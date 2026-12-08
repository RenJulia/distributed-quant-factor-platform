import unittest
from quant.data import demo, validated
from quant.dag import plan
from quant.strategy import STRATEGIES, best, descriptors, exposure, normalize, score


class StrategyTests(unittest.TestCase):
    def test_known_factors(self):
        stock = dict(symbol="X",sector="科技",close=[1,2,4],dividend=.1,growth=.2,book_to_price=.5)
        import math
        x = exposure(stock)
        self.assertAlmostEqual(x["trend"],math.log(2))
        self.assertAlmostEqual(x["risk"],0)
        ranked = score([x],normalize([descriptors([x])]),1)
        self.assertTrue(all(rows[0]["score"]==0 for rows in ranked.values()))

    def test_split_matches_whole_universe(self):
        inputs = list(demo(23,12,41))
        all_rows = list(map(exposure,inputs))
        expected = score(all_rows,normalize([descriptors(all_rows)]),5)
        chunks = [all_rows[i:i+4] for i in range(0, len(all_rows), 4)]
        stats = normalize([descriptors(rows) for rows in chunks])
        candidates = [score(rows, stats, 5) for rows in chunks]
        result = {name: best([r for part in candidates for r in part[name]], 5)
                  for name in STRATEGIES}
        for name in expected:
            self.assertEqual([r["symbol"] for r in result[name]], [r["symbol"] for r in expected[name]])
            for a,b in zip(result[name],expected[name]):
                self.assertAlmostEqual(a["score"],b["score"])
        self.assertTrue(all(r["sector"]=="科技" for r in result["科技成长"]))

    def test_tie_break(self):
        self.assertEqual(best([dict(symbol=s,score=1) for s in "CBA"],1)[0]["symbol"],"A")

    def test_dag(self):
        seen=set()
        for name,_,_,_,deps in plan(7):
            self.assertTrue(set(deps)<=seen)
            seen.add(name)
        self.assertEqual(len(seen),16)

    def test_future_rejected(self):
        with self.assertRaises(ValueError):
            validated(next(demo(1,4,3)), "2025-06-29")
