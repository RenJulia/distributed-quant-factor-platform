from factors.portfolio import Portfolio

PARAMETER_SCHEMA = {
  "title": "反转",
  "fields": {
    "rev": {
      "label": "反转窗口（日）",
      "type": "integer",
      "default": 5,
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
    "vol": {
      "label": "波动窗口（日）",
      "type": "integer",
      "default": 60,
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

STRATEGY = Portfolio(PARAMETER_SCHEMA, {'rev': 0.5, 'liq': 0.3, 'vol': -0.2})
