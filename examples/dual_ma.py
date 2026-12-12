"""Long-or-cash dual moving average parameter scan on daily observations."""
from itertools import product

import numpy as np


def pnl(prices, returns, short, long, cost):
    prefix = np.r_[0., np.cumsum(prices)]
    fast = (prefix[long:] - prefix[long-short:-short]) / short
    slow = (prefix[long:] - prefix[:-long]) / long
    position = np.zeros(prices.size)
    position[long:] = (fast > slow)[:-1]
    return position * returns - np.abs(np.diff(position, prepend=0)) * cost


def metrics(returns):
    curve = np.r_[1., np.cumprod(1 + returns)]
    sd = returns.std()
    return {"return":float(curve[-1]-1),
            "drawdown":float(np.min(curve / np.maximum.accumulate(curve) - 1)),
            "sharpe":float(np.sqrt(252) * returns.mean() / sd) if sd > 1e-12 else 0.}


def arrays(data):
    if all(row["daily_return"] is not None for row in data):
        returns = np.array([row["daily_return"] for row in data])
        return np.cumprod(1 + returns), returns
    if all(row["close_price"] is not None for row in data):
        prices = np.array([row["close_price"] for row in data])
        return prices, np.r_[0., prices[1:] / prices[:-1] - 1]
    raise ValueError("双均线需要完整的日收益率或收盘价序列")


class DualMA:
    title = "双均线参数扫描"
    # 接收页面的四个参数，以及所有标的中最短的行情条数。它验证参数和数据长度，
    # 返回 处理后的参数对象及每个扫描节点的工作量。
    # `prepare()` 在 Master 里执行一次，后续各 Worker 读取这份已经生成的参数。
    def prepare(self, params, min_rows):
        settings = {"short":10,"long":60,"variants":24,"cost_bps":5}
        if params.keys() - settings.keys():
            raise ValueError("可用参数为 short、long、variants、cost_bps")
        settings.update(params)
        short, long, variants, cost = settings.values()
        if (any(type(n) is not int for n in settings.values()) or not 2 <= short < long <= 252
                or not 1 <= variants <= 96 or not 0 <= cost <= 1000):
            raise ValueError("均线窗口、扫描数量或手续费超出范围")
        pairs = [(s,l) for s,l in product(range(short,short+variants),range(long,long+2*variants,2)) if s<l]
        warmup = max(l for _, l in pairs)
        split = min_rows * 7 // 10
        if split <= warmup + 1 or min_rows - split < 2:
            raise ValueError("行情长度不足以覆盖最长窗口及训练、评估区间")
        return {"pairs":pairs,"warmup":warmup,"cost":cost/10000}, len(pairs)

    def compute(self, data, params, blocks, save):
        prices, returns = arrays(data)
        split = len(data) * 7 // 10
        pairs = params["pairs"]
        start = blocks[-1][0] if blocks else 0
        candidates = [value for _, value in blocks]
        for offset in range(start, len(pairs), 64):
            batch = pairs[offset:offset+64]
            rows = [{"windows":[short,long],
                     "train":metrics(pnl(prices[:split],returns[:split],short,long,params["cost"])[params["warmup"]:])}
                    for short,long in batch]
            chosen = max(rows, key=self.rank)
            save(offset+len(batch), chosen)
            candidates.append(chosen)
        return max(candidates, key=self.rank)

    @staticmethod
    def rank(row):
        return row["train"]["sharpe"], *(-n for n in row["windows"])

    def evaluate(self, data, params, chosen):
        prices, returns = arrays(data)
        short, long = chosen["windows"]
        split = len(data) * 7 // 10
        return {**chosen,"test":metrics(pnl(prices,returns,short,long,params["cost"])[split:])}


STRATEGY = DualMA()
