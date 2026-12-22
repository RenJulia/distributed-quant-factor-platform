"""中证 500 固定池轮动。使用平台 Qlib 日线，非 Alpha158 模型复刻。
特征思路见 https://github.com/microsoft/qlib/blob/main/qlib/contrib/data/loader.py
涨跌幅占比参考 TA-Lib RSI，采用等权滚动窗口而非 Wilder 平滑。
"""
import numpy as np
import polars as pl
from quant.api import DAY, ID, KEYS, Portfolio, clean, combine, forward

PARAMETER_SCHEMA = {
    "title": "日频 Alpha158 · 多周期轮动",
    "fields": {
        "expanded": {"label":"逐因子建图（0 合并，1 展开）","type":"integer","default":0,"min":0,"max":1},
        "top": {"label":"目标持股数","type":"integer","default":30,"min":1,"max":200},
        "drop": {"label":"每日主动替换上限","type":"integer","default":5,"min":0,"max":200},
        "cost_bps": {"label":"单边成本（基点）","type":"integer","default":10,"min":0,"max":1000}
    }
}

WINDOWS = (5, 15, 30, 60, 240)
WEIGHTS = {"trend": .35, "range": .20, "risk": .20, "flow": .15, "candle": .10}
LABELS = {
    "trend": ("动量", "均线偏离", "趋势斜率", "趋势拟合", "末端残差", "涨跌强度", "涨跌广度"),
    "range": ("距高点", "距低点", "区间位置", "高分位偏离", "低分位偏离", "价格排名", "高点时序", "低点时序"),
    "risk": ("波动率", "下行风险", "相对波动", "振幅", "趋势噪声", "量加权风险"),
    "flow": ("相对成交量", "成交量波动", "量价相关", "涨跌量相关", "量增强度", "成交额方向", "均价偏离", "非流动性"),
    "candle": ("实体收益", "全段振幅", "实体占比", "上影线", "下影线", "上影占比", "下影占比",
               "影线差", "收盘位置", "前半段收益", "后半段收益", "末30日量占比", "活跃占比"),
}
FAMILY = {"trend":"趋势", "range":"区间", "risk":"风险", "flow":"量价", "candle":"K线"}


def ratio(x, y):
    return pl.when(y != 0).then(x / y).otherwise(0.)


def extreme_time(x, n, high):
    # 与分钟版一样，并列极值取最早的一个。每次只处理一只股票。
    def rolling(series):
        values = series.to_numpy()
        out = np.full(len(values), np.nan)
        if len(values) >= n:
            view = np.lib.stride_tricks.sliding_window_view(values, n)
            out[n-1:] = (np.argmax if high else np.argmin)(view, axis=1) / n
        return pl.Series(out)
    return x.map_batches(rolling, return_dtype=pl.Float64)


def features(n):
    """与分钟策略 window 同序。n 根日线的收益需要额外一根基准线。"""
    c, h, l, v, r, dv, amount = (
        pl.col(k) for k in ("close", "high", "low", "volume", "ret", "dv", "amount"))

    def mean(x):
        return x.rolling_mean(n)

    def std(x):
        return x.rolling_std(n, ddof=0)

    def corr(x, y):
        cov = pl.rolling_cov(x, y, window_size=n, ddof=0)
        valid = (x.rolling_max(n) > x.rolling_min(n)) & (y.rolling_max(n) > y.rolling_min(n))
        return pl.when(valid).then(ratio(cov, std(x)*std(y)).clip(-1, 1)).otherwise(0.)

    high, low = h.rolling_max(n), l.rolling_min(n)
    t = pl.int_range(pl.len()).cast(pl.Float64)
    var_t = (n*n-1) / 12
    slope = pl.rolling_cov(c, t, window_size=n, ddof=0) / var_t
    slope = pl.when(c.rolling_max(n) > c.rolling_min(n)).then(slope).otherwise(0.)
    trend = ratio(slope * var_t**.5, std(c)).clip(-1, 1)
    # 最小二乘残差方差 = 价格方差 - 斜率² × 时间方差。
    noise = (c.rolling_var(n, ddof=0) - slope**2 * var_t).clip(lower_bound=0).sqrt()
    return {
        "trend": [
            c / c.shift(n) - 1, c / mean(c) - 1, slope / c, trend * trend.abs(),
            (c - mean(c) - slope * ((n-1)/2)) / c, ratio(mean(r), mean(r.abs())), mean(r.sign()),
        ],
        "range": [
            c / high - 1, c / low - 1, ratio(c-low, high-low),
            c / c.rolling_quantile(.8, interpolation="linear", window_size=n) - 1,
            c / c.rolling_quantile(.2, interpolation="linear", window_size=n) - 1,
            (c.rolling_rank(n, method="min").cast(pl.Float64)-1)/n,
            extreme_time(h, n, True), -extreme_time(l, n, False),
        ],
        "risk": [
            -std(r), -mean(r.clip(upper_bound=0).pow(2)).sqrt(), -std(c)/c,
            -mean((h-l)/c), -noise/c, -ratio(mean(r.abs()*v), mean(v)),
        ],
        "flow": [
            ratio(v, mean(v)), -ratio(std(v), mean(v)), corr(c, v.log1p()), corr(r, dv),
            ratio(mean(dv), mean(dv.abs())), ratio(mean(r.sign()*amount), mean(amount)),
            ratio(c*mean(v)-mean(amount), mean(amount)), -ratio(mean(r.abs()), mean(amount)),
        ],
    }


