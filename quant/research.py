"""Build research runs and coordinate scheduling and status views."""
from uuid import uuid4

from . import repository as repo
from .graph import TaskGraph
from .strategy_loader import strategy

# 输入数据集，参数列表；返回运行批次id
def submit(dataset, selections):
    if not isinstance(selections, list) or not 1 <= len(selections) <= 8:
        raise ValueError("每批须包含 1 至 8 个策略配置")
    run = uuid4().hex
    definitions, deps, nodes = [], {}, {}
    # 查询有哪些标的
    instruments = repo.list_dataset_instruments(dataset)
    if not instruments:
        raise ValueError("请选择已导入的日行情数据集")
    for ix, selection in enumerate(selections):
        source, params = selection["source"], selection.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("策略参数须为 JSON 对象")
        # 获取上传策略代码实例
        implementation = strategy(source)
        prepared, units = implementation.prepare(params, min(row["observations"] for row in instruments))
        evaluate = callable(getattr(implementation, "evaluate", None))
        if type(units) is not int or units < 1:
            raise ValueError("策略须返回正整数工作量")
        definitions.append({"source":source, "params":prepared,
                            "title":str(getattr(implementation, "title", "Python 策略"))[:100]})
        terminals = []
        for i, row in enumerate(instruments):
            symbol = row["instrument_id"]
            scan = f"s{ix+1}/compute-{i+1}"
            deps[scan] = ()
            nodes[scan] = ("compute", ix, symbol, units)
            terminal = scan
            if evaluate:
                terminal = f"s{ix+1}/evaluate-{i+1}"
                deps[terminal] = (scan,)
                nodes[terminal] = ("evaluate", ix, symbol, 1)
            terminals.append(terminal)
        report = f"s{ix+1}/report"
        deps[report] = terminals
        nodes[report] = ("report", ix, None, 1)
    graph = TaskGraph(deps)
    # 写入表
    repo.create_research_run(run, dataset, definitions, nodes, graph.order, graph.edges)
    return run


def register(host, slots, memory):
    if not isinstance(host, str) or not 0 < len(host) <= 96 or "/" in host:
        raise ValueError("执行机名称无效")
    if type(slots) is not int or not 0 <= slots <= 128 or type(memory) is not int or memory < 0:
        raise ValueError("执行机容量无效")
    repo.register_host(host, slots, memory)


def demand(available=None):
    if available is not None and (type(available) is not int or available < 0):
        raise ValueError("执行机可用内存无效")
    total, ready = 0, 0
    for run in repo.active_runs():
        counts = repo.recover_and_measure(run)
        total += counts["n"]
        ready += counts["ready"]
    return {"demand":total, "ready":ready}


def claim(host, worker, slot, memory, lease):
    if (type(memory) is not int or memory < 0 or type(slot) is not int or slot < 0
            or not isinstance(worker, str) or not 1 <= len(worker) <= 120):
        raise ValueError("Worker 名称或内存预算无效")
    budget, runs = repo.claim_candidates(host, slot)
    if budget is None:
        return {"status":"wait"}
    admitted = min(memory, budget)
    if admitted == 0:
        return {"status":"wait"}
    for run in runs:
        token = uuid4().hex
        task = repo.claim_task(run, host, worker, admitted, lease, token)
        if task is not None:
            return dict(task, status="work", run=run, token=token, lease=lease, admitted_mb=admitted)
    return {"status":"wait"}


def detail(run):
    snapshot = repo.research_snapshot(run)
    if snapshot is None:
        return None
    nodes, edges = snapshot["tasks"], snapshot["edges"]
    no_capacity, hosts_online = snapshot["no_capacity"], snapshot["hosts_online"]
    work_left = {node["name"] for node in nodes if node["state"] != "done"}
    waiting = {edge["child"] for edge in edges if edge["parent"] in work_left}
    for node in nodes:
        if node["state"] == "pending":
            node["state"] = ("waiting" if node["name"] in waiting else "offline" if not hosts_online
                             else "memory" if node["name"] in no_capacity else "ready")
        elif node["state"] == "done":
            node["completed_units"] = node["total_units"]
    return {key: snapshot[key] for key in ("tasks", "edges", "results", "strategies")}
