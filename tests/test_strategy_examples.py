from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import os

import polars as pl

from quant.common.strategy_loader import strategy
from quant.common.workflow import run_stage
from quant.data import storage
from quant.master import planner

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
