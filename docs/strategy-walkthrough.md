# 一份策略从上传到出报告

第一次看，读完前三节就能对照工作台预览图。想改某个函数时，查[逐函数索引](functions.md)。想直接观察多 Worker 和计算复用，跳到[试跑记录](#demo)。

## 1　谁在什么时候做什么

```mermaid
flowchart TD
  A["python -m quant serve"] --> B["Master 等待 HTTP 请求"]
  A --> C["默认同时启动本机 Launcher"]
  U["研究员上传 .py"] --> F["浏览器提取参数表单，收集源码和参数"]
  F -->|预览或提交| B
  B --> P["读取数据清单，加载策略，调用 prepare"]
  P --> W["调用 workflow，记录每一步的输入来源"]
  W --> G["合并公共步骤，展开分片，校验 DAG"]
  G -->|预览| V["浏览器画图，到此结束"]
  G -->|正式提交| DB[("MySQL 保存批次、任务和边")]
  DB -->|返回批次编号| F
  C -->|有待算任务和可用内存| K["Worker 主动领取任务"]
  K --> Q["Master 查找所有上游已成功的任务"]
  DB --> Q
  Q -->|领取成功| E["Worker 读取输入，执行一个分片"]
  S[("共享 Parquet 行情和中间表")] --> E
  E -->|写入表格| S
  E -->|提交结果或文件引用| DB
  E --> K
  DB --> D["Master 按批次返回状态、错误和报告"]
  D --> R["浏览器显示进度与报告"]
```

[main()](../quant/__main__.py) 负责启动服务。它用 create_app 注册 FastAPI 接口，再由 Uvicorn 监听请求。接下来有两个入口，一边是研究员点击按钮，另一边是 Worker 来领任务。**两边靠同一个批次编号和数据库里的任务状态接上。**

浏览器请求的核心内容如下，source 实际是完整源码。

```json
{"dataset":"brazil-v1","strategies":[{"source":"…","params":{"window":20}}]}
```

[前端](../quant/web/research.js) 只读取参数声明。点预览后，Master 的 [POST /research/preview](../quant/common/network.py) 调用 [preview](../quant/master/research.py)，返回策略名、任务和边。正式提交调用 submit，重新建图并写库，先返回 run 编号。两次都执行文件顶层代码、prepare 和 workflow。只使用可信文件，避免在这些位置写文件、发送请求或依赖随机状态。预览通过也不能保证实际行情列和计算公式一定有效。

## 2　研究员只需要提交什么

从工作台下载**标准策略模板**。每份策略是一个 UTF-8 Python 文件，最多 256 KiB。研究员可以复用已安装的库，平台不收集本机其他 Python 文件。行情、分片、计算机器由平台负责。每批 1 到 8 组配置。

| 文件里的内容 | 谁调用，输入是什么 | 应当返回什么 |
|---|---|---|
| 必需的 STRATEGY | 平台执行源码后按这个固定名称取对象 | 例如文件末尾写 `STRATEGY = MyStrategy()`，对象须提供下面两个方法 |
| prepare(self, params) | Master 传入一组参数字典，未提供时为 {} | 补齐默认值、校验范围后返回 JSON 字典。无参数时返回 {}。错误用 ValueError 说明 |
| workflow(self, data, params) | Master 传入行情引用和 prepare 的结果 | 最终步骤引用，或 combine 组成的多个具名结果引用 |
| 自定义计算方法 | Worker 传入真实数据和 params。单输入形参叫 data，多输入按 combine 的名字接收 | 中间表用 Polars DataFrame，小结果可用 JSON。最终报告返回 JSON 可表示的值 |
| 可选的 PARAMETER_SCHEMA | 浏览器读取 JSON 格式的字典，末尾大括号顶格 | 自动生成表单。省略时直接填 JSON。可用 integer、integers、number、text |

**模板的核心在这七行。** 下面和工作台的下载文件一致。

```python
def workflow(self, data, params):
    prices = data.apply(clean, by="partition")
    n = params["window"]
    m = prices.apply(momentum, by="partition", window=n)
    v = prices.apply(volatility, by="partition", window=n)
    both = combine(mom=m, vol=v)
    counts = both.apply(self.count, by="date")
    return counts.apply(self.summary, by="all")
```

```mermaid
flowchart LR
  X[原始行情] --> P[清洗]
  P --> M[动量]
  P --> V[波动率]
  M -->|mom| C[按日期段匹配并计数]
  V -->|vol| C
  C --> S[汇总计数]
  S --> R[报告]
```

- **先后顺序看输入。** m 和 v 都取 prices。虽然 v 写在 m 后面，计算 v 无需等待 m。若把第二条分支改为使用 m，就会多一道依赖，还需要检查 m 的输出列是否满足下游要求。
- **汇合看参数名。** combine 只是给两份输入命名。真正把两张表按股票编号和日期匹配的是 count(self, mom, vol, params) 中的 join。某段里同一股票同一天两个因子都有效才计一次。
- **终点看 return。** 如果只返回 counts，汇总不会执行。没有通往最终结果的步骤会被删去。需要多个报告字段可以在 summary 中返回字典。
- **声明与执行分开。** 写 `apply(self.count, ...)`，不要提前调用 count。建图时 data 只能用作引用。根据窗口参数决定要不要添加某一步是可行的，根据未来表格行数判断要放在 Worker 的计算方法中。Worker 可能重新加载策略，不能依赖建图时临时写进 self 的值。

### 数据到底长什么样

clean 输出股票编号、日期、代码、成交量 volume、成交额 amount 和收益率 ret。如需直接读取成交量和成交额，在策略类上声明 `market_fields = ["volume", "amount"]`，通过 `data.apply(self.compute, by="partition")` 使用这两列。动量与波动率分别输出 instrument_id、trade_date、value 三列。count 返回一个整数。假设两个日期段分别返回 120 和 80，summary 收到 [120, 80]，给出 `{"有效记录数":200}`。这里的单位是股票与日期的组合数。

## 3　Master 怎样推导出任务执行顺序

1. [strategy(source)](../quant/common/strategy_loader.py) 执行源码并取得 STRATEGY。[planner.build](../quant/master/planner.py) 逐份调用 prepare，再把对象交给 Workflow。
2. [Workflow.build](../quant/common/workflow.py) 从 `DataRef(当前流程, "bars")` 开始，调用研究员写的 workflow。每次 apply 都让 add 向步骤表写一行，然后返回一个只带流程和步骤编号的 DataRef。combine 先收集多个引用，下一次 apply 才增加节点。
3. 例如 m 是 stage-2，v 是 stage-3。计数步骤的 inputs 是 `{"mom":"stage-2","vol":"stage-3"}`。平台从 report 倒查引用，保留用到的步骤。正式规划时将各策略的本地编号映射到整批编号。
4. 公共函数在 [OPERATORS](../factors/__init__.py) 登记。数据版本、函数及版本、拆分方式、上游映射、选项都相同才合并。改显示名称不会改变计算。私有方法即使重名也分开跑。
5. _expand 展开各分片。相同的局部范围只连同一片，跨范围或全局汇总连接该上游的所有分片。原始行情先按股票处理。日期范围由交易日历切成最多 8 段，按日期读股票分片时用 trade_date 过滤。跨片表按行拼接，普通 JSON 跨片值组成列表。
6. [TaskGraph](../quant/master/graph.py) 校验节点、重复边和缺失的上游，用拓扑排序检查环并生成优先顺序。[claim_task](../quant/data/repository.py) 每次只在已就绪任务中按优先号选一项。前一个编号还没结束时，独立的后续任务照样能被领取。

| 两个股票分区 A、B，两个日期段 1、2 | 任务数 | 要等谁 |
|---|---:|---|
| 清洗 | 2 | 各自读原始行情 |
| 动量、波动率 | 4 | A 的两个任务只等清洗 A，B 同理 |
| 按日期段计数 | 2 | 每段都需 A、B 两个分区的两种因子，共 4 个上游 |
| summary | 1 | 两个日期段的计数 |
| report | 1 | summary 返回的字典 |

所以界面看到的 **6 个阶段** 在这个例子里共展开成 **10 个任务**。图上双边框表示多份配置使用同一阶段。一个阶段内可以同时有已完成、运行中和等待中的任务。

### Worker 怎么知道什么时候可以继续

[Launcher](../quant/client/launcher.py) 登记进程槽位和可用内存。[Worker](../quant/client/research_worker.py) 领到任务和临时凭证，读计划及上游结果，调用 run_stage。公共方法按登记号和版本查找，私有方法按名字调用策略实例。表格写共享目录，文件引用或小结果经 finish_task 写回 MySQL。后续 Worker 在下一次领取时发现依赖已满足。

- 一般计算异常或领取凭证超时，累计领取达 3 次后标记 failed。_recover 沿依赖边把下游标记为 blocked。其他分支可继续。内存不足退回单独记录，不消耗重试次数。
- 如果上传源码、参数或图本身有错误，建图即中止，整批不会创建。运行中某个共享因子失败，则所有依赖它的报告都受影响。
- 任务表只显示 ready 还不代表立即有空闲 Worker。登记过期、内存预算不足、其他批次占用机器都可能延迟领取。

<a id="demo"></a>
## 4　用真实行情比较两组 Topk-Dropout 策略

[可上传文件](../examples/subtasks/qlib_topk.py) 参考微软 Qlib 的 [Topk-Dropout 规则](https://qlib.readthedocs.io/en/latest/component/strategy.html) 与[调仓源码](https://github.com/microsoft/qlib/blob/main/qlib/contrib/strategy/signal_strategy.py)。Qlib 提供[行情采集脚本](https://github.com/microsoft/qlib/tree/main/scripts/data_collector)和[数据格式文档](https://qlib.readthedocs.io/en/latest/component/data.html)，原项目采用 .bin 等文件组织行情。本次在平台实现调仓规则，行情继续用 [BovDB](https://doi.org/10.7910/DVN/TMB4IG) 的 SQLite 归档，便于在同一数据版本下比较并行效果。

```mermaid
flowchart TD
  C[清洗] --> A[20 日动量]
  C --> B[120 日动量]
  C --> V[60 日波动率]
  C --> L[20 日流动性]
  C --> F[次日收益]
  A --> ZA[标准化]
  B --> ZB[标准化]
  V --> ZV[标准化]
  L --> ZL[标准化]
  ZA & ZB & ZV & ZL --> S1[配置一评分]
  ZA & ZB & ZV & ZL --> S2[配置二评分]
  S1 --> R1[按日轮换上限 2]
  S2 --> R2[按日轮换上限 10]
  R1 & F --> M1[匹配收益并回测一]
  R2 & F --> M2[匹配收益并回测二]
```

四个因子各自标准化后按 0.2、0.4、−0.3、0.1 加权。持仓目标 30 只。比如昨日持有 A、B，今日排序为 C、D、A、B，目标 2 只、每日主动替换 1 只。保留排名更高的旧仓 A，以 C 换出 B。次日从 A、C 接着算。所以评分可按日期段并行，轮换须按时间顺序处理。次日收益只在选股完成后用于结算。

**如何复现**　按 [README](../README.md) 启动平台。选 brazil-v1，上传一次 examples/subtasks/qlib_topk.py，勾选「批量填写参数（JSON）」，填入下列数组。先预览，再开始计算。两个报告按输入顺序对应 drop 2 和 10。

```json
[{"drop":2},{"drop":10}]
```

本机行情覆盖 1995-01-02 至 2024-06-28，1,938 个股票标识、7,301 个交易日、18 个股票分区和 8 个日期段。单份 15 个阶段、152 个任务。两份同批 20 个阶段、164 个任务、788 条边。两份各跑需 304 个任务，共省 140 个。具体是 6 个按股票分区的公共阶段 × 18，加 4 个标准化阶段 × 8。两份策略各自保留 8 个评分任务以及轮换、匹配、回测、报告各 1 个。

| 本机试跑 | 任务完成 | 提交至观测完成 | 本地批次编号 |
|---|---:|---:|---|
| 1 个 Worker | 164/164 | 16.52 秒 | ace13d86d6274adc89af71e2ef7b8b2e |
| 3 个 Worker | 164/164 | 7.30 秒 | 67f0abadd2754f26b1578e0e97654bff |

本次约 2.26 倍。通过本机 HTTP Master、Launcher、Worker、MySQL 和共享 Parquet 跑通。每个 Worker 设置 POLARS_MAX_THREADS=1，租约 60 秒。比较时一次只启动一个 Launcher，将 QUANT_WORKER_CAPACITY 分别设为 1 和 3。计时包含提交、启动 Worker 和写入结果，以约 1 秒间隔查询，先单后多，各跑一次，缓存和轮询会影响结果。基线也是合图后的平台运行，没有测直接调用策略的耗时。两次每组的报告内容一致，各含 7,180 个回测日。

**适用范围**　这是计算演示。没有运行 Qlib 的预测模型与撮合引擎。简化版使用平台等权回测，缺少有效评分的持仓退出候选池并另行补位，可能超出主动替换上限。轮换只遍历有评分的日期，整日无评分时回测记空仓，下一有评分日沿用上次有评分的候选持仓。缺失次日收益按零处理，未完整模拟公司行为、停牌、退市和成交限制。行情源字段定义见 [BovDB 项目](https://github.com/Ginfofinance/BovDBrepository)。报告用于核对计算一致性。
