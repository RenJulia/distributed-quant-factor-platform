"""Qlib Topk-Dropout 调仓规则的简化实现，使用本平台的信号和回测。
https://qlib.readthedocs.io/en/latest/component/strategy.html
同一批上传两次，分别将 drop 设为 2 和 10，观察共用的因子与独立的持仓。
"""
import polars as pl

from factors import DAY, ID, KEYS, clean, forward, momentum, volatility, liquidity, standardize
from factors.portfolio import Portfolio
from quant.common.workflow import combine

PARAMETER_SCHEMA = {
    "title": "Topk-Dropout 轮换",
    "fields": {
        "fast": {"label":"短期动量（日）","type":"integer","default":20,"min":2,"max":504},
        "slow": {"label":"长期动量（日）","type":"integer","default":120,"min":3,"max":504},
        "vol": {"label":"波动率（日）","type":"integer","default":60,"min":2,"max":504},
        "liq": {"label":"流动性（日）","type":"integer","default":20,"min":2,"max":504},
        "top": {"label":"目标持股数","type":"integer","default":30,"min":1,"max":200},
        "drop": {"label":"每日主动替换上限","type":"integer","default":2,"min":0,"max":200},
        "cost_bps": {"label":"换手成本（基点）","type":"integer","default":10,"min":0,"max":1000}
    }
}

# 继承portifolio类，更新rotation类
class Rotation(Portfolio):
    def prepare(self, params):
        p = super().prepare(params)
        if p["fast"] >= p["slow"] or p["drop"] > p["top"]:
            raise ValueError("短期窗口须小于长期窗口，每日替换数不能超过目标持股数")
        return p

    def workflow(self, data, params):
        prices = data.apply(clean, by="partition", label="日收益清洗")
        signals = {}
        for key, fn in [("fast", momentum), ("slow", momentum),
                        ("vol", volatility), ("liq", liquidity)]:
            raw = prices.apply(fn, by="partition", window=params[key], label=key + str(params[key]))
            signals[key] = raw.apply(standardize, by="date", label="标准化 " + key)
        scores = combine(**signals).apply(self.score, by="date", label="截面评分")
        # 昨日持仓决定今日能替换哪些股票，不能在日期分片边界重新建仓。
        picks = scores.apply(self.rotate, by="all", label=f"逐日轮换 ≤ {params['drop']}")
        returns = prices.apply(forward, by="partition", label="次日收益")
        pnl = combine(picks=picks, returns=returns).apply(self.match, by="all", label="匹配次日收益")
        return pnl.apply(self.backtest, by="all", label="等权回测")

    def score(self, params, **signals):
        scores = None
        for key, weight in self.weights.items():
            part = signals[key].select(*KEYS, (pl.col("value") * weight).alias(key))
            scores = part if scores is None else scores.join(part, on=KEYS)
        return scores.select(*KEYS, pl.sum_horizontal(*self.weights).alias("score"))

    def rotate(self, data, params):
        k, limit = params["top"], params["drop"]
        ordered = data.sort([DAY, "score", ID], descending=[False, True, False])
        days = ordered.group_by(DAY, maintain_order=True).agg(ID)
        held, rows = set(), []
        for day, ranked in days.iter_rows():
            # 无有效评分的旧持仓退出候选池，空位另行补齐。
            outside = [s for s in ranked[k:] if s in held]
            keep = outside[:max(0, len(outside) - limit)]
            selected = [s for s in ranked[:k] if s in held]
            selected.extend(keep)
            newcomers = [s for s in ranked[:k] if s not in held]
            selected.extend(newcomers[:k - len(selected)])
            held = set(selected)
            rows.extend((day, code) for code in selected)
        return pl.DataFrame(rows, schema={DAY: pl.String, ID: pl.String}, orient="row")


STRATEGY = Rotation(PARAMETER_SCHEMA, {"fast": 0.2, "slow": 0.4, "vol": -0.3, "liq": 0.1})
