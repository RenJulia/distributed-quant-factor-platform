"""Check a launcher's HTTP, MySQL and shared storage access before starting it."""
import argparse
from tempfile import TemporaryDirectory
from pathlib import Path

import polars as pl

from quant.common.http_client import request
from quant.config import master_url, setting
from quant.data import repository, storage


def check(master, dataset):
    markets = request(master, "datasets")
    if not markets:
        raise ValueError("Master 尚未登记行情")
    dataset = dataset or markets[0]["id"]
    print(f"正在检查行情 {dataset}")
    if not any(item["id"] == dataset for item in markets):
        raise ValueError("Master 没有登记这个数据集")
    remote = request(master, "runs")
    if remote and not {r["id"] for r in remote}.intersection(r["id"] for r in repository.runs()):
        raise ValueError("本机 MySQL 的批次与 Master 不匹配")
    source = repository.market_source(dataset)
    if not source:
        raise ValueError("本机 MySQL 没有该数据集")
    _, parts, days = storage.stock_layout(source)
    if not parts or not days:
        raise ValueError("行情清单为空")
    for part in parts.values():
        pl.scan_parquet(storage.path_for(part["parquet"])).collect_schema()
    results = storage.path_for("results")
    results.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=results) as tmp:
        file = Path(tmp) / "probe.parquet"
        pl.DataFrame({"value":[1]}).write_parquet(file)
        if pl.read_parquet(file).item() != 1:
            raise ValueError("临时结果读写不一致")
    print(f"Master、MySQL、{len(parts)} 个行情分区和结果目录读写检查通过。")
    print("两台机器还需确认使用同一共享目录，启动后请核对各自的任务记录。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--master", default=master_url())
    parser.add_argument("--dataset", default=setting("CHECK_DATASET"))
    args = parser.parse_args()
    check(args.master, args.dataset)
