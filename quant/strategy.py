"""Pure calculations. All descriptors use one immutable, point-in-time snapshot."""
import math
from statistics import median, pstdev

# name -> (eligible sector or None, require positive dividend, weights)
STRATEGIES = {
    "科技成长": ("科技", False, {"trend": .60, "growth": .40}),
    "红利稳健": (None, True, {"dividend": .70, "risk": -.30}),
    "价值精选": (None, False, {"book_to_price": .65, "growth": .35}),
    "低波动": (None, False, {"risk": -.80, "dividend": .20}),
}


def exposure(stock):
    logs = [math.log(p) for p in stock["close"]]
    # Theil–Sen median of all pairwise daily slopes, robust to isolated jumps.
    slopes = [(price - logs[j]) / (i-j)
              for i, price in enumerate(logs) for j in range(i)]
    return dict(symbol=stock["symbol"], sector=stock["sector"],
                trend=median(slopes), risk=pstdev(b-a for a, b in zip(logs, logs[1:])),
                **{key: stock[key] for key in ("dividend", "growth", "book_to_price")})


def descriptors(rows):
    parts = {}
    for key in ("trend", "risk", "dividend", "growth", "book_to_price"):
        mean = math.fsum(r[key] for r in rows) / len(rows)
        squared_deviations = math.fsum((r[key] - mean) ** 2 for r in rows)
        parts[key] = [len(rows), mean, squared_deviations]
    return parts


def normalize(parts):
    stats = {}
    for key in parts[0]:
        groups = [part[key] for part in parts]
        n = sum(count for count, _, _ in groups)
        mean = math.fsum(count * avg for count, avg, _ in groups) / n
        variance = math.fsum(m2 + count * (avg - mean) ** 2 for count, avg, m2 in groups) / n
        stats[key] = [mean, math.sqrt(variance)]
    return stats


def best(rows, k):
    return sorted(rows, key=lambda r: (-r["score"], r["symbol"]))[:k]


def score(rows, stats, k):
    result = {}
    for name, (sector, positive_dividend, weights) in STRATEGIES.items():
        candidates = []
        for r in rows:
            if (sector and r["sector"] != sector) or (positive_dividend and r["dividend"] <= 0):
                continue
            value = 0.
            for key, weight in weights.items():
                mean, sd = stats[key]
                if sd > 1e-12:
                    value += weight * max(-3., min(3., (r[key]-mean)/sd))
            candidates.append(dict(symbol=r["symbol"], sector=r["sector"], score=value))
        result[name] = best(candidates, k)
    return result
