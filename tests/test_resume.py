from unittest import TestCase
from unittest.mock import patch

from quant.master import planner, research
from scripts.verify_failure import selections


class RecoveryTests(TestCase):
    def setUp(self):
        self.layout = (["stock-1", "stock-2"], [str(i) for i in range(16)], "sample")
        self.plan, self.nodes, self.graph = planner.build(selections(True), *self.layout)
        self.done = {name: (spec.kind, spec.instrument_id, 42) for name,spec in self.nodes.items()}

    def test_only_failed_shard_and_its_descendants_run_again(self):
        root = next(iter(self.graph.order))
        self.done.pop(root)
        kept = planner.reusable(self.plan, self.done, self.plan, self.nodes, self.graph)
        self.assertNotIn(root, kept)
        self.assertIn("s1/g1-2", kept)
        self.assertNotIn("s1/report", kept)
        self.assertIn("s2/report", kept)

    def test_source_and_shared_window_changes_invalidate_descendants(self):
        # A stored plan contains only source and params for each selection.
        self.plan["selections"] = [{k:s[k] for k in ("source","params")} for s in self.plan["selections"]]
        with (patch.object(research.repo, "recovery_inputs", return_value=("dataset",self.plan,self.done)),
              patch("quant.data.storage.stock_layout", return_value=("sample",*self.layout[:2])),
              patch.object(research.repo,"create_research_run") as save):
            changes = {str(i):selections(False)[i]["source"] for i in (0,4,6)}
            research.resume("original",changes)
            kept = save.call_args.kwargs["reused"]
            self.assertIn("s2/report",kept)
            for n in (1,5,7):
                self.assertNotIn(f"s{n}/report",kept)
            self.assertFalse(any(self.plan["stages"][self.nodes[n].kind]["method"]=="beta" for n in kept))
            self.assertNotEqual(save.call_args.args[0],"original")

    def test_missing_file_invalidates_downstream(self):
        root = self.graph.order[0]
        kind,part,_ = self.done[root]
        self.done[root] = (kind,part,{"parquet":"missing/does-not-exist.parquet"})
        kept = planner.reusable(self.plan,self.done,self.plan,self.nodes,self.graph)
        self.assertNotIn("s1/report",kept)
        self.assertNotIn(root,kept)
