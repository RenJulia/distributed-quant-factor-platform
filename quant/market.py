"""Import daily observations without placing entire histories in one field."""
from datetime import date
from hashlib import sha256
from io import BytesIO, StringIO
from urllib.request import urlopen
from zipfile import ZipFile

import polars as pl

from .repository import transaction

FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/49_Industry_Portfolios_daily_CSV.zip"

# 从 ZIP 中读取行业日收益率，用 Polars 把「一天一行、每个行业一列」展开成「一天、一个行业、一条记录」。收益率从百分数转成小数。
# 然后调用 store(dataset, frame, source)。
# source 带原归档的 SHA-256。
def import_french(dataset, start, end, archive=None):
    start, end = date.fromisoformat(start), date.fromisoformat(end)
    if start > end:
        raise ValueError("起始日期不能晚于结束日期")
    if archive:
        raw = archive.read_bytes()
    else:
        with urlopen(FRENCH, timeout=30) as response:
            raw = response.read()
    with ZipFile(BytesIO(raw)) as zipped:
        filename, = zipped.namelist()
        lines = iter(zipped.read(filename).decode("latin1").splitlines())
    header = next((line.strip() for line in lines if line.lstrip().startswith(",")), None)
    if header is None:
        raise ValueError("未找到日收益数据")
    rows = []
    for line in lines:
        if line.split(",", 1)[0].strip().isdigit():
            rows.append(line)
        elif rows:
            break
    frame = pl.read_csv(StringIO("day" + header + "\n" + "\n".join(rows)))
    frame = frame.rename({name: name.strip() for name in frame.columns})
    frame = (frame.unpivot(index="day", variable_name="instrument_id", value_name="raw_return")
             .with_columns(
                 pl.col("day").cast(pl.String).str.strptime(pl.Date, "%Y%m%d").alias("trade_date"),
                 pl.col("raw_return").cast(pl.String).str.strip_chars().cast(pl.Float64))
             .filter(pl.col("trade_date").is_between(start, end), pl.col("raw_return") > -99.99)
             .with_columns((pl.col("raw_return") / 100).alias("daily_return")))
    return store(dataset, frame, "French 49 VW daily sha256=" + sha256(raw).hexdigest())


def import_csv(dataset, path):
    raw = path.read_bytes()
    return store(dataset, pl.read_csv(BytesIO(raw)), "CSV sha256=" + sha256(raw).hexdigest())

# 输入：数据集名，polars表，来源说明
# 将数据写入数据库表：datasets，daily_bars
def store(dataset, frame, source):
    for name in ("close_price", "daily_return"):
        if name not in frame:
            frame = frame.with_columns(pl.lit(None, dtype=pl.Float64).alias(name))
    frame = frame.select(
        pl.col("instrument_id").cast(pl.String).str.strip_chars(),
        pl.col("trade_date").cast(pl.Date),
        pl.col("close_price", "daily_return").cast(pl.Float64),
    )
    price, change = pl.col("close_price"), pl.col("daily_return")
    if frame.is_empty() or frame.filter(
        pl.col("instrument_id").is_null() | ~pl.col("instrument_id").str.len_chars().is_between(1, 64)
        | pl.col("trade_date").is_null() | (price.is_null() & change.is_null())
        | (price.is_not_null() & (~price.is_finite() | (price <= 0)))
        | (change.is_not_null() & (~change.is_finite() | (change <= -1)))
    ).height:
        raise ValueError("行情为空或存在非法标的、日期、价格或收益率")
    if frame.select("instrument_id", "trade_date").is_duplicated().any():
        raise ValueError("存在重复标的和交易日")
    count = frame["instrument_id"].n_unique()
    with transaction() as c:
        c.execute("INSERT INTO datasets VALUES (%s,%s,%s,%s,%s)",
                  (dataset, frame["trade_date"].max(), source, count, count))
        for batch in frame.iter_slices(2000):
            c.executemany("INSERT INTO daily_bars VALUES (%s,%s,%s,%s,%s)",
                          [(dataset, *row) for row in batch.iter_rows()])
    return frame.height, count
