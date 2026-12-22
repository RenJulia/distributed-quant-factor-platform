"""Alpha158 风格分钟轮动。参考 Qlib Alpha158DL，窗口改为收盘前的交易分钟。
https://github.com/microsoft/qlib/blob/main/qlib/contrib/data/loader.py
每个交易日输出 13 + 5 × 29 个有方向的特征。日频换仓，不做分钟撮合。
"""
import numpy as np
import polars as pl

from quant.api import DAY, ID, KEYS, Portfolio

PARAMETER_SCHEMA = {
    "title": "分钟 Alpha158 · 多周期轮动",
    "fields": {
        "top": {"label":"目标持股数","type":"integer","default":30,"min":1,"max":500},
        "cost_bps": {"label":"单边成本（基点）","type":"integer","default":10,"min":0,"max":1000}
    }
}


def ratio(a, b):
    # 无成交、无振幅时用中性值，避免无穷大进入排名。
    return np.divide(a, b, out=np.zeros_like(a, dtype=float), where=b != 0)


def corr(x, y):
    x = x - x.mean(axis=1, keepdims=True)
    y = y - y.mean(axis=1, keepdims=True)
    return ratio((x*y).sum(1), np.sqrt((x*x).sum(1)*(y*y).sum(1)))


def sessions(data):
    # cn_1min 清单按股票、日期、分钟排序。检查边界，避免跨股票或跨日拼接。
    first = data[::241]
    if (data.height % 241 or not first.select(KEYS).equals(data[240::241].select(KEYS))
            or first.select(KEYS).is_duplicated().any()
            or not first["timestamp"].dt.strftime("%H:%M").eq("09:30").all()
            or not data["timestamp"][240::241].dt.strftime("%H:%M").eq("15:00").all()):
        raise ValueError("需要每个股票交易日 241 条有序分钟行情，含 09:30 开盘记录")
    return first.select(KEYS)


def window(data, n):
    keys = sessions(data)
    def bars(k):
        return data[k].to_numpy().reshape(-1, 241)[:, -n-1:]
    prices, volumes = bars("close"), bars("volume").astype(float)
    c, v = prices[:, 1:], volumes[:, 1:]
    h, l, amount = (bars(k)[:, 1:] for k in ("high", "low", "amount"))
    r = np.diff(prices, axis=1)/prices[:, :-1]
    dv = np.diff(np.log1p(volumes), axis=1)
    end, high, low = c[:, -1], h.max(1), l.min(1)
    t = np.arange(n) - (n-1)/2
    slope = (c*t).sum(1)/(t*t).sum()
    error = c - c.mean(1, keepdims=True) - slope[:, None]*t
    trend = corr(c, t[None, :])
    q20, q80 = np.quantile(c, [.2, .8], axis=1)
    flow = np.sign(r)
    total = v.sum(1)
    features = {
        "roc": end/prices[:, 0]-1, "ma": end/c.mean(1)-1,
        "slope": slope/end, "fit": trend*abs(trend), "residual": error[:, -1]/end,
        "strength": ratio(r.sum(1), abs(r).sum(1)), "breadth": flow.mean(1),
        "high": end/high-1, "low": end/low-1, "rsv": ratio(end-low, high-low),
        "q80": end/q80-1, "q20": end/q20-1, "rank": (c < end[:, None]).mean(1),
        "high_time": h.argmax(1)/n, "low_time": -l.argmin(1)/n,
        "volatility": -r.std(1), "downside": -np.sqrt((np.minimum(r, 0)**2).mean(1)),
        "dispersion": -c.std(1)/end, "range": -((h-l)/c).mean(1),
        "noise": -error.std(1)/end, "weighted_risk": -ratio((abs(r)*v).sum(1), total),
        "volume_ratio": ratio(v[:, -1], v.mean(1)), "volume_cv": -ratio(v.std(1), v.mean(1)),
        "price_volume": corr(c, np.log1p(v)), "return_volume": corr(r, dv),
        "volume_strength": ratio(dv.sum(1), abs(dv).sum(1)),
        "money_flow": ratio((flow*amount).sum(1), amount.sum(1)),
        "vwap": ratio(end*total-amount.sum(1), amount.sum(1)),
        "illiquidity": -ratio(abs(r).sum(1), amount.sum(1)),
    }
    return keys.with_columns(pl.Series(f"{k}_{n}", x) for k, x in features.items())


