from pathlib import Path
from unittest import TestCase

import polars as pl

from quant.common.strategy_loader import strategy
from quant.master import planner


EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "independent"


class IndependentStrategies(TestCase):
    def test_disjoint_plans(self):
        items = [dict(source=p.read_text()) for p in sorted(EXAMPLES.glob("*.py"))]
        self.assertEqual(len(items), 3)
        plan, tasks, graph = planner.build(items, ["A", "B"], ["2026-01-05"], "test")
        self.assertEqual(len(graph.terminals), 3)
        self.assertEqual(len(tasks), 12)
        for parent, child in graph.edges:
            self.assertEqual(tasks[parent].selection_no, tasks[child].selection_no)
        for i in range(len(items)):
            stages = [s for s in plan["stages"].values() if s["owner"] == i]
            self.assertEqual([s["uses"] for s in stages], [[i], [i], [i]])
            self.assertEqual([(s["method"], s["by"]) for s in stages],
                             [("history", "partition"), ("run", "all"), (None, "all")])

    def test_signals_and_full_run(self):
        data = pl.DataFrame(dict(instrument_id=["A"]*5, ticker=["A"]*5,
                                 trade_date=["01","02","03","04","05"],
                                 ret=[.1, -.2, .3, .4, .5], volume=[1.]*5, amount=[10., 20., 45., 30., 20.]))
        for name, expected in [("up_days", .5), ("downside", -(.04 / 2)**.5), ("activity", 3.)]:
            with self.subTest(name=name):
                impl = strategy((EXAMPLES / (name + ".py")).read_text())
                params = impl.prepare({"window": 2})
                self.assertAlmostEqual(data.select(impl.signal(params)).item(2, 0), expected)
                self.assertEqual(impl.run(data, params)["holdings"], ["A"])