def candle_features():
    # 一天 241 条分钟记录映射到滚动 241 根日线，首尾均包含。
    o, h, l, c, v = (pl.col(k) for k in ("open", "high", "low", "close", "volume"))
    o, h, l = o.shift(240), h.rolling_max(241), l.rolling_min(241)
    width, body = h-l, c-o
    upper, lower = h-pl.max_horizontal(o,c), pl.min_horizontal(o,c)-l
    mid = c.shift(120)
    return [body/o, -width/o, ratio(body, width), -upper/o, lower/o, -ratio(upper, width),
            ratio(lower, width), (lower-upper)/o, ratio(lower-upper, width), mid/o-1, c/mid-1,
            ratio(v.rolling_sum(30), v.rolling_sum(241)), (v > 0).cast(pl.Float64).rolling_mean(241)]



class AlphaRotation(Portfolio):
    market_fields = ["open", "high", "low", "close", "volume", "amount", "ambiguous", "qlib_volume"]

    def prepare(self, params):
        p = super().prepare(params)
        if p["drop"] > p["top"]:
            raise ValueError("每日主动替换数不能超过持股数")
        return p

    def workflow(self, data, params):
        if params["expanded"]:
            base = data.apply(self.inputs, by="partition", label="量价预处理")
            blocks = {}
            for key, labels in LABELS.items():
                for n in ((0,) if key == "candle" else WINDOWS):
                    prefix = f"{key}_{n}"
                    signals = {}
                    for j, label in enumerate(labels):
                        # 具名输入携带特征标识，Worker 重新加载源码后也能定位同一个公式。
                        name = f"{prefix}_{j}"
                        signals[name] = combine(**{name: base}).apply(
                            self.single, by="partition", label=f"{n}日{label}" if n else label)
                    blocks[prefix] = combine(**signals).apply(
                        self.blend, by="partition", label=(f"{n}日" if n else "") + FAMILY[key]+"合成")
            groups = combine(base=base, **blocks).apply(self.aggregate, by="partition", label="跨周期五组信号")
        else:
            groups = data.apply(self.compute, by="partition", label="158 特征与五组信号")
        scores = groups.apply(self.score, by="date", label="截面排序与加权")
        picks = scores.apply(self.rotate, by="all", label="跨日限额轮动")
        prices = data.apply(clean, by="partition", label="日收益清洗")
        returns = prices.apply(forward, by="partition", label="次日收益")
        pnl = combine(picks=picks, returns=returns).apply(self.match, by="date", label="匹配次日收益")
        return pnl.apply(self.backtest, by="all", label="扣费回测")

    def inputs(self, data, params):
        valid = [pl.col(k).is_finite() & (pl.col(k) > 0)
                 for k in ("open", "high", "low", "close")]
        valid.extend(pl.col(k).is_finite() & (pl.col(k) >= 0) for k in ("volume", "amount"))
        df = data.filter(~pl.col("ambiguous") & pl.all_horizontal(valid)).sort(KEYS)
        adjacent = pl.col(DAY).shift().over(ID) == pl.col("_previous_session")
        df = df.with_columns(
            ret=pl.col("close").pct_change().over(ID),
            dv=pl.col("volume").log1p().diff().over(ID),
            gap=(~adjacent.fill_null(False)).cast(pl.Int32))
        return df

    def single(self, params, **inputs):
        (name, df), = inputs.items()
        key, n, j = name.split("_")
        expr = (candle_features()[int(j)] if key == "candle"
                else features(int(n))[key][int(j)]).over(ID)
        # 同一分区所有分支只做逐行投影，不改变排序和行数。
        return df.select(expr.alias("value"))

    def blend(self, params, **signals):
        values = []
        for name in sorted(signals, key=lambda k: int(k.split("_")[-1])):
            col = signals[name]["value"].alias(name)
            values.append(col if name.startswith("candle_") else col.fill_nan(0).arctan())
        return pl.DataFrame(values).select(pl.mean_horizontal(pl.all()).alias("value"))

    def aggregate(self, base, params, **blocks):
        groups = {"candle": blocks["candle_0"]["value"]}
        for key in WEIGHTS:
            if key != "candle":
                groups[key] = sum(blocks[f"{key}_{n}"]["value"] / len(WINDOWS) for n in WINDOWS)
        return self.lag(base, groups)

    def compute(self, data, params):
        df = self.inputs(data, params)
        # 按窗口逐批计算，避免把 158 列中间值写入共享目录。
        groups = {}
        for n in WINDOWS:
            block = features(n)
            names = {key: [f"{key}{j}" for j in range(len(items))] for key, items in block.items()}
            frame = df.select([x.over(ID).alias(name) for key, items in block.items()
                               for name, x in zip(names[key], items)])
            for key, cols in names.items():
                # 无量纲值经 atan 限制异常值的影响。常量序列的相关系数按中性处理。
                value = frame.select(pl.mean_horizontal(
                    [pl.col(k).fill_nan(0).arctan() for k in cols]).alias(key))[key]
                groups[key] = groups.get(key, 0) + value / len(WINDOWS)
        groups["candle"] = df.select(pl.mean_horizontal([x.over(ID) for x in candle_features()]).alias("candle"))["candle"]
        return self.lag(df, groups)

    def lag(self, df, groups):
        # T 日收盘选股只用截至 T-1 的信号。要求连续交易且具备完整最长窗口。
        return (df.with_columns(**groups)
                .with_columns([pl.col(k).shift().over(ID).alias(k) for k in WEIGHTS])
                .filter(pl.col("gap").rolling_sum(max(WINDOWS)+1).over(ID) == 0,
                        pl.col("volume") > 0, pl.col("volume").shift().over(ID) > 0)
                .select(*KEYS, *WEIGHTS))

    def score(self, data, params):
        # 分片内按日做横截面百分位，等值股票共享排名。
        # 消除不同线程归约产生的浮点尾差。平均名次乘 2 后为整数，权重按百分数计。
        ranks = [(pl.col(k).round(10).rank("average").over(DAY) * 2).cast(pl.Int64) * round(100*w)
                 for k, w in WEIGHTS.items()]
        return data.select(*KEYS, (pl.sum_horizontal(ranks) / (200 * pl.len().over(DAY))).alias("score"))

    def rotate(self, data, params):
        k, limit = params["top"], params["drop"]
        ordered = data.sort([DAY, "score", ID], descending=[False, True, False])
        held, rows = set(), []
        for day, ranked in ordered.group_by(DAY, maintain_order=True).agg(ID).iter_rows():
            # 失去资格的持仓强制退出。其余旧仓中只淘汰落在前 K 之外的末位股票。
            outside = [x for x in ranked[k:] if x in held]
            keep = outside[:max(0, len(outside)-limit)]
            selected = [x for x in ranked[:k] if x in held] + keep
            selected += [x for x in ranked[:k] if x not in held][:k-len(selected)]
            held = set(selected)
            rows.extend((day, code) for code in selected)
        return pl.DataFrame(rows, schema={DAY:pl.String, ID:pl.String}, orient="row")


STRATEGY = AlphaRotation(PARAMETER_SCHEMA, WEIGHTS)
