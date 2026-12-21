"""Client 启动、HTTP 接口和服务日志。"""
import logging
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

import httpx

from quant.client.resources import sample_processes
from quant.common.logs import DailyLog, configure
from quant.master.http_server import MAX_BODY, create_app
from quant.data import repository as repo
from quant.master import research
from quant.web.presentation import run_view
from scripts.start_client import prepare_config, ssh_command, validate


class ClientStartupTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "client.env"
        self.master = "http://127.0.0.1:18767"
        self.values = dict(TOKEN="token", DB_PASSWORD="password", DATA_ROOT=directory.name,
                           MASTER_URL=self.master, DB_HOST="127.0.0.1", DB_PORT="43317",
                           WORKER_CAPACITY="2", RESERVE_MB="256", SSH_MASTER_PORT="8767",
                           SSH_DB_PORT="33317")

    def test_worker_samples_reset_cpu_baseline_on_restart(self):
        processes = {}
        child = Mock(pid=123)
        with patch("quant.client.resources.psutil.Process") as lookup:
            process = lookup.return_value
            process.pid = child.pid
            process.cpu_percent.side_effect = [0, 152.5, 0]
            process.memory_info.return_value.rss = 8192
            self.assertEqual(sample_processes({0: child}, processes), [])
            self.assertEqual(sample_processes({0: child}, processes),
                             [dict(slot=0, pid=123, cpu=152.5, rss=8192)])
            child.pid = 456
            self.assertEqual(sample_processes({0: child}, processes), [])
            lookup.assert_called_with(456)
            self.assertEqual(sample_processes({}, processes), [])
            self.assertEqual(processes, {})

    def test_initial_config_never_overwrites_local_file(self):
        with self.assertRaises(SystemExit):
            prepare_config(self.path)
        self.assertIn("QUANT_MASTER_URL=", self.path.read_text(encoding="utf8"))
        if os.name == "posix":
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.path.write_text("custom")
        prepare_config(self.path)
        self.assertEqual(self.path.read_text(), "custom")

    def test_configuration_precedence_and_child_process(self):
        self.path.write_text("QUANT_MASTER_URL=http://node:8767\nQUANT_CLIENT_HOST=node-B\n")
        env = {k:v for k,v in os.environ.items() if not k.startswith("QUANT_")}
        env["QUANT_ENV_FILE"] = str(self.path)
        code = 'from quant.config import master_url, setting; print(master_url(), setting("CLIENT_HOST"))'
        command = [sys.executable, "-c", code]
        self.assertEqual(subprocess.check_output(command, env=env, text=True).strip(), "http://node:8767 node-B")
        env["QUANT_MASTER_URL"] = self.master
        self.assertEqual(subprocess.check_output(command, env=env, text=True).strip(), self.master+" node-B")

    def test_automatic_host_and_invalid_settings(self):
        with patch("socket.gethostname", return_value="node"):
            self.assertEqual(validate(self.values.get, self.master), "node")
        for key, value in [("WORKER_CAPACITY", "0"), ("TOKEN", ""), ("DB_PORT", "65536"),
                           ("DATA_ROOT", str(self.path)), ("CLIENT_HOST", "bad/name")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(dict(self.values, **{key:value}).get, self.master)

    def test_optional_ssh_forwarding(self):
        self.assertEqual(ssh_command(self.values.get, self.master), [])
        self.values["SSH_TARGET"] = "user@node"
        cmd = ssh_command(self.values.get, self.master)
        self.assertEqual(cmd[-5:], ["-L", "127.0.0.1:18767:127.0.0.1:8767",
                                    "-L", "127.0.0.1:43317:127.0.0.1:33317", "user@node"])
        with self.assertRaises(ValueError):
            ssh_command(self.values.get, "http://node:8767")
        self.values["SSH_TARGET"] = "-other"
        with self.assertRaises(ValueError):
            ssh_command(self.values.get, self.master)


class NetworkTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.dict("os.environ", QUANT_TOKEN="test-secret"):
            self.app = app = create_app(lease=17)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://test", headers={"Authorization": "Bearer test-secret"})
        self.addAsyncCleanup(self.client.aclose)

    async def test_workspace_and_api_authentication(self):
        self.client.headers.clear()
        for path in ("/", "/research.js", "/monitor.js", "/workspace.js", "/workspace.css", "/cytoscape.js", "/docs", "/openapi.json"):
            response = await self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(response.headers["cache-control"], "no-store")
        spec = response.json()
        self.assertEqual(sum(len(route) for route in spec["paths"].values()), 13)
        for path in ("/runs", "/datasets", "/stock-examples", "/runs/abc", "/runs/abc/samples"):
            response = await self.client.get(path)
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json(), {"error": "令牌无效"})
        with patch.object(research, "submit") as submit:
            response = await self.client.post("/runs", json={"dataset":"sample","strategies":[{"source":"x"}]},
                                              headers={"Authorization":"Bearer wrong"})
            self.assertEqual(response.status_code, 401)
            submit.assert_not_called()

    async def test_worker_telemetry(self):
        body = dict(host="demo", samples=[dict(pid=100, slot=1, cpu=123.5, rss=1024)])
        with patch.object(repo, "record_samples") as save:
            response = await self.client.post("/research/samples", json=body)
            self.assertEqual(response.status_code, 200)
            save.assert_called_once_with({"demo/1-100": (123.5, 1024)})
            body["samples"][0]["rss"] = -1
            self.assertGreaterEqual((await self.client.post("/research/samples", json=body)).status_code, 400)
            save.assert_called_once()
        with patch.object(repo, "worker_samples", return_value=[]) as fetch:
            self.assertEqual((await self.client.get("/runs/abc/samples")).json(), [])
            fetch.assert_called_once_with("abc")

    async def test_preview_submit_resume_and_detail(self):
        data = {"dataset":"sample","strategies":[{"source":"my code","params":{"top":30}}]}
        snapshot = dict(strategies=["a"], tasks=[], edges=[])
        with patch.object(research, "preview", return_value=snapshot) as preview:
            self.assertEqual((await self.client.post("/research/preview", json=data)).json(),snapshot)
            preview.assert_called_once_with("sample", data["strategies"])
        with patch.object(research, "submit", return_value="abc") as submit:
            response = await self.client.post("/runs", json=data)
            submit.assert_called_once_with("sample", data["strategies"])
            self.assertEqual((response.status_code, response.json()), (201, {"run":"abc"}))
        with patch.object(research, "resume", return_value={"run":"xyz"}) as resume:
            response = await self.client.post("/research/resume", json={"run":"abc"})
            self.assertEqual(response.status_code, 201)
            resume.assert_called_once_with("abc", {})
        with patch.object(research, "detail", return_value=None):
            response = await self.client.get("/runs/missing")
            self.assertEqual((response.status_code,response.json()), (404, {"error":"未知批次"}))

    async def test_bad_requests_keep_error_envelope(self):
        with patch.object(research, "submit") as submit:
            response = await self.client.post("/runs", json={"strategies":[]})
            self.assertEqual(response.status_code, 400)
            self.assertIn("error", response.json())
            response = await self.client.post("/runs", json={}, headers={"Content-Length":str(MAX_BODY+1)})
            self.assertEqual(response.status_code, 413)
            submit.assert_not_called()
            submit.side_effect = ValueError("private/path")
            response = await self.client.post("/runs", json={"dataset":"d","strategies":[{"source":"x"}]})
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("private", response.text)

    async def test_master_recovers_without_clients(self):
        import asyncio
        with (patch.object(repo, "init_monitoring") as init_monitoring,
              patch.object(repo, "active_runs", return_value=["r"]),
              patch.object(repo, "recover_and_measure", return_value={"n":3,"ready":2}) as recover):
            async with self.app.router.lifespan_context(self.app):
                for _ in range(100):
                    if self.app.state.demand["ready"]:
                        break
                    await asyncio.sleep(.01)
                response = await self.client.get("/research/demand")
                self.assertEqual(response.json(), {"demand":3,"ready":2})
                init_monitoring.assert_called_once_with()
                recover.assert_any_call("r")

    async def test_host_and_claim(self):
        self.assertEqual((await self.client.post("/research/hosts",json={})).status_code, 404)
        with patch.object(research,"claim",return_value={"status":"wait"}) as claim:
            response = await self.client.post("/research/claim",json={"host":"a","worker":"w","slot":0,"slots":3,"memory":50})
            claim.assert_called_once_with("a","w",0,50,17,3)
            self.assertEqual(response.json(),{"status":"wait"})

    async def test_lease_conflicts_and_error_categories(self):
        key = {"run":"r","name":"task","token":"lease"}
        with patch.object(repo,"update",return_value=False) as update:
            response = await self.client.post("/beat",json=key)
            self.assertEqual(response.status_code, 404)
            update.assert_not_called()
            with self.assertLogs(level="WARNING"):
                response = await self.client.post("/error",json=key)
            self.assertEqual((response.status_code,response.json()), (409, {"ok":False}))
            for category,action in [("database","database_error"), ("","error")]:
                update.return_value = True
                with self.assertLogs(level="WARNING"):
                    response = await self.client.post("/error",json=dict(key,category=category,error="failure"))
                self.assertEqual(response.json(), {"ok":True})
                update.assert_called_with("r","task","lease",action,"failure")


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
        view = run_view(dict(data, results={}, elapsed_seconds=2.5, hosts=[dict(host="node-a",slots=3,memory_mb=50)]))
        self.assertEqual(view["elapsed_seconds"], 2.5)
        self.assertEqual(view["execution"]["stage"],
                         dict(host="node-a",slot=2,pid=900,attempts=3,reason="计算失败"))
        self.assertNotIn("private", str(view))
        task["error_text"] = "Worker lease expired"
        for state, reason in [("failed", "任务执行超时"), ("ready", "任务超时，等待重试")]:
            task["state"] = state
            self.assertEqual(run_view(dict(data, results={}, hosts=[]))["execution"]["stage"]["reason"], reason)
