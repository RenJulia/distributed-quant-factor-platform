from quant.api import Portfolio

PARAMETER_SCHEMA = {
  "title": "多因子",
  "fields": {
    "mom": {
      "label": "动量窗口（日）",
      "type": "integer",
      "default": 60,
      "min": 2,
      "max": 504
    },
    "vol": {
      "label": "波动窗口（日）",
      "type": "integer",
      "default": 60,
      "min": 2,
      "max": 504
    },
    "beta": {
      "label": "贝塔窗口（日）",
      "type": "integer",
      "default": 252,
      "min": 2,
      "max": 504
    },
    "liq": {
      "label": "成交额窗口（日）",
      "type": "integer",
      "default": 20,
      "min": 2,
      "max": 504
    },
    "rev": {
      "label": "反转窗口（日）",
      "type": "integer",
      "default": 5,
      "min": 2,
      "max": 504
    },
    "top": {
      "label": "持股上限",
      "type": "integer",
      "default": 30,
      "min": 1,
      "max": 504
    },
    "cost_bps": {
      "label": "换手成本（基点）",
      "type": "integer",
      "default": 10,
      "min": 0,
      "max": 1000
    }
  }
}

STRATEGY = Portfolio(PARAMETER_SCHEMA, {'mom': 0.3, 'vol': -0.2, 'beta': -0.2, 'liq': 0.2, 'rev': 0.1})

class FailedBeta(Portfolio):
    def workflow(self, data, params):
        # Simulate an erroneous formula passing a negative window to rolling_var.
        return super().workflow(data, dict(params, beta=-1))

STRATEGY = FailedBeta(PARAMETER_SCHEMA, STRATEGY.weights)
STRATEGY.title += "（故障演练）"
