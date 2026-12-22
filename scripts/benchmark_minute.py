"""Run from the project root with python -m scripts.benchmark_minute."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, time

from scripts.benchmark_rotation import isolated_db, master, measure, setup


def benchmark():
    key = Path("data/minute/manifest.txt").read_text().strip()
    path = Path("data/shared/catalog") / (key.split(":")[1] + ".json")
    source = Path("examples/subtasks/minute_alpha_rotation.py").read_text()
    body = dict(dataset="benchmark", strategies=[dict(source=source, params={})])
    target = Path("data/minute/alpha158-optimized.json")
    version, manifest, parts = setup(path)
    if version != key:
        raise ValueError("清单版本不一致")
    baseline = Path("data/minute/direct-1.json")
    direct = json.loads(baseline.read_text()) if baseline.exists() else None
    if direct and (direct["manifest"] != version or direct["threads"] != 1):
        raise ValueError("Direct-1 基线不匹配")
    rows = []
    info = dict(manifest=version, strategy_sha256=sha256(source.encode()).hexdigest(),
                sessions=len(manifest["calendar"]), rows=sum(p["rows"] for p in parts),
                polars_threads=1, runs=rows)
    with master() as url:
        for count in (1, 2, 4, 8):
            print("开始", count, flush=True)
            for attempt in range(3):
                offset = time() - monotonic()
                try:
                    row = measure(url, body, count)
                except RuntimeError:
                    if abs(time() - monotonic() - offset) <= 2:
                        raise
                else:
                    row["clock_drift_seconds"] = round(time() - monotonic() - offset, 4)
                    if abs(row["clock_drift_seconds"]) <= 2:
                        break
                print("系统时钟跳变，丢弃本轮", count, attempt+1, flush=True)
            else:
                raise RuntimeError("系统时钟不稳定")
            if len(row["assignments"]) != count:
                raise RuntimeError(row["assignments"])
            if rows and row["results"] != rows[0]["results"]:
                raise RuntimeError("回测报告不一致")
            if direct:
                if row["results"]["s1/report"] != direct["result"]:
                    raise RuntimeError("与 Direct-1 报告不一致")
                row["vs_direct"] = round(direct["median"] / row["seconds"], 4)
            files = list((Path(os.environ["QUANT_DATA_ROOT"]) / "results" / row["run"]).rglob("*.parquet"))
            row["files"] = len(files)
            row["bytes"] = sum(f.stat().st_size for f in files)
            rows.append(row)
            row["speedup"] = round(rows[0]["seconds"]/row["seconds"], 4)
            target.with_suffix(".tmp").write_text(json.dumps(info, ensure_ascii=False, indent=2))
            target.with_suffix(".tmp").replace(target)
            print(count, row["seconds"], row["speedup"], row["assignments"], flush=True)


if __name__ == "__main__":
    with TemporaryDirectory(dir="data") as directory, isolated_db(Path(directory).resolve()):
        benchmark()