class MinuteAlpha(Portfolio):
    market_fields = ["timestamp", "open", "high", "low", "close", "volume", "amount", "adjusted_close"]

    def workflow(self, data, params):
        panel = data.apply(self.panel, by="partition", label="分区计算 158 特征与次日收益")
        matched = panel.apply(self.rank_match, by="date", label="截面排名、选股与收益匹配")
        return matched.apply(self.backtest, by="all", label="等权轮动与扣费")

    def panel(self, data, params):
        # 同一股票分区只加载一次，五个窗口共享分钟行情。
        base = self.candle(data, params)
        branches = {f"m{n}": getattr(self, f"m{n}")(data, params) for n in (5, 15, 30, 60, 240)}
        signals = self.align(base, params, **branches).with_columns(pl.lit(True).alias("eligible"))
        # 保留无信号的交易日，便于回测正确处理空仓。
        return self.prices(base, params).join(signals, on=KEYS, how="left").sort(DAY)

    def rank_match(self, data, params):
        returns = data.select(*KEYS, "ticker", "realized")
        signals = data.filter(pl.col("eligible")).drop("eligible", "ticker", "realized")
        return self.match(self.select(signals, params), returns, params)

    def m5(self, data, params):
        return window(data, 5)

    def m15(self, data, params):
        return window(data, 15)

    def m30(self, data, params):
        return window(data, 30)

    def m60(self, data, params):
        return window(data, 60)

    def m240(self, data, params):
        return window(data, 240)

    def candle(self, data, params):
        keys = sessions(data)
        def bars(name):
            return data[name].to_numpy().reshape(-1, 241)
        o, c = bars("open")[:, 0], bars("close")[:, -1]
        h, l = bars("high").max(1), bars("low").min(1)
        v = bars("volume")
        width, body = h-l, c-o
        upper, lower = h-np.maximum(o, c), np.minimum(o, c)-l
        noon = bars("close")[:, 120]
        features = dict(body=body/o, amplitude=-width/o, body_share=ratio(body, width),
                        upper=-upper/o, lower=lower/o, upper_share=-ratio(upper, width),
                        lower_share=ratio(lower, width), balance=(lower-upper)/o,
                        location=ratio(lower-upper, width), morning=noon/o-1, afternoon=c/noon-1,
                        tail=ratio(v[:, -30:].sum(1), v.sum(1)), activity=(v > 0).mean(1))
        return keys.with_columns(data["_previous_session"][::241].alias("prev"),
                                 data["adjusted_close"][240::241].alias("price"),
                                 pl.Series("traded", v.sum(1)>0),
                                 *[pl.Series(k, x) for k, x in features.items()])

    def align(self, base, params, **branches):
        # 将前一交易日的特征连接到今日，不跨缺失日期沿用旧信号。
        today = base.filter(pl.col("price").is_not_null() & pl.col("traded")).select(*KEYS, "prev")
        features = base.drop("prev", "price")
        for part in branches.values():
            features = features.join(part, on=KEYS, validate="1:1")
        prior = features.filter(pl.col("traded")).drop("traded").rename({DAY:"prev"})
        return today.join(prior, on=[ID, "prev"]).drop("prev")

    def prices(self, data, params):
        data = data.sort([ID, DAY])
        price = pl.col("price")
        consecutive = pl.col("prev").shift(-1).over(ID) == pl.col(DAY)
        return data.select(*KEYS, pl.col(ID).alias("ticker"),
                           pl.when(consecutive).then(price.shift(-1).over(ID)/price-1).alias("realized"))

    def select(self, data, params):
        ranks = [pl.col(k).rank("average").over(DAY) for k in data.columns if k not in KEYS]
        return (data.select(*KEYS, pl.mean_horizontal(ranks).alias("score"))
                .sort([DAY, "score", ID], descending=[False, True, False])
                .group_by(DAY).head(params["top"]))


STRATEGY = MinuteAlpha(PARAMETER_SCHEMA, {})
