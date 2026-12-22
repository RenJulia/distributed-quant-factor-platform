"""Expand strategy stages into task specifications and incoming edges."""
import json

from ..data.market import required_fields
from ..data.storage import catalog, date_ranges
from .graph import TaskGraph
from ..common.strategy_loader import strategy
from ..common.tasks import TaskSpec
from ..common.workflow import Workflow

# 输入selections（策略源码，参数），股票分区，交易日历，行情版本
def build(selections, blocks, days, dataset_version, *, prepared_indices=()):
    if not days:
        raise ValueError("股票行情为空")
    ranges = date_ranges(days)
    plan = dict(selections=[], stages={}, dates=ranges, dataset_version=dataset_version)
    stages, shared = plan["stages"], {}
    available = None
    minute = isinstance(blocks, dict) and any(b.get("market") == "cn_1min" for b in blocks.values() if isinstance(b, dict))
    for ix, selection in enumerate(selections):
        source, params = selection["source"], selection.get("params", {})
        if not isinstance(params, dict):
            raise ValueError("策略参数须为 JSON 对象")
        # 获取策略员上传的策略对象
        impl = strategy(source)
        fields = required_fields(impl)
        if minute and "timestamp" not in fields:
            raise ValueError("分钟行情需要在 market_fields 声明 timestamp，请载入分钟量价轮动示例或选择日线行情")
        if fields:
            if available is None:
                available = set(catalog(dataset_version).get("fields", {}))
            missing = set(fields) - available
            if missing:
                raise ValueError("当前行情缺少字段：" + "、".join(sorted(missing)))
        # 调用策略对象内置的 prepare 函数，获取策略参数
        prepared = params if ix in prepared_indices else impl.prepare(params)
        if not isinstance(prepared, dict):
            raise ValueError("prepare 须返回参数字典")
        title = str(getattr(impl, "title", "Python 策略"))[:100]
        plan["selections"].append(dict(source=source, title=title, params=prepared))
        aliases = {"bars": "bars"}
        # 创建worflow，建图
        for local, stage in Workflow(impl).build(prepared).items():
            stage["inputs"] = {arg: aliases[ref] for arg, ref in stage["inputs"].items()}
            if minute and "bars" in stage["inputs"].values() and ("public" in stage or local=="report"):
                raise ValueError("分钟行情请先用策略自定义方法按股票分区处理，再调用日线算子")
            key = f"g{len(stages)+1}"
            
            if "public" in stage:
                # All strategies in a run share one immutable set of partitions and date boundaries.
                signature = json.dumps([dataset_version, stage["public"], stage["version"],
                                        stage["by"], stage["inputs"], stage["options"]],
                                       sort_keys=True, allow_nan=False)
                if signature in shared:
                    aliases[local] = existing = shared[signature]
                    if ix not in stages[existing]["uses"]:
                        stages[existing]["uses"].append(ix)
                    continue
                shared[signature] = key
            if local == "report":
                key = f"r{ix+1}"
                stage["label"] = title
            aliases[local] = key
            stages[key] = dict(stage, owner=ix, uses=[ix])
    nodes, deps = {}, {}
    # 任务展开
    _expand(stages, {"partition": blocks, "date": ranges}, nodes, deps)
    return plan, nodes, TaskGraph(deps)

# 将步骤按照partition展开为任务
def _expand(stages, partitions, nodes, deps):
    expanded = {}
    for key, stage in stages.items():
        ix = stage["owner"]
        by = stage["by"]
        local = by != "all"
        if local and not partitions.get(by):
            raise ValueError(f"数据集不支持 {by} 分片")
        if by == "date" and "bars" in stage["inputs"].values():
            raise ValueError("请先按标的分区处理行情，再按日期计算")
        parents = list(dict.fromkeys(stage["inputs"].values()))
        expanded[key] = {}
        for i, symbol in enumerate(partitions[by] if local else [None], 1):
            name = f"s{ix+1}/{key}" + (f"-{i}" if local else "")
            if stage["method"] is None:
                name = f"s{ix+1}/report"
            expanded[key][symbol] = name
            nodes[name] = TaskSpec(key, ix, symbol, 1)
            incoming = []
            for parent in parents:
                if parent == "bars":
                    continue
                if local and stages[parent]["by"] == by:
                    incoming.append(expanded[parent][symbol])
                else:
                    incoming.extend(expanded[parent].values())
            deps[name] = tuple(incoming)

def reusable(previous, done, plan, nodes, graph):
    """Reuse only identical successful shards whose entire input chain is reusable."""
    from ..data.storage import path_for
    if previous["dataset_version"] != plan["dataset_version"] or previous["dates"] != plan["dates"]:
        return {}
    keep = {}
    for name in graph.order:
        if name not in done or not all(parent in keep for parent in graph.dependencies[name]):
            continue
        kind, partition, result = done[name]
        spec = nodes[name]
        if (kind, partition) != (spec.kind, spec.instrument_id):
            continue
        old, new = previous["stages"][kind], plan["stages"][kind]
        if any(old.get(k) != new.get(k) for k in ("method","by","inputs","public","version","options","owner")):
            continue
        if "public" not in new:
            ix = new["owner"]
            selection = plan["selections"][ix]
            if any(previous["selections"][ix][k] != selection[k] for k in ("source","params")):
                continue
        if isinstance(result, dict) and "parquet" in result and not path_for(result["parquet"]).is_file():
            continue
        keep[name] = result
    return keep
