"""日频风格轮动。参考 Qlib Alpha158 的多窗口特征思路，自定义攻守权重。
https://github.com/microsoft/qlib/blob/main/qlib/contrib/data/loader.py
"""
import polars as pl
from quant.api import (DAY, ID, KEYS, Portfolio, beta, clean, combine, forward,
                       liquidity, market, market_sums, momentum, reversal, standardize, volatility)

PARAMETER_SCHEMA = {
    "title": "市场风格轮动 · 15 条因子分支",
    "fields": {
        "top": {"label":"目标持股数","type":"integer","default":30,"min":1,"max":200},
        "lookback": {"label":"市场趋势窗口（日）","type":"integer","default":20,"min":2,"max":252},
        "cost_bps": {"label":"单边成本（基点）","type":"integer","default":10,"min":0,"max":1000}
    }
}

FAMILIES = {
    "mom": (momentum, "动量", (20, 60, 120)),
    "rev": (reversal, "反转", (3, 5, 10)),
    "vol": (volatility, "波动", (20, 60, 120)),
    "liq": (liquidity, "流动性", (5, 20, 60)),
    "beta": (beta, "贝塔", (60, 120, 252)),
}


class RegimeRotation(Portfolio):
    def workflow(self, data, params):
        prices = data.apply(clean, by="partition", label="日收益清洗")
        sums = prices.apply(market_sums, by="partition", label="市场分区统计")
        index = sums.apply(market, by="all", label="等权市场收益")
        state = index.apply(self.regime, by="all", label="市场趋势与调仓日")
        groups = {}
        for key, (fn, title, windows) in FAMILIES.items():
            source = combine(data=prices, benchmark=index) if fn is beta else prices
            signals = {}
            for n in windows:
                label = title + str(n)
                raw = source.apply(fn, by="partition", window=n, label=label)
                signals[f"w{n}"] = raw.apply(standardize, by="date", label="标准化 " + label)
            groups[key] = combine(**signals).apply(self.blend, by="date", label=title+"多周期合成")
        attack = combine(mom=groups["mom"], liq=groups["liq"], vol=groups["vol"]).apply(
            self.attack, by="date", label="进攻评分")
        defense = combine(rev=groups["rev"], vol=groups["vol"], beta=groups["beta"]).apply(
            self.defense, by="date", label="防守评分")
        picks = combine(attack=attack, defense=defense, state=state).apply(
            self.select, by="date", label="按市场趋势选股")
        returns = prices.apply(forward, by="partition", label="次日收益")
        # 选股日与持仓日可能跨越两个日期分片，全局对齐后再回测。
        pnl = combine(picks=picks, returns=returns).apply(self.match, by="all", label="下一日建仓与收益匹配")
        return pnl.apply(self.backtest, by="all", label="等权扣费回测")

    def regime(self, data, params):
        return data.sort(DAY).select(
            DAY, pl.col(DAY).shift(-1).alias("execution"),
            (pl.col("m").log1p().rolling_sum(params["lookback"]) > 0).alias("rising")
        ).drop_nulls()

    def blend(self, params, **signals):
        # 只对三个窗口均有效的股票打分，截断极端标准分。
        parts = [v.select(*KEYS, pl.col("value").clip(-3, 3).alias(k)) for k, v in signals.items()]
        panel = parts[0]
        for other in parts[1:]:
            panel = panel.join(other, on=KEYS)
        return panel.select(*KEYS, pl.mean_horizontal(*signals).alias("value"))

    def attack(self, mom, liq, vol, params):
        return self.weighted(mom, liq, vol, (.6, .25, -.15))

    def defense(self, rev, vol, beta, params):
        return self.weighted(rev, vol, beta, (.2, -.4, -.4))

    def weighted(self, a, b, c, weights):
        panel = a.join(b.rename({"value":"b"}), on=KEYS).join(c.rename({"value":"c"}), on=KEYS)
        score = sum(pl.col(k)*w for k, w in zip(("value", "b", "c"), weights))
        return panel.select(*KEYS, score.round(10).alias("score"))

    def select(self, attack, defense, state, params):
        candidates = pl.concat([
            frame.join(state.filter(pl.col("rising") == rising), on=DAY)
            for frame, rising in ((attack, True), (defense, False))
        ])
        ordered = candidates.sort([DAY, "score", ID], descending=[False, True, False])
        return ordered.group_by(DAY).head(params["top"]).select(ID, pl.col("execution").alias(DAY))


STRATEGY = RegimeRotation(PARAMETER_SCHEMA, {})
