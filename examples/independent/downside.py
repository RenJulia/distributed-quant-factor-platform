import polars as pl

from quant.api import IndependentPortfolio

PARAMETER_SCHEMA = {
    "title": "低下行风险",
    "fields": {
        "window": {"label": "窗口（日）", "type": "integer", "default": 60, "min": 2, "max": 504},
        "top": {"label": "持股上限", "type": "integer", "default": 30, "min": 1, "max": 504},
        "cost_bps": {"label": "换手成本（基点）", "type": "integer", "default": 10, "min": 0, "max": 1000}
    }
}


class Downside(IndependentPortfolio):
    def signal(self, params):
        # 只惩罚负收益，按下行均方根从小到大选股。
        losses = pl.col("ret").clip(upper_bound=0)
        return -losses.pow(2).rolling_mean(params["window"]).sqrt()


STRATEGY = Downside(PARAMETER_SCHEMA)
