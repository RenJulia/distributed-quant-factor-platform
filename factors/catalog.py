"""Public strategy documentation. Only registered functions appear in the guide."""
from inspect import signature

from . import OPERATORS


_PANEL = "每只股票每天一个有效因子值，列为 instrument_id、trade_date、value。"
_PRICES = "clean 返回的行情表 prices"
_DOCS = {
    "clean": ("行情清洗", "剔除有冲突的记录，计算相邻交易日的收益率。", "原始行情 data",
              "instrument_id、trade_date、ticker、volume、ret。ret 是当日收益率，缺失时为空。"),
    "momentum": ("动量", "计算窗口内的复合收益率。", _PRICES, _PANEL),
    "volatility": ("波动率", "计算窗口内日收益率的样本标准差。", _PRICES, _PANEL),
    "liquidity": ("流动性", "计算窗口内日均成交额的自然对数。", _PRICES, _PANEL),
    "reversal": ("反转", "取窗口内复合收益率的相反数。", _PRICES, _PANEL),
    "market_sums": ("市场收益分组统计", "按日统计每组股票的有效收益。", _PRICES,
                    "每行依次为交易日、收益率之和、有效股票数。交给 market 汇总。"),
    "market": ("等权市场收益", "按日汇总各组的收益与股票数，计算全市场平均收益。", "market_sums 的各组统计结果",
               "trade_date 和市场收益率 m。可用作 beta 的市场基准。"),
    "beta": ("贝塔", "衡量个股收益相对市场收益的敏感度。", "data 接 clean 的行情表，benchmark 接 market 的市场收益表", _PANEL),
    "standardize": ("截面标准化", "每天用因子值减去当日均值，再除以当日样本标准差。", "含 value 的因子表，如动量表",
                    "保留原表字段，value 更新为当日标准分，仅保留有效值。"),
    "forward": ("次日收益", "用于选股后的回测。请勿用于当天选股，以免引入未来信息。", _PRICES,
                "instrument_id、trade_date、ticker、realized。realized 为次日收益率。"),
}

# Each snippet starts with workflow's data argument and includes its prerequisites.
_STEPS = {
    "clean": ("prices", "data"),
    "market_sums": ("sums", "prices"),
    "market": ("index", "sums"),
    "beta": ("result", "combine(data=prices, benchmark=index)"),
    "standardize": ("result", "signal"),
}


def _example(name):
    steps = ["clean"]
    if name in ("market", "beta"):
        steps.append("market_sums")
    if name == "beta":
        steps.append("market")
    if name == "standardize":
        steps.append("momentum")
    if name != "clean":
        steps.append(name)
    if any(step not in OPERATORS for step in steps):
        return "", ""
    imports = "from factors import " + ", ".join(steps)
    if name == "beta":
        imports += "\nfrom quant.common.workflow import combine"
    lines = []
    for step in steps:
        fn, scope, _ = OPERATORS[step]
        target, source = _STEPS.get(step, ("result", "prices"))
        if step == "momentum" and name == "standardize":
            target = "signal"
        window = ", window=60" if "window" in signature(fn).parameters else ""
        lines.append(f'{target} = {source}.apply({step}, by="{scope}"{window})')
    return imports, "\n".join(lines)


def strategy_functions():
    """Expose names and usage only, never Python objects or internal versions."""
    entries = []
    for name, (fn, scope, _) in OPERATORS.items():
        params = list(signature(fn).parameters)
        title, description, inputs, output = _DOCS.get(name, (name, "", "", ""))
        entry = dict(name=name, title=title, description=description, inputs=inputs,
                     output=output, params=params, scope=scope)
        if name in _DOCS:
            entry["imports"], entry["example"] = _example(name)
        entries.append(entry)
    return entries
