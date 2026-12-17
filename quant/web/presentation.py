"""Public fields used by the researcher workspace."""
import json
from pathlib import Path

from factors.catalog import strategy_functions


def index_page():
    html = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
    data = json.dumps(strategy_functions(), ensure_ascii=False).replace("<", r"\u003c")
    return html.replace('id="functions-data">[]', 'id="functions-data">' + data).encode()


def _report(value):
    if isinstance(value, dict):
        if "parquet" in value:
            return "此步骤返回了数据表。请在策略末尾汇总为数字或报告字典。"
        return {key: _report(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_report(item) for item in value]
    return value


def run_view(detail):
    # The CLI keeps the full diagnostics. Browser reports only need step progress.
    fields = ("name", "kind", "state", "selection_no", "uses", "stage_label")
    tasks = [{k: task[k] for k in fields if k in task} for task in detail["tasks"]]
    view = dict(tasks=tasks, strategies=detail["strategies"], edges=detail["edges"])
    if "results" in detail:
        view["results"] = _report(detail["results"])
    return view


def strategy_error(error):
    """Only relay validation messages intended for strategy authors."""
    if isinstance(error, SyntaxError):
        return f"策略第 {error.lineno} 行有语法错误，请检查括号、引号和缩进。"
    if isinstance(error, KeyError):
        return "缺少所需的输入。请核对策略参数和 combine 中的名称。"
    if isinstance(error, TypeError):
        return "请检查函数参数、apply 的 by 分组方式和各步的返回值。"
    message = str(error)
    if isinstance(error, ValueError) and not any(c in message for c in ("/", "\\", "\n", "parquet:", "Worker")):
        return message[:240]
    return "请检查策略文件、参数和所选行情，再重新预览。"
