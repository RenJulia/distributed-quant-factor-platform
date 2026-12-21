"""独立策略、带子任务的策略与研究员接口。"""
import json
import os
from html import unescape
from inspect import signature
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from unittest import TestCase
from unittest.mock import patch

import polars as pl

from factors import OPERATORS
from factors.catalog import strategy_functions
from quant import api
from quant.common.strategy_loader import strategy
from quant.common.workflow import Workflow, run_stage
from quant.data import storage
from quant.master import planner
from quant.web.presentation import index_page, run_view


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


ROOT = Path(__file__).resolve().parents[1]


class StrategyExamples(TestCase):
    def test_downloaded_template_runs_two_branches(self):
        html = (ROOT / "quant/web/index.html").read_text()
        source = html.split('<script id="custom-sample" type="text/plain">')[1].split('</script>')[0]
        impl = strategy(source)
        with self.assertRaises(ValueError):
            impl.prepare({"window": 1})
        with TemporaryDirectory() as tmp, patch.dict(os.environ, QUANT_DATA_ROOT=tmp):
            parts = []
            for symbol in ["A", "B"]:
                frame = pl.DataFrame(dict(instrument_id=[symbol]*4, ticker=[symbol]*4,
                    trade_date=["01","02","03","04"], close=[100.,110.,120.,130.],
                    factor=[1]*4, volume=[2.]*4, amount=[200.]*4, ambiguous=[False]*4))
                parts.append(storage.save_frame(frame, "input"))
            version = storage.publish_manifest({"assets": {"stock": parts}})
            _, blocks, days = storage.stock_layout(version)
            plan, nodes, graph = planner.build([dict(source=source, params={"window":2})],
                                               blocks, days, version)
            outputs = {}
            for name in graph.order:
                task = nodes[name]
                parents = [(nodes[p].kind, outputs[p]) for p in graph.dependencies[name]]
                result = run_stage(impl, plan, task.kind, parents, task.instrument_id)
                outputs[name] = storage.save_frame(result, "tmp") if isinstance(result, pl.DataFrame) else result
            self.assertEqual(outputs["s1/report"], {"有效记录数": 4})

    def test_rotation_limit_and_shared_inputs(self):
        source = (ROOT / "examples/subtasks/qlib_topk.py").read_text()
        impl = strategy(source)
        with self.assertRaises(ValueError):
            impl.prepare({"drop": 3, "top": 2})
        frame = pl.DataFrame(dict(trade_date=["01"]*4+["02"]*4,
                                  instrument_id=list("ABCDCDAB"), score=[4,3,2,1]*2))
        for drop, expected in [(0,"AB"), (1,"AC"), (2,"CD")]:
            picks = impl.rotate(frame, impl.prepare({"top":2, "drop":drop}))
            self.assertEqual(set(picks["instrument_id"][-2:]), set(expected))
        items = [dict(source=source, params={"drop":d}) for d in (2,10)]
        plan, _, graph = planner.build(items, ["A","B"], ["01","02"], "demo")
        self.assertEqual(len(graph.terminals), 2)
        for stage in plan["stages"].values():
            if "public" in stage:
                self.assertEqual(stage["uses"], [0,1])
            else:
                self.assertEqual(len(stage["uses"]), 1)


class AlphaRotationTests(TestCase):
    def setUp(self):
        self.impl = strategy((ROOT / "examples/subtasks/alpha_rotation.py").read_text())
        self.params = self.impl.prepare({})

    def test_window_lag_and_partition_independence(self):
        n = 90
        def bars(code, scale):
            prices = [scale * (100+i+i%3) for i in range(n)]
            return pl.DataFrame(dict(instrument_id=[code]*n, trade_date=list(map(str,range(100,100+n))),
                _previous_session=list(map(str,range(99,99+n))), close=prices, open=prices,
                high=prices, low=prices, volume=[1000+i%7 for i in range(n)],
                amount=[p*1000 for p in prices], ambiguous=[False]*n))
        a = bars("A", 1.)
        expected = self.impl.compute(a, self.params)
        # Run every declared feature branch on the same preprocessed partition.
        params = self.impl.prepare({"expanded":1})
        stages = Workflow(self.impl).build(params)
        self.assertEqual(sum(stage["method"]=="single" for stage in stages.values()),106)
        self.assertEqual(len(stages),136)
        values = {"bars": a}
        for name, stage in stages.items():
            args = {k:values[v] for k,v in stage["inputs"].items()}
            values[name] = getattr(self.impl, stage["method"])(**args, params=params)
            if stage["method"] == "aggregate":
                break
        from polars.testing import assert_frame_equal
        assert_frame_equal(values[name], expected)
        self.assertEqual(expected.height, n-61)
        self.assertEqual(expected.width, 7)
        self.assertTrue(expected.select(pl.all().exclude("instrument_id","trade_date").is_finite().all()).row(0)
                        == (True,)*5)
        # Changing the current close cannot change today's lagged score.
        a[-1, "close"] = 10000.
        actual = self.impl.compute(pl.concat([bars("B", 2.), a]), self.params)
        self.assertTrue(actual.filter(pl.col("instrument_id")=="A").equals(expected))
        self.assertTrue(self.impl.compute(a.filter(pl.col("trade_date")!="150"), self.params).is_empty())

    def test_near_ties_are_resolved_by_stock_id(self):
        data = pl.DataFrame(dict(trade_date=["01"]*2, instrument_id=["B","A"],
                                 **{key:[.1+1e-16, .1] for key in self.impl.weights}))
        scores = self.impl.score(data, self.params)
        self.assertEqual(scores["score"].to_list(), [.75, .75])
        picks = self.impl.rotate(scores, self.impl.prepare({"top":1, "drop":1}))
        self.assertEqual(picks["instrument_id"].to_list(), ["A"])

    def test_exposure_and_trading_limit(self):
        from examples.subtasks.alpha_rotation import WINDOWS, features, candle_features, WEIGHTS
        count = sum(len(xs) for n in WINDOWS for xs in features(n).values())
        self.assertEqual(count + len(candle_features()), 106)
        self.assertAlmostEqual(sum(WEIGHTS.values()), 1.)
        data = pl.DataFrame(dict(trade_date=["01"]*4+["02"]*4,
                                 instrument_id=list("ABCDCDAB"), score=[4,3,2,1]*2))
        picks = self.impl.rotate(data, self.impl.prepare({"top":2,"drop":1}))
        self.assertEqual(set(picks["instrument_id"][-2:]), {"A","C"})
        with self.assertRaises(ValueError):
            self.impl.prepare({"top":2, "drop":3})


