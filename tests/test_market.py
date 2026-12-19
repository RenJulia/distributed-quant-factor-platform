"""行情导入和分区读取。"""
import hashlib
import json
import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import polars as pl

from factors import clean, forward, liquidity
from factors.portfolio import Portfolio
from quant.common.strategy_loader import strategy
from quant.common.workflow import run_stage
from quant.data import brazil, market, storage
from quant.master import planner, research
from scripts.prepare_qlib import publish, stock_frame


class BrazilTest(TestCase):
    def test_market_units_and_default_columns(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("""
                CREATE TABLE price(id_ticker,date,open,high,low,average,close,buy_offer,business,
                                   sell_offer,amount_stock,volume,factor);
                CREATE TABLE ticker(id_ticker,ticker,id_type);
                INSERT INTO ticker VALUES(1,'AAA',1);
                INSERT INTO price VALUES(1,'2020-01-02',8,12,7,9,11,8,5,9,100,900,2);
            """)
            frame = market.standardize(next(brazil._bovdb(db)).with_columns(ambiguous=False), "bovdb")
        self.assertEqual(frame.select("volume","amount","business","buy_offer").row(0), (100.,900.,5,8.))
        with TemporaryDirectory() as tmp, patch.dict(os.environ, QUANT_DATA_ROOT=tmp):
            ref = dict(storage.save_frame(frame, "test"), market="bovdb")
            bars = market.load_bars(ref)
            self.assertTrue(bars.equals(frame))
            self.assertEqual(bars.select("volume","amount","factor").row(0), (100.,900.,2.))

    def test_calendar_and_partition_routing(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, QUANT_DATA_ROOT=tmp):
            refs = [storage.save_frame(pl.DataFrame({"trade_date": dates, "instrument_id": [key]*len(dates)}),
                                       "test") for key, dates in [("A",["01","03"]),("B",["02","03"])]]
            source = """
class S:

    def prepare(self, params):
        return params

    def workflow(self, data, params):
        return data.apply(self.copy, by="partition").apply(self.reduce, by="date")

    def copy(self, data, params):
        return data

    def reduce(self, data, params):
        return sorted(data["instrument_id"].to_list())
STRATEGY=S()
"""
            version = storage.publish_manifest({"assets": {"stock": refs}})
            with patch.object(storage, "trading_days", side_effect=AssertionError("重复扫描行情")):
                version, parts, days = storage.stock_layout(version)
            self.assertEqual(days, ["01","02","03"])
            defs, nodes, graph = planner.build([dict(source=source)],parts,days,version)
            self.assertEqual(set(defs), {"selections","stages","dates","dataset_version"})
            self.assertEqual(defs["dataset_version"], version)
            self.assertEqual(len(nodes),6)
            outputs = {}
            for name in graph.order:
                n = nodes[name]
                parents = [(nodes[p].kind,outputs[p]) for p in graph.dependencies[name]]
                with patch.object(storage, "catalog", wraps=storage.catalog) as read_catalog:
                    out = run_stage(strategy(source), defs, n.kind, parents, n.instrument_id)
                if parents:
                    read_catalog.assert_not_called()
                else:
                    read_catalog.assert_called_once_with(version)
                if isinstance(out, pl.DataFrame):
                    self.assertEqual(out["_previous_session"][-1],"02")
                    old = dict(defs, calendar=days, partitions=parts, dataset_version="old")
                    self.assertTrue(out.equals(run_stage(strategy(source), old, n.kind, parents, n.instrument_id)))
                    out = storage.save_frame(out,"test")
                outputs[name]=out
            self.assertEqual(outputs["s1/report"],[["A"],["B"],["A","B"]])

    def test_existing_dataset_shares_one_upgraded_manifest(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, QUANT_DATA_ROOT=tmp):
            ref = storage.save_frame(pl.DataFrame({"trade_date":["02","01","02"]}), "test")
            raw = json.dumps({"assets":{"stock":[ref]}}).encode()
            key = hashlib.sha256(raw).hexdigest()
            path = storage.path_for(f"catalog/{key}.json")
            path.parent.mkdir()
            path.write_bytes(raw)
            with (patch.object(research.repo, "market_source", return_value="parquet:"+key),
                  patch.object(research.repo, "create_research_run") as create,
                  patch.object(pl, "scan_parquet", wraps=pl.scan_parquet) as scan):
                example = Path(__file__).resolve().parents[1] / "examples/subtasks/momentum.py"
                for _ in range(2):
                    research.submit("legacy", [{"source": example.read_text()}])
            self.assertEqual(scan.call_count, 1)
            first, second = [call.args[2] for call in create.call_args_list]
            self.assertEqual(first, second)
            self.assertNotIn("calendar", first)
            self.assertNotIn("partitions", first)
            shared = storage.catalog(first["dataset_version"])
            self.assertEqual(shared["calendar"], ["01","02"])
            self.assertEqual(shared["assets"]["stock"], [ref])
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(len(list(path.parent.glob("*.json"))), 2)

    def test_missing_session_and_conflicts_are_not_returns(self):
        data = pl.DataFrame(dict(instrument_id=["A"]*4, ticker=["A"]*4, trade_date=["1","2","3","4"],
                                 _previous_session=[None,"1","2","3"], volume=[1.]*4, amount=[100.]*4, factor=[1]*4,
                                 close=[100,105,110,121], ambiguous=[False,True,False,False]))
        prices = clean(data)
        self.assertEqual(prices["ret"].to_list()[:2], [None,None])
        self.assertAlmostEqual(forward(prices)["realized"][1], .1)
        self.assertIsNone(forward(prices)["realized"][-1])

    def test_rank_then_match_and_charge_turnover_across_dates(self):
        model = Portfolio({"title":"test","fields":{}}, {"mom":1})
        df = pl.DataFrame(dict(instrument_id=["A","B"]*3, trade_date=["1","1","2","2","3","3"],
                               value=[1.,0.,0.,1.,0.,1.]))
        returns = df.with_columns(ticker=pl.col("instrument_id"),
                                  realized=pl.Series([None,.5,.5,.1,None,None]))
        params = dict(top=1, cost_bps=10)
        picks = model.rank(params,mom=df)
        self.assertEqual(picks.sort("trade_date")["instrument_id"].to_list(), ["A","B","B"])
        result = model.backtest(model.match(picks,returns,params),params)
        self.assertAlmostEqual(result["cumulative"], .999*1.099-1)
        self.assertEqual(result["days"],2)


class QlibImportTests(TestCase):
    def test_offset_and_units(self):
        days = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]
        fields = {("SZ000001", "close"): np.array([1, 1, np.nan, 1.1]),
                  ("SZ000001", "amount"): np.array([1, 12, 0, 14])}
        for name in ("open", "high", "low", "factor", "adjclose", "change", "vwap", "volume"):
            fields["SZ000001", name] = np.array([1, 3, 0, 4])
        frame = stock_frame("SZ000001", days, fields)
        self.assertEqual(frame["trade_date"].to_list(), [days[1], days[3]])
        self.assertEqual(frame["amount"].to_list(), [12000, 14000])
        self.assertEqual(frame["factor"].to_list(), [3, 4])
        with TemporaryDirectory() as tmp, patch.dict(os.environ, QUANT_DATA_ROOT=tmp):
            version = publish([frame], {"membership": "fixed"})
            _, blocks, calendar = storage.stock_layout(version)
            self.assertEqual(calendar, [days[1], days[3]])
            ref = blocks["stock-1"]
            self.assertTrue(storage.load_frame(ref).equals(frame))
            self.assertEqual(frame["volume"].to_list(), [300, 400])
            self.assertEqual(frame["qlib_volume"].to_list(), [3, 4])
            self.assertEqual({x["name"] for x in market.dictionary(version)}, set(frame.columns))
            bars = market.load_bars(ref)
            self.assertEqual(bars["factor"].to_list(), [3, 4])
            prices = clean(bars.with_columns(pl.col("trade_date").shift(1).alias("_previous_session")))
            self.assertEqual(prices["volume"].to_list(), [300, 400])
            self.assertEqual(prices["amount"].to_list(), [12000, 14000])
            self.assertAlmostEqual(prices["ret"][1], 0.1)
            self.assertAlmostEqual(liquidity(prices, 2)["value"][0], np.log(13000))
            source = """
class S:
    market_fields = ["open", "volume", "amount"]
    def prepare(self, params): return params
    def workflow(self, data, params): return data.apply(self.read, by="partition")
    def read(self, data, params): return data
STRATEGY = S()
"""
            plan, _, _ = planner.build([dict(source=source)], blocks, calendar, version)
            result = run_stage(strategy(source), plan, "g1", [], "stock-1")
            self.assertEqual(result["volume"].to_list(), [300, 400])
            self.assertNotIn("factor", result.columns)
            with self.assertRaisesRegex(ValueError, "business"):
                planner.build([dict(source=source.replace("open", "business"))], blocks, calendar, version)

    def test_misaligned_turnover(self):
        fields = {("A", k): np.array([0, 1]) for k in ("open", "high", "low", "close", "volume")}
        fields["A", "amount"] = np.array([1, 12])
        with self.assertRaises(ValueError):
            stock_frame("A", ["2024-01-02", "2024-01-03"], fields)
