"""Build research runs and coordinate scheduling and status views."""
import logging
from uuid import uuid4

from ..data import repository as repo
from . import planner

def _plan(dataset, selections):
    if not isinstance(selections, list) or not 1 <= len(selections) <= 8:
        raise ValueError("每批须包含 1 至 8 个策略配置")
    from ..data.storage import stock_layout
    source = repo.market_source(dataset)
    if not source.startswith("parquet:"):
        raise ValueError("请选择股票数据集")
    version, partitions, calendar = stock_layout(source)
    return planner.build(selections, partitions, calendar, version)


def preview(dataset, selections):
    """Validate and plan without creating a run or dispatching work."""
    plan, nodes, graph = _plan(dataset, selections)
    tasks = []
    for name in graph.order:
        spec = nodes[name]
        stage = plan["stages"][spec.kind]
        tasks.append(dict(name=name, kind=spec.kind, stage_label=stage["label"],
                          uses=stage["uses"], selection_no=spec.selection_no,
                          instrument_id=spec.instrument_id, split_by=stage["by"], state="preview"))
    return dict(strategies=[s["title"] for s in plan["selections"]], tasks=tasks,
                edges=[dict(parent=a, child=b) for a, b in graph.edges])

# selections是策略列表
def submit(dataset, selections):
    definitions, nodes, graph = _plan(dataset, selections)
    run = uuid4().hex
    # 写入表
    repo.create_research_run(run, dataset, definitions, nodes, graph.order, graph.edges)
    logging.info("创建批次 run=%s dataset=%s strategies=%d tasks=%d", run, dataset, len(selections), len(nodes))
    return run


def resume(run, replacements):
    from ..data.storage import stock_layout
    dataset, previous, done = repo.recovery_inputs(run)
    selections = list(previous["selections"])
    if not isinstance(replacements, dict) or replacements.keys() - {str(i) for i in range(len(selections))}:
        raise ValueError("修正文件与策略序号不匹配")
    for index, source in replacements.items():
        selections[int(index)] = dict(selections[int(index)], source=source)
    version, blocks, calendar = stock_layout(previous["dataset_version"])
    unchanged = {i for i in range(len(selections)) if str(i) not in replacements}
    plan, nodes, graph = planner.build(selections, blocks, calendar, version, prepared_indices=unchanged)
    reused = planner.reusable(previous, done, plan, nodes, graph)
    new = uuid4().hex
    repo.create_research_run(new, dataset, plan, nodes, graph.order, graph.edges, reused=reused)
    logging.info("续算 source_run=%s run=%s reused=%d total=%d", run, new, len(reused), len(nodes))
    return dict(run=new, reused=len(reused), pending=len(nodes)-len(reused))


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
    # 查询这台机器是否仍然在线、计算槽位是否有效，以及当前有哪些尚未结束的批次。
    budget, runs = repo.claim_candidates(host, slot)
    if budget is None:
        return {"status":"wait"}
    admitted = min(memory, budget)
    if admitted == 0:
        return {"status":"wait"}
    for run in runs:
        token = uuid4().hex
        #领取任务
        task = repo.claim_task(run, host, worker, admitted, lease, token)
        if task is not None:
            logging.info("分配任务 run=%s task=%s worker=%s attempt=%s", run, task["name"], worker, task["attempts"])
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
    return {key: snapshot[key] for key in ("tasks", "edges", "results", "strategies", "hosts")}
