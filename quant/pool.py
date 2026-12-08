"""Resolve logical task inputs independently of the strategy and transport."""
from . import repository as repo


def references(job):
    kind, run, shard = job["kind"], job["run"], job["shard"]
    if kind == "factor":
        return [{"type":"stocks","dataset":job["dataset"],"shard":shard}]
    if kind == "stats":
        return [{"type":"summary","run":run,"kind":"factor"}]
    if kind == "score":
        return [{"type":"result","run":run,"name":name} for name in (f"factor-{shard}", "stats")]
    return [{"type":"result","run":run,"kind":"score"}]

# 给每一个要传输的数据确定传数据本身还是传引用
def dispatch(job, limit):
    packets = []
    for ref in references(job):
        if limit and repo.read_ref(ref, size=True) <= limit:
            value = repo.read_ref(ref)
            size = len(repo.encode(value).encode())
            if size <= limit:
                packets.append({"value":value})
                limit -= size
                continue
        packets.append({"ref":ref})
    return packets

# 遇到 value 直接使用，遇到 ref 就读共享库
def load(job):
    values = [p["value"] if "value" in p else repo.read_ref(p["ref"]) for p in job["inputs"]]
    return values[0] if job["kind"] in ("stats","merge") else values
