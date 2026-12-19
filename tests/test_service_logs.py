import logging
import os
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from quant.common.logs import DailyLog, configure
from quant.web.presentation import run_view


class ServiceLogs(TestCase):
    def test_midnight_rotation_and_expiry(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "master.log"
            def archive(age):
                return Path(f"{path}.{date.today()-timedelta(days=age)}")
            archive(16).touch()
            archive(14).touch()
            other = Path(tmp) / "launcher.log.2020-01-01"
            other.touch()
            log = DailyLog(path, 14)
            try:
                self.assertFalse(archive(16).exists())
                self.assertTrue(archive(14).exists())
                self.assertTrue(other.exists())
                path.write_text("previous")
                log.rolloverAt -= 86400
                log.emit(logging.makeLogRecord(dict(msg="today")))
                self.assertEqual(archive(1).read_text(), "previous")
                self.assertEqual(path.read_text().strip(), "today")
            finally:
                log.close()

    def test_launcher_isolated_from_embedded_master(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, QUANT_LOG_DIR=tmp):
            root = logging.getLogger()
            launcher = logging.getLogger("quant.client.launcher")
            with (patch.object(root, "handlers", []), patch.object(root, "level"),
                  patch.object(launcher, "handlers", []), patch.object(launcher, "level"),
                  patch.object(launcher, "propagate")):
                try:
                    configure("master").info("master only")
                    configure("launcher", "test").info("launcher only")
                    for slot in (0, 1):
                        configure(f"worker-{slot}", "test").info("slot %d", slot)
                    for key, value in [("master","master only"), ("host-test/launcher","launcher only"),
                                       ("host-test/worker-0","slot 0"), ("host-test/worker-1","slot 1")]:
                        lines = (Path(tmp) / (key+".log")).read_text().splitlines()
                        self.assertEqual(len(lines), 1)
                        self.assertTrue(lines[0].endswith(value))
                finally:
                    for handler in root.handlers + launcher.handlers:
                        handler.close()
            root.setLevel(root.level)

    def test_worker_snapshot_exposes_only_safe_task_details(self):
        task = dict(name="stage", state="failed", worker="node-a/2-900", attempts=3,
                    error_text="private stack", token="private lease")
        data = dict(tasks=[task], edges=[], strategies=["策略"])
        self.assertNotIn("execution", run_view(data))
        view = run_view(dict(data, results={}, hosts=[dict(host="node-a",slots=3,memory_mb=50)]))
        self.assertEqual(view["execution"]["stage"],
                         dict(host="node-a",slot=2,pid=900,attempts=3,reason="计算失败"))
        self.assertNotIn("private", str(view))
