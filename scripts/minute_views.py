"""Refresh only the CSI 500 minute views in the local DBeaver DuckDB file.
Requires the optional duckdb Python package. Close the DBeaver connection first.
"""
import argparse
import json
from pathlib import Path

import duckdb

from quant.data import storage


def files_sql(parts):
    paths = [storage.path_for(p["parquet"]) for p in parts]
    return ", ".join("'" + str(path).replace("'", "''") + "'" for path in paths)


def strategy_views(db, run, version):
    from quant.data.repository import transaction
    with transaction() as cursor:
        cursor.execute("""
            SELECT s.method, t.result, t.state
            FROM tasks t JOIN research_stages s ON s.run_id=t.run_id AND s.stage_id=t.kind
            JOIN runs r ON r.id=t.run_id
            JOIN research_selections a ON a.run_id=r.id AND a.selection_no=s.owner
            WHERE r.id=%s AND r.dataset_version=%s AND a.title=%s
              AND s.method IN ('align','select','panel','rank_match')
        """, (run, version, "分钟 Alpha158 · 多周期轮动"))
        rows = list(cursor)
    if not rows or any(r["state"] != "done" for r in rows):
        raise ValueError("需要当前分钟行情上已完成的 Alpha158 批次")
    views = [("align", "分钟Alpha158_因子", "*", ""), ("select", "分钟Alpha158_选股", "*", "")]
    if any(r["method"] == "panel" for r in rows):
        views = [
            ("panel", "分钟Alpha158_因子", "* EXCLUDE (eligible, ticker, realized)", "WHERE eligible"),
            ("rank_match", "分钟Alpha158_选股", "* EXCLUDE (ticker, realized)", "WHERE instrument_id IS NOT NULL"),
        ]
    for method, name, columns, condition in views:
        refs = [json.loads(r["result"]) for r in rows if r["method"] == method]
        db.execute(f"""CREATE OR REPLACE VIEW "{name}" AS
                       SELECT {columns} REPLACE (CAST(trade_date AS DATE) AS trade_date)
                       FROM read_parquet([{files_sql(refs)}]) {condition}""")
        result = db.execute(f'SELECT count(*), count(DISTINCT (instrument_id, trade_date)) FROM "{name}"').fetchone()
        if result[0] != result[1] or not result[0]:
            raise ValueError("请使用单策略批次")
        print(name, result[0])


def refresh(run):
    version = Path("data/minute/manifest.txt").read_text().strip()
    manifest = storage.catalog(version)
    if manifest["market"] != "cn_1min" or manifest["index"] != "000905":
        raise ValueError("需要中证500分钟清单")
    parts = manifest["assets"]["stock"]
    files = files_sql(parts)
    with duckdb.connect("data/行情浏览.duckdb") as db:
        db.execute("BEGIN")
        db.execute(f"""
            CREATE OR REPLACE VIEW "中证500_1分钟" AS
            SELECT instrument_id, ticker, CAST(trade_date AS DATE) AS trade_date, "timestamp",
                   open, high, low, close, volume, amount, adjusted_close
            FROM read_parquet([{files}])
        """)
        db.execute(f"""
            CREATE OR REPLACE VIEW "中证500_分钟覆盖" AS
            SELECT instrument_id, min(trade_date) AS first_day, max(trade_date) AS last_day,
                   count(DISTINCT trade_date) AS trading_days, count(*) AS minute_rows,
                   count(adjusted_close) AS verified_closes,
                   {len(manifest["calendar"])} - count(DISTINCT trade_date) AS missing_days
            FROM "中证500_1分钟" GROUP BY instrument_id
        """)
        actual = db.execute('SELECT count(*), sum(minute_rows), countif(missing_days=0) FROM "中证500_分钟覆盖"').fetchone()
        if actual[:2] != (len(manifest["audit"]), sum(p["rows"] for p in parts)):
            raise ValueError(actual)
        if run:
            strategy_views(db, run, version)
        db.execute("COMMIT")
        print(actual, db.execute("SHOW TABLES").fetchall())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", help="已完成的分钟 Alpha158 单策略批次")
    refresh(parser.parse_args().run)
