"""Convert Qlib community daily bars and two CSI constituent snapshots to platform manifests.

Run from the project root with python -m scripts.prepare_qlib. No database writes.
The equity universe is fixed at the date in each CSI file, not historical membership.
"""
import hashlib
import json
import tarfile
from datetime import datetime
from pathlib import Path

import numpy as np
import polars as pl

from quant.data import storage
from quant.data.market import standardize


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(path, count):
    # Qlib scripts/data_collector/cn_index: date in column 0, stock code in 4.
    import xlrd

    sheet = xlrd.open_workbook(str(path)).sheet_by_index(0)
    dates, symbols = set(), set()
    for i in range(1, sheet.nrows):
        dates.add(datetime.strptime(str(sheet.cell_value(i, 0)), "%Y%m%d").date().isoformat())
        if str(sheet.cell_value(i, 1)) != path.stem:
            raise ValueError(f"指数不匹配 {path}")
        code = f"{int(sheet.cell_value(i, 4)):06d}"
        # Use the exchange column, including SH689009 which prefix heuristics miss.
        market = {"上海证券交易所": "SH", "深圳证券交易所": "SZ"}[sheet.cell_value(i, 7)]
        symbols.add(market + code)
    if len(dates) != 1 or len(symbols) != count or sheet.nrows != count + 1:
        raise ValueError(f"成分股数量或日期不一致 {path}")
    return dates.pop(), symbols


def read_daily(archive, symbols):
    # Read selected members only. Qlib daily bins start with a calendar offset.
    fields = {}
    calendar = []
    with tarfile.open(archive, "r|gz") as stream:
        for item in stream:
            if not item.isfile():
                continue
            parts = item.name.split("/")
            if item.name == "qlib_bin/calendars/day.txt":
                calendar = stream.extractfile(item).read().decode().splitlines()
            elif (len(parts) == 4 and parts[:2] == ["qlib_bin", "features"]
                  and parts[2].upper() in symbols and parts[3].endswith(".day.bin")):
                key = parts[2].upper(), parts[3].split(".")[0]
                if key in fields:
                    raise ValueError(f"重复行情 {key}")
                fields[key] = np.frombuffer(stream.extractfile(item).read(), dtype="<f4")
    if not calendar or calendar != sorted(set(calendar)):
        raise ValueError("交易日历为空或顺序错误")
    return calendar, fields


def stock_frame(symbol, days, fields):
    price = fields[symbol, "close"]
    start = int(price[0])
    stop = start + len(price) - 1
    series = {}
    for name in ("open", "high", "low", "close", "volume", "amount", "factor", "adjclose", "change", "vwap"):
        values = fields.get((symbol, name))
        if (values is None or len(values) != len(price) or start < 0 or values[0] != start
                or stop > len(days)):
            raise ValueError(f"{symbol} {name} 缺失或与日历不匹配")
        series[name] = values[1:].astype(float)
    frame = pl.DataFrame({"trade_date": days[start:stop], **series}, nan_to_null=True)
    frame = frame.filter(pl.col("close").is_finite() & (pl.col("close") > 0))
    if frame.is_empty():
        raise ValueError(f"{symbol} 没有有效行情")
    # The source uses thousands of CNY and adjusted lots. Preserve both original values.
    frame = frame.with_columns(
        instrument_id=pl.lit(symbol), ticker=pl.lit(symbol), ambiguous=pl.lit(False),
        qlib_volume=pl.col("volume"), qlib_amount=pl.col("amount"),
        volume=pl.col("volume") * 100,
        amount=pl.when(pl.col("amount").is_finite() & (pl.col("amount") >= 0))
                 .then(pl.col("amount") * 1000))
    return standardize(frame, "qlib")


def publish(frames, metadata):
    parts, group, rows = [], [], 0
    for i, frame in enumerate(frames, 1):
        group.append(frame)
        rows += frame.height
        if rows >= 120000 or i == len(frames):
            batch = pl.concat(group)
            ref = storage.save_frame(batch, "market/stock")
            parts.append(dict(ref, symbols=len(group), first=batch["trade_date"].min(),
                              last=batch["trade_date"].max()))
            group, rows = [], 0
    return storage.publish_manifest(dict(assets={"stock": parts}, market="qlib",
                                         fields={k: str(v) for k, v in frames[0].schema.items()}, **metadata))


def main():
    directory = Path("data/qlib")
    archive = directory / "qlib_bin.tar.gz"
    release = json.loads((directory / "release.json").read_text())
    asset = next(a for a in release["assets"] if a["name"] == archive.name)
    checksum = digest(archive)
    if "sha256:" + checksum != asset["digest"]:
        raise ValueError("日线归档 SHA256 与发行记录不一致")
    pools = {}
    for code, count in [("000300", 300), ("000905", 500)]:
        path = directory / (code + ".xls")
        date, symbols = snapshot(path, count)
        pools[code] = (date, symbols, digest(path))
    first, second = pools.values()
    if first[0] != second[0] or first[1] & second[1]:
        raise ValueError("两个指数名单日期不同或成分有重叠")
    symbols = first[1] | second[1]
    days, fields = read_daily(archive, symbols)
    frames = {s: stock_frame(s, days, fields) for s in sorted(symbols)}
    for code, (date, members, xls_hash) in pools.items():
        data = [frames[s] for s in sorted(members)]
        meta = dict(index=code, membership="fixed", snapshot=date, release=release["tag_name"],
                    source=asset["browser_download_url"], amount_unit="CNY",
                    files={archive.name: checksum, code + ".xls": xls_hash})
        source = publish(data, meta)
        print(code, date, len(data), sum(f.height for f in data), source)


if __name__ == "__main__":
    main()
