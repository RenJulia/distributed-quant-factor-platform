# 股票因子计算工作台

研究员选一个行情版本、添加 1 至 8 份 Python 策略配置，点击「开始计算」。同批策略共用一张 DAG，双边框标记共享阶段。大图默认折叠结构相同的并行阶段。悬停可高亮上下游，点击节点可查看分片、执行机器和错误。在侧栏点阶段名称只查看其分片，关闭即可回到原图。点「展开所有分组」查看原始阶段依赖，点「重新合并分组」返回概览，放大后可用缩略图定位。导出 PNG 保留当前分组方式。图上减少的任务数按各策略单独建图之和计算，耗时还受机器与存储影响。批次用时从数据库创建批次算至批次结算，未结束时算至当前。答辩实验从提交请求前算至报告入库被检测到，包含建图。

[分片、故障续算、双节点部署与 FastAPI](docs/recovery.md) · [四个场景与历史批次演示](docs/demo.html) · [从上传到报告的流程图与策略接口](docs/strategy-walkthrough.md) · [逐函数输入输出](docs/functions.md) · [Topk-Dropout 试跑与复现](docs/strategy-walkthrough.md#demo)

## 先看自己要做什么

| 目的 | 使用哪些文件 |
|---|---|
| 安装平台或运行测试 | 只需 [requirements.txt](requirements.txt) 一份依赖清单 |
| 在第一台电脑上启动平台 | [本机启动](#本机启动)使用 `.env` 和 [compose.yaml](compose.yaml) |
| 给已有平台加一台电脑 | 选择一个启动脚本。Mac 用 [start-client.command](start-client.command)，Windows 用 [start-client.cmd](start-client.cmd)。两者都读取同一份 `client.env` |
| 编写策略 | 从[标准策略模板](docs/标准策略模板.py)开始，参考 [examples](examples/) |
| 看进度和实测记录 | [PROGRESS.md](PROGRESS.md) 汇总批次和结果，[演示页](docs/demo.html) 展示图表 |

## 代码目录

| 目录 | 用途 |
|---|---|
| [quant/api.py](quant/api.py) | 研究员统一导入公共函数、列名、combine 和回测模板 |
| [quant/master/](quant/master/) | Master 创建批次、合并策略、构建 DAG 和调度任务 |
| [quant/client/](quant/client/) | Launcher 管理本机进程，Worker 领取和执行任务 |
| [quant/common/](quant/common/) | HTTP 通信、任务对象、策略加载与计算流程 |
| [quant/data/](quant/data/) | MySQL 读写、建表脚本、行情导入与 Parquet 文件访问 |
| [quant/web/](quant/web/) | 工作台页面、脚本和 Cytoscape.js |
| [scripts/](scripts/) | 启动 Client、检查连接、准备行情与验证故障场景 |
| [tests/](tests/) | [五组自动化测试](#运行测试)，日常使用平台无需打开 |
| [docs/](docs/) | 演示页、使用指南、源码手册。配图和数据库关系图集中在 [assets/](docs/assets/) |
| [factors/](factors/) 与 [examples/](examples/) | 公共算子、组合计算模板和示例策略 |

[命令入口](quant/__main__.py) 与配置仍在 `quant/` 下。策略需要合并多个输入时使用 `from quant.api import combine`。项目根目录的 `data/` 存放本地行情和计算结果，与存放读写代码的 `quant/data/` 分开。

## 给现有 Master 新增一台 Client

新电脑安装相同版本代码和依赖，挂载主机的 `data/shared` 后，双击 [start-client.command](start-client.command)（Mac）或 [start-client.cmd](start-client.cmd)（Windows）。首次运行会生成 `client.env` 并退出。按[双机部署指南](docs/recovery.md#换成真正的两台电脑)填写凭证、地址和共享路径，保存后再次双击即可。Linux 可运行 `sh start-client.command`。无需在新电脑上建库或导入行情。

## 本机启动

使用 Python 3.11 以上版本、Docker Compose 和 MySQL 8.4。在项目根目录执行以下命令。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m quant.configure
docker compose up -d db
```

等 MySQL 就绪后首次初始化。将 [BovDB 1.1 的 SQLite 归档](https://doi.org/10.7910/DVN/TMB4IG) 放在 `data/bovdb/10551779.db`。导入器校验固定版本 MD5，只读取 price 表中 ticker.id_type=1 的 SHARES 日线。

```sh
python -m quant init
python -m quant brazil brazil-v1
POLARS_MAX_THREADS=1 QUANT_WORKER_CAPACITY=3 python -m quant serve
```

已导入的版本跳过前两步。数据库使用 Compose 项目 quant-stocks，默认本机端口 33317，和旧库分离。已有共享目录可用 `python -m quant brazil 新编号 --manifest parquet:清单哈希` 注册，不覆盖已有编号。

启动后可查看 [FastAPI 交互文档](http://127.0.0.1:8767/docs) 和 [OpenAPI 接口定义](http://127.0.0.1:8767/openapi.json)。

打开 [工作台](http://127.0.0.1:8767/)，输入本机 .env 中的 QUANT_TOKEN，连接 Master，选择已登记的行情，点击「载入示例策略」并提交。也可以多选 examples 目录里的文件。所有进程须安装同版代码，使用同一 MySQL、令牌与共享读写目录（默认 data/shared，可设置 QUANT_DATA_ROOT）。异机部署按[双机指南](docs/recovery.md#换成真正的两台电脑)配置。仅向可信内网及可信研究员开放，上传源码会在 Master 和 Worker 执行。

## 执行记录与日志

从「新建计算」上传可信的 Python 策略或载入示例，选中文件设置参数。预览后可直接提交。左侧选中批次后，以下页面共用该批次。

- **计算画布** 默认显示全局图，可切到单份策略、展开分组或切换原大小。点击节点查看分片、所属 Worker 及失败原因。批次结束后可从失败分片替换策略并创建续算批次。
- **资源监控** 可按 Client、Worker 和时段查看 CPU 与常驻内存。图下方是各进程的任务统计。机器上报的可用内存是调度预算，与进程实际占用分开显示。
- **任务明细** 可按机器、进程、状态、策略或任务编号筛选。每项任务按最后一次分配归属，未领取和复用的任务不计入 Worker 工作量。尝试次数不含独立的数据库重试。
- **回测报告** 汇总已完成的报告，展示累计收益、回撤、换手和持仓等结果。自定义输出保留原有展示方式。

升级时等在算批次结束，同步重启 Master 和各 Launcher。Master 自动尝试创建 MySQL 表 `worker_samples`，如无建表权限可由管理员执行 [monitoring.sql](quant/data/monitoring.sql)。采样异常不会阻断任务调度。

Launcher 约每秒采集子进程的 CPU 和 RSS，首次读数只建立 CPU 基线。100% 对应一个逻辑核心，进程可能超过 100%。采样按参与的活动批次保存，多个并发批次共用进程时不能把资源消耗拆分到单个任务。时间以 Master 数据库接收时刻相对批次创建时刻计算。每批最多展示最新 12,000 条，采样随批次删除。旧批次、单独启动的 Worker 及过短批次可能无采样，任务记录仍可查询。

每个任务每次尝试默认最多运行 300 秒，包含读取输入、计算和提交结果。长任务可在启动时使用 `python -m quant serve --task-timeout 900`（兼容 `--lease`，范围 2 至 3600 秒）。升级前先等当前批次结束，再同步重启 Master 和各台 Launcher。

默认在各台机器的项目目录 `logs/` 中记录运行日志。可通过 `QUANT_LOG_DIR` 更换目录、`QUANT_LOG_DAYS` 设置归档保留天数（默认 14）。修改配置后重启对应进程。日志在本地时间跨日后的首次写入时轮换，归档名附加日期。各日志在启动和轮换时清理过期归档。

| 日志文件 | 主要内容 |
|---|---|
| `master.log` | 服务启动、批次创建、任务分配、过期租约与错误上报 |
| `host-机器名/launcher.log` | 机器容量、进程启动与退出、查询任务需求异常 |
| `host-机器名/worker-槽位号.log` | 领取、计算、完成耗时、拒绝、数据库重试及异常堆栈 |

用批次号和任务名关联各文件，进程重启后可通过 PID 区分。日志可能包含策略异常细节，限运维人员查看。网页仅显示任务摘要，不读取原始日志。多机运行时在各执行机上查阅相应日志。

## A 股固定成分股行情

工作台可选「沪深300-固定池20261217」或「中证500-固定池20261217」。日期是成分股名单快照日，日线截至 2026-12-16。历史区间沿用固定名单，可能产生前视偏差和幸存者偏差。适用于策略计算与性能演示，不能据此评价历史指数表现。

在新环境复现这两份数据时，使用原始快照。下列文件放在本地 `data/qlib/`，大文件不随 Git 提交。

- [Qlib cn_index](https://github.com/microsoft/qlib/blob/main/scripts/data_collector/cn_index/collector.py) 所用中证指数公司 [000300.xls](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls) 和 [000905.xls](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000905cons.xls)。这两个地址会更新，重下时核对日期并使用新的数据集编号。
- [社区日线归档 qlib_bin.tar.gz](https://github.com/chenditc/investment_data/releases/tag/2026-12-16) 及同版 [GitHub 发行信息](https://api.github.com/repos/chenditc/investment_data/releases/tags/2026-12-16)，将发行信息保存为 release.json 用于 SHA256 校验。

```sh
python -m pip install --target data/qlib/deps xlrd==2.0.2
PYTHONPATH=data/qlib/deps python -m scripts.prepare_qlib
```

脚本仅生成共享文件与清单。输出每行依次为指数代码、名单日期、标的数、行数和清单引用。对每个新版本执行 `python -m quant brazil 新编号 --manifest parquet:清单哈希`。此入口带 --manifest 时直接验证并登记已有清单，跳过巴西归档导入。已登记版本可直接选择。

## 中证 500 固定池的 1 分钟行情

在「新建计算」选择「中证500-固定池20261217-1分钟-202201至202608」，可选下节的分钟 Alpha158，或载入 [分钟量价轮动](examples/subtasks/minute_rotation.py) 后预览。示例从分钟线计算日内动量、波动、尾盘成交占比和收盘价相对成交均价的偏离，用上一交易日的信号每日选股。原有日线策略请继续搭配日线数据集。

分钟数据来自 [neigezhu 的 A 股 1 分钟归档](https://huggingface.co/datasets/neigezhu/china-a-share-1min-ohlcv)。本机版本取 2022-01-04 至 2026-08-06，排除归档末尾不完整的 8 月 7 日。固定池共 500 只股票，1,112 个交易日，129,325,902 行。449 只覆盖全部交易日，其余按实际记录保留，不填补缺失日期。名单快照晚于回测区间，仅用于工程验证。

自定义策略在 `market_fields` 声明 `timestamp`，先用 `by="partition"` 处理分钟线。时间戳为北京时间，正常每日含 09:30 开盘记录共 241 条，价格未复权，成交量为股，成交额为元。仅在 15:00 原始收盘价与 Qlib 日线还原价相差小于 0.005 元时提供 `adjusted_close`。536,622 个股票交易日中 535,459 个核对通过。示例按复权价计算隔日收益，缺失收益沿用平台零收益处理。

复现时先完成上节日线准备，保留其输出到 `data/qlib/manifests.txt`。在仓库根目录执行以下命令。下载脚本跳过已有文件，清单记录每只股票的文件摘要及覆盖情况。登记时使用与名单和区间一致的新编号。

```sh
PYTHONPATH=data/qlib/deps python -m scripts.download_minute
PYTHONPATH=data/qlib/deps python -m scripts.prepare_minute "$(awk '$1=="000905"{print $5}' data/qlib/manifests.txt)"
python -m quant brazil 中证500-固定池20261217-1分钟-202201至202608 --manifest "$(cat data/minute/manifest.txt)"
```

### 分钟 Alpha158 多周期轮动

选择「分钟 Alpha158 · 5 个窗口与 158 个特征」载入 [策略源码](examples/subtasks/minute_alpha_rotation.py)。参考 [Qlib Alpha158DL](https://github.com/microsoft/qlib/blob/main/qlib/contrib/data/loader.py) 的特征类别，改用交易分钟窗口和等权截面排名。没有训练模型。每个窗口只取当日收盘前的交易分钟，09:30 记录作为全天窗口首个收益率的基准。

| 分支 | 每股每日特征数 | 计算内容 |
|---|---:|---|
| 全日形态 | 13 | 实体、上下影线、振幅、上午与下午收益、尾盘量占比、活跃度 |
| 5、15、30、60、240 分钟 | 每个窗口 29 | 趋势与方向 7、区间位置 8、风险 6、成交量与流动性 8 |

每个股票分区只读一次行情，在内存中计算全日形态、五个窗口、滞后信号和复权收益。按日期分区时，仅使用滞后特征排名，选股后再匹配收益。63 个股票任务、8 个日期任务、1 个回测和 1 个报告任务共 73 个任务，513 条依赖边。旧版为 522 个任务，行情分区读取由 378 次减少到 63 次。

全池保留实际有数据的股票。T 日以 T−1 交易日特征打分，两天均须有成交，T 日须有已核对的收盘价。各特征先统一偏好方向，按日排名取均值，分数相同按股票代码排序。默认取前 30 只等权持有，计算 T 到下一交易日的复权收盘收益，按换手扣 10 个基点。缺失次日收益按平台默认计零，不提前据此剔除股票。样本为事后固定池，使用当日收盘可用性并假设收盘成交，未模拟涨跌停与实际撮合，仅用于计算实验。

运行 `python -m scripts.benchmark_minute` 在独立临时 MySQL 中逐次启动 1、2、4、8 个 Worker（本机需已有 mysql:8.4 镜像）。结果保存至 `data/minute/alpha158-optimized.json`。每档有效计时一次，计时从提交到取得报告，包含 Worker 启动和读写，未清理系统缓存。检查实际领取任务的进程数、无失败或重试以及整份报告相同。若存在 `data/minute/direct-1.json`，还会核对行情版本、单线程设置和回测报告。临时批次不会出现在正式工作台中。

[优化前后对照](docs/分钟Alpha158优化前后对照.csv)使用同一台 Apple M2（8 核、16 GB），一个 Launcher，每个 Worker 一个 Polars 线程。沿用同一行情和计算函数的 Direct-1 基线，启动 Python 至生成报告三轮中位数 34.1108 秒。加速比为基准耗时除以本档耗时。保留[旧版实测](docs/分钟Alpha158并行实测.csv)。

| Worker | 优化前（秒） | 优化后（秒） | 相对 Direct-1 | 相对新版单 Worker |
|---:|---:|---:|---:|---:|
| 1 | 148.67 | 47.14 | 0.72× | 1.00× |
| 2 | 79.39 | 26.57 | 1.28× | 1.77× |
| 4 | 50.23 | 19.84 | 1.72× | 2.38× |
| 8 | 44.88 | 17.37 | 1.96× | 2.71× |

### DBeaver 分钟视图

在「A股行情 (DuckDB)」连接刷新 main 下的视图。「中证500_1分钟」展示原始分钟线，「中证500_分钟覆盖」按股票显示有效天数与缺口。后两张策略视图固定指向一次正式计算，因子日期表示用于选股的日期，特征已滞后一个交易日。

```sql
SELECT * FROM "中证500_分钟覆盖" ORDER BY missing_days DESC;
SELECT * FROM "中证500_1分钟"
WHERE instrument_id='SH600004' AND trade_date=DATE '2026-08-06' ORDER BY "timestamp";
SELECT * FROM "分钟Alpha158_选股" WHERE trade_date=DATE '2026-08-06' ORDER BY score DESC;
SELECT * FROM "分钟Alpha158_因子" WHERE trade_date=DATE '2026-08-06' LIMIT 20;
```

关闭 DBeaver 连接后，在装有可选 Python 包 `duckdb` 的环境中运行 `python -m scripts.minute_views --run 正式批次号` 可更新四个视图。省略 --run 只重建行情视图。视图直接引用共享目录中的 Parquet 文件，移动文件或清理关联批次会影响查询。

## 行情数据字典

连接工作台，选择行情后点「查看行情数据字典」。在策略类声明 `market_fields = ["open", "close", "volume", "amount"]`，再在 `workflow` 里用 `data.apply(self.compute, by="partition")` 读取。平台自动带上股票标识和日期，预览时会检查声明的字段。字典内有一份可运行的示例。

原有三份日线行情中 `volume` 表示成交量，`amount` 表示成交额。`clean` 同时保留这两列，流动性及成交额放大策略使用 `amount`。省略 `market_fields` 时自定义方法可读取全部行情字段。已有自定义策略如果曾用 `volume` 计算成交额，请改用 `amount`，并同步更新 Master 和 Worker。

本机 DBeaver 的「A股行情 (DuckDB)」连接使用 `data/行情浏览.duckdb` 中的「沪深300」「中证500」「巴西股票」视图。视图引用本机这次导入的分区文件，换机器、移动目录或重新导入时要同步更新视图。历史批次始终使用自己的行情清单。

## 共享数据清单

每个股票数据版本在 `data/shared/catalog/` 下有一份按内容哈希命名的 JSON 清单，保存股票分区列表和从行情提取的交易日历。多个批次共用同一份清单。MySQL 的 `runs.dataset_version` 和 `runs.date_ranges` 保存本批清单引用和日期分段。`research_selections` 保存策略配置，`research_stages` 保存计算阶段。

升级时请让 Master 和 Worker 同步使用新版代码，并确保 Master 能写入共享清单目录。已有的 `brazil-v1` 无需重新导入。首次提交时，若原清单缺少交易日历，Master 会生成带日历的新清单并把它的版本号写入新批次，保留原清单、数据集登记和历史批次。备份或迁移时请连同共享目录一起保留。

## 场景一：三份互不依赖的策略

在工作台选择沪深 300，点「选择文件或拖到这里」，同时选择 [examples/independent](examples/independent/) 下的三个 .py 文件，点「检查并预览依赖图」。选择「带子任务」后点「载入示例策略」，可加载 [subtasks](examples/subtasks/) 下的五份示例，适合观察公共计算复用。

| 策略 | 每日选股依据 |
|---|---|
| [成交额放大](examples/independent/activity.py) | 当日成交额除以前 20 日平均成交额，优先比值高的股票 |
| [低下行风险](examples/independent/downside.py) | 最近 60 日将正收益置零，优先选收益均方根小的股票 |
| [上涨频率](examples/independent/up_days.py) | 按最近 40 日中正收益交易日占比从高到低排列 |

三份策略只共用行情版本和[模板代码](factors/independent.py)，各自读取分区并清洗，各自选股、等权回测和出报告。默认每日取前 30 名，换手成本 10 个基点。每个文件单独上传也能运行。复制模板到其他机器时需要同步 factors 下的代码。

```text
成交额放大备数 × 10 → 成交额放大选股回测 → 报告 A
低下行风险备数 × 10 → 低下行风险选股回测 → 报告 B
上涨频率备数   × 10 → 上涨频率选股回测   → 报告 C
```

以本机沪深 300 的 10 个分区为例，每个策略在自己的分区备齐后，由一个 Worker 执行完整的选股回测。预览图应有三条互不相连的分支，零共享阶段。各分区准备和报告也由平台动态调度，不保证整条分支由同一进程执行。详见[场景一实测](PROGRESS.md#独立策略实测)。

## 为什么特征多，图上的节点却少？

在中证 500 固定池选择「联合演示」，载入三份策略后预览。旧 106 特征版本可以打开[本机历史批次](http://127.0.0.1:8767/#run=0cfed0e625c84b9da319446807281c57)或[高清阶段图](docs/assets/rotation-dag.png)。

| 策略 | 计算阶段 | 分片任务 | 任务间依赖 |
|---|---:|---:|---:|
| [日频 Alpha158 轮动](examples/subtasks/alpha_rotation.py) | 8 | 67 | 297 |
| [Topk-Dropout](examples/subtasks/qlib_topk.py) | 15 | 140 | 651 |
| [市场风格轮动](examples/subtasks/regime_rotation.py) | 46 | 477 | 2475 |
| 联合计算 | 57 | 524 | 2815 |

Master 记录 workflow 中的 apply 调用，再加一个报告阶段。股票分区、日期分片、全局计算在这份行情上分别产生 16、8、1 个任务。158 个特征的循环在 Worker 的 compute 内部。TopK 在 workflow 中为每条因子分支分别登记计算和标准化。两者的任务数无法直接衡量计算量。

市场风格轮动按动量、反转、波动、流动性和贝塔各三个窗口建图。每条分支先算时间序列，再做逐日标准化。组内标准分截断到 ±3 后取均值。等权市场最近 20 日复合收益为正时使用进攻评分（60% 动量、25% 流动性、−15% 波动），否则使用防守评分（20% 反转、−40% 波动、−40% 贝塔）。按得分选前 30 只，在市场序列的下一个交易日建仓，按等权持仓计算扣费收益。使用固定股票池，仅用于工程演示。

联合批次共享清洗和次日收益，三份只需各算一次，减少 64 个任务。TopK 与市场风格轮动还共享四个窗口的因子和标准化，再减少 96 个。图上的双边框表示共享阶段，点击阶段可查看任务。

## 逐因子查看 158 个特征

选择「复杂轮动」并载入示例，设置「逐因子建图」。默认 0 使用原有合并计算，填 1 后点击「检查并预览依赖图」。在中证 500 固定池上，两种模式分别产生 67 和 2,947 个任务。旧 106 特征版本可在[展开版批次](http://127.0.0.1:8767/#run=ee0ba114ab494792ac011d8f288b3040)放大查看，或打开[高清阶段图](docs/assets/alpha-expanded.png)。

展开版的 `workflow()` 先声明量价预处理，为每个窗口的每个指标分别声明 `single` 任务。图中每一行的特征可独立执行，右侧的 `blend` 等待同行全部结果，最后 `aggregate` 将 21 组合成结果汇总为五组信号。所有分支来自同一有序分区，只输出等长数值列，合成前不能单独过滤或重排。两种模式共用滞后、评分、轮动与回测逻辑。

| 中证 500 展开版 | 阶段数 | 任务数 |
|---|---:|---:|
| 量价预处理 | 1 | 16 |
| 29 个指标 × 5 个窗口，加 13 项形态与活跃度 | 158 | 2,528 |
| 4 类 × 5 个窗口，加 1 组 K 线 | 21 | 336 |
| 跨周期信号汇总 | 1 | 16 |
| 原有评分、轮动、收益清洗与匹配、回测及报告 | 7 | 51 |

展开模式适合讲解任务依赖，额外的调度和中间文件会增加开销。原答辩计时对应合并模式。

## 复杂轮动与并行测试

在「新建计算」选择中证 500 或沪深 300 的 Qlib 日线，选择「复杂轮动」，点击「载入示例策略」。也可以直接上传 [alpha_rotation.py](examples/subtasks/alpha_rotation.py)。原有 5 份子任务示例和 3 份独立示例仍可一起提交。

- 参考 [Qlib Alpha158](https://github.com/microsoft/qlib/blob/main/qlib/contrib/data/loader.py)，与分钟示例统一为自定义 158 项特征。5、15、30、60、240 根线各计算 7 项趋势、8 项区间、6 项风险和 8 项量价指标。另用含基准线在内的 241 根线提取 13 项形态与活跃度。取极值最早出现的位置，常量序列的相关性按零处理。
- 日频版每根线为一个交易日。首根开盘、前半段末收盘、末根收盘对应分钟版的开盘、午间和收盘，末 30 日成交量占比对应尾盘 30 分钟成交量占比。使用前一日结束的连续窗口，历史缺口不拼接。保留零成交但价格有效的历史行计算活跃度，选股日与前一日均需成交。
- 两版特征公式在同样的 241 根输入上逐项测试。分钟版在当日内取窗口，直接平均 158 项截面名次。日频版保留原先五组加权和主动换股限制。数据区间、分片数和组合规则不同，只能比较各自的并行效果，不能把耗时差都归因于采样频率。
- 每个股票分区独立计算，在分区内压缩成趋势、区间、风险、量价和 K 线五组信号。按交易日对前一天信号做截面排序，权重依次为 35%、20%、20%、15%、10%。使用整数加权名次，同分按股票代码排序。
- 默认目标 30 只，主动换股每日最多 5 只，失去资格的股票强制退出。持仓按日递推，等权回测扣除单边 10 个基点的成本。固定池含幸存者偏差，连续交易过滤和缺失收益处理会影响结果，仅用于计算实验。
- [答辩补充页](docs/多因子轮动与并行加速实测.pptx)展示计算拆分与计时。所有运行在同一台电脑上，不能推断跨机加速。分钟回测请使用上面的分钟 Alpha158 示例。

复现时在仓库根目录激活虚拟环境，准备已下载的 Docker 镜像 `mysql:8.4` 和本地中证 500 行情。下面使用本次清单，其他版本请换成对应的 Qlib 清单路径。脚本在 data 下临时硬链接行情分区，要求同一文件系统。它使用独立的临时 MySQL 容器和临时结果目录，退出时清理。测试批次不会出现在工作台历史中。

```sh
python -m scripts.benchmark_rotation data/shared/catalog/2dcf023e6473da5e74c25c648b225e7e484be02298885444ac6156d258e92c6e.json --output data/rotation-replay.json
```

每组运行三次，轮换执行顺序，固定每个 Worker 的 Polars 线程数为 1。计时从提交请求开始，到首次查询到入库报告为止，含 Worker 启动，轮询间隔约 0.1 秒。脚本检查每个任务一次完成、实际进程数及完整报告一致性，输出逐轮耗时和分配记录。

日频策略更新后，仅重测涉及日频 Alpha158 的答辩实验可使用 `python -m scripts.benchmark_defense data/shared/catalog/2dcf*.json --alpha-only`。单策略 B1 测 1、2、3、4、6、8 个 Worker，三策略联合 C2 和逐项展开各测 1、4 个 Worker，每档五轮。结果写入 `data/defense-alpha158.json`，保留历史 `data/defense-results.json`。

## 四个基础示例

第五个示例 [Topk-Dropout 轮换](examples/subtasks/qlib_topk.py) 结合昨日持仓控制每日主动替换数量。详见[五个策略的计算逻辑](ARCHITECTURE.md#五个示例策略)。

权重作用于当日每个因子各自有效股票的截面标准分。每个策略只对所需因子均有效的股票排序。参数可独立改动。

|策略|默认评分|
|---|---|
|[动量](examples/subtasks/momentum.py)|0.6 动量60 − 0.2 波动60 + 0.2 流动性20|
|[低风险](examples/subtasks/low_risk.py)|−0.6 波动60 − 0.4 贝塔252|
|[反转](examples/subtasks/reversal.py)|0.5 反转5 + 0.3 流动性20 − 0.2 波动60|
|[多因子](examples/subtasks/multi_factor.py)|0.3 动量60 − 0.2 波动60 − 0.2 贝塔252 + 0.2 流动性20 + 0.1 反转5|

动量为窗口复合收益，反转取负，波动用日收益样本标准差，流动性取日均成交额的自然对数，贝塔为与等权市场的滚动协方差除以市场方差。每日等权选前 30 只，同分按标的 ID 排序。选股后匹配次日收益，按调仓前漂移权重计算单边换手，默认每单位换手扣 10 个基点，首次建仓计入成本。按 252 日年化夏普，无风险利率设为零。最后一天仅列持仓。

此演示用于验证计算复用。股票范围沿用源分类，价格用 close/factor，排除冲突键、无效价格和不相邻交易日收益，单日价格比在 [0.5, 2] 之外的收益记缺失。持仓缺失次日收益按 0 处理。未完整处理分红、拆并股、停牌、退市和成交约束，尤其反转策略可能产生极高的模拟收益。不同窗口的回测起点不同。示例只实现风格因子选股与回测，未估计完整 Barra 风险模型。

## 运行测试

在项目根目录激活虚拟环境，和启动平台共用 `python -m pip install -r requirements.txt`。执行 `python -B -m unittest discover`，默认跳过 3 项需要已初始化 MySQL 的测试。启用数据库测试时，在 Mac 或 Linux 运行 `QUANT_TEST_MYSQL=1 python -B -m unittest discover`。前端脚本可用 `node --check quant/web/research.js` 检查语法。

| 文件 | 验证内容 |
|---|---|
| [test_market.py](tests/test_market.py) | 巴西与 Qlib 行情导入、分区读写 |
| [test_strategies.py](tests/test_strategies.py) | 独立策略、复合策略、网页编写指南和标准模板 |
| [test_research.py](tests/test_research.py) | 工作流、DAG 合图复用、任务分配与调度 |
| [test_recovery.py](tests/test_recovery.py) | 数据库事务回滚、租约、异常重试与故障续算 |
| [test_services.py](tests/test_services.py) | Client 一键启动、FastAPI 接口、日志轮换 |

只检查一组时，例如验证新 Client 的启动配置，可运行 `python -B -m unittest tests.test_services`。
