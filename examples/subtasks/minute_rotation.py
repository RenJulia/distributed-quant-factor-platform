"""1 分钟量价信号，隔日收盘轮动。仅用于固定池计算演示。"""
import polars as pl

from quant.api import DAY, ID, KEYS, Portfolio, combine


PARAMETER_SCHEMA = {
    "title": "分钟量价轮动 · 日内信号",
    "fields": {
        "top": {"label":"目标持股数","type":"integer","default":30,"min":1,"max":500},
        "cost_bps": {"label":"换手成本（基点）","type":"integer","default":10,"min":0,"max":1000}
    }
}


class MinuteRotation(Portfolio):
    market_fields = ["timestamp", "open", "close", "volume", "amount", "adjusted_close"]

    def workflow(self, data, params):
        daily = data.apply(self.intraday, by="partition", label="分钟行情与日内特征")
        scores = daily.apply(self.lag, by="partition", label="信号滞后一个交易日")
        returns = daily.apply(self.prices, by="partition", label="复权收盘与次日收益")
        picks = scores.apply(self.select, by="date", label="截面排名与轮动")
        matched = combine(picks=picks, returns=returns).apply(self.match, by="date", label="持仓收益匹配")
        return matched.apply(self.backtest, by="all", label="等权扣费回测")

    def intraday(self, data, params):
        # 导入时已按股票和时间戳升序排列。09:30 开盘记录计入成交量。
        c, v = pl.col("close"), pl.col("volume")
        tail = pl.col("timestamp").dt.time() > pl.time(14, 30)
        return (data.group_by(KEYS).agg(
            pl.col("_previous_session").first().alias("prev"),
            pl.col("adjusted_close").last().alias("price"),
            pl.len().alias("bars"),
            (c.last()/pl.col("open").first()-1).alias("momentum"),
            c.log().diff().pow(2).sum().sqrt().alias("risk"),
            (v.filter(tail).sum()/v.sum()).alias("tail"),
            (c.last()*v.sum()/pl.col("amount").sum()-1).alias("premium"))
            .sort(KEYS))

    def lag(self, data, params):
        # 只用上一完整交易日的信号，跨停牌不沿用旧信号。
        valid = ((pl.col(DAY).shift().over(ID)==pl.col("prev"))
                 & (pl.col("bars").shift().over(ID)==241) & pl.col("price").is_not_null())
        fields = ["momentum","risk","tail","premium"]
        return (data.with_columns(pl.col(*fields).shift().over(ID))
                .filter(valid & pl.all_horizontal(pl.col(*fields).is_finite())).select(*KEYS,*fields))

    def prices(self, data, params):
        following = pl.col("prev").shift(-1).over(ID)==pl.col(DAY)
        price = pl.col("price")
        return data.select(*KEYS, pl.col(ID).alias("ticker"),
                           pl.when(following).then(price.shift(-1).over(ID)/price-1).alias("realized"))

    def select(self, data, params):
        weights = {"momentum":.35, "risk":-.30, "tail":.15, "premium":.20}
        score = sum(w*pl.col(k).round(10).rank("average").over(DAY) for k,w in weights.items())
        return (data.select(*KEYS,score.round(8).alias("score"))
                .sort([DAY,"score",ID],descending=[False,True,False])
                .group_by(DAY).head(params["top"]))


STRATEGY = MinuteRotation(PARAMETER_SCHEMA, {})
