"""Claim over HTTP, read inputs and commit outputs through the shared database."""
from contextlib import contextmanager
import logging
import os
import threading
from time import sleep
from urllib.error import HTTPError, URLError

from pymysql import OperationalError

from ..data import repository as repo
from .launcher import available_mb
from ..common.network import request
from ..common.strategy_loader import strategy
from ..common.workflow import run_stage
from ..common.tasks import TaskAssignment, TaskLease


class LeaseLost(Exception):
    pass


@contextmanager
def heartbeats(url, key, lease):
    stop = threading.Event()

    def heartbeat():
        # 每10s发送一次心跳请求
        while not stop.wait(lease/3):
            try:
                request(url,"beat",key)
            except HTTPError as e:
                if e.code==409:
                    return
            except (OSError,TimeoutError):
                continue

    thread = threading.Thread(target=heartbeat,daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def work(url, host, slot):
    worker = f"{host}/{slot}-{os.getpid()}"
    while True:
        try:
            # 如果可用内存为零，等待 0.7 秒后重新检查。
            # 如果有可用内存，向 Master 申请任务，并告知自己的可用内存。
            memory = available_mb()
            if memory == 0:
                sleep(.7)
                continue
            reply = request(url,"research/claim",{"host":host,"worker":worker,"slot":slot,"memory":memory})
            if reply["status"] == "wait":
                sleep(.7)
                continue
            execute(url, host, TaskAssignment.from_reply(reply, memory))
        except LeaseLost:
            continue
        except HTTPError as exc:
            if exc.code == 409:
                continue
            if exc.code < 500:
                raise
            sleep(1)
        except (URLError, TimeoutError, ConnectionError, OperationalError):
            sleep(1)


def execute(url, host, task: TaskAssignment):
    lease = task.lease
    key = {"run":lease.run_id, "name":lease.task_name, "token":lease.token}
    with heartbeats(url, key, task.lease_seconds):
        try:
            if available_mb() == 0:
                # 领取后的退回机制
                reject(lease, host, 0, "领取后可用内存不足")
                return
            from ..data.storage import save_frame
            import polars as pl
            plan, upstream = repo.load_inputs(lease.run_id, lease.task_name)
            stage = plan["stages"][task.kind]
            implementation = None
            if stage["method"] is not None and "public" not in stage:
                implementation = strategy(plan["selections"][stage["owner"]]["source"])
            # 进入workflow.py,完成真正的计算
            result = run_stage(implementation, plan, task.kind, upstream, task.instrument_id)
            #Polars DataFrame 用 Parquet 存，其他形式存为 JSON
            if isinstance(result, pl.DataFrame):
                result = save_frame(result, f"results/{lease.run_id}/{task.kind}")
                # 将结果parquet保存
            if not repo.finish_task(lease, result):
                raise LeaseLost
        except (LeaseLost, OperationalError):
            raise
        except MemoryError:
            reject(lease, host, task.admitted_mb + 32, "计算超过可用内存")
        except Exception as exc:
            logging.exception("Research task %s failed", lease.task_name)
            request(url, "error", dict(key,error=str(exc)))


def reject(lease: TaskLease, host, budget, reason):
    if not repo.reject_task(lease, host, budget, reason):
        raise LeaseLost
