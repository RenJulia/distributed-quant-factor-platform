"""Submit a healthy batch and a fault-injected copy to the local running platform."""
import argparse
from collections import Counter
from pathlib import Path
from time import monotonic, sleep

from quant.client.http_client import request
from quant.data import repository

ROOT = Path(__file__).resolve().parents[1] / "examples"
FILES = ("independent/activity", "independent/downside", "independent/up_days",
         "momentum", "low_risk", "reversal", "multi_factor", "qlib_topk")

# Only the submitted copies change. Both errors occur on Workers, after planning.
PRIVATE_FAILURE = '''
class FailedActivity(Activity):
    def run(self, data, params):
        raise ValueError("故障演练：成交额回测主动停止")

STRATEGY = FailedActivity(PARAMETER_SCHEMA)
STRATEGY.title += "（故障演练）"
'''
SHARED_FAILURE = '''
class FailedBeta(Portfolio):
    def workflow(self, data, params):
        # Simulate an erroneous formula passing a negative window to rolling_var.
        return super().workflow(data, dict(params, beta=-1))

STRATEGY = FailedBeta(PARAMETER_SCHEMA, STRATEGY.weights)
STRATEGY.title += "（故障演练）"
'''


def selections(faults):
    items = []
    for name in FILES:
        folder = ROOT if name.startswith("independent/") else ROOT / "subtasks"
        source = (folder / (name + ".py")).read_text()
        if faults and name == "independent/activity":
            source += PRIVATE_FAILURE
        if faults and name in ("low_risk", "multi_factor"):
            source += SHARED_FAILURE
        items.append(dict(source=source, params={}))
    return items


def submit(url, dataset, faults):
    body = dict(dataset=dataset, strategies=selections(faults))
    request(url, "research/preview", body)
    run = request(url, "runs", body)["run"]
    print("故障组" if faults else "对照组", run, flush=True)
    deadline = monotonic() + 300
    while monotonic() < deadline:
        view = request(url, "runs/" + run)
        counts = Counter(t["state"] for t in view["tasks"])
        if set(counts) <= {"done", "failed", "blocked"}:
            print(counts, sorted(view["results"]), flush=True)
            return view, repository.research_snapshot(run)
        sleep(1)
    raise TimeoutError(f"批次仍在执行，请查看 {run}")


def verify(control, view, snapshot):
    assert len(control["results"]) == len(FILES)
    tasks = {t["name"]: t for t in snapshot["tasks"]}
    failed = {k for k, t in tasks.items() if t["state"] == "failed"}
    blocked = {k for k, t in tasks.items() if t["state"] == "blocked"}
    assert {tuple(tasks[k]["uses"]) for k in failed} == {(0,), (4, 6)}
    assert all(tasks[k]["attempts"] == 3 for k in failed)
    assert all(tasks[k]["attempts"] == 0 for k in blocked)
    # Derive the affected set independently from the persisted edges.
    affected = failed.copy()
    while True:
        children = {e["child"] for e in snapshot["edges"] if e["parent"] in affected}
        if children <= affected:
            break
        affected.update(children)
    assert blocked == affected - failed
    assert all(t["state"] == "done" for k, t in tasks.items() if k not in affected)
    expected = {k: v for k, v in control["results"].items()
                if k not in {"s1/report", "s5/report", "s7/report"}}
    assert view["results"] == expected
    print("已验证重试次数、阻塞范围及未受影响的五份报告。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset")
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"
    control, _ = submit(url, args.dataset, False)
    if len(control["results"]) != len(FILES):
        raise RuntimeError("对照批次未全部成功")
    view, snapshot = submit(url, args.dataset, True)
    verify(control, view, snapshot)
