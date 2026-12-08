"""Time complete runs on the same immutable dataset, verifying every ranked row."""
import argparse
import hashlib
import json
import statistics
import subprocess
import sys
import threading
import time
from . import repository as repo
from .network import server
from .__main__ import bounded


def timed(url,dataset,n,timeout):
    run = repo.create(dataset,10)
    start = time.monotonic()
    children = []
    try:
        for i in range(n):
            children.append(subprocess.Popen([sys.executable,"-m","quant","worker",run,
                                              "--master",url,"--name",f"bench-{i+1}"]))
        for child in children:
            if child.wait(timeout=max(.01, timeout-(time.monotonic()-start))):
                raise RuntimeError(f"Worker 失败：{run}")
        elapsed = time.monotonic()-start
    finally:
        for child in children:
            if child.poll() is None:
                child.kill()
            child.wait()
    answer = repo.inspect(run)["ranking"]
    if not answer:
        raise RuntimeError("缺少最终排名")
    digest = hashlib.sha256(json.dumps(answer,sort_keys=True).encode()).hexdigest()
    print(f"workers={n} seconds={elapsed:.3f} run={run} sha256={digest}",flush=True)
    return elapsed,digest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dataset")
    p.add_argument("--workers",type=bounded(2,128),default=4)
    p.add_argument("--rounds",type=bounded(1,20),default=3)
    p.add_argument("--timeout",type=bounded(10,86400),default=600)
    a = p.parse_args()
    times = {1:[],a.workers:[]}
    checks = set()
    with server("127.0.0.1",0,30,65536) as http:
        thread = threading.Thread(target=http.serve_forever,daemon=True)
        thread.start()
        try:
            for i in range(a.rounds):
                for n in ([1,a.workers] if i%2==0 else [a.workers,1]):
                    seconds,digest = timed(f"http://127.0.0.1:{http.server_port}",a.dataset,n,a.timeout)
                    times[n].append(seconds)
                    checks.add(digest)
        finally:
            http.shutdown()
            thread.join()
    if len(checks)!=1:
        raise RuntimeError("不同批次选股结果不一致")
    one,many = (statistics.median(t) for t in times.values())
    print(f"median_1={one:.3f}s median_{a.workers}={many:.3f}s speedup={one/many:.2f}x")

if __name__=="__main__":
    main()
