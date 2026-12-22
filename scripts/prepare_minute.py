"""Prepare the fixed CSI 500 pool as timestamped stock partitions, without DB writes."""
import json
from datetime import datetime
from pathlib import Path

import polars as pl

from quant.data import storage
from scripts.download_minute import REPO, ROOT
from scripts.prepare_qlib import digest, snapshot

START = datetime(2022, 1, 1)
STOP = datetime(2026, 8, 7)  # source ends mid-session on Aug 7
SNAPSHOT = Path("data/qlib/000905.xls")
PRICES = ["open", "high", "low", "close"]


def minute_frame(path, code, daily):
    ts = pl.col("timestamp")
    df = (pl.scan_parquet(path).filter(ts.is_between(START, STOP, closed="left"))
          .collect().sort("timestamp"))
    if df.is_empty() or df["symbol"].unique().to_list() != [code[2:]] or df["exchange"].unique().to_list() != [code[:2]]:
        raise ValueError(f"{code} 股票标识与文件不符，或没有区间数据")
    if df["timestamp"].n_unique() != df.height:
        raise ValueError(f"{code} 存在重复分钟")
    minute = ts.dt.hour().cast(pl.Int32)*60 + ts.dt.minute()
    valid = (pl.all_horizontal(pl.col(*PRICES).is_finite() & (pl.col(*PRICES)>0))
             & (pl.col("low")<=pl.min_horizontal("open","close"))
             & (pl.col("high")>=pl.max_horizontal("open","close"))
             & (pl.col("volume")>=0) & pl.col("turnover").is_finite() & (pl.col("turnover")>=0)
             & (minute.is_between(570,690) | minute.is_between(781,900))
             & (ts == ts.dt.truncate("1m")))
    frame = (df.filter(valid).select(pl.lit(code).alias("instrument_id"), pl.lit(code).alias("ticker"),
             ts.dt.strftime("%Y-%m-%d").alias("trade_date"), ts, *PRICES,
             "volume", pl.col("turnover").alias("amount")))
    # Only attach Qlib's adjusted daily close to a verified 15:00 record.
    # No future daily price is repeated on earlier minutes.
    close = frame.filter(ts.dt.hour()==15).select("timestamp","trade_date","close")
    verified = (close.join(daily,on="trade_date")
                .filter((pl.col("close")-pl.col("adjusted_close")/pl.col("factor")).abs()<0.005)
                .select("timestamp","adjusted_close"))
    frame = frame.join(verified,on="timestamp",how="left",maintain_order="left")
    days = frame.group_by("trade_date").len()
    stats = dict(rows=frame.height, rejected=df.height-frame.height, days=days.height,
                 full=days.filter(pl.col("len")==241).height, verified=verified.height,
                 first=frame["trade_date"].min(),last=frame["trade_date"].max(),sha256=digest(path))
    return frame, stats


def prepare(version):
    date, codes = snapshot(SNAPSHOT,500)
    daily = storage.catalog(version)
    if daily["snapshot"] != date or daily["market"] != "qlib" or daily["index"] != "000905":
        raise ValueError("请选择与 000905.xls 同一快照的 Qlib 中证500日线")
    prices = (pl.scan_parquet([storage.path_for(p["parquet"]) for p in daily["assets"]["stock"]])
              .select("instrument_id","trade_date",pl.col("close").alias("adjusted_close"),"factor")
              .collect().partition_by("instrument_id",as_dict=True))
    stats, parts, batch = {}, [], []
    for i,code in enumerate(sorted(codes),1):
        frame, stats[code] = minute_frame(ROOT / f"{code}.parquet", code, prices[code,])
        if not stats[code]["verified"]:
            raise ValueError(f"{code} 收盘价无法与日线对应")
        batch.append(frame)
        if len(batch)==8 or i==len(codes):
            df = pl.concat(batch)
            ref = storage.save_frame(df, "market/minute")
            parts.append(dict(ref, symbols=len(batch), first=df["trade_date"].min(), last=df["trade_date"].max()))
            batch.clear()
            print(i,code,flush=True)
    days = storage.trading_days(parts)
    calendar = [d for d in daily["calendar"] if START.date().isoformat() <= d < STOP.date().isoformat()]
    if days != calendar:
        raise ValueError("分钟行情与日线交易日历不同，请检查缺失交易日")
    manifest = dict(market="cn_1min",index="000905",membership="fixed",snapshot=date,frequency="1min",
                    source=REPO,daily=version,timezone="Asia/Shanghai",audit=stats,
                    files={SNAPSHOT.name:digest(SNAPSHOT)},calendar=days,assets={"stock":parts},
                    fields={k:str(v) for k,v in df.schema.items()})
    key = storage.publish_manifest(manifest)
    Path("data/minute/manifest.txt").write_text(key+'\n')
    print(key,days[0],days[-1],len(days),len(parts),
          {k:sum(x[k] for x in stats.values()) for k in ("rows","rejected","days","full","verified")})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("version",help="Qlib 日线清单 parquet:...")
    prepare(parser.parse_args().version)
