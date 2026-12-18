"""Independent strategy demo: each selection owns its inputs and one full backtest."""
import polars as pl

from factors import DAY, ID, KEYS, clean, forward
from factors.portfolio import Portfolio


class IndependentPortfolio(Portfolio):
    def __init__(self, schema):
        super().__init__(schema, {"signal": 1.0})

    def workflow(self, data, params):
        # Keep each selection's partition reads separate, even for the same market.
        history = data.apply(self.history, by="partition", label=self.title + " · 备数")
        return history.apply(self.run, by="all", label=self.title + " · 选股回测")

    def history(self, data, params):
        return clean(data)

    def signal(self, params):
        """Return a trailing Polars expression for one stock. Larger values rank first."""
        raise NotImplementedError

    def run(self, data, params):
        prices = data.sort([ID, DAY])
        values = prices.select(*KEYS, self.signal(params).over(ID).alias("value"))
        valid = values.filter(pl.col("value").is_finite())
        picks = self.rank(params, signal=valid)
        matched = self.match(picks, forward(prices), params)
        return self.backtest(matched, params)
