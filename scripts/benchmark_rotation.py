"""Run from the repository root with python -m scripts.benchmark_rotation MANIFEST.
Requires a local mysql:8.4 Docker image. No writes to the workbench database.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import socket
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


@contextmanager
def isolated_db(tmp):
    password = secrets.token_hex(24)
    os.environ["MYSQL_PASSWORD"] = password
    cid = docker("run", "--rm", "--pull=never", "-d", "-p", "127.0.0.1::3306",
                 "-e", "MYSQL_DATABASE=quant", "-e", "MYSQL_USER=quant",
                 "-e", "MYSQL_PASSWORD", "-e", "MYSQL_RANDOM_ROOT_PASSWORD=yes", "mysql:8.4")
    try:
        os.environ.update(QUANT_DB_HOST="127.0.0.1", QUANT_DB_PORT=docker("port",cid,"3306/tcp").rsplit(":",1)[1],
                          QUANT_DB_USER="quant", QUANT_DB_NAME="quant", QUANT_DB_PASSWORD=password,
                          QUANT_TOKEN=secrets.token_hex(24), QUANT_DATA_ROOT=str(tmp),
                          QUANT_LOG_DIR=str(tmp/"logs"), POLARS_MAX_THREADS="1")
        yield
    finally:
        docker("stop", cid)


@contextmanager
def master():
    import uvicorn
    from quant.master.http_server import create_app
    config = uvicorn.Config(create_app(), log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        thread = Thread(target=server.run, kwargs={"sockets":[sock]})
        thread.start()
        try:
            while not server.started:
                if not thread.is_alive():
                    raise RuntimeError("Master 启动失败")
                sleep(.02)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join()


def measure(url, body, count):
    from quant.client.launcher import launch
    from quant.client.http_client import request
    from quant.data import repository as repo
    os.environ["QUANT_WORKER_CAPACITY"] = str(count)
    stop = Event()
    thread = Thread(target=launch, args=(url, stop, "bench"))
    start = monotonic()
    run = request(url, "runs", body)["run"]
    thread.start()
    try:
        while monotonic()-start < 600:
            sleep(.1)
            snap = repo.research_snapshot(run)
            errors = [t["error_text"] for t in snap["tasks"] if t["state"] == "failed"]
            if errors:
                raise RuntimeError(errors)
            if len(snap["results"]) == len(body["strategies"]):
                break
        else:
            raise TimeoutError(run)
        elapsed = monotonic()-start
        workers = Counter(t["worker"] for t in snap["tasks"])
        if len(workers) > count or any(t["state"] != "done" or t["attempts"] != 1 for t in snap["tasks"]):
            raise RuntimeError("实际进程数不符、任务未完成或出现重试")
        return dict(run=run, workers=count, seconds=round(elapsed, 4), assignments=dict(workers),
                    tasks=len(snap["tasks"]), edges=len(snap["edges"]), results=snap["results"])
    finally:
        stop.set()
        thread.join()
        repo.recover_and_measure(run)


def setup(path):
    from pymysql import OperationalError
    from quant.data import repository as repo, storage, brazil
    for _ in range(60):
        try:
            repo.init()
            break
        except OperationalError:
            sleep(1)
    else:
        raise TimeoutError("MySQL")
    manifest = json.loads(path.read_text())
    parts = manifest["assets"]["stock"]
    for ref in parts:
        dest = storage.path_for(ref["parquet"])
        dest.parent.mkdir(exist_ok=True, parents=True)
        os.link(path.parent.parent/ref["parquet"], dest)
    version = storage.publish_manifest(manifest)
    brazil.register("benchmark", version)
    return version, manifest, parts


def benchmark(path, tmp):
    version, manifest, parts = setup(path)
    source = Path("examples/subtasks/alpha_rotation.py").read_text()
    body = dict(dataset="benchmark", strategies=[dict(source=source, params={})])
    rows = []
    info = dict(manifest=version, strategy_sha256=sha256(source.encode()).hexdigest(),
                partitions=len(parts), rows=sum(p["rows"] for p in parts),
                sessions=len(manifest["calendar"]), polars_threads=1, runs=rows)
    with master() as url:
        for count in (1,2,4, 2,4,1, 4,1,2):
            row = measure(url, body, count)
            if rows and row["results"] != rows[0]["results"]:
                raise RuntimeError("回测报告不一致")
            rows.append(row)
            print(count, row["seconds"], row["assignments"], flush=True)
    info["medians"] = {n:median(r["seconds"] for r in rows if r["workers"] == n) for n in (1,2,4)}
    return info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/rotation-benchmark.json"))
    args = parser.parse_args()
    with TemporaryDirectory(dir="data") as directory, isolated_db(Path(directory).resolve()):
        result = benchmark(args.manifest, Path(directory).resolve())
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
    print(result["medians"])
