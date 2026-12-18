"""Build a static workflow from references, without running any calculations."""
from dataclasses import dataclass
from inspect import signature

import polars as pl

from factors import OPERATORS
from ..data.market import load_bars, required_fields
from ..data.storage import load_frame, stock_layout


@dataclass(frozen=True)
# 一个计算结果的引用
class DataRef:
    workflow: "Workflow"# 平台记录的策略流程
    key: str # 本步计算引用的数据来源

    def apply(self, method, *, by, label=None, **options):
        return self.workflow.add(method, by, {"data": self}, label, options)

    def __bool__(self):
        raise ValueError("建图时不能根据尚未计算的数据判断条件")

# 多个计算结果的引用
@dataclass(frozen=True)
class Inputs:
    refs: dict
    # 接收研究员的多个引用参数，转交给 add()
    def apply(self, method, *, by, label=None, **options):
        first = next(iter(self.refs.values()))
        return first.workflow.add(method, by, self.refs, label, options)

# 输入的引用对象个数不限
def combine(**refs):
    """Bind named inputs to the next method's keyword arguments."""
    if not refs or not all(isinstance(ref, DataRef) for ref in refs.values()):
        raise ValueError("combine 需要具名数据引用")
    return Inputs(refs)


class Workflow:
    def __init__(self, implementation):
        self.implementation = implementation # 研究员创造的策略对象
        self.stages = {} # 计算步骤表
    # 返回一个代表当前计算步骤的引用
    def add(self, method, by, refs, label, options):
        name = getattr(method, "__name__", None)
        public = next((key for key, entry in OPERATORS.items() if entry[0] is method), None)
        if public:
            _, scope, version = OPERATORS[public]
            if by != scope:
                raise ValueError(f"{name} 需要按 {scope} 计算")
        elif not name or not callable(method) or getattr(self.implementation, name, None) != method or options:
            raise ValueError("apply 需要已注册的公共算子或策略自身的方法，私有方法通过 params 取参数")
        if by not in ("partition", "date", "all"):
            raise ValueError("计算范围支持 partition、date、all")
        if any(ref.workflow is not self or ref.key not in self.stages and ref.key != "bars"
               for ref in refs.values()):
            raise ValueError("不能引用其他流程的输入")
        if by == "all" and any(ref.key == "bars" for ref in refs.values()):
            raise ValueError("请先按标的处理行情，再汇总")
        if "params" in refs:
            raise ValueError("params 是平台保留的参数名")
        try:
            signature(method).bind(**refs, **(options if public else {"params": None}))
        except TypeError as exc:
            raise ValueError(f"{name} 的参数与输入不匹配：{exc}") from exc
        # 以上均为格式检查
        #将步骤编号，计算方法，输入来源，拆分方式写入dataref对象
        key = f"stage-{len(self.stages)+1}"
        self.stages[key] = {"method": name, "by": by, "label": str(label or name)[:100],
                            "inputs": {key: ref.key for key, ref in refs.items()}}
        if public:
            self.stages[key].update(public=public, version=version, options=options)
        return DataRef(self, key)


    def build(self, params):
        # portfolio.py建图
        output = self.implementation.workflow(DataRef(self, "bars"), params)
        if isinstance(output, DataRef):
            output = combine(data=output)
        if not isinstance(output, Inputs) or any(
                ref.workflow is not self or ref.key not in self.stages for ref in output.refs.values()):
            raise ValueError("workflow 须返回本流程的计算结果引用或 combine(...)")
        self.stages["report"] = {"method": None, "by": "all", "label": "汇总",
                                 "inputs": {k: ref.key for k, ref in output.refs.items()}}
        needed = {"report"}
        for key, stage in reversed(self.stages.items()):
            if key in needed:
                needed.update(stage["inputs"].values())
        return {key: stage for key, stage in self.stages.items() if key in needed}


def run_stage(implementation, plan, kind, parents, partition=None):
    stage = plan["stages"][kind]
    grouped = {}
    for parent, result in parents:
        grouped.setdefault(parent, []).append(result)
    inputs = {}
    for key, source in stage["inputs"].items():
        if source == "bars":
            if "calendar" in plan:  # Previously submitted batches embedded the layout.
                partitions, dates = plan["partitions"], plan["calendar"]
            else:
                _, partitions, dates = stock_layout(plan["dataset_version"])
            previous = pl.DataFrame({"trade_date": dates, "_previous_session": [None]+dates[:-1]})
            # Public operators keep their versioned input contract, even in mixed batches.
            fields = () if "public" in stage else required_fields(implementation)
            inputs[key] = load_bars(partitions[partition], fields).join(
                previous, on="trade_date", how="left", maintain_order="left")
            continue
        scope = plan["stages"][source]["by"]
        values = grouped[source]
        if isinstance(values[0], dict) and "parquet" in values[0]:
            dates = plan["dates"][partition] if scope == "partition" and stage["by"] == "date" else None
            inputs[key] = pl.concat([load_frame(v, dates) for v in values], how="vertical_relaxed")
        elif scope == "all" or scope == stage["by"]:
            inputs[key], = values
        else:
            inputs[key] = values
    if stage["method"] is None:
        return inputs["data"] if inputs.keys() == {"data"} else inputs
    if "public" in stage:
        fn, scope, version = OPERATORS[stage["public"]]
        if (scope, version) != (stage["by"], stage["version"]):
            raise ValueError("Worker 公共算子版本不匹配")
        return fn(**inputs, **stage["options"])
    params = plan["selections"][stage["owner"]]["params"]
    return getattr(implementation, stage["method"])(params=params, **inputs)
