"""Import only BovDB daily SHARES."""
import hashlib
import sqlite3
from pathlib import Path


import polars as pl

from . import storage
from .market import standardize


def _digest(path, name="sha256"):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, name).hexdigest()

#将原始的 SQLite 数据库中的数据转化为 Polars 数据表
def _bovdb(db):
    count = db.execute("""SELECT id_ticker,count(*) FROM price JOIN ticker USING(id_ticker)
                          WHERE id_type=1 GROUP BY id_ticker ORDER BY id_ticker""")
    groups, first, rows = [], None, 0
    for ticker, n in count:
        if first is None:
            first = ticker
        rows += n
        if rows >= 120000:
            groups.append((first, ticker))
            first, rows = None, 0
    if first is not None:
        groups.append((first, ticker))
    for low, high in groups:
        # Keep duplicate sessions in the legacy order even when SQLite changes its covering index.
        query = """SELECT p.id_ticker, t.ticker, p.date AS trade_date, p.open, p.high, p.low, p.close,
                          p.average, p.buy_offer, p.sell_offer, p.business, p.factor,
                          p.amount_stock AS volume, p.volume AS amount
                   FROM price p JOIN ticker t USING(id_ticker)
                   WHERE t.id_type=1 AND p.id_ticker BETWEEN ? AND ?
                   ORDER BY p.id_ticker,p.date,p.close,p.volume,p.factor,p.rowid"""
        frame = pl.read_database(query, db, execute_options={"parameters": (low, high)}, infer_schema_length=None)
        yield frame.with_columns(pl.col("id_ticker").cast(pl.String).alias("instrument_id"))

# 返回数据版本标识
def prepare_archive(directory):
    directory = Path(directory)
    archive = directory / "bovdb/10551779.db"
    if _digest(archive, "md5") != "8b11533760cde0e5ad75a6732838c8a5":
        raise ValueError("BovDB 归档版本不符")
    parts = []
    manifest = {"market": "bovdb", "files": {archive.name: _digest(archive)}, "assets": {"stock": parts}}
    db = sqlite3.connect(archive.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    try:
        for frame in _bovdb(db):
            if frame["trade_date"].null_count():
                raise ValueError("股票分区日期缺失")
            frame = frame.with_columns(ambiguous=pl.struct("instrument_id","trade_date").is_duplicated())
            frame = standardize(frame, "bovdb")
            manifest["fields"] = {k: str(v) for k, v in frame.schema.items()}
            ref = storage.save_frame(frame, "market/stock")
            parts.append(dict(ref, symbols=frame["instrument_id"].n_unique(),
                              first=frame["trade_date"].min(), last=frame["trade_date"].max()))
    finally:
        db.close()
    return storage.publish_manifest(manifest)


def register(dataset, source):
    from . import repository
    parts = storage.catalog(source)["assets"]["stock"]
    symbols = set()
    for ref in parts:
        ids = pl.read_parquet(storage.path_for(ref["parquet"]), columns=["instrument_id"])
        codes = set(ids["instrument_id"])
        if ids.height != ref["rows"] or symbols.intersection(codes):
            raise ValueError("行情行数不符或同一股票跨分区")
        symbols.update(codes)
    repository.register_market(dataset,source,max(p["last"] for p in parts),len(symbols),len(parts))
    return len(symbols), sum(p["rows"] for p in parts)