class RegimeRotationTests(TestCase):
    def test_factor_branches_share_topk_work(self):
        items = [dict(source=(ROOT / f"examples/subtasks/{name}.py").read_text())
                 for name in ("regime_rotation", "qlib_topk")]
        args = ([f"stock-{i}" for i in range(16)], [str(i) for i in range(16)], "sample")
        plan, nodes, graph = planner.build(items[:1], *args)
        self.assertEqual((len(plan["stages"]),len(nodes),len(graph.edges)), (46,477,2475))
        plan, nodes, _ = planner.build(items, *args)
        self.assertEqual(sum(len(s["uses"]) == 2 for s in plan["stages"].values()), 10)
        self.assertEqual(len(nodes), 477+140-128)

    def test_signal_executes_next_session_and_changes_style(self):
        impl = strategy((ROOT / "examples/subtasks/regime_rotation.py").read_text())
        params = impl.prepare({"lookback":2, "top":1})
        state = impl.regime(pl.DataFrame(dict(trade_date=["01","02","05","06"],
                                             m=[.1,.1,-.2,.3])), params)
        attack = pl.DataFrame(dict(instrument_id=["A","B"]*2, trade_date=["02","02","05","05"],
                                   score=[1.,0.,1.,0.]))
        defense = attack.with_columns(score=-pl.col("score"))
        picks = impl.select(attack, defense, state, params)
        self.assertEqual(picks.sort("trade_date").rows(), [("A","05"),("B","06")])


class StrategyGuideTests(TestCase):
    def test_api_preserves_registered_functions(self):
        for name, (fn, _, _) in OPERATORS.items():
            self.assertIn(name, api.__all__)
            self.assertIs(getattr(api, name), fn)

    def test_complete_guide_samples(self):
        html = index_page().decode()
        for name in ("field-example", "custom-sample", "strategy-sample", "signal-sample"):
            with self.subTest(name=name):
                code = html.split(f'id="{name}"', 1)[1].split(">", 1)[1].split("</", 1)[0]
                if name == "custom-sample":
                    template = Path(__file__).resolve().parents[1] / "docs/标准策略模板.py"
                    self.assertEqual(code.strip(), template.read_text().strip())
                impl = strategy(unescape(code) if name.endswith("example") or name == "signal-sample" else code)
                self.assertIn("report", Workflow(impl).build(impl.prepare({})))

    def test_page_follows_registry_and_only_exports_public_fields(self):
        def demo(data):
            return data

        with patch.dict(OPERATORS, demo=(demo, "date", 99)):
            html = index_page().decode()
            entries = json.loads(html.split('id="functions-data">')[1].split('</script>')[0])
            self.assertEqual({item["name"] for item in entries}, set(OPERATORS))
            for item in entries:
                fn, scope, _ = OPERATORS[item["name"]]
                self.assertEqual(item["params"], list(signature(fn).parameters))
                self.assertEqual(item["scope"], scope)
                self.assertNotIn("version", item)

    def test_all_documented_examples_build(self):
        for item in strategy_functions():
            with self.subTest(name=item["name"]):
                self.assertTrue(item["inputs"] and item["output"])
                self.assertTrue(item["imports"].startswith("from quant.api import "))
                steps = item["example"]
                result = steps.splitlines()[-1].split(" = ")[0]
                source = (item["imports"] + "\nclass Example:\n"
                          "    def prepare(self, params): return params\n"
                          "    def workflow(self, data, params):\n"
                          + indent(steps, "        ") + f"\n        return {result}\n"
                          "STRATEGY = Example()\n")
                stages = Workflow(strategy(source)).build({})
                output = stages["report"]["inputs"]["data"]
                self.assertEqual(stages[output]["public"], item["name"])

    def test_browser_view_omits_internal_diagnostics(self):
        detail = dict(strategies=["动量"], edges=[], tasks=[dict(
            name="s1/report", state="failed", worker="host", error_text="internal",
            instrument_id="stock-1", attempts=3)], results={"s1/report": {"parquet": "private"}})
        view = run_view(detail)
        self.assertEqual(view["tasks"], [dict(name="s1/report", state="failed")])
        self.assertNotIn("private", str(view))
        self.assertEqual(detail["tasks"][0]["worker"], "host")
