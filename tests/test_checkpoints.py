import unittest
from quant.checkpoints import resume
from quant.data import demo
from quant.strategy import STRATEGIES, best, descriptors, exposure, normalize, score


class CheckpointTests(unittest.TestCase):
    def test_resume_all_stages(self):
        stocks = list(demo(17,12,42))
        rows = [exposure(stock) for stock in stocks]
        summary = descriptors(rows)
        stats = normalize([summary])
        scores = score(rows, stats, 3)
        merged = {name: best(scores[name], 3) for name in STRATEGIES}
        stages = (
            ("factor", [stocks], (rows, summary)),
            ("stats", [summary], (stats, None)),
            ("score", [rows, stats], (scores, None)),
            ("merge", [scores], (merged, None)),
        )
        for kind, inputs, expected in stages:
            with self.subTest(kind=kind):
                saved = []
                def interrupt(index, part):
                    if index == 1:
                        raise InterruptedError()
                    saved.append(part)
                with self.assertRaises(InterruptedError):
                    resume(kind,inputs,3,[],interrupt,2)
                actual = resume(kind,inputs,3,saved,lambda *_: None,3)
                self.assertEqual(actual,expected)
