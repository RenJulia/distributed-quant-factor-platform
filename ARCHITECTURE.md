# 分布式量化因子计算平台架构

第一次上传策略？先看[研究员接入指南](#接入约定)，可直接复制标准策略模板试跑。

## 系统整体架构

研究员提交策略、数据集编号和参数。Master 把同批策略合并为一张有向无环图（DAG），空闲的 Worker 主动领取前置条件已满足的任务。工作台按计算阶段展示进度和报告。

![研究工作台、Master、Client 和共享存储之间的任务与数据流](docs/assets/platform-architecture.png)

[下载 16:9 高清汇报图](docs/assets/platform-architecture.png) · [五个策略的计算逻辑](#五个示例策略) · [验证记录](PROGRESS.md)

**读图顺序**　上方沿 HTTP 请求看策略如何变成任务，下方沿共享存储看真实数据如何传递。Master 保存计划，Worker 直接读取大表。图中的 Client 数量表示可扩展的部署方式，本次实测在一台机器上完成。

<details>
<summary>展开模块级架构图（Mermaid 可编辑）</summary>

```mermaid
flowchart TB
    USER["量化研究员"] --> UI["前端研究工作台<br/>index.html / research.js"]

    subgraph MASTER["Master 主控端"]
        direction TB
        NETWORK["http_server.py<br/>FastAPI 路由"]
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

    SOURCE["BovDB 日线"] --> IMPORT["brazil.py · 归档导入或清单登记"]
    CN["中证成分股名单 + Qlib 社区日线"] --> PREP["prepare_qlib.py · 格式转换"]
    PREP --> STORAGE
    PREP -->|"清单引用"| IMPORT
    IMPORT --> STORAGE
    IMPORT --> REPO
    GUIDE["catalog.py · 算子说明"] --> VIEW["presentation.py · 研究员视图"]
    VIEW --> UI
    UI -->|"预览或提交策略、数据集编号和参数"| MASTER
    MASTER -->|"返回任务图、进度和报告"| UI
    CLIENTS -->|"查询需求、领取任务并报告错误"| MASTER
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

</details>

图中的 **Client** 代表一台计算机器。每台机器运行一个 Launcher 和多个 Worker，数量按机器配置确定。图中合并了集群对外的连线。实际运行时，Launcher 和每个 Worker 各自向 Master 发起 HTTP 请求，Master 通过响应返回信息。Client 内部无需额外的转发服务。

## Client 如何加入平台

1. 新电脑运行[一键启动程序](scripts/start_client.py)。首次从 [client.env.example](client.env.example) 生成本机的 `client.env` 并退出。填写后再次启动，脚本先选定该文件，随后加载平台模块。已有环境变量优先，Worker 继承 Launcher 的配置。
2. 如设置了 `QUANT_SSH_TARGET`，脚本建立 Master 与 MySQL 两条端口转发。共享目录由操作系统挂载，`QUANT_DATA_ROOT` 指向这台电脑上的挂载路径。
3. [节点检查](scripts/check_node.py)验证 Master、数据库和行情文件，试写临时结果。通过后 Launcher 有空槽位且内存充足时通过 `GET /research/demand` 查询需求，有就绪任务时启动 Worker。Master 用机器名更新登记信息，同一集群内机器名应唯一。

详见[双机操作步骤](docs/recovery.md#换成真正的两台电脑)。普通命令行入口默认读取 `.env`。Launcher 的 `--master` 和 `--host` 分别可覆盖 `QUANT_MASTER_URL` 和 `QUANT_CLIENT_HOST`。

## 模块职责

架构图按运行角色分组，源码按职责分包。`quant/master/` 负责规划和调度，`quant/client/` 负责本机进程和任务执行。`quant/common/` 存放两端共用的任务对象、日志、策略加载和计算流程。图中的 `http_server.py` 由 Master 处理 HTTP 请求，Launcher 和 Worker 使用 `http_client.py` 中的 `request()` 发起请求。

[命令入口](quant/__main__.py) 保持在包根目录。策略通过 `from quant.api import combine` 引用[流程模块](quant/common/workflow.py)中的多输入接口。

| 模块 | 对应代码 | 主要职责 |
|---|---|---|
| 研究工作台 | [index.html](quant/web/index.html)、[research.js](quant/web/research.js) | 读取策略文件，生成参数表单，提交批次，按阶段展示 DAG、分片进度和报告 |
| 研究员视图 | [presentation.py](quant/web/presentation.py)、[catalog.py](factors/catalog.py) | 生成算子说明与调用示例，筛选浏览器可见的进度、错误和报告字段。完整诊断由命令行 show 查询 |
| HTTP 通信 | [http_server.py](quant/master/http_server.py)、[http_client.py](quant/client/http_client.py) | Uvicorn 监听端口，FastAPI 匹配接口、校验请求并调用后端函数。Launcher 和 Worker 通过 request 发起请求 |
| 批次管理与调度 | [research.py](quant/master/research.py) | 创建批次，登记机器容量，统计可领取任务，处理领取请求，区分节点等待原因 |
| 策略加载 | [strategy_loader.py](quant/common/strategy_loader.py) | 加载可信 Python 源码，检查 `STRATEGY` 是否提供 `prepare` 和 `workflow` |
| 计算流程 | [workflow.py](quant/common/workflow.py) | Master 通过 `Workflow.build` 记录阶段和输入依赖，Worker 通过 `run_stage` 组装数据并执行一个阶段的任务 |
| 任务规划 | [planner.py](quant/master/planner.py) | 合并同批策略的公共计算，按股票分区、日期区间或全局范围展开任务并连接依赖 |
| 图结构 | [graph.py](quant/master/graph.py) | 用 `TaskGraph` 表示节点和边，检查无效依赖及环，生成拓扑顺序 |
| 本机资源 | [resources.py](quant/client/resources.py) | 供 Launcher 和 Worker 查询进程容量与可用内存 |
| 进程管理 | [launcher.py](quant/client/launcher.py) | 检查本机资源，查询任务需求，有就绪任务时启动或补齐 Worker 进程 |
| 任务执行 | [worker.py](quant/client/worker.py) | 携带容量领取任务、读取输入、执行计算、提交结果或报告异常 |
| 任务对象 | [tasks.py](quant/common/tasks.py) | 用 `TaskSpec` 描述计划中的任务，用 `TaskAssignment` 和 `TaskLease` 表示已领取的任务和有效凭证 |
| 因子与组合计算 | [公共算子](factors/__init__.py)、[组合模板](factors/portfolio.py) | 登记可复用的公共算子，提供各策略独立执行的选股、持仓匹配和回测方法 |
| 数据库访问 | [repository.py](quant/data/repository.py) | 执行 SQL，管理批次、依赖和状态，在事务中分配任务、校验凭证并保存结果 |
| 文件访问 | [storage.py](quant/data/storage.py) | 校验数据清单，读取交易日和行情分区，读写 Parquet 文件 |
| 行情导入 | [brazil.py](quant/data/brazil.py) | 从 BovDB 归档提取股票日线，按股票分区，生成清单并登记数据版本 |

[数据库关系图 PNG](docs/assets/quant-er.png) · [矢量图 SVG](docs/assets/quant-er.svg) · [打印版 PDF](docs/assets/quant-er.pdf)

## 通信关系

### 工作台、Launcher 和 Worker 与 Master

以下业务接口使用 `Authorization: Bearer <令牌>`。每次请求由表中的发起方主动发送。

| 发起方 | HTTP 接口 | 发送内容 | Master 返回 |
|---|---|---|---|
| 工作台 | `GET /datasets`、`GET /stock-examples`、`GET /independent-examples` | 查询数据集或示例策略 | 可选数据版本或示例文件名和源码 |
| 工作台 | `POST /research/preview` | 数据集与策略配置 | 返回阶段、任务与依赖供预览，不创建批次 |
| 工作台 | `POST /runs` | 数据集编号 `dataset` 和 1 至 8 组 `strategies`，每组含 `source` 与可选的 `params` | 新批次编号 `run` |
| 工作台 | `POST /research/resume` | 原批次编号和可选的策略替换表 | 新批次编号、复用和待计算任务数 |
| 工作台 | `GET /runs` | 查询近期批次 | 最近 50 个批次以内的列表 |
| 工作台 | `GET /runs/{run}` | 批次编号 | 任务 `tasks`、依赖 `edges`、策略名称 `strategies` 和报告 `results`，报告键从 `s1/report` 起按提交顺序编号 |
| Launcher | `GET /research/demand` | 无请求体 | 运行中与就绪任务总数 `demand`、可领取任务数 `ready` |
| Worker | `POST /research/claim` | 机器名、Worker 名、进程槽位、槽位总数、可用内存 | `work` 和一项任务的说明、凭证、有效期与内存预算，或 `wait` |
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
3. Worker 空闲时携带本机容量主动领取任务。Master 检查前置任务和执行权限，Worker 直接读取行情、上游及策略。每次尝试写独立 Parquet 文件，仅在数据库确认当前执行凭证和有效期后发布引用。中断时已完成分片保留，未提交的分片重新计算。未发布的文件不会被下游引用，当前没有自动回收。
4. 本机 18 个股票分区、8 个日期分段的四个基础策略（不含轮换）中，清洗、次日收益、市场统计和五对因子与标准化共 14 个共享阶段。四个策略分别执行选股、持仓匹配、回测和报告，共 30 阶段。任务计数按分片展开，独立执行 592 个，合并后 257 个。

## 持久化边界

[基础表](quant/data/schema.sql) 和 [研究表](quant/data/research.sql) 共定义九张 MySQL 表。原始日线和中间表位于共享目录，行情按股票连续存放，因子面板以 `instrument_id`、`trade_date`、`value` 表达。

| 存储位置 | 内容与用途 |
|---|---|
| `datasets.source` | 数据集登记时的清单引用，格式为 `parquet:<哈希>` |
| `catalog/<哈希>.json` | 共享清单。按原顺序保存 `assets.stock` 分区列表，`calendar` 保存全部行情日期去重排序后的交易日历 |
| `runs` | 批次、实际行情版本 `dataset_version` 和本批日期分段 `date_ranges` |
| `research_selections` | 每份策略配置的源码、标题和参数，批次内从 0 编号 |
| `research_stages` | 每个阶段的函数、输入引用和拆分方式。`owner` 为首次定义它的配置编号，`uses_json` 列出所有使用者 |
| `tasks`、`research_task_specs`、`edges` | 任务状态、执行凭证、结果或文件引用、定义者、分片编号和依赖关系 |
| `research_hosts`、`task_rejections` | 机器容量和内存不足的退回记录 |

导入时，`storage.publish_manifest()` 从股票分区提取交易日并写入清单。Master 提交批次时通过 `storage.stock_layout()` 取得清单版本、按列表顺序生成的 `stock-1` 等分区映射及日历。`planner.build()` 用这些信息展开任务，只把日期分段和版本引用随策略计划保存。Worker 只有在阶段输入包含原始行情 `bars` 时才读取该版本的清单，使用同一顺序定位分区，用日历生成 `_previous_session`。

旧清单缺少 `calendar` 时，Master 生成新的带日历清单，原文件保持不变。此时新批次的 `dataset_version` 与 `datasets.source` 可能不同，Worker 以批次引用为准。Worker 只读取当前阶段、直接上游的分片方式及结果，执行私有方法时才读取该配置的源码和参数。

### 数据库故障和策略失败如何区分

- Master 每轮检查活动批次后等待 1 秒，无客户端时也会回收超时任务。每次领取的有效期固定，默认 300 秒。Worker 本地设置一次性计时器，到期退出。Launcher 发现空槽位后在有就绪任务时补齐进程。超时或计算错误累计达到 3 次后，该任务失败，其下游被阻塞，独立分支继续执行。
- [事务入口](quant/data/repository.py) 关闭自动提交。执行或提交异常时尝试回滚，清理连接后保留原始异常。若提交回执丢失，下一次写入会再次检查租约，已经完成的任务不能被旧凭证覆盖。
- [Worker](quant/client/worker.py) 对读取输入、提交结果、退回任务分别处理临时数据库错误。每次操作最多尝试 3 次，重试前分别等待 1 秒和 2 秒。提交重试复用原结果。日志记录主机、进程、批次、任务、操作、错误类型、错误码和尝试次数。
- 数据库重试耗尽或出现权限等不可重试错误时，Worker 通过 `/error` 上报 `category=database`。Master 仅在租约仍有效时标记失败并撤销本次领取计数。策略计算异常沿用最多 3 次任务尝试。若 Master 也无法记录错误，仍由原有租约超时机制处理，超时会计入任务尝试。

## 五个示例策略

五份源码都接收平台提供的行情。前四份复用 [Portfolio](factors/portfolio.py)，第五份 [Rotation](examples/subtasks/qlib_topk.py#L25) 自定义评分和调仓。表中的每个因子均已按当日有效股票做标准化，数字表示交易日窗口。任务数按 18 个股票分区、8 个日期段单独建图。

| 策略与源码 | 默认得分 | 高分股票的特征 | 任务 |
|---|---|---|---:|
| [动量](examples/subtasks/momentum.py) | 0.6 × 动量60 − 0.2 × 波动60 + 0.2 × 流动性20 | 近期涨幅较高，兼顾稳定性和交易活跃度 | 132 |
| [低风险](examples/subtasks/low_risk.py) | −0.6 × 波动60 − 0.4 × 贝塔252 | 波动小、市场敏感度较低；先汇总各分区日收益得到等权市场 | 125 |
| [反转](examples/subtasks/reversal.py) | 0.5 × 反转5 + 0.3 × 流动性20 − 0.2 × 波动60 | 短期相对跌幅较大，同时偏好低波动和高流动性 | 132 |
| [多因子](examples/subtasks/multi_factor.py) | 0.3 × 动量60 − 0.2 × 波动60 − 0.2 × 贝塔252 + 0.2 × 流动性20 + 0.1 × 反转5 | 中期强、短期回调，同时控制波动和市场敏感度 | 203 |
| [Topk-Dropout 轮换](examples/subtasks/qlib_topk.py) | 0.2 × 动量20 + 0.4 × 动量120 − 0.3 × 波动60 + 0.1 × 流动性20 | 同时考虑长短期趋势，按昨日持仓限制每日主动替换数量 | 152 |

**因子如何计算**　[公共算子](factors/__init__.py) 先剔除冲突键和无效价格，用巴西行情的 close / factor 或 A 股已调整的 close 计算价格，计算相邻交易日收益，单日收益超出 −50% 至 +100% 时置空。动量为窗口内复合收益，反转为其相反数，波动为日收益样本标准差，流动性为窗口内 amount 均值的自然对数。贝塔为个股与等权市场日收益的滚动协方差除以市场方差。每个因子按日减均值再除以标准差，保留有限值，按股票和日期内连接后加权。

**选股和结算**　前四份每天取分数最高的至多 30 只，同分按股票编号排序。轮换策略参考 [Qlib Topk-Dropout](https://qlib.readthedocs.io/en/latest/component/strategy.html)，从有评分的旧仓中优先保留仍在前 30 的股票，默认最多主动换出 2 只排名靠后的股票，再按分数补位。缺少评分的持仓退出候选池，另行补位。评分可按日期并行，轮换需按日顺序处理。此处复用调仓思想，未运行 Qlib 的模型训练和撮合引擎。

五份都在选股后匹配下一期收益，等权持有，按调仓前漂移权重计算单边换手，每单位换手扣 10 个基点，首次建仓计成本。报告包含累计收益、最大回撤、年化夏普、平均换手和末日持仓。缺失次日收益按零处理，未完整模拟公司行为、停牌、退市和成交约束。示例用于验证计算流程。

## 行情来源与 A 股接入

当前内置的 [brazil.py](quant/data/brazil.py) 校验指定版本的 [BovDB](https://doi.org/10.7910/DVN/TMB4IG) SQLite 归档，读取 price 与 ticker 表的股票日线，生成共享 Parquet 和版本清单。选择它是因本机已有固定样本和可复现的导入流程，便于控制性能对比中的数据变量。策略接口与调度器不限定国家。

[Qlib 采集目录](https://github.com/microsoft/qlib/tree/main/scripts/data_collector) 提供 [Yahoo 中国日线采集](https://github.com/microsoft/qlib/tree/main/scripts/data_collector/yahoo) 和 [沪深 300 等历史成分股工具](https://github.com/microsoft/qlib/tree/main/scripts/data_collector/cn_index)。后者提供股票池变动信息，价格还需另取。查阅时 [Qlib 首页](https://github.com/microsoft/qlib#data-preparation) 提示官方预制数据集暂时停用，另列社区来源。Yahoo 采集说明也提示中国境内访问限制。

[A 股转换脚本](scripts/prepare_qlib.py) 采用 cn_index 所用的中证指数公司名单和 [Qlib 社区日线](https://github.com/chenditc/investment_data/releases/tag/2026-12-16)，按交易日历偏移对齐全部十项日线。保留原始 factor 和 adjclose，close 沿用 Qlib 调整价。剔除无效收盘价，股票完整历史保留在同一分区。共享目录保存清单和明细，MySQL datasets 保存版本、清单引用、最新交易日、分区数和标的数。

[行情接口](quant/data/market.py) 统一了股票标识、代码、日期、开高低收、成交量、成交额、调整因子及歧义标志。DuckDB 展示日期为 DATE，策略沿用 ISO 日期字符串。字段类型随行情清单保存，工作台只展示字段名、类型和说明。

| 来源 | volume（成交量） | amount（成交额） | 额外保留的字段 |
|---|---|---|---|
| 巴西 BovDB | amount_stock | 原 volume（本币） | id_ticker、average、buy_offer、sell_offer、business |
| A 股 Qlib | 原 volume × 100，沿用调整口径 | 原 amount × 1000（元） | adjclose、change、vwap、qlib_volume、qlib_amount |

A 股的 qlib_volume、qlib_amount 保留换算前的数值。不同市场的调整因子按各自数据源解释，不能直接混用。原始行情与 clean 输出均使用 volume 表示成交量、amount 表示成交额。A 股保留原始 factor，收益率使用已调整的 close。策略可选填 market_fields，按需读取列并在预览时检查字段。

沪深 300、中证 500 使用 2026-12-17 固定成分股快照。它们是股票池，未还原逐日成分，历史回测存在前视与幸存者偏差。评估交易表现还需处理停牌、涨跌停、T+1 和费用规则。[复现步骤](README.md#A-股固定成分股行情)

## 接入约定

### 我该下载哪个文件？

每个策略只需上传一个 Python 文件。两种写法都使用同一套接口，选一份即可。

| 你想做什么 | 下载哪个文件 | 需要改哪里 |
|---|---|---|
| 自己写公式、安排计算步骤、决定每一步如何拆分 | **标准策略模板.py（推荐）** | 在同一个文件里修改参数、计算函数和 `workflow` |
| 沿用现成的选股和回测流程 | **因子选股示例.py** | 在末尾调整权重，上传后在网页调整窗口和持股数 |

因子选股示例对应 [momentum.py](examples/subtasks/momentum.py)。它调用平台已有的 [Portfolio](factors/portfolio.py)，里面已经写好了 `prepare` 和 `workflow`，无需再上传 `portfolio.py`。

### 标准策略模板怎么写？

下面是工作台标准模板。每份策略需导出 STRATEGY 对象，提供 prepare 和 workflow。count 和 summary 是这个示例自行定义的方法。

| 方法 | 输入 | 输出 |
|---|---|---|
| prepare | 一组参数字典 | 补全并校验后的参数字典 |
| workflow | 原始行情引用、参数 | 最终结果引用 |
| count | 同一日期段的动量表和波动率表、参数 | 两项因子同时有效的股票日期记录数 |
| summary | 各段计数列表、参数 | 总记录数报告 |

```python
from quant.api import clean, momentum, volatility, KEYS, combine

# 可选。使用 JSON 格式，最后一个右大括号顶格。
PARAMETER_SCHEMA = {
    "title": "动量与波动率覆盖统计",
    "fields": {
        "window": {"label": "窗口（日）", "type": "integer", "default": 60, "min": 2, "max": 504}
    }
}


class MyStrategy:
    title = PARAMETER_SCHEMA["title"]

    # 必需。输入一组运行参数，返回补齐默认值的字典。无参数策略可返回 {}。
    def prepare(self, params):
        if params.keys() - {"window"}:
            raise ValueError("本模板仅支持 window 参数")
        window = params.get("window", PARAMETER_SCHEMA["fields"]["window"]["default"])
        if type(window) is not int or not 2 <= window <= 504:
            raise ValueError("窗口须为 2 到 504 的整数")
        return {"window": window}

    # 必需。data 代表原始行情。m 和 v 都从 prices 开始，互相无需等待。
    def workflow(self, data, params):
        prices = data.apply(clean, by="partition")
        n = params["window"]
        m = prices.apply(momentum, by="partition", window=n)
        v = prices.apply(volatility, by="partition", window=n)
        both = combine(mom=m, vol=v)
        counts = both.apply(self.count, by="date")
        return counts.apply(self.summary, by="all")

    # 自定义方法。mom 和 vol 对应 combine 中的名字，都是该日期段的真实表格。
    def count(self, mom, vol, params):
        return mom.join(vol, on=KEYS, how="inner").height

    # 输入各日期段的整数列表。输出可直接展示的 JSON 报告。
    def summary(self, data, params):
        return {"有效记录数": sum(data)}


STRATEGY = MyStrategy()
```

### 一步计算怎么拆？

动量与波动率都使用 prices，可以并行。combine 给两路结果命名，count 必须等两路都完成后才能匹配。by 决定每次交给它多少数据。

| 这一步需要哪些数据 | 写法 | 例子 |
|---|---|---|
| 同一只股票的完整历史 | `by="partition"` | 把股票分组，每组独立计算 60 日动量 |
| 同一天的所有股票 | `by="date"` | 把交易日分段，每天在全市场选前 30 名 |
| 所有组的结果 | `by="all"` | 把各组的记录数加起来 |

原始行情先按股票分区处理。要按日期计算，上一步的表格需保留 ISO 格式的 `trade_date` 列。同一分组方式下，各组只读取对应组的结果。

### 上传前怎么检查？

1. 将策略保存为 UTF-8 编码的单个 `.py` 文件，大小不超过 256 KiB。依赖库需预装。预览和提交都会在服务器执行源码，只使用可信代码。
2. 在工作台选择行情，上传文件并检查参数。点击「检查并预览依赖图」，确认清洗、动量与波动率、计数和汇总的先后顺序。预览只建图，不执行回测。
3. 点击「开始计算」，到「计算画布」查看进度，在「回测报告」查看结果。若提示缺少策略入口，检查文件末尾的 `STRATEGY = MyStrategy()` 是否顶格书写，类名是否一致。

### 扩展策略时的接口细节

- **网页参数。** `PARAMETER_SCHEMA` 可选，省略时在网页填写 JSON。声明时使用双引号、无尾逗号的 JSON 字典，多行结束大括号顶格。`fields` 每项提供 `label`、`type`、`default`，可提供 `min`、`max`、`help`。支持 `integer`、`integers`、`number`、`text`。在 `prepare` 中重新校验，返回可用 JSON 表示的字典。
- **建图和执行。** Master 调用 `workflow` 时只记录依赖，不能按尚未算出的值判断条件。没有被最终结果用到的步骤会被裁剪。Worker 会重新创建策略对象，自定义函数应从输入和 `params` 取值，避免依赖建图时临时写入的属性。
- **多个输入。** 单个输入通过 `data` 传入。多个输入用 `from quant.api import combine`，再写 `combine(a=x, b=y).apply(self.compare, by="all")`。对应函数签名是 `compare(self, a, b, params)`。也可以在 `workflow` 末尾直接返回 `combine(a=x, b=y)`，保留两份结果。
- **数据格式。** 未声明 `market_fields` 的自定义方法默认接收该市场的全部行情列。跨组汇总时，Polars DataFrame 会拼成一张表，普通 JSON 值会组成列表，全局值直接传递。最终报告应能用 JSON 表示，避免使用存储保留键 `parquet`。
- **公共计算。** [公共函数](factors/__init__.py) 在 `OPERATORS` 中登记计算范围和版本，使用时按规定选择 `by` 并显式传入窗口等参数。改变算法须递增版本。研究员自定义的方法即使同名也不会自动共享。
