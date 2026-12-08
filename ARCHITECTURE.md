# 系统架构

平台使用 Python、HTTP 和 MySQL，把一批量化计算拆成带先后关系的任务。Master 负责分配和记录，多个 Worker 独立取数与计算，浏览器查看批次进度及结果。初步采用四种选股策略演示分布式计算链路。


```mermaid
flowchart TB
    CLI("入口：run 命令创建批次")
    UI("前端工作台")
    M("Master：任务调度<br/>检查前置任务是否完成，分配可领取的任务")

    subgraph WORKERS["计算 Worker 组 · 领取任务、取数并计算"]
        direction LR
        W1("Worker 1") ~~~ W2("Worker 2")
    end

    P("DataPool：为 Worker 准备输入数据")
    I("原数据导入")
    R("Repository：读输入、读写任务、进度和结果")
    DB[("底层 MySQL<br/>输入数据、批次与版本、任务依赖、状态、检查点、计算结果")]

    CLI -.->|"批次建好后可调度"| M
    CLI -->|"写入批次、任务及先后关系"| R
    UI -.->|"查询进度与结果"| M
    M <-->|"HTTP：Worker 领取任务、提交进度与结果<br/>Master 返回小输入或数据位置，以及已保存进度"| WORKERS
    WORKERS -->|"加载本次任务输入"| P
    P -->|"收到数据位置时，按位置取数"| R
    M -->|"查询任务，保存进度与结果"| R
    I -->|"校验、分片并写入输入数据"| R
    R -->|"执行 SQL 读写"| DB

    classDef module fill:#f0f3fb,stroke:#253247,color:#172033
    classDef storage fill:#e1f4e5,stroke:#385b40,color:#172e1c
    class CLI,UI,M,W1,W2,P,I,R module
    class DB storage
    style WORKERS fill:#fffde6,stroke:#bcb457,color:#34331b
```

## 设计目标与模块职责

同一批输入可以用于计算多种因子和策略。平台按任务的先后关系安排并行计算，并保存计算过程中已经完成的部分。设计目标有三项：

1. **缩短计算时间。** 固定输入与任务，对比单 Worker 和多 Worker 的耗时，并检查输出一致性。
2. **支持执行中断后的恢复。** 记录任务状态、已完成的分段结果和下一计算位置，使其他 Worker 可以接手。
3. **扩大可计算的数据规模。** 按分片取数、逐步汇总，减少单个 Worker 一次需要读入的数据。后续需在固定资源上限下对比整批读入与分片方案，测量峰值内存，并检验分片方案是否能在整批载入失败时产出正确结果。目前单项任务所需的输入仍会由 Worker 读入内存。

各模块通过明确的输入和输出衔接。MySQL 存储层定义表、主键和约束；Repository 集中处理 SQL；DataPool 决定怎么传输和加载任务输入；DAG 定义任务关系；Worker 调用计算函数；工作台读取批次状态和结果。计算函数接收数据并返回结果，使用 HTTP、查询数据库和保存进度由平台代码负责。

Master 使用多线程 HTTP 服务处理来自多个 Worker 和浏览器的请求。因子计算由独立的 Worker 进程执行。每个 Worker 在计算期间用一个后台线程定期报告任务仍在执行。同机多进程和跨机部署使用相同的 HTTP 接口，接口数据以 JSON 表示。

## 执行流程

1. **导入输入。** 命令行通过 `data.records()` 读取 JSONL，或通过 `data.demo()` 生成模拟数据。`repository.ingest()` 校验并分片，把输入说明写入 `datasets`，股票记录写入 `stocks`。
2. **创建批次。** `run` 命令调用 `repository.create()`，它读取分片数并调用 `dag.plan()`。批次、代码识别值、任务和前置关系分别写入 `runs`、`run_versions`、`tasks`、`edges`。同一输入可用于多次计算，每次用自己的批次编号。
3. **领取任务。** `worker.work()` 发起 `POST /claim`。Master 的 `Handler.do_POST()` 调用 `repository.claim()`，检查先前任务是否完成，再登记执行者。同一批次的领取操作在登记时短暂排队，登记完成后各 Worker 独立计算。首次领取的 `checkpoints` 为空，重新领取时带回已保存的分段成果。
4. **准备数据。** Master 的 `pool.dispatch()` 决定将实际数据 `value` 随任务返回，还是只给数据位置 `ref`。Worker 的 `pool.load()` 直接使用 `value`；遇到 `ref` 时，通过 `repository.read_ref()` 从 MySQL 读取。默认每项任务的输入值内联预算为 64 KiB。
5. **分段计算与提交。** `worker.execute()` 统一调用 `checkpoints.resume()`。每完成一段，通过 `POST /checkpoint` 将段号、下一位置和成果交给 Master，由 `repository.checkpoint()` 写入。整项完成后，`POST /finish` 触发 `repository.update()`，同时保存结果和完成状态。Worker 会定期报告仍在运行。长时间未报告后，其他 Worker 可以接手并从已保存的位置继续；之前的执行者不能以原提交编号覆盖它的结果。
6. **显示结果。** 浏览器通过 `GET /runs` 查询列表，通过 `GET /runs/<批次编号>` 查询详情。后端的 `repository.inspect()` 返回任务状态和最终合并结果。

## 函数调用与数据流



```mermaid
flowchart TB
    I["导入数据<br/>records() / demo() → ingest()"]
    C["创建批次<br/>create(dataset, k) → plan(shards)"]
    DB[("共享 MySQL")]
    M["Master<br/>do_POST() → claim() → dispatch()"]
    W["Worker<br/>work() → execute() → load()"]
    R["resume() 分段计算"]
    S["Master 写库<br/>checkpoint() / update()"]
    U["工作台<br/>do_GET() → inspect(run)"]

    I -->|"datasets、stocks"| DB
    C -->|"runs、run_versions、tasks、edges"| DB
    DB -->|"任务、依赖、已保存进度"| M
    M <-->|"HTTP：领取请求与任务回复"| W
    W -.->|"只有 ref 时用 read_ref() 读取实际输入"| DB
    W -->|"实际输入值与已保存进度"| R
    R -->|"HTTP：分段成果、下一位置或整项结果"| S
    S -->|"保存分段进度或提交完成状态与最终结果"| DB
    DB -->|"任务状态与最终排名"| U
```

Worker 领取任务时按批次编号查询。Master 确认前置任务的**结果已写入**后才允许下游任务开始。同一批次的下游任务可以读取已经完成的上游结果，重新领取的任务可以复用此前保存的分段成果。

## 计算依赖

原始指标按股票分片并行计算。所有分片的摘要到齐后，统计任务生成全体均值和标准差。各评分任务读取本片指标和这份统一标准，分别产出本片候选；最后一个合并任务生成全体排名。分成 S 片时，共有 2S+2 个任务。

[启动与部署](README.md) · [项目进度](PROGRESS.md)
