"""工作流建图、任务分配和批次调度。"""
import os
import unittest
from contextlib import nullcontext
from dataclasses import FrozenInstanceError
from graphlib import CycleError
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import polars as pl

from quant.client import launcher, worker
from quant.common.strategy_loader import strategy
from quant.common.tasks import TaskAssignment, TaskLease
from quant.common.workflow import run_stage
from quant.data import repository as repo, storage
from quant.master import planner, research
from quant.master.graph import TaskGraph


ROOT = Path(__file__).resolve().parents[1] / "examples" / "subtasks"


def selection(name, **params):
    return dict(source=(ROOT / (name+".py")).read_text(), params=params)


def plan(*items):
    return planner.build(items, [f"stock-{i+1}" for i in range(18)], [str(i) for i in range(16)], "sample")


class SharingTests(TestCase):
    def test_preview_matches_submission_without_creating_run(self):
        items = [selection("momentum"), selection("low_risk")]
        layout = ("sample", ["stock-1", "stock-2"], ["2020-01-01", "2020-01-02"])
        with (patch.object(research.repo, "market_source", return_value="parquet:test"),
              patch("quant.data.storage.stock_layout", return_value=layout),
              patch.object(research.repo, "create_research_run") as save):
            preview = research.preview("test", items)
            save.assert_not_called()
            research.submit("test", items)
            _, _, definitions, _, order, edges = save.call_args.args
        self.assertEqual(preview["strategies"], [s["title"] for s in definitions["selections"]])
        self.assertEqual([t["name"] for t in preview["tasks"]], list(order))
        self.assertEqual(preview["edges"], [dict(parent=a, child=b) for a, b in edges])
        self.assertTrue(any(len(t["uses"]) > 1 for t in preview["tasks"]))

    def test_batch_fanout(self):
        items = [selection(k) for k in ("momentum","low_risk","reversal","multi_factor")]
        batch, nodes, graph = plan(*items)
        self.assertEqual(len(nodes),257)
        self.assertEqual(set(graph.terminals), {f"s{i}/report" for i in range(1,5)})
        stages = batch["stages"]
        self.assertEqual(sum(len(stages[n.kind]["uses"]) for n in nodes.values()),
                         sum(len(plan(i)[1]) for i in items))
        vol, = [s for s in stages.values() if s.get("public") == "volatility"]
        self.assertEqual(vol["uses"], [0,1,2,3])
        self.assertEqual(len([s for s in stages.values() if s.get("public")=="standardize"]),5)

    def test_different_windows_split_only_their_descendants(self):
        first = selection("momentum")
        same, _, _ = plan(first, selection("momentum",top=10))
        changed, _, _ = plan(first, selection("momentum",mom=120))
        self.assertEqual(len(changed["stages"]),len(same["stages"])+2)
        for batch in (same,changed):
            ranks = [s for s in batch["stages"].values() if s["method"]=="rank"]
            self.assertEqual([s["uses"] for s in ranks],[[0],[1]])
            self.assertEqual(ranks[0]["inputs"]["mom"] == ranks[1]["inputs"]["mom"], batch is same)

    def test_param_validation_and_no_compute_fallback(self):
        for fields in (dict(top=0),dict(vol=True),dict(other=1)):
            with self.assertRaises(ValueError):
                plan(selection("momentum",**fields))
        with self.assertRaises(ValueError):
            strategy("class Legacy:\n    prepare = compute = lambda *a: {}\nSTRATEGY=Legacy()")


class TaskGraphTests(unittest.TestCase):
    def test_edges_and_order(self):
        graph = TaskGraph({"report": ("evaluate",), "evaluate": ("compute",), "compute": ()})
        self.assertEqual(set(graph.nodes), {"compute", "evaluate", "report"})
        self.assertEqual(graph.order, ("compute", "evaluate", "report"))
        self.assertEqual(graph.terminals, ("report",))
        self.assertEqual(set(graph.edges), {("compute", "evaluate"), ("evaluate", "report")})

    def test_rejects_missing_nodes_and_cycles(self):
        with self.assertRaises(ValueError):
            TaskGraph({"report": ("missing",)})
        with self.assertRaises(CycleError):
            TaskGraph({"a": ("b",), "b": ("a",)})


class TaskAssignmentTests(unittest.TestCase):
    def test_claim_reply_exposes_only_execution_fields(self):
        reply = {
            "status": "work", "run": "run-1", "name": "s1/compute-1", "token": "lease-1",
            "kind": "compute", "instrument_id": "Aero", "lease": 30,
            "selection_no": 0, "total_units": 576, "admitted_mb": 256,
        }
        task = TaskAssignment.from_reply(reply, 512)
        self.assertEqual(task, TaskAssignment(
            TaskLease("run-1", "s1/compute-1", "lease-1"), "compute", "Aero", 30, 256,
        ))
        with self.assertRaises(FrozenInstanceError):
            task.lease.token = "replacement"


