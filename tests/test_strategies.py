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
        n = 270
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
        self.assertEqual(sum(stage["method"]=="single" for stage in stages.values()),158)
        self.assertEqual(len(stages),188)
        values = {"bars": a}
        for name, stage in stages.items():
            args = {k:values[v] for k,v in stage["inputs"].items()}
            values[name] = getattr(self.impl, stage["method"])(**args, params=params)
            if stage["method"] == "aggregate":
                break
        from polars.testing import assert_frame_equal
        assert_frame_equal(values[name], expected)
        self.assertEqual(expected.height, n-241)
        self.assertEqual(expected.width, 7)
        self.assertTrue(expected.select(pl.all().exclude("instrument_id","trade_date").is_finite().all()).row(0)
                        == (True,)*5)
        # Changing the current close cannot change today's lagged score.
        a[-1, "close"] = 10000.
        actual = self.impl.compute(pl.concat([bars("B", 2.), a]), self.params)
        self.assertTrue(actual.filter(pl.col("instrument_id")=="A").equals(expected))
        self.assertTrue(self.impl.compute(a.filter(pl.col("trade_date")!="150"), self.params).is_empty())

    def test_daily_and_minute_158_same_bars(self):
        # 把同一组 241 根线分别解释为日线和分钟线，独立核对全部因子。
        from datetime import datetime, timedelta
        import numpy as np
        from examples.subtasks.alpha_rotation import WINDOWS, features, candle_features
        from examples.subtasks.minute_alpha_rotation import STRATEGY, window

        rng = np.random.default_rng(42)
        price = 10 + rng.normal(0, .02, 241).cumsum()
        volume = rng.integers(0, 3000, 241)
        volume[18:22] = 0
        bars = pl.DataFrame(dict(
            instrument_id=["A"]*241, trade_date=[str(i) for i in range(100,341)],
            _previous_session=[str(i) for i in range(99,340)], open=price-.01,
            close=price, high=price+.02, low=price-.03, volume=volume,
            amount=price*volume, ambiguous=[False]*241))
        daily = self.impl.inputs(bars, self.params)
        start = datetime(2025, 1, 2, 9, 30)
        minutes = bars.with_columns(
            trade_date=pl.lit("2025-01-02"), adjusted_close=pl.col("close"),
            timestamp=pl.Series([start+timedelta(minutes=i if i<=120 else i+90) for i in range(241)]))
        def check(exprs, reference):
            got = daily.select([x.alias(str(i)) for i,x in enumerate(exprs)]).row(-1)
            np.testing.assert_allclose(got, reference, rtol=1e-7, atol=1e-9)
        check(candle_features(), STRATEGY.candle(minutes, {}).row(0)[5:])
        for n in WINDOWS:
            check([x for family in features(n).values() for x in family], window(minutes,n).row(0)[2:])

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
        self.assertEqual(count + len(candle_features()), 158)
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


