import polars as pl

from quant.api import IndependentPortfolio

PARAMETER_SCHEMA = {
    "title": "成交额放大",
    "fields": {
        "window": {"label": "窗口（日）", "type": "integer", "default": 20, "min": 2, "max": 504},
        "top": {"label": "持股上限", "type": "integer", "default": 30, "min": 1, "max": 504},
        "cost_bps": {"label": "换手成本（基点）", "type": "integer", "default": 10, "min": 0, "max": 1000}
    }
}


class Activity(IndependentPortfolio):
    def signal(self, params):
        # 当日成交额与此前窗口的日均成交额相比，基准不包含今天。
        amount = pl.col("amount")
        baseline = amount.shift(1).rolling_mean(params["window"])
        return pl.when(baseline > 0).then(amount / baseline)


STRATEGY = Activity(PARAMETER_SCHEMA)

class FailedActivity(Activity):
    def run(self, data, params):
        raise ValueError("故障演练：成交额回测主动停止")

STRATEGY = FailedActivity(PARAMETER_SCHEMA)
STRATEGY.title += "（故障演练）"
