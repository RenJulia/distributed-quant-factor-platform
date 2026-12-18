from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from quant.master import planner, research
from quant.common.strategy_loader import strategy

ROOT = Path(__file__).resolve().parents[1] / "examples" / "subtasks"


def selection(name, **params):
    return dict(source=(ROOT / (name+".py")).read_text(), params=params)


def plan(*items):
    return planner.build(items, [f"stock-{i+1}" for i in range(18)], [str(i) for i in range(16)], "sample")


class SharingTests(TestCase):
    def test_preview_matches_submission_without_creating_run(self):
        items = [selection("momentum"), selection("low_risk")]
        layout = ("sample", ["stock-1", "stock-2"], ["2020-01-01", "2020-01-02"])
        with (patch.object(research.repo, "market_source", return_value="parquet:test"),
              patch("quant.data.storage.stock_layout", return_value=layout),
              patch.object(research.repo, "create_research_run") as save):
            preview = research.preview("test", items)
            save.assert_not_called()
            research.submit("test", items)
            _, _, definitions, _, order, edges = save.call_args.args
        self.assertEqual(preview["strategies"], [s["title"] for s in definitions["selections"]])
        self.assertEqual([t["name"] for t in preview["tasks"]], list(order))
        self.assertEqual(preview["edges"], [dict(parent=a, child=b) for a, b in edges])
        self.assertTrue(any(len(t["uses"]) > 1 for t in preview["tasks"]))

    def test_batch_fanout(self):
        items = [selection(k) for k in ("momentum","low_risk","reversal","multi_factor")]
        batch, nodes, graph = plan(*items)
        self.assertEqual(len(nodes),257)
        self.assertEqual(set(graph.terminals), {f"s{i}/report" for i in range(1,5)})
        stages = batch["stages"]
        self.assertEqual(sum(len(stages[n.kind]["uses"]) for n in nodes.values()),
                         sum(len(plan(i)[1]) for i in items))
        vol, = [s for s in stages.values() if s.get("public") == "volatility"]
        self.assertEqual(vol["uses"], [0,1,2,3])
        self.assertEqual(len([s for s in stages.values() if s.get("public")=="standardize"]),5)

    def test_different_windows_split_only_their_descendants(self):
        first = selection("momentum")
        same, _, _ = plan(first, selection("momentum",top=10))
        changed, _, _ = plan(first, selection("momentum",mom=120))
        self.assertEqual(len(changed["stages"]),len(same["stages"])+2)
        for batch in (same,changed):
            ranks = [s for s in batch["stages"].values() if s["method"]=="rank"]
            self.assertEqual([s["uses"] for s in ranks],[[0],[1]])
            self.assertEqual(ranks[0]["inputs"]["mom"] == ranks[1]["inputs"]["mom"], batch is same)

    def test_param_validation_and_no_compute_fallback(self):
        for fields in (dict(top=0),dict(vol=True),dict(other=1)):
            with self.assertRaises(ValueError):
                plan(selection("momentum",**fields))
        with self.assertRaises(ValueError):
            strategy("class Legacy:\n    prepare = compute = lambda *a: {}\nSTRATEGY=Legacy()")
