"""事务、租约、异常重试和故障续算。"""
import os
import unittest
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import call, patch
from uuid import uuid4

import pymysql

from quant.client import worker
from quant.common.tasks import TaskAssignment, TaskLease
from quant.data import repository as repo
from quant.master import planner, research
from scripts.verify_failure import selections


class TransactionTests(unittest.TestCase):
    def test_statement_failure_rolls_back_before_close(self):
        with patch.object(repo.pymysql, "connect") as connect:
            db = connect.return_value
            with self.assertRaises(ValueError):
                with repo.transaction():
                    raise ValueError("bad input")
            self.assertFalse(connect.call_args.kwargs["autocommit"])
            db.commit.assert_not_called()
            self.assertEqual(db.method_calls[-2:], [call.rollback(), call.close()])

    def test_commit_error_survives_cleanup_errors(self):
        original = pymysql.OperationalError(2013, "lost connection")
        with patch.object(repo.pymysql, "connect") as connect, self.assertLogs(level="ERROR"):
            db = connect.return_value
            db.commit.side_effect = original
            db.rollback.side_effect = pymysql.InterfaceError(0, "closed")
            db.close.side_effect = pymysql.InterfaceError(0, "closed")
            with self.assertRaises(pymysql.OperationalError) as caught:
                with repo.transaction():
                    pass
            self.assertIs(caught.exception, original)
            self.assertEqual(db.method_calls[-3:], [call.commit(), call.rollback(), call.close()])


class WorkerDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.task = TaskAssignment(TaskLease("run1", "s1/report", "private-token"), "r1", None, 30, 500)
        self.enterContext(patch.object(worker, "available_mb", return_value=500))
        self.sleep = self.enterContext(patch.object(worker, "sleep"))
        self.http = self.enterContext(patch.object(worker, "request"))
        self.compute = self.enterContext(patch.object(worker, "run_stage", return_value=42))
        self.load = self.enterContext(patch.object(repo, "load_inputs", autospec=True))
        self.load.return_value = ({"stages": {"r1": {"method": None}}}, [])
        self.finish = self.enterContext(patch.object(repo, "finish_task", autospec=True))

    def test_retry_only_the_database_operation(self):
        self.load.side_effect = [pymysql.OperationalError(1213, "deadlock"), self.load.return_value]
        self.finish.side_effect = [pymysql.OperationalError(2013, "private-message"), True]
        with self.assertLogs(level="WARNING") as logs:
            worker.execute("url", "host", self.task)
        self.assertEqual(self.load.call_count, 2)
        self.compute.assert_called_once()
        self.assertEqual(self.finish.call_args_list, [call(self.task.lease, 42)] * 2)
        self.http.assert_not_called()
        log = " ".join(logs.output)
        for field in ("run1", "s1/report", "finish_task", "2013", "pid="):
            self.assertIn(field, log)
        self.assertNotIn("private", log)

    def test_lost_acknowledgement_does_not_report_strategy_error(self):
        self.finish.side_effect = [pymysql.OperationalError(2013, "lost ack"), False]
        with self.assertLogs(level="WARNING"), self.assertRaises(worker.LeaseLost):
            worker.execute("url", "host", self.task)
        self.compute.assert_called_once()
        self.http.assert_not_called()

    def test_database_budget_is_bounded(self):
        self.load.side_effect = pymysql.OperationalError(2003, "offline")
        with self.assertLogs(level="ERROR"):
            worker.execute("url", "host", self.task)
        self.assertEqual(self.load.call_count, 3)
        self.assertEqual(self.sleep.call_args_list, [call(1), call(2)])
        self.compute.assert_not_called()
        self.assertEqual(self.http.call_args.args[2]["category"], "database")

    def test_memory_rejection_retries_only_the_write(self):
        self.compute.side_effect = MemoryError()
        with patch.object(repo, "reject_task", autospec=True) as reject, self.assertLogs(level="WARNING"):
            reject.side_effect = [pymysql.OperationalError(1205, "lock timeout"), True]
            worker.execute("url", "host", self.task)
        self.assertEqual(reject.call_count, 2)
        self.compute.assert_called_once()
        self.http.assert_not_called()

    def test_bad_credentials_do_not_retry(self):
        self.load.side_effect = pymysql.OperationalError(1045, "denied")
        with self.assertLogs(level="ERROR"):
            worker.execute("url", "host", self.task)
        self.sleep.assert_not_called()
        self.assertEqual(self.http.call_args.args[2]["category"], "database")

    def test_strategy_exception_still_uses_normal_error_path(self):
        self.compute.side_effect = ValueError("bad window")
        with self.assertLogs(level="ERROR"):
            worker.execute("url", "host", self.task)
        self.http.assert_called_once()
        self.assertNotIn("category", self.http.call_args.args[2])
        self.assertEqual(self.http.call_args.args[2]["error"], "bad window")


