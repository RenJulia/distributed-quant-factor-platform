import logging
import socket
import threading
import time
import os
from urllib.error import HTTPError, URLError

from .checkpoints import resume
from .config import setting
from .network import request
from .pool import load
from .version import VERSION

# 输入 Master 地址、批次编号和可选的计算进程名称，向master请求任务
def work(url,run,worker=None):
    worker = worker or f"{socket.gethostname()}-{os.getpid()}"
    while True:
        try:
            job = request(url,"claim",{"run":run,"worker":worker,"version":VERSION})
            if job["status"]=="wait":
                time.sleep(.12)
                continue
            if job["status"]!="work":
                return job["status"]
            execute(url,job)
        except HTTPError as e:
            if e.code==409:  # The lease has passed to another worker.
                continue
            if e.code < 500:
                raise
            time.sleep(1)
        except (URLError,TimeoutError,ConnectionError):
            time.sleep(1)


def execute(url,job):
    key = {k:job[k] for k in ("run","name","token")}
    stop = threading.Event()

    def heartbeat():
        while not stop.wait(job["lease"]/3):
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
        try:
            parts = job["checkpoints"]
            #调用repository的load()取数据
            inputs = load(job)

            def save(index, part):
                request(url, "checkpoint", dict(key, index=index, part=part))

            block_size = int(setting("CHECKPOINT_ROWS", 8))
            if block_size < 1:
                raise ValueError("QUANT_CHECKPOINT_ROWS 必须为正整数")
            #算完一段就向 Master 提交，Master 调用 checkpoint() 保存
            result, summary = resume(job["kind"], inputs, job["top_k"], parts, save, block_size)
        except (HTTPError, URLError, TimeoutError, ConnectionError):
            # A lost acknowledgment may follow a committed block. Reclaim from the database.
            raise
        except Exception as exc:
            logging.exception("Task %s failed",job["name"])
            request(url,"error",dict(key,error=str(exc)))
        else:
            request(url,"finish",dict(key,result=result,summary=summary))
    finally:
        stop.set()
        thread.join()
