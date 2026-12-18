import os
from contextlib import nullcontext
from dataclasses import FrozenInstanceError
from tempfile import TemporaryDirectory
from graphlib import CycleError
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import polars as pl

from quant.common.strategy_loader import strategy
from quant.common.workflow import run_stage
from quant.data import repository as repo, storage

from quant.client import launcher, research_worker
from quant.master import research
from quant.master.graph import TaskGraph
from quant.common.tasks import TaskAssignment, TaskLease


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
        reported_slots = []
        workers_before_report = []
        ready = iter([0, 1, 1, 1])

        def report(url, path, body):
            reported_slots.append(body["slots"])
            workers_before_report.append(spawn.call_count)
            return {"demand": 5, "ready": next(ready)}

        with (
            patch.dict("os.environ", {"QUANT_WORKER_CAPACITY": "3"}),
            patch.object(launcher, "available_mb", side_effect=[50, 0, 50, 0]),
            patch.object(launcher, "request", side_effect=report),
            patch.object(launcher.subprocess, "Popen", return_value=child) as spawn,
        ):
            launcher.launch("http://master", stop, "node-a")
        self.assertEqual(reported_slots, [3, 0, 3, 0])
        self.assertEqual(workers_before_report, [0, 0, 0, 3])
        self.assertEqual([call.args[0][-1] for call in spawn.call_args_list], ["0", "1", "2"])
        self.assertEqual(child.terminate.call_count, 3)

    def test_worker_skips_claim_until_memory_recovers(self):
        with (
            patch.object(research_worker, "available_mb", side_effect=[0, 50]),
            patch.object(research_worker, "request", side_effect=StopIteration) as request,
            patch.object(research_worker, "sleep") as sleep,
            self.assertRaises(StopIteration),
        ):
            research_worker.work("http://master", "node-a", 0)
        sleep.assert_called_once_with(.7)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[2]["memory"], 50)

    def test_master_waits_when_host_or_worker_has_no_memory_headroom(self):
        with (
            patch.object(research.repo, "claim_candidates", side_effect=[(50, ["run-1"]), (0, ["run-1"])]),
            patch.object(research.repo, "claim_task") as claim_task,
        ):
            self.assertEqual(research.claim("node-a", "worker", 0, 0, 30), {"status": "wait"})
            self.assertEqual(research.claim("node-a", "worker", 0, 50, 30), {"status": "wait"})
        claim_task.assert_not_called()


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
        snapshot = repo.research_snapshot(run)
        self.assertEqual(snapshot["results"], {"s1/report": [2, 2], "s2/report": [3, 3]})
        self.assertEqual(snapshot["strategies"], ["计数", "计数"])
