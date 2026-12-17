"""Shared strategy template. Ranking and portfolio accounting remain private to a selection."""
import math

import polars as pl

from quant.common.workflow import combine
from . import (ID, DAY, KEYS, clean, forward, market_sums, market, momentum, volatility,
               reversal, liquidity, beta, standardize)

FACTORS = {"mom": (momentum, "动量"), "vol": (volatility, "波动"),
           "liq": (liquidity, "流动性"), "rev": (reversal, "反转"), "beta": (beta, "贝塔")}


class Portfolio:
    def __init__(self, schema, weights):
        self.title = schema["title"]
        self.fields = schema["fields"]
        self.weights = weights

    # 检查参数是否合法，并补齐没有填写的默认值。返回整理好的参数字典
    def prepare(self, params):
        if params.keys() - self.fields.keys():
            raise ValueError("未知参数 " + str(params.keys() - self.fields.keys()))
        result = {}
        for key, field in self.fields.items():
            value = params.get(key, field["default"])
            if type(value) is not int or not field["min"] <= value <= field["max"]:
                raise ValueError(field["label"] + " 超出整数范围")
            result[key] = value
        return result
 
 # 输入data是一个包含workflow的dataref对象
    def workflow(self, data, params):
        prices = data.apply(clean, by="partition", label="日收益清洗")
        signals = {}
        for key in self.weights:
            method, title = FACTORS[key]
            source = prices
            if key == "beta":
                sums = prices.apply(market_sums, by="partition", label="市场分区统计")
                index = sums.apply(market, by="all", label="等权市场")
                source = combine(data=prices, benchmark=index)
            label = title + str(params[key])
            raw = source.apply(method, by="partition", label=label, window=params[key])
            signals[key] = raw.apply(standardize, by="date", label="Z · " + label)
        realized = prices.apply(forward, by="partition", label="次日收益")
        picks = combine(**signals).apply(self.rank, by="date", label=self.title + "选股")
        pnl = combine(picks=picks, returns=realized).apply(self.match, by="date", label=self.title + "持仓")
        return pnl.apply(self.backtest, by="all", label=self.title + "回测")

    def rank(self, params, **signals):
        scores = None
        for key, weight in self.weights.items():
            part = signals[key].select(*KEYS, (pl.col("value") * weight).alias(key))
            scores = part if scores is None else scores.join(part, on=KEYS)
        scores = scores.select(*KEYS, pl.sum_horizontal(*self.weights).alias("score"))
        return scores.sort([DAY, "score", ID], descending=[False, True, False]).group_by(
            DAY, maintain_order=True).head(params["top"])

    #将每天实际持有的股票与对应的次日收益匹配起来
    def match(self, picks, returns, params):
        # Keep an empty row for trading days with no eligible stocks.
        dates = returns.select(DAY).unique()
        return dates.join(picks, on=DAY, how="left").join(returns, on=KEYS, how="left")

    def backtest(self, data, params):
        days = data.sort([DAY, ID]).group_by(DAY, maintain_order=True).agg(
            pl.col(ID).drop_nulls(), pl.col("ticker").drop_nulls(),
            pl.col("realized").fill_null(0))
        if days.height < 2:
            raise ValueError("回测至少需要两个交易日")
        previous, history = {}, []
        nav = peak = 1.
        drawdown = total_turn = 0.
        for day, ids, _, returns in days.head(-1).iter_rows():
            if not ids and not history:
                continue
            weights = {code: 1/len(ids) for code in ids}
            turnover = 1 - sum(min(w, previous.get(code, 0)) for code, w in weights.items())
            if not ids and not previous:
                turnover = 0.
            gross = sum(returns)/len(ids) if ids else 0.
            net = gross - turnover * params["cost_bps"]/10000
            nav *= 1 + net
            peak = max(nav, peak)
            drawdown = min(drawdown, nav/peak - 1)
            history.append(net)
            total_turn += turnover
            previous = {code: w*(1+r)/(1+gross) for (code,w),r in zip(weights.items(), returns)}
        if not history:
            raise ValueError("窗口内没有可用信号，请缩短窗口或补充行情")
        series = pl.Series(history)
        std = series.std()
        return dict(days=len(history), cumulative=nav-1, max_drawdown=drawdown,
                    sharpe=math.sqrt(252)*series.mean()/std if std else None,
                    turnover=total_turn/len(history), asof=days[DAY][-1],
                    holdings=days["ticker"][-1].to_list())
