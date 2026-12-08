import json
import math
import random
from datetime import date, timedelta

# fake data
def demo(count, days, seed):
    rng = random.Random(seed)
    end = date(2025, 6, 30)
    dates = []
    day = end
    while len(dates) < days:
        if day.weekday() < 5:
            dates.append(day.isoformat())
        day -= timedelta(days=1)
    dates.reverse()
    for i in range(count):
        price = rng.uniform(8, 100)
        drift, sigma = rng.uniform(-.001, .002), rng.uniform(.006, .04)
        closes = []
        for _ in dates:
            price *= math.exp(rng.gauss(drift, sigma))
            closes.append(round(price, 5))
        yield dict(symbol=f"SIM{i:06}", sector=["科技","工业","金融","消费"][i%4],
                   dates=dates, close=closes, dividend=rng.choice([0., rng.uniform(.01,.08)]),
                   book_to_price=rng.uniform(.1,2), growth=rng.uniform(-.3,.6))


def records(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def validated(row, asof):
    dates, prices = row["dates"], row["close"]
    if not (3 <= len(dates) == len(prices) <= 252):
        raise ValueError("每只股票需 3 至 252 个收盘价")
    days = [date.fromisoformat(d) for d in dates]
    if sorted(set(days)) != days or days[-1] != date.fromisoformat(asof):
        raise ValueError("行情日期须严格递增并截至快照日")
    for field in ("symbol", "sector"):
        if not isinstance(row[field], str) or not 1 <= len(row[field].strip()) <= 64:
            raise ValueError(field)
    for x in [*prices, row["dividend"], row["growth"], row["book_to_price"]]:
        if type(x) not in (float, int) or not math.isfinite(x):
            raise ValueError("因子输入必须是有限数")
    if min(prices) <= 0:
        raise ValueError("复权收盘价须大于零")
    return {key: row[key] for key in ("symbol","sector","dates","close","dividend","growth","book_to_price")}
