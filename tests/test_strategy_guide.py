import json
from html import unescape
from pathlib import Path
from inspect import signature
from textwrap import indent
from unittest import TestCase
from unittest.mock import patch

from factors import OPERATORS
from factors.catalog import strategy_functions
from quant import api
from quant.common.strategy_loader import strategy
from quant.common.workflow import Workflow
from quant.web.presentation import index_page, run_view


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
