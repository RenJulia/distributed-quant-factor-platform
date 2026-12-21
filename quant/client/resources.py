"""Local memory budget and process capacity shared by Launcher and Worker."""
import os
from pathlib import Path

import psutil

from ..config import setting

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


def capacity():
    # 获取本机 CPU 数量
    cpus = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    # 默认最多启动 8 个进程。如果用户手动配置了 worker 数，则使用用户设置的
    return max(0, min(int(setting("WORKER_CAPACITY", min(8, cpus))), 128))


def sample_processes(children, processes):
    """Keep psutil's per-process CPU baseline between ticks, including slot restarts."""
    samples = []
    for slot, child in children.items():
        try:
            proc = processes.get(slot)
            if proc is None or proc.pid != child.pid:
                proc = psutil.Process(child.pid)
                proc.cpu_percent(None)  # first value is not a measurement
                processes[slot] = proc
                continue
            if proc.is_running():
                samples.append(dict(slot=slot, pid=proc.pid, cpu=proc.cpu_percent(None),
                                    rss=proc.memory_info().rss))
        except psutil.Error:
            processes.pop(slot, None)
    for slot in processes.keys() - children.keys():
        del processes[slot]
    return samples
