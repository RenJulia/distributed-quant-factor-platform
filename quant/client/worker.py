"""Claim over HTTP, read inputs and commit outputs through the shared database."""
import logging
import os
import threading
from time import monotonic, sleep
from urllib.error import HTTPError, URLError

from pymysql import InterfaceError, MySQLError, OperationalError

from ..data import repository as repo
from .resources import available_mb, capacity
from .http_client import request
from ..common.strategy_loader import strategy
from ..common.workflow import run_stage
from ..common.tasks import TaskAssignment, TaskLease


class LeaseLost(Exception):
    pass


def work(url, host, slot):
    worker = f"{host}/{slot}-{os.getpid()}"
    slots = capacity()
    logging.info("启动 worker=%s", worker)
    while True:
        try:
            # 如果可用内存为零，等待 0.7 秒后重新检查。
            # 如果有可用内存，向 Master 申请任务，并告知自己的可用内存。
            memory = available_mb()
            if memory == 0:
                sleep(.7)
                continue
            reply = request(url,"research/claim",{"host":host,"worker":worker,"slot":slot,"slots":slots,"memory":memory})
            if reply["status"] == "wait":
                sleep(.7)
                continue
            task = TaskAssignment.from_reply(reply, memory)
            logging.info("领取任务 run=%s task=%s worker=%s attempt=%s", task.lease.run_id,
                         task.lease.task_name, worker, reply.get("attempts", "?"))
            # 一次性本地超时保护。卡住的进程退出后，Launcher 可补齐该槽位。
            timer = threading.Timer(task.lease_seconds, os._exit, args=(124,))
            timer.start()
            try:
                execute(url, host, task)
            finally:
                timer.cancel()
                timer.join()
        except LeaseLost:
            continue
        except HTTPError as exc:
            logging.warning("Master 请求失败 worker=%s http=%s", worker, exc.code)
            if exc.code == 409:
                continue
            if exc.code < 500:
                raise
            sleep(1)
        except (URLError, TimeoutError, ConnectionError):
            logging.warning("连接异常，1 秒后重试 worker=%s", worker)
            sleep(1)


# 连接、锁等待和死锁等临时故障。权限、SQL 和数据格式错误不反复重试。
_TRANSIENT_CODES = {1040, 1205, 1213, 2002, 2003, 2006, 2013, 2055}


class DatabaseFailure(Exception):
    pass


def _db_call(host, lease, operation, *args):
    """只重试读操作或带租约校验的写操作，每次重建事务。"""
    name = getattr(operation, "__name__", type(operation).__name__)
    for attempt in range(1, 4):
        try:
            result = operation(*args)
            if attempt > 1:
                logging.info("数据库重试成功 run=%s task=%s operation=%s attempt=%s",
                             lease.run_id, lease.task_name, name, attempt)
            return result
        except MySQLError as exc:
            code = exc.args[0] if exc.args and isinstance(exc.args[0], int) else None
            transient = isinstance(exc, InterfaceError) or (
                isinstance(exc, OperationalError) and code in _TRANSIENT_CODES)
            retry = transient and attempt < 3
            logging.log(logging.WARNING if retry else logging.ERROR,
                        "Worker host=%s pid=%s run=%s task=%s operation=%s database=%s code=%s attempt=%s retry=%s",
                        host, os.getpid(), lease.run_id, lease.task_name, name,
                        type(exc).__name__, code, attempt, retry)
            if not retry:
                raise DatabaseFailure(
                    f"MySQL {name} failed ({type(exc).__name__}, code={code}, attempts={attempt})"
                ) from exc
            sleep(attempt)


def execute(url, host, task: TaskAssignment):
    lease = task.lease
    key = {"run":lease.run_id, "name":lease.task_name, "token":lease.token}
    try:
        _run_task(host, task)
    except LeaseLost:
        logging.warning("租约已失效 run=%s task=%s", lease.run_id, lease.task_name)
        raise
    except DatabaseFailure as exc:
        # 由 Master 校验租约。已提交的任务不会被改回失败。
        request(url, "error", dict(key, category="database", error=str(exc)))
    except Exception as exc:
        logging.exception("计算失败 run=%s task=%s", lease.run_id, lease.task_name)
        request(url, "error", dict(key,error=str(exc)))


def _run_task(host, task):
    lease = task.lease
    if available_mb() == 0:
        reject(lease, host, 0, "领取后可用内存不足")
        return
    try:
        from ..data.storage import save_frame
        import polars as pl
        started = monotonic()
        # 查询上游任务结果
        plan, upstream = _db_call(host, lease, repo.load_inputs, lease.run_id, lease.task_name)
        stage = plan["stages"][task.kind]
        implementation = None
        if stage["method"] is not None and "public" not in stage:
            implementation = strategy(plan["selections"][stage["owner"]]["source"])
        logging.info("开始计算 run=%s task=%s stage=%s partition=%s", lease.run_id,
                     lease.task_name, task.kind, task.instrument_id)
        result = run_stage(implementation, plan, task.kind, upstream, task.instrument_id)
        if isinstance(result, pl.DataFrame):
            result = save_frame(result, f"results/{lease.run_id}/{task.kind}")
        # 重试时复用已经算好的结果或文件引用。
        if not _db_call(host, lease, repo.finish_task, lease, result):
            raise LeaseLost
        logging.info("完成并提交 run=%s task=%s elapsed=%.3fs", lease.run_id, lease.task_name,
                     monotonic() - started)
    except MemoryError:
        reject(lease, host, task.admitted_mb + 32, "计算超过可用内存")


def reject(lease: TaskLease, host, budget, reason):
    if not _db_call(host, lease, repo.reject_task, lease, host, budget, reason):
        raise LeaseLost
    logging.warning("退回任务 run=%s task=%s reason=%s", lease.run_id, lease.task_name, reason)
