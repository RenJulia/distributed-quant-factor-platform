"""One launcher per machine admits Worker processes before they claim tasks."""
import logging
import socket
import subprocess
import sys
import threading
from urllib.error import URLError

from .http_client import request
from .resources import available_mb, capacity, sample_processes

log = logging.getLogger(__name__)


def _monitor(url, host, children, stop):
    # Reporting stalls or an older Master must not delay launching or replacing Workers.
    processes = {}
    warned = False
    while not stop.wait(1):
        try:
            samples = sample_processes(children.copy(), processes)
            if samples:
                request(url, "research/samples", dict(host=host, samples=samples))
                warned = False
        except Exception:
            if not warned:
                log.warning("资源采样上报失败 host=%s，下一轮重试", host, exc_info=True)
                warned = True


def launch(url, stop, host=None):
    host = host or socket.gethostname()
    maximum = capacity()
    log.info("启动 host=%s capacity=%s", host, maximum)
    children = {}
    monitor_stop = threading.Event()
    monitor = threading.Thread(target=_monitor, args=(url, host, children, monitor_stop), daemon=True)
    monitor.start()
    try:
        while not stop.is_set():
            for slot, child in list(children.items()):
                if child.poll() is not None:
                    log.warning("进程退出 slot=%s pid=%s code=%s", slot, child.pid, child.returncode)
                    del children[slot]
            memory = available_mb() if len(children) < maximum else 0
            try:
                if memory and request(url, "research/demand")["ready"]:
                    for slot in range(maximum):
                        if slot not in children:
                            children[slot] = subprocess.Popen([
                                sys.executable, "-m", "quant", "worker", "--master", url,
                                "--research-host", host, "--slot", str(slot),
                            ])
                            log.info("启动 Worker slot=%s pid=%s available_mb=%s", slot, children[slot].pid, memory)
            except (URLError, OSError):
                log.exception("查询需求或启动 Worker 失败 host=%s", host)
            stop.wait(1)
    finally:
        monitor_stop.set()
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
        monitor.join(timeout=1)


def start(url):
    stop = threading.Event()
    thread = threading.Thread(target=launch,args=(url,stop),daemon=True)
    thread.start()
    return stop, thread
