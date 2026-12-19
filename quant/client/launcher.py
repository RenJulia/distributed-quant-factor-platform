"""One launcher per machine admits Worker processes before they claim tasks."""
import logging
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
from urllib.error import URLError

import psutil

from ..config import setting
from ..common.http_client import request

log = logging.getLogger(__name__)
MIB = 1024 * 1024

# 返回扣除预留量后的可用内存
def available_mb():
    available = psutil.virtual_memory().available
    cgroup = Path("/sys/fs/cgroup")
    try:
        limit = (cgroup / "memory.max").read_text().strip()
        if limit != "max":
            available = min(available, int(limit) - int((cgroup / "memory.current").read_text()))
    except FileNotFoundError:
        pass
    return max(0, available // MIB - int(setting("RESERVE_MB", 256)))

# 向 Master 报告机器容量并查询是否有就绪任务
def launch(url, stop, host=None):
    host = host or socket.gethostname()
    # 获取本机 CPU 数量
    cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    # 默认最多启动 8 个进程。如果用户手动配置了 worker 数，则使用用户设置的
    maximum = max(0, min(int(setting("WORKER_CAPACITY", min(8, cpus))), 128))
    log.info("启动 host=%s capacity=%s", host, maximum)
    children = {}
    try:
        while not stop.is_set():
            for slot, child in list(children.items()):
                if child.poll() is not None:
                    log.warning("进程退出 slot=%s pid=%s code=%s", slot, child.pid, child.returncode)
                    del children[slot]
            memory = available_mb()
            slots = maximum if memory > 0 else 0
            try:
                answer = request(url, "research/hosts", {"host":host,"slots":slots,"memory":memory,"available":memory})
                if answer.get("ready", answer["demand"]):
                    for slot in range(slots):
                        if slot not in children:
                            children[slot] = subprocess.Popen([
                                sys.executable, "-m", "quant", "worker", "--master", url,
                                "--research-host", host, "--slot", str(slot),
                            ])
                            log.info("启动 Worker slot=%s pid=%s available_mb=%s", slot, children[slot].pid, memory)
            except (URLError, OSError):
                log.exception("上报资源或启动 Worker 失败 host=%s", host)
            stop.wait(1)
    finally:
        log.info("停止 host=%s workers=%s", host, len(children))
        for child in children.values():
            if child.poll() is None:
                child.terminate()
        for child in children.values():
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def start(url):
    stop = threading.Event()
    thread = threading.Thread(target=launch,args=(url,stop),daemon=True)
    thread.start()
    return stop, thread
