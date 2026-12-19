import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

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
