"""Claim over HTTP, read inputs and commit outputs through the shared database."""
from contextlib import contextmanager
import logging
import os
import threading
from time import sleep
from urllib.error import HTTPError, URLError

from pymysql import OperationalError

from . import repository as repo
from .launcher import available_mb
from .network import request
from .strategy_loader import strategy
from .tasks import TaskAssignment, TaskLease


class LeaseLost(Exception):
    pass


@contextmanager
def heartbeats(url, key, lease):
    stop = threading.Event()

    def heartbeat():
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
                reject(lease, host, 0, "领取后可用内存不足")
                return
            # 策略定义、Aero 的行情、上游结果、已经保存的检查点
            definition, series, upstream, blocks = repo.load_inputs(lease.run_id, lease.task_name)
            implementation = strategy(definition["source"])
            params = definition["params"]

            def save(end, value):
                if not repo.save_checkpoint(lease, end, value):
                    raise LeaseLost
                blocks.append((end,value))

            if task.kind == "compute":
                result = implementation.compute(series, params, tuple(blocks), save)
            elif task.kind == "evaluate":
                result = implementation.evaluate(series, params, upstream[0])
            else:
                summarize = getattr(implementation, "summarize", list)
                result = summarize(upstream)
            if task.instrument_id is not None:
                if not isinstance(result, dict):
                    raise ValueError("compute 和 evaluate 必须返回 JSON 对象")
                result = dict(result, instrument_id=task.instrument_id)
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
