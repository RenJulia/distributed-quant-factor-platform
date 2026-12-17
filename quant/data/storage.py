"""Shared Parquet partitions. Only completed task results publish file references."""
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

import polars as pl

from ..config import ROOT, setting


def root():
    return Path(setting("DATA_ROOT", ROOT / "data" / "shared")).resolve()


def path_for(key):
    path = (root() / key).resolve()
    if not path.is_relative_to(root()):
        raise ValueError("分区地址超出数据目录")
    return path

# 将数据转化为parquet
def save_frame(frame, directory):
    key = f"{directory}/{uuid4().hex}.parquet"
    path = path_for(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(path, compression="zstd", statistics=True, row_group_size=16384)
    return {"parquet": key, "rows": frame.height}


def load_frame(ref, dates=None):
    # polars扫描
    data = pl.scan_parquet(path_for(ref["parquet"]))
    if dates:
        data = data.filter(pl.col("trade_date").is_between(pl.lit(dates[0]),pl.lit(dates[1])))
    return data.collect()


def publish_manifest(manifest):
    if "calendar" not in manifest:
        manifest = dict(manifest, calendar=trading_days(manifest["assets"]["stock"]))
    payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode()
    key = hashlib.sha256(payload).hexdigest()
    path = path_for(f"catalog/{key}.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        # Concurrent submissions may upgrade the same legacy manifest.
        tmp = path.with_suffix(f".{uuid4().hex}.tmp")
        try:
            tmp.write_bytes(payload)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return "parquet:" + key


def catalog(source):
    key = source.removeprefix("parquet:")
    payload = path_for(f"catalog/{key}.json").read_bytes()
    if hashlib.sha256(payload).hexdigest() != key:
        raise ValueError("数据目录校验失败")
    return json.loads(payload)


def stock_layout(source):
    """Resolve a dataset to an immutable manifest, ordered stock partitions and sessions."""
    manifest = catalog(source)
    if "calendar" not in manifest:
        # Older archives only list the partitions. Never overwrite a hashed manifest.
        source = publish_manifest(manifest)
        manifest = catalog(source)
    parts = manifest["assets"]["stock"]
    return source, {f"stock-{i}": part for i, part in enumerate(parts, 1)}, manifest["calendar"]


def trading_days(parts):
    return list(_sessions(tuple(path_for(p["parquet"]) for p in parts)))


@lru_cache(maxsize=16)
def _sessions(paths):
    # Derive ranges from actual trading dates, not calendar assumptions.
    if not paths:
        return ()
    dates = pl.scan_parquet(list(paths)).select(
        pl.col("trade_date").unique().sort()).collect()["trade_date"].to_list()
    return tuple(dates)


def date_ranges(dates, count=8):
    step = (len(dates) + count - 1) // count
    return {f"{dates[i]}..{dates[min(i+step,len(dates))-1]}":
            [dates[i],dates[min(i+step,len(dates))-1]] for i in range(0,len(dates),step)}
