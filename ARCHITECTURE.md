# 系统架构

平台把一次策略研究拆成带依赖的任务。研究员通过工作台提交 Python 策略、数据集和参数。Master 建图并提供任务领取接口，每台执行机的 Launcher 管理本机 Worker，Worker 主动领取并执行任务。各进程通过共享的 MySQL 8.4 交换任务状态、输入、检查点和结果。

## 模块职责

- **工作台与 HTTP 入口**。`index.html`、`research.js` 提交策略并显示 DAG、任务进度和结果。`network.py` 处理提交、查询、机器上报、领取、续租和错误上报。
- **Master**。`research.py` 负责准备参数、建图、协调领取和整理批次状态。`graph.py` 校验依赖并生成拓扑顺序。这个顺序决定领取优先级，任务是否就绪仍取决于上游是否都已完成。
- **执行机**。`launcher.py` 按机器的固定并发上限启动 Worker。`research_worker.py` 把 HTTP 领取响应转换成 `TaskAssignment` 和 `TaskLease`，读取输入、运行策略、定时续租并提交检查点和结果。
- **数据访问**。`repository.py` 负责研究流程的 SQL、事务、任务状态和租约校验。`market.py` 校验并批量导入日行情。Master 和 Worker 分别通过 Repository 访问同一个数据库。
- **策略**。`strategy_loader.py` 加载研究员提供的 `STRATEGY`。Master 调用 `prepare()`，Worker 调用 `compute()`、可选的 `evaluate()` 和 `summarize()`。方法签名与可表达的计算依赖见 [README 的策略文件接口](README.md#策略文件接口)。

```mermaid
flowchart LR
    U["研究工作台"] -->|提交策略与查询批次| M["Master"]
    L["执行机 Launcher"] -->|上报槽位和内存余量| M
    L -->|启动进程| W["Worker"]
    W -->|主动领取、续租与报错| M
    M -->|建批次、调度、查询| R["Repository"]
    W -->|读输入、写检查点与结果| R
    I["行情导入"] -->|写数据集与日行情| DB[("共享 MySQL")]
    R <--> DB
```

## Quant 数据库设计

[基础表](quant/schema.sql)和[研究表](quant/research.sql)共定义 10 张 InnoDB 表。数据集 ID 标识输入，批次 ID 标识一次提交，`(run_id, name)` 标识批次里的一个任务。同一份行情可以被多个批次复用。

### 输入数据、批次与策略

- **`datasets`** 每份数据集一行。主键为 `id`，记录数据来源、截止交易日和标的数。现有的 `stocks` 字段存标的数，`shard_count` 是历史分片字段。
- **`daily_bars`** 每个数据集、标的、交易日一行。联合主键为 `(dataset_id, instrument_id, trade_date)`，通过 `dataset_id` 关联 `datasets`。行情字段是 `close_price` 和 `daily_return`，导入时每行至少需要提供其中一项。
- **`runs`** 每次提交一行。主键为批次 ID `id`，`dataset` 关联所选的数据集，`created` 和 `finished` 记录批次创建及结束时间。`top_k` 是旧原型字段，当前研究批次写入 `0`。
- **`research_submissions`** 每个批次一行，以 `run_id` 关联 `runs`。`definition` 是一个 JSON 数组，每项保存策略源码、`prepare()` 返回的参数和标题。Worker 执行时按任务规格中的策略下标取其中一项。

### DAG、执行状态与结果

- **`tasks`** 每个 DAG 节点一行，主键为 `(run_id, name)`。记录任务类型、优先级、状态、Worker、租约令牌及过期时间、尝试次数、错误和节点最终的 JSON 结果。`shard` 是历史分片字段，研究任务使用 `-1`。
- **`research_task_specs`** 每个任务一行，与 `tasks` 使用相同的联合主键。保存 `selection_no`（策略配置从 0 开始的下标）、`instrument_id`（标的，汇总节点为空）和 `total_units`（进度分母和检查点上限）。
- **`edges`** 每条依赖一行，主键为 `(run_id, child, parent)`。`parent` 是上游，`child` 是下游，分别以外键引用同一批次的任务。下游通过这些边找到已完成上游的 `tasks.result`。
- **`research_blocks`** 每次提交的任务检查点一行，主键为 `(run_id, name, end_offset)`。偏移是累计已完成的工作单元数，`payload` 存对应的块结果。重新领取后按偏移顺序读取，继续处理上次保存位置之后的工作。

例如双均线的一组配置会为每个行业创建扫描和样本外评估节点，再将所有评估节点连到一个汇总节点。扫描选出的窗口、单行业的评估结果和整组策略的汇总，都分别写在对应节点的 `tasks.result` 中。

### 执行机容量与资源拒绝

- **`research_hosts`** 每台执行机一行，`host` 为主键。记录当前开放槽位 `slots`、机器的实际内存余量 `memory_mb` 和最近上报时间 `seen`。触及预留内存线时暂停领取新任务，余量恢复后继续。
- **`task_rejections`** 每个「批次、任务、机器」一行。保存内存相关拒绝发生时的预算 `budget_mb` 和原因。该机预算提高后可以再次考虑这项任务，其他可用机器也可以领取。

## 事务与断点恢复

1. 导入行情时，在一个事务内写入数据集和日行情。用户提交策略后，Master 在另一个事务内写入批次、策略定义、任务、任务规格及依赖边。
2. Worker 领取时，Master 根据依赖、执行机容量和拒绝记录筛选候选。Repository 在锁定批次的事务内选中任务、发放租约并更新为运行中。
3. Worker 带租约提交检查点和最终结果。Repository 检查租约有效、检查点偏移递增且不超过 `total_units`，完成时在同一个事务内保存节点结果和完成状态。
4. Worker 掉线后，过期租约会触发重新排队或失败处理。接手的 Worker 从库中读取已经提交的块。旧租约的迟到提交会被拒绝。页面通过批次详情读取 DAG、任务状态和已经完成的汇总。

## 数据库升级

新库执行 `python -m quant init` 创建表。已有研究库也可在升级到当前版本时执行同一命令，它会在旧列存在时删除 `research_task_specs.memory_mb`，保留该表其余字段和数据。升级时先停止仍依赖旧列的 Master，再执行 `init` 并用新版启动。执行机实际余量仍保存在 `research_hosts.memory_mb`。迁移与任务读写实现在 [repository.py](quant/repository.py)。

旧版固定选股原型及其 DataPool 流程可在 Git 历史中查看。当前启动与多机演示见 [README](README.md)，验证记录见 [PROGRESS](PROGRESS.md)。
