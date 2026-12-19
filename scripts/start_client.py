"""Start one configured Client, optionally owning an SSH tunnel for its lifetime."""
import os
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def prepare_config(path):
    if not path.exists():
        with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as file:
            file.write((ROOT / "client.env.example").read_bytes())
        raise SystemExit(f"已生成 {path}，请填写连接信息并保存，再次启动。")


def validate(get, master):
    for key in ("TOKEN", "DB_PASSWORD", "DATA_ROOT", "MASTER_URL"):
        if not get(key, "").strip():
            raise ValueError(f"请填写 QUANT_{key}")
    url = urlsplit(master)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None or url.query or url.fragment:
        raise ValueError("请检查 QUANT_MASTER_URL，仅填写 HTTP 或 HTTPS 服务地址")
    host = get("CLIENT_HOST", "").strip() or socket.gethostname()
    if "/" in host or len(host) > 96:
        raise ValueError("机器名不能包含 / 或超过 96 个字符")
    for key, low, high in (("WORKER_CAPACITY", 1, 128), ("RESERVE_MB", 0, 2**31-1), ("DB_PORT", 1, 65535)):
        value = get(key, "")
        if not value.isdecimal() or not low <= int(value) <= high:
            raise ValueError(f"请检查 QUANT_{key}，应为 {low} 至 {high} 的整数")
    if not Path(get("DATA_ROOT")).is_dir():
        raise ValueError("找不到 QUANT_DATA_ROOT，请先挂载共享目录")
    return host


def ssh_command(get, master):
    target = get("SSH_TARGET", "").strip()
    if not target:
        return []
    url = urlsplit(master)
    if target.startswith("-") or any(c.isspace() for c in target):
        raise ValueError("QUANT_SSH_TARGET 只填写 SSH 登录地址")
    if url.hostname != "127.0.0.1" or not url.port or get("DB_HOST") != "127.0.0.1":
        raise ValueError("自动转发时，Master 和 MySQL 均需使用 127.0.0.1 并指定端口")
    ports = [url.port, int(get("DB_PORT"))]
    if ports[0] == ports[1]:
        raise ValueError("Master 和 MySQL 需要不同的本地端口")
    cmd = ["ssh", "-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=15"]
    for local, key in zip(ports, ("SSH_MASTER_PORT", "SSH_DB_PORT")):
        remote = get(key, "")
        if not remote.isdecimal() or not 1 <= int(remote) <= 65535:
            raise ValueError(f"请检查 QUANT_{key}")
        cmd.extend(["-L", f"127.0.0.1:{local}:127.0.0.1:{remote}"])
    return cmd + [target]


@contextmanager
def tunnel(get, master, stop):
    cmd = ssh_command(get, master)
    if not cmd:
        yield
        return
    port = urlsplit(master).port
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", port))
    print("正在建立 SSH 转发，请按终端提示登录。")
    with subprocess.Popen(cmd) as proc:
        try:
            deadline = time.monotonic() + 90
            while proc.poll() is None:
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", port)) == 0:
                        break
                if time.monotonic() >= deadline:
                    raise TimeoutError("SSH 登录超时")
                time.sleep(.2)
            if proc.poll() is not None:
                raise RuntimeError("SSH 转发失败，请检查登录地址和端口占用")

            def monitor():
                proc.wait()
                stop.set()

            threading.Thread(target=monitor, daemon=True).start()
            yield
            if proc.poll() is not None:
                raise RuntimeError("SSH 连接已断开，请重新启动 Client")
        finally:
            if proc.poll() is None:
                proc.terminate()


def main():
    # Select the file before importing quant.config or Polars. Workers inherit it.
    path = ROOT / "client.env"
    prepare_config(path)
    os.environ["QUANT_ENV_FILE"] = str(path)
    from quant.config import master_url, setting
    from quant.client.launcher import launch
    from quant.common.logs import configure
    from scripts.check_node import check

    master = master_url()
    host = validate(setting, master)
    stop = threading.Event()
    with tunnel(setting, master, stop):
        print(f"正在检查 {host} 与 Master 的连接…")
        check(master, setting("CHECK_DATASET"))
        configure("launcher", host)
        print(f"启动 Client {host}，最多 {setting('WORKER_CAPACITY')} 个 Worker。按 Ctrl+C 停止。")
        launch(master, stop, host)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        raise SystemExit(f"Client 启动失败，请检查 client.env、网络和共享目录。{exc}") from None