class WorkerCapacityTests(unittest.TestCase):
    def test_launcher_fills_fixed_slots_only_when_work_is_ready_and_memory_is_available(self):
        stop = Mock()
        stop.is_set.side_effect = [False, False, False, False, True]
        child = Mock()
        child.poll.return_value = None
        def report(url, path):
            self.assertEqual(path, "research/demand")
            self.assertEqual(spawn.call_count, 0)
            return {"ready": report_mock.call_count - 1}

        with (
            patch.dict("os.environ", {"QUANT_WORKER_CAPACITY": "3"}),
            patch.object(launcher, "available_mb", side_effect=[50, 0, 50, 0]),
            patch.object(launcher, "request", side_effect=report) as report_mock,
            patch.object(launcher.subprocess, "Popen", return_value=child) as spawn,
        ):
            launcher.launch("http://master", stop, "node-a")
        self.assertEqual(report_mock.call_count, 2)
        self.assertEqual([call.args[0][-1] for call in spawn.call_args_list], ["0", "1", "2"])
        self.assertEqual(child.terminate.call_count, 3)

    def test_worker_skips_claim_until_memory_recovers(self):
        with (
            patch.object(worker, "available_mb", side_effect=[0, 50]),
            patch.object(worker, "request", side_effect=StopIteration) as request,
            patch.object(worker, "sleep") as sleep,
            self.assertRaises(StopIteration),
        ):
            worker.work("http://master", "node-a", 0)
        sleep.assert_called_once_with(.7)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[2]["memory"], 50)

    def test_claim_uses_current_capacity_without_previous_host_registration(self):
        with (
            patch.object(research.repo, "claim_candidates", return_value=["run-1"]) as candidates,
            patch.object(research.repo, "claim_task", return_value={"name":"t","attempts":1}) as claim_task,
        ):
            self.assertEqual(research.claim("node-a", "worker", 0, 0, 30, 1), {"status":"wait"})
            self.assertEqual(research.claim("node-a", "worker", 1, 50, 30, 1), {"status":"wait"})
            claim_task.assert_not_called()
            reply = research.claim("node-a", "worker", 0, 50, 300, 1)
            candidates.assert_called_once_with("node-a", 1, 50)
            self.assertEqual((reply["status"], reply["admitted_mb"], reply["lease"]), ("work", 50, 300))


COUNT_SOURCE = """
from factors import clean

class Count:
    title = "计数"

    def prepare(self, params):
        return params

    def workflow(self, data, params):
        cleaned = data.apply(clean, by="partition")
        return cleaned.apply(self.count, by="date")

    def count(self, data, params):
        return data.height * params["weight"]

STRATEGY = Count()
"""


@unittest.skipUnless(os.getenv("QUANT_TEST_MYSQL") == "1", "requires initialized MySQL")
class ResearchDatabase(unittest.TestCase):
    def test_shared_stage_and_private_parameters(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, QUANT_DATA_ROOT=tmp), repo.transaction() as c:
            try:
                with patch.object(repo, "transaction", side_effect=lambda: nullcontext(c)):
                    self.run_batch()
            finally:
                c.connection.rollback()

    def run_batch(self):
        dataset = uuid4().hex
        days = ["2026-01-05", "2026-01-06"]
        bars = pl.DataFrame(dict(trade_date=days, instrument_id=["A"]*2, ticker=["A"]*2,
                                 close=[10.,11.], factor=[1.]*2, volume=[1.]*2, amount=[10.,11.], ambiguous=[False]*2))
        ref = storage.save_frame(bars, "test")
        version = storage.publish_manifest({"assets": {"stock": [ref]}, "calendar": days})
        repo.register_market(dataset, version, days[-1], 1, 1)
        run = research.submit(dataset, [dict(source=COUNT_SOURCE, params={"weight": i}) for i in (2, 3)])
        for _ in range(7):
            token = uuid4().hex
            task = repo.claim_task(run, "test", "worker", 1024, 30, token)
            repo.record_samples({"worker": (32.5, 1024), "idle": (0, 100)})
            plan, parents = repo.load_inputs(run, task["name"])
            stage = plan["stages"][task["kind"]]
            impl = None
            if "public" in stage:
                self.assertEqual(stage["uses"], [0, 1])
                self.assertFalse(plan["selections"])
            elif stage["method"]:
                impl = strategy(plan["selections"][stage["owner"]]["source"])
            result = run_stage(impl, plan, task["kind"], parents, task["instrument_id"])
            if isinstance(result, pl.DataFrame):
                result = storage.save_frame(result, "test")
            self.assertTrue(repo.finish_task(TaskLease(run, task["name"], token), result))
        repo.recover_and_measure(run)
        repo.record_samples({"worker": (99, 2048)})
        samples = repo.worker_samples(run)
        self.assertEqual(len(samples), 7)
        self.assertEqual({s["worker"] for s in samples}, {"worker"})
        self.assertEqual([s["completed"] for s in samples], list(range(7)))
        snapshot = repo.research_snapshot(run)
        self.assertEqual(snapshot["results"], {"s1/report": [2, 2], "s2/report": [3, 3]})
        self.assertEqual(snapshot["strategies"], ["计数", "计数"])
        self.assertGreaterEqual(snapshot["elapsed_seconds"], 0)
        self.assertIn("elapsed_seconds", research.detail(run))
