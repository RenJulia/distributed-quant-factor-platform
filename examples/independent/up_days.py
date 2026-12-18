import polars as pl

from quant.api import IndependentPortfolio

PARAMETER_SCHEMA = {
    "title": "上涨频率",
    "fields": {
        "window": {"label": "窗口（日）", "type": "integer", "default": 40, "min": 2, "max": 504},
        "top": {"label": "持股上限", "type": "integer", "default": 30, "min": 1, "max": 504},
        "cost_bps": {"label": "换手成本（基点）", "type": "integer", "default": 10, "min": 0, "max": 1000}
    }
}


class UpDays(IndependentPortfolio):
    def signal(self, params):
        # 过去窗口内，上涨交易日占比越高，得分越高。
        return (pl.col("ret") > 0).cast(pl.Float64).rolling_mean(params["window"])


STRATEGY = UpDays(PARAMETER_SCHEMA)
