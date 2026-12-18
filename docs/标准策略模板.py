from quant.api import clean, momentum, volatility, KEYS, combine

# 可选。使用 JSON 格式，最后一个右大括号顶格。
PARAMETER_SCHEMA = {
    "title": "动量与波动率覆盖统计",
    "fields": {
        "window": {"label": "窗口（日）", "type": "integer", "default": 60, "min": 2, "max": 504}
    }
}


class MyStrategy:
    title = PARAMETER_SCHEMA["title"]

    # 必需。输入一组运行参数，返回补齐默认值的字典。无参数策略可返回 {}。
    def prepare(self, params):
        if params.keys() - {"window"}:
            raise ValueError("本模板仅支持 window 参数")
        window = params.get("window", PARAMETER_SCHEMA["fields"]["window"]["default"])
        if type(window) is not int or not 2 <= window <= 504:
            raise ValueError("窗口须为 2 到 504 的整数")
        return {"window": window}

    # 必需。data 代表原始行情。m 和 v 都从 prices 开始，互相无需等待。
    def workflow(self, data, params):
        prices = data.apply(clean, by="partition")
        n = params["window"]
        m = prices.apply(momentum, by="partition", window=n)
        v = prices.apply(volatility, by="partition", window=n)
        both = combine(mom=m, vol=v)
        counts = both.apply(self.count, by="date")
        return counts.apply(self.summary, by="all")

    # 自定义方法。mom 和 vol 对应 combine 中的名字，都是该日期段的真实表格。
    def count(self, mom, vol, params):
        return mom.join(vol, on=KEYS, how="inner").height

    # 输入各日期段的整数列表。输出可直接展示的 JSON 报告。
    def summary(self, data, params):
        return {"有效记录数": sum(data)}


STRATEGY = MyStrategy()
