"""Installed, versioned equity operators. Only these functions are shared."""
import polars as pl

ID, DAY = "instrument_id", "trade_date"
KEYS = [ID, DAY]
R = pl.col("ret")


def clean(data):
    data = data.filter(~pl.col("ambiguous") & (pl.col("close") > 0) & (pl.col("factor") > 0))
    data = data.sort(KEYS).with_columns(price=pl.col("close") / pl.col("factor"))
    price = pl.col("price")
    change = price / price.shift(1).over(ID) - 1
    adjacent = pl.col(DAY).shift(1).over(ID) == pl.col("_previous_session")
    return data.select(*KEYS, "ticker", "volume",
                       pl.when(adjacent & change.is_between(-.5, 1)).then(change).alias("ret"))


def forward(data):
    # Realised P&L is joined only after ranking, never used to filter candidates.
    return data.select(*KEYS, "ticker", R.shift(-1).over(ID).alias("realized"))


def market_sums(data):
    return data.filter(R.is_finite()).group_by(DAY).agg(R.sum(), pl.len().alias("n")).rows()


def market(data):
    df = pl.DataFrame([row for part in data for row in part],
                      schema={DAY: pl.String, "sum": pl.Float64, "n": pl.Int64}, orient="row")
    return df.group_by(DAY).agg((pl.col("sum").sum()/pl.col("n").sum()).alias("m")).sort(DAY)


def _panel(data, expr):
    return data.select(*KEYS, expr.over(ID).alias("value")).filter(pl.col("value").is_finite())


def momentum(data, window):
    return _panel(data, R.log1p().rolling_sum(window).exp() - 1)


def volatility(data, window):
    return _panel(data, R.rolling_std(window))


def liquidity(data, window):
    return _panel(data, pl.col("volume").rolling_mean(window).log())


def reversal(data, window):
    return _panel(data, 1 - R.log1p().rolling_sum(window).exp())


def beta(data, benchmark, window):
    df = data.join(benchmark, on=DAY, how="left", maintain_order="left")
    m = pl.col("m")
    variance = m.rolling_var(window)
    return _panel(df, pl.when(variance > 1e-12).then(pl.rolling_cov(R, m, window_size=window)/variance))


def standardize(data):
    x = pl.col("value")
    z = ((x-x.mean())/x.std()).over(DAY)
    return data.with_columns(value=z).filter(pl.col("value").is_finite())


# Scope and implementation version are part of the Master comparison key.
OPERATORS = {fn.__name__: (fn, "partition", 1) for fn in
             (clean, forward, market_sums, momentum, volatility, liquidity, reversal, beta)}
OPERATORS.update(market=(market, "all", 1), standardize=(standardize, "date", 1))