@unittest.skipUnless(os.getenv("QUANT_TEST_MYSQL") == "1", "requires initialized MySQL")
class MySQLRecoveryTests(unittest.TestCase):
    def test_uncommitted_insert_is_invisible_after_exception(self):
        dataset = uuid4().hex
        with self.assertRaises(RuntimeError):
            with repo.transaction() as c:
                c.execute("INSERT INTO datasets VALUES (%s,'2026-01-01','test',1,1)", (dataset,))
                raise RuntimeError("interrupted before commit")
        self.assertEqual(repo.market_source(dataset), "")

    def test_timeout_requeues_then_blocks_only_descendants(self):
        run = uuid4().hex
        plan, nodes, graph = planner.build(selections(True), ["stock-1"], [str(i) for i in range(16)], "sample")
        with repo.transaction() as c, patch.object(repo, "transaction", side_effect=lambda: nullcontext(c)):
            try:
                repo.register_market(run, "test", "2026-01-01", 1, 1)
                repo.create_research_run(run, run, plan, nodes, graph.order, graph.edges)
                self.assertIn(run, repo.claim_candidates(run, 1, 512))
                for attempt in range(1, 4):
                    task = repo.claim_task(run, run, "worker", 512, 300, str(attempt))
                    self.assertEqual(task["attempts"], attempt)
                    name = task["name"]
                    c.execute("UPDATE tasks SET expires=NOW(6) WHERE run_id=%s AND name=%s", (run,name))
                    self.assertFalse(repo.finish_task(TaskLease(run, name, str(attempt)), 99))
                    with self.assertLogs(level="WARNING"):
                        repo.recover_and_measure(run)
                c.execute("SELECT name,state FROM tasks WHERE run_id=%s", (run,))
                states = {t["name"]: t["state"] for t in c}
                self.assertEqual(states[name], "failed")
                self.assertIn("blocked", states.values())
                self.assertIn("pending", states.values())
            finally:
                c.connection.rollback()

    def test_lease_fences_late_writes_and_error_reports(self):
        # Only the current connection sees these temporary tables.
        with repo.transaction() as c:
            c.execute("CREATE TEMPORARY TABLE runs (id CHAR(32) PRIMARY KEY) ENGINE=InnoDB")
            c.execute("""CREATE TEMPORARY TABLE tasks (
                run_id CHAR(32), name VARCHAR(80), kind VARCHAR(20), priority_no INT,
                state VARCHAR(12), token CHAR(32), expires DATETIME(6), attempts INT,
                result JSON, error_text VARCHAR(500), PRIMARY KEY(run_id,name)
            ) ENGINE=InnoDB""")
            c.execute("INSERT INTO runs VALUES ('r')")
            c.execute("""INSERT INTO tasks(run_id,name,kind,priority_no,state,token,expires,attempts)
                         VALUES('r','t','g1',1,'running','live',NOW()+INTERVAL 1 MINUTE,1)""")
            with patch.object(repo, "transaction", side_effect=lambda: nullcontext(c)):
                self.assertFalse(repo.update("r","t","old","database_error","db"))
                self.assertTrue(repo.update("r","t","live","database_error","db"))
                c.execute("SELECT state,attempts,error_text FROM tasks")
                self.assertEqual(c.fetchone(), dict(state="failed", attempts=0, error_text="db"))
                for attempt in range(1, 4):
                    c.execute("UPDATE tasks SET state='running',token='calc',attempts=%s", (attempt,))
                    self.assertTrue(repo.update("r", "t", "calc", "error", "strategy"))
                    c.execute("SELECT state,attempts FROM tasks")
                    state = "pending" if attempt < 3 else "failed"
                    self.assertEqual(c.fetchone(), dict(state=state, attempts=attempt))
                c.execute("UPDATE tasks SET state='running',token='new',attempts=1")
                lease = TaskLease("r", "t", "new")
                self.assertTrue(repo.finish_task(lease, 42))
                c.connection.commit()  # The first write succeeded but its acknowledgement was lost.
                self.assertFalse(repo.finish_task(lease, 99))
                self.assertFalse(repo.update("r","t","new","database_error","late"))
                c.execute("SELECT state,result FROM tasks")
                self.assertEqual(c.fetchone(), dict(state="done", result="42"))


class RecoveryTests(TestCase):
    def setUp(self):
        self.layout = (["stock-1", "stock-2"], [str(i) for i in range(16)], "sample")
        self.plan, self.nodes, self.graph = planner.build(selections(True), *self.layout)
        self.done = {name: (spec.kind, spec.instrument_id, 42) for name,spec in self.nodes.items()}

    def test_only_failed_shard_and_its_descendants_run_again(self):
        root = next(iter(self.graph.order))
        self.done.pop(root)
        kept = planner.reusable(self.plan, self.done, self.plan, self.nodes, self.graph)
        self.assertNotIn(root, kept)
        self.assertIn("s1/g1-2", kept)
        self.assertNotIn("s1/report", kept)
        self.assertIn("s2/report", kept)

    def test_source_and_shared_window_changes_invalidate_descendants(self):
        # A stored plan contains only source and params for each selection.
        self.plan["selections"] = [{k:s[k] for k in ("source","params")} for s in self.plan["selections"]]
        with (patch.object(research.repo, "recovery_inputs", return_value=("dataset",self.plan,self.done)),
              patch("quant.data.storage.stock_layout", return_value=("sample",*self.layout[:2])),
              patch.object(research.repo,"create_research_run") as save):
            changes = {str(i):selections(False)[i]["source"] for i in (0,4,6)}
            research.resume("original",changes)
            kept = save.call_args.kwargs["reused"]
            self.assertIn("s2/report",kept)
            for n in (1,5,7):
                self.assertNotIn(f"s{n}/report",kept)
            self.assertFalse(any(self.plan["stages"][self.nodes[n].kind]["method"]=="beta" for n in kept))
            self.assertNotEqual(save.call_args.args[0],"original")

    def test_missing_file_invalidates_downstream(self):
        root = self.graph.order[0]
        kind,part,_ = self.done[root]
        self.done[root] = (kind,part,{"parquet":"missing/does-not-exist.parquet"})
        kept = planner.reusable(self.plan,self.done,self.plan,self.nodes,self.graph)
        self.assertNotIn("s1/report",kept)
        self.assertNotIn(root,kept)
