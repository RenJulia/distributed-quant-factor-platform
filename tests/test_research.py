from dataclasses import FrozenInstanceError
from graphlib import CycleError
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from quant import launcher, research, research_worker
from quant.graph import TaskGraph
from quant.strategy_loader import strategy
from quant.tasks import TaskAssignment, TaskLease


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


class ResearchResumeTests(unittest.TestCase):
    def test_dual_ma_resumes_from_last_committed_block(self):
        path = Path(__file__).resolve().parents[1] / "examples/dual_ma.py"
        sample = strategy(path.read_text())
        series = [{"daily_return": (i % 13 - 5) / 1000} for i in range(300)]
        params, units = sample.prepare({"variants": 12}, len(series))
        self.assertGreater(units, 64)
        blocks = []

        def interrupt(offset, value):
            blocks.append((offset, value))
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            sample.compute(series, params, (), interrupt)
        new_offsets = []
        resumed = sample.compute(series, params, blocks, lambda offset, value: new_offsets.append(offset))
        expected = sample.compute(series, params, (), lambda *_: None)
        self.assertEqual(resumed, expected)
        self.assertEqual(new_offsets, [128, units])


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
