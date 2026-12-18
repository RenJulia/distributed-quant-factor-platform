import os
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import polars as pl

from factors import clean, liquidity

from quant.data import storage, market
from quant.master import planner
from quant.common.strategy_loader import strategy
from quant.common.workflow import run_stage
from scripts.prepare_qlib import publish, stock_frame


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
