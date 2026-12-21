"""Public fields used by the researcher workspace."""
import json
import re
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


def _execution(task):
    """Expose assignment and a safe status, never SQL, tokens or tracebacks."""
    item = {"attempts": task.get("attempts", 0)}
    match = re.fullmatch(r"([^/]+)/(\d+)-(\d+)", task.get("worker") or "")
    if match:
        item.update(host=match[1], slot=int(match[2]), pid=int(match[3]))
    error = task.get("error_text") or ""
    if task["state"] == "blocked":
        item["reason"] = "上游失败"
    elif task["state"] == "done" and not task.get("worker") and not task.get("attempts"):
        item.update(reused=True, reason="复用上次结果")
    elif error == "故障演练：成交额回测主动停止":
        item["reason"] = "演练代码主动停止回测，请替换成交额策略"
    elif error == "can't convert negative int to unsigned":
        item["reason"] = "计算收到负整数，请检查窗口大小"
    elif error == "Worker lease expired":
        item["reason"] = "任务执行超时" if task["state"] == "failed" else "任务超时，等待重试"
    elif error.startswith("MySQL "):
        item["reason"] = "数据库操作失败"
    elif task["state"] == "failed":
        item["reason"] = "计算失败"
    elif error:
        item["reason"] = "内存不足，已退回" if "内存" in error else "等待重试"
    return item


def run_view(detail):
    # The CLI keeps the full diagnostics. Browser reports only need step progress.
    fields = ("name", "kind", "state", "selection_no", "uses", "stage_label", "split_by")
    tasks = [{k: task[k] for k in fields if k in task} for task in detail["tasks"]]
    for task, source in zip(tasks, detail["tasks"]):
        if task.get("split_by") in ("partition", "date"):
            task["shard"] = source["instrument_id"]
    view = dict(tasks=tasks, strategies=detail["strategies"], edges=detail["edges"])
    if "results" in detail:
        if "elapsed_seconds" in detail:
            view["elapsed_seconds"] = detail["elapsed_seconds"]
        view["results"] = _report(detail["results"])
        view["execution"] = {t["name"]: _execution(t) for t in detail["tasks"]}
        view["hosts"] = [{k: h[k] for k in ("host", "slots", "memory_mb")}
                         for h in detail.get("hosts", [])]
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
