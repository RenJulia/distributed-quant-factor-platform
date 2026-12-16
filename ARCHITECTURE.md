# 分布式量化因子计算平台架构

第一次上传策略？先看[研究员接入指南](#接入约定)，可直接复制标准策略模板试跑。

## 系统整体架构

研究员提交策略、数据集编号和参数。Master 把同批策略合并为一张有向无环图（DAG），空闲的 Worker 主动领取前置条件已满足的任务。工作台按计算阶段展示进度和报告。

```mermaid
flowchart TB
    USER["量化研究员"] --> UI["前端研究工作台<br/>index.html / research.js"]

    subgraph MASTER["Master 主控端"]
        direction TB
        NETWORK["network.py<br/>HTTP 通信入口"]
        RESEARCH["research.py<br/>批次管理与任务调度"]
        PLANNER["planner.py<br/>策略合并、计算复用、任务拆分"]
        LOADER["strategy_loader.py<br/>加载策略"]
        WORKFLOW["workflow.py<br/>记录计算流程"]
        GRAPH["graph.py<br/>校验 DAG 与拓扑排序"]
        NETWORK --> RESEARCH --> PLANNER
        PLANNER --> LOADER
        PLANNER --> WORKFLOW
        PLANNER --> GRAPH
    end

    subgraph CLIENTS["分布式计算集群"]
        direction LR
        subgraph C1["Client 1 · 计算机器"]
            direction TB
            L1["Launcher<br/>资源检测与进程管理"]
            L1 --> W1["Worker 1"]
            L1 --> W2["Worker 2"]
            L1 --> W3["Worker 3"]
        end
        subgraph C2["Client 2 · 计算机器"]
            direction TB
            L2["Launcher<br/>资源检测与进程管理"]
            L2 --> W4["Worker 1"]
            L2 --> W5["Worker 2"]
        end
        subgraph CN["Client N · 计算机器"]
            direction TB
            LN["Launcher<br/>资源检测与进程管理"]
            LN --> WN1["Worker 1"]
            LN --> WN2["…"]
            LN --> WN3["Worker N"]
        end
    end

    FACTORS["factors<br/>公共因子计算库"]
    subgraph ACCESS["数据访问层"]
        direction LR
        REPO["repository.py<br/>数据库访问"]
        STORAGE["storage.py<br/>共享文件访问"]
    end
    subgraph DATABASE["数据存储层"]
        direction LR
        MYSQL[("MySQL<br/>批次、计划、依赖、状态<br/>小型结果与文件引用")]
        PARQUET[("共享 Parquet 文件<br/>行情与大规模中间结果")]
    end

    UI -->|"提交策略、数据集编号和参数"| MASTER
    MASTER -->|"返回任务图、进度和报告"| UI
    CLIENTS -->|"上报容量、领取任务、报告存活和错误"| MASTER
    MASTER -->|"响应领取请求，返回任务和领取凭证"| CLIENTS
    MASTER <-->|"保存任务图、查询状态、读取数据清单"| ACCESS
    CLIENTS <-->|"读取策略、行情和上游结果<br/>保存计算结果"| ACCESS
    CLIENTS -->|"调用公共算子"| FACTORS
    REPO <-->|"SQL 读写"| MYSQL
    STORAGE <-->|"文件读写"| PARQUET

    classDef master fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A
    classDef worker fill:#FEF3C7,stroke:#D97706,color:#78350F
    classDef database fill:#DCFCE7,stroke:#16A34A,color:#14532D
    classDef factor fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95
    classDef frontend fill:#F1F5F9,stroke:#64748B,color:#1E293B
    class NETWORK,RESEARCH,PLANNER,LOADER,WORKFLOW,GRAPH master
    class L1,L2,LN,W1,W2,W3,W4,W5,WN1,WN2,WN3 worker
    class REPO,STORAGE,MYSQL,PARQUET database
    class FACTORS factor
    class USER,UI frontend
    style MASTER fill:#EFF6FF,stroke:#93C5FD,color:#1E3A8A
    style CLIENTS fill:#FFFBEB,stroke:#FCD34D,color:#78350F
    style C1 fill:#FFFDF5,stroke:#FBBF24,color:#78350F
    style C2 fill:#FFFDF5,stroke:#FBBF24,color:#78350F
    style CN fill:#FFFDF5,stroke:#FBBF24,color:#78350F
    style ACCESS fill:#F0FDF4,stroke:#86EFAC,color:#14532D
    style DATABASE fill:#F0FDF4,stroke:#86EFAC,color:#14532D
```

图中的 **Client** 代表一台计算机器。每台机器运行一个 Launcher 和多个 Worker，数量按机器配置确定。图中合并了集群对外的连线。实际运行时，Launcher 和每个 Worker 各自向 Master 发起 HTTP 请求，Master 通过响应返回信息。Client 内部无需额外的转发服务。

## 模块职责

架构图按运行角色分组，源码按职责分包。`quant/master/` 负责规划和调度，`quant/client/` 负责本机进程和任务执行。`quant/common/` 存放两端共用的通信、任务对象和策略接口。图中的 `network.py` 由 Master 处理 HTTP 请求，Launcher 和 Worker 使用同一模块的 `request()` 发起请求。

[命令入口](quant/__main__.py) 保持在包根目录。策略通过 `from quant.common.workflow import combine` 引用[流程模块](quant/common/workflow.py)中的多输入接口。

| 模块 | 对应代码 | 主要职责 |
|---|---|---|
| 研究工作台 | [index.html](quant/web/index.html)、[research.js](quant/web/research.js) | 读取策略文件，生成参数表单，提交批次，按阶段展示 DAG、分片进度和报告 |
| HTTP 通信 | [network.py](quant/common/network.py) | 接收请求、校验令牌、调用相应的后端函数，并提供 Launcher 和 Worker 使用的请求函数 |
| 批次管理与调度 | [research.py](quant/master/research.py) | 创建批次，登记机器容量，统计可领取任务，处理领取请求，区分节点等待原因 |
| 策略加载 | [strategy_loader.py](quant/common/strategy_loader.py) | 加载可信 Python 源码，检查 `STRATEGY` 是否提供 `prepare` 和 `workflow` |
| 计算流程 | [workflow.py](quant/common/workflow.py) | Master 通过 `Workflow.build` 记录阶段和输入依赖，Worker 通过 `run_stage` 组装数据并执行一个阶段的任务 |
| 任务规划 | [planner.py](quant/master/planner.py) | 合并同批策略的公共计算，按股票分区、日期区间或全局范围展开任务并连接依赖 |
| 图结构 | [graph.py](quant/master/graph.py) | 用 `TaskGraph` 表示节点和边，检查无效依赖及环，生成拓扑顺序 |
| 进程管理 | [launcher.py](quant/client/launcher.py) | 检查本机资源，上报容量，有就绪任务时启动或补齐 Worker 进程 |
| 任务执行 | [research_worker.py](quant/client/research_worker.py) | 领取任务、定期报告存活、读取输入、执行计算、提交结果或报告异常 |
| 任务对象 | [tasks.py](quant/common/tasks.py) | 用 `TaskSpec` 描述计划中的任务，用 `TaskAssignment` 和 `TaskLease` 表示已领取的任务和有效凭证 |
| 因子与组合计算 | [公共算子](factors/__init__.py)、[组合模板](factors/portfolio.py) | 登记可复用的公共算子，提供各策略独立执行的选股、持仓匹配和回测方法 |
| 数据库访问 | [repository.py](quant/data/repository.py) | 执行 SQL，管理批次、依赖和状态，在事务中分配任务、校验凭证并保存结果 |
| 文件访问 | [storage.py](quant/data/storage.py) | 校验数据清单，读取交易日和行情分区，读写 Parquet 文件 |
| 行情导入 | [brazil.py](quant/data/brazil.py) | 从 BovDB 归档提取股票日线，按股票分区，生成清单并登记数据版本 |

## 通信关系

### 工作台、Launcher 和 Worker 与 Master

以下业务接口使用 `Authorization: Bearer <令牌>`。每次请求由表中的发起方主动发送。

| 发起方 | HTTP 接口 | 发送内容 | Master 返回 |
|---|---|---|---|
| 工作台 | `GET /datasets`、`GET /stock-examples` | 查询数据集或示例策略 | 可选数据版本或示例文件名和源码 |
| 工作台 | `POST /runs` | 数据集编号 `dataset` 和 1 至 8 组 `strategies`，每组含 `source` 与可选的 `params` | 新批次编号 `run` |
| 工作台 | `GET /runs` | 查询近期批次 | 最近 50 个批次以内的列表 |
| 工作台 | `GET /runs/{run}` | 批次编号 | 任务 `tasks`、依赖 `edges`、策略名称 `strategies` 和报告 `results`，报告键从 `s1/report` 起按提交顺序编号 |
| Launcher | `POST /research/hosts` | 机器名、进程容量、可用内存 | 运行中与就绪任务总数 `demand`、可领取任务数 `ready` |
| Worker | `POST /research/claim` | 机器名、Worker 名、进程槽位、可用内存 | `work` 和一项任务的说明、凭证、有效期与内存预算，或 `wait` |
| Worker | `POST /beat` | 批次编号、任务名、领取凭证 | 是否成功延长凭证有效期 |
| Worker | `POST /error` | 批次编号、任务名、领取凭证及错误信息 | 是否成功记录错误并更新任务状态 |

### Master、Worker 与共享存储

`repository.py` 和 `storage.py` 是进程内调用的 Python 模块。各台机器需要访问同一个 MySQL 数据库和同一份共享文件目录。

| 调用方 | 访问方式 | 读取或写入的内容 |
|---|---|---|
| Master ↔ MySQL | `repository.py` | 登记容量，保存计划和依赖，检查任务是否可执行，分配任务并查询进度 |
| Master → 共享文件 | `storage.py` | 读取数据清单和交易日，确定股票分区和日期区间 |
| Worker ↔ MySQL | `repository.py` | 读取计算计划和上游结果，提交小型结果或文件引用，记录内存不足导致的任务退回 |
| Worker ↔ 共享文件 | `storage.py` | 直接使用原始行情的任务按版本读取共享清单。其他阶段按上游引用取数，表格结果写成 Parquet 文件 |

Worker 之间通过共享存储交接结果。例如，Worker 1 清洗完一个股票分区后，先保存 Parquet 文件，再把文件引用和完成状态一起提交给 MySQL。Worker 2 领取该分区的波动率任务后，从 MySQL 取得引用，直接读取对应文件。两个 Worker 无需互相建立连接，Master 也无需转发行情表。

## 批次 DAG 的构建与执行

1. Master 获取不可变清单，统一股票分区及交易日分段。每个策略使用独立的局部引用。planner 按依赖顺序替换为全局 ID，在单个批次内比较数据版本、算子、版本、分片范围、具名上游 ID 与显式参数。相同记录追加 uses，后续阶段直接引用已存在的 ID。不同窗口会分开对应因子及其下游标准化。持股数或成本只影响私有步骤。
2. 每个全局阶段只展开一次。相同范围只连接对应分片，跨范围连接全部相关前置任务。TaskGraph 用标准库拓扑排序校验并给出调度顺序。页面按全局阶段 ID 折叠物理任务并合并重复边，uses 是使用策略的零基序号，selection_no 只标记首次定义者。
3. Launcher 上报容量，Worker 空闲时主动领取。Master 检查前置任务和执行权限，Worker 直接读取行情、上游及策略。每次尝试写独立 Parquet 文件，仅在数据库确认当前执行凭证和有效期后发布引用。中断时已完成分片保留，未提交的分片重新计算。未发布的文件不会被下游引用，当前没有自动回收。
4. 本机 18 个股票分区、8 个日期分段的默认例子中，清洗、次日收益、市场统计和五对因子与标准化共 14 个共享阶段。四个策略分别执行选股、持仓匹配、回测和报告，共 30 阶段。任务计数按分片展开，独立执行 592 个，合并后 257 个。

## 持久化边界

[基础表](quant/data/schema.sql) 和 [研究表](quant/data/research.sql) 共定义八张 MySQL 表。原始日线和中间表位于共享目录，行情按股票连续存放，因子面板以 `instrument_id`、`trade_date`、`value` 表达。

| 存储位置 | 内容与用途 |
|---|---|
| `datasets.source` | 数据集登记时的清单引用，格式为 `parquet:<哈希>` |
| `catalog/<哈希>.json` | 共享清单。按原顺序保存 `assets.stock` 分区列表，`calendar` 保存全部行情日期去重排序后的交易日历 |
| `runs`、`research_submissions.definition` | 批次及计划。新计划包含 `dataset_version`、`selections`（源码、标题、参数）、`stages`（阶段和依赖）、`dates`（本次日期分段） |
| `tasks`、`research_task_specs`、`edges` | 任务状态、执行凭证、结果或文件引用、定义者、分片编号和依赖关系 |
| `research_hosts`、`task_rejections` | 机器容量和内存不足的退回记录 |

导入时，`storage.publish_manifest()` 从股票分区提取交易日并写入清单。Master 提交批次时通过 `storage.stock_layout()` 取得清单版本、按列表顺序生成的 `stock-1` 等分区映射及日历。`planner.build()` 用这些信息展开任务，只把日期分段和版本引用随策略计划保存。Worker 只有在阶段输入包含原始行情 `bars` 时才读取该版本的清单，使用同一顺序定位分区，用日历生成 `_previous_session`。

旧清单缺少 `calendar` 时，Master 生成新的带日历清单，原文件保持不变。此时新批次的 `dataset_version` 与 `datasets.source` 可能不同，Worker 以批次引用为准。历史批次若已内嵌 `calendar` 和 `partitions`，继续按原计划执行，无需修改历史记录。

## 接入约定

### 我该下载哪个文件？

每个策略只需上传一个 Python 文件。两种写法都使用同一套接口，选一份即可。

| 你想做什么 | 下载哪个文件 | 需要改哪里 |
|---|---|---|
| 自己写公式、安排计算步骤、决定每一步如何拆分 | **标准策略模板.py（推荐）** | 在同一个文件里修改参数、计算函数和 `workflow` |
| 沿用现成的选股和回测流程 | **因子选股示例.py** | 在末尾调整权重，上传后在网页调整窗口和持股数 |

因子选股示例对应 [momentum.py](examples/momentum.py)。它调用平台已有的 [Portfolio](factors/portfolio.py)，里面已经写好了 `prepare` 和 `workflow`，无需再上传 `portfolio.py`。

### 标准策略模板怎么写？

第一次可以直接上传下面的代码。它统计所有股票中有多少条有效的动量记录。同一只股票在两个交易日都有有效动量，就算两条。

| 代码位置 | 收到什么 | 要返回什么 |
|---|---|---|
| `prepare(self, params)` | 网页传入的参数，例如 `{"window": 60}` | 检查后的参数字典。无参数时可返回 `{}` |
| `workflow(self, data, params)` | 行情的引用和检查后的参数 | 最后一步的结果引用。平台据此安排先后顺序 |
| `count(self, data, params)` | 一组股票的动量表和参数 | 本组有效记录数，例如 `120` |
| `summary(self, data, params)` | 所有组返回的数字，例如 `[120, 80]`，以及参数 | 报告内容，例如 `{"有效动量记录数": 200}` |

平台要求文件顶层有一个名为 `STRATEGY` 的对象，它必须提供 `prepare` 和 `workflow`。类名可以自己取，无需继承指定的类。`count` 和 `summary` 是本例自定义的函数，改名时要同步修改 `workflow` 中的调用。

```python
from factors import clean, momentum

# 1. 修改策略名称和默认窗口。上传后可在页面上调整窗口。
PARAMETER_SCHEMA = {
    "title": "动量覆盖统计",
    "fields": {
        "window": {"label": "窗口（日）", "type": "integer", "default": 60, "min": 2, "max": 504}
    }
}

class MyStrategy:
    title = PARAMETER_SCHEMA["title"]

    # 2. 检查网页传入的参数，返回后续步骤使用的字典。
    def prepare(self, params):
        window = params.get("window", PARAMETER_SCHEMA["fields"]["window"]["default"])
        if type(window) is not int or not 2 <= window <= 504:
            raise ValueError("窗口须为 2 到 504 的整数")
        return {"window": window}

    # 3. 用 apply 安排步骤。这里的 data 代表行情，真正计算时才会读入数据。
    def workflow(self, data, params):
        prices = data.apply(clean, by="partition")
        signal = prices.apply(momentum, by="partition", window=params["window"])
        # 每组股票单独调用一次 count，再把各组的数字交给 summary。
        counts = signal.apply(self.count, by="partition")
        return counts.apply(self.summary, by="all")

    # 4. 在这里写自己的公式。data 是这一组股票的动量表，height 是行数。
    def count(self, data, params):
        return data.height

    # 5. 这里的 data 是各组数字组成的列表。例如 [120, 80] 会得到 200。
    def summary(self, data, params):
        return {"有效动量记录数": sum(data)}

# 保留策略入口
STRATEGY = MyStrategy()
```

### 一步计算怎么拆？

读 `counts = signal.apply(self.count, by="partition")` 时，从左到右看等号右边的三部分。`signal` 表示用上一步的动量结果，`self.count` 表示要调用的函数，`by` 决定每次交给它多少数据。

| 这一步需要哪些数据 | 写法 | 例子 |
|---|---|---|
| 同一只股票的完整历史 | `by="partition"` | 把股票分组，每组独立计算 60 日动量 |
| 同一天的所有股票 | `by="date"` | 把交易日分段，每天在全市场选前 30 名 |
| 所有组的结果 | `by="all"` | 把各组的记录数加起来 |

原始行情先按股票分区处理。要按日期计算，上一步的表格需保留 ISO 格式的 `trade_date` 列。同一分组方式下，各组只读取对应组的结果。

### 上传前怎么检查？

1. 将策略保存为 UTF-8 编码的单个 `.py` 文件，大小不超过 256 KiB。依赖库需预装。预览和提交都会在服务器执行源码，只使用可信代码。
2. 在工作台选择行情，上传文件并检查参数。点击「检查并预览依赖图」，确认清洗、动量、计数和汇总的先后顺序。预览只建图，不执行回测。
3. 点击「开始计算」，到「进度与报告」查看结果。若提示缺少策略入口，检查文件末尾的 `STRATEGY = MyStrategy()` 是否顶格书写，类名是否一致。

### 扩展策略时的接口细节

- **网页参数。** `PARAMETER_SCHEMA` 可选，省略时在网页填写 JSON。声明时使用双引号、无尾逗号的 JSON 字典，多行结束大括号顶格。`fields` 每项提供 `label`、`type`、`default`，可提供 `min`、`max`、`help`。支持 `integer`、`integers`、`number`、`text`。在 `prepare` 中重新校验，返回可用 JSON 表示的字典。
- **建图和执行。** Master 调用 `workflow` 时只记录依赖，不能按尚未算出的值判断条件。没有被最终结果用到的步骤会被裁剪。Worker 会重新创建策略对象，自定义函数应从输入和 `params` 取值，避免依赖建图时临时写入的属性。
- **多个输入。** 单个输入通过 `data` 传入。多个输入用 `from quant.common.workflow import combine`，再写 `combine(a=x, b=y).apply(self.compare, by="all")`。对应函数签名是 `compare(self, a, b, params)`。也可以在 `workflow` 末尾直接返回 `combine(a=x, b=y)`，保留两份结果。
- **数据格式。** 原始行情表包含 `instrument_id`、`ticker`、`trade_date`、`close`、`factor`、`volume`、`ambiguous` 和 `_previous_session`。跨组汇总时，Polars DataFrame 会拼成一张表，普通 JSON 值会组成列表，全局值直接传递。最终报告应能用 JSON 表示，避免使用存储保留键 `parquet`。
- **公共计算。** [公共函数](factors/__init__.py) 在 `OPERATORS` 中登记计算范围和版本，使用时按规定选择 `by` 并显式传入窗口等参数。改变算法须递增版本。研究员自定义的方法即使同名也不会自动共享。
