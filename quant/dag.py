from graphlib import TopologicalSorter

# 构造dag并存入数据库
def plan(shards):
    factors = [f"factor-{i}" for i in range(shards)]
    scores = [f"score-{i}" for i in range(shards)]
    deps = {f: () for f in factors}
    deps["stats"] = factors
    deps.update({s: (f, "stats") for s, f in zip(scores, factors)})
    deps["merge"] = scores
    for order, name in enumerate(TopologicalSorter(deps).static_order()):
        kind, _, index = name.partition("-")
        yield name, kind, int(index or -1), order, deps[name]