class MinuteStrategyTests(TestCase):
    def test_frequency_and_session_alignment(self):
        source = (EXAMPLES.parent / "subtasks/minute_rotation.py").read_text()
        impl = strategy(source)
        blocks = {"stock-1":{"market":"cn_1min"}}
        days = ["2025-01-02","2025-01-03","2025-01-06","2025-01-07"]
        with patch.object(planner, "catalog", return_value={"fields":impl.market_fields}):
            planner.build([dict(source=source)],blocks,days,"minute")
            old = (EXAMPLES.parent / "subtasks/qlib_topk.py").read_text()
            with self.assertRaisesRegex(ValueError, "timestamp"):
                planner.build([dict(source=old)],blocks,days,"minute")
        with patch.object(planner, "catalog", return_value={"fields":["close"]}):
            with self.assertRaisesRegex(ValueError, "timestamp"):
                planner.build([dict(source=source)],["stock-1"],days,"day")
        daily = pl.DataFrame(dict(instrument_id=["X"]*3, trade_date=[days[0],days[1],days[3]],
                                  prev=[None,days[0],days[2]],price=[10.,11.,12.],
                                  bars=[241]*3, momentum=[1.,2.,3.],risk=[1.]*3,
                                  tail=[1.]*3,premium=[1.]*3))
        signals = impl.lag(daily,{})
        self.assertEqual(signals.select("trade_date","momentum").rows(),[(days[1],1.)])
        returns = impl.prices(daily,{})["realized"].to_list()
        self.assertAlmostEqual(returns[0],.1)
        self.assertEqual(returns[1:],[None,None])

    def test_minute_import_preserves_time_and_checks_close(self):
        from datetime import datetime
        from scripts.prepare_minute import minute_frame
        times = [datetime(2025,1,2,h,m) for h,m in [(9,30),(9,31),(12,0),(15,0)]]
        bars = pl.DataFrame(dict(symbol=["600004"]*4,exchange=["SH"]*4,timestamp=times,
                                 open=[10.]*4,high=[10.]*4,low=[10.]*4,close=[10.]*4,
                                 volume=[100]*4,turnover=[1000.]*4))
        daily = pl.DataFrame(dict(trade_date=["2025-01-02"],adjusted_close=[5.],factor=[.5]))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bars.parquet"
            bars.write_parquet(path)
            frame,audit = minute_frame(path,"SH600004",daily)
            self.assertEqual(audit["rejected"],1)
            self.assertEqual(frame["adjusted_close"].to_list(),[None,None,5.])
            self.assertEqual(frame["timestamp"].to_list(),[times[0],times[1],times[3]])
            pl.concat([bars,bars]).write_parquet(path)
            with self.assertRaisesRegex(ValueError,"重复"):
                minute_frame(path,"SH600004",daily)

    def test_minute_alpha_branches_and_lag(self):
        from datetime import datetime, timedelta
        source = (EXAMPLES.parent / "subtasks/minute_alpha_rotation.py").read_text()
        impl = strategy(source)
        stages = Workflow(impl).build(impl.prepare({}))
        roots = [s for s in stages.values() if "bars" in s["inputs"].values()]
        self.assertEqual([s["method"] for s in roots], ["panel"])
        self.assertTrue(all(s["by"] == "partition" for s in roots))
        frames = []
        for day in (2, 3, 5):
            start = datetime(2025, 1, day, 9, 30)
            times = [start + timedelta(minutes=i if i <= 120 else i+90) for i in range(241)]
            price = [10. + i/100 if day == 2 else 11. for i in range(241)]
            frames.append(pl.DataFrame(dict(
                instrument_id=["A"]*241, trade_date=[str(start.date())]*241,
                _previous_session=[str(start.date()-timedelta(days=1))]*241,
                timestamp=times, open=price, close=price, high=price, low=price,
                adjusted_close=[None]*240+[price[-1]], volume=[1]*241, amount=price)))
        data = pl.concat(frames)
        base = impl.candle(data, {})
        branches = {f"m{n}": getattr(impl, f"m{n}")(data, {}) for n in (5, 15, 30, 60, 240)}
        signals = impl.align(base, {}, **branches)
        params = impl.prepare({})
        panel = impl.panel(data, params)
        expected = impl.match(impl.select(signals, params), impl.prices(base, params), params)
        actual = impl.rank_match(panel, params)
        self.assertTrue(actual.sort("trade_date").equals(expected.sort("trade_date")))
        self.assertEqual(actual.height, 3)
        self.assertEqual(signals.shape, (1, 160))
        self.assertEqual(signals["trade_date"][0], "2025-01-03")
        self.assertAlmostEqual(signals["roc_5"][0], 12.40/12.35-1)
        self.assertAlmostEqual(signals["roc_240"][0], .24)
        self.assertTrue(branches["m5"].select(pl.exclude("instrument_id","trade_date").is_finite().all()).row(0).count(True) == 29)
        with self.assertRaisesRegex(ValueError, "241"):
            impl.candle(data.slice(1), {})
