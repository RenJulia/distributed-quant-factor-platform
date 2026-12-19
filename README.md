# 股票因子计算工作台

研究员选一个行情版本、添加 1 至 8 份 Python 策略配置，点击「开始计算」。同批策略共用一张 DAG，双边框标记共享阶段。点击报告节点高亮全部上游，点击阶段查看进度，在图下方查看机器和 Worker 的任务分配。图上减少的任务数按各策略单独建图之和计算，耗时还受机器与存储影响。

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

在「进度与报告」选择批次，向下滚动到全局依赖图下方。「执行机器与 Worker」按机器和进程汇总当前任务、成功数和失败数。批次运行时可看到最近 10 秒内上报的机器容量和可用内存，槽位表示容量上限。历史批次只展示有任务记录的进程。每项任务按最后一次分配归属，未分配的任务仍可在下方明细查看。可按机器、进程、状态、策略或任务编号筛选。尝试次数取自任务表，不包含每次独立的数据库重试。

默认在各台机器的项目目录 `logs/` 中记录运行日志。可通过 `QUANT_LOG_DIR` 更换目录、`QUANT_LOG_DAYS` 设置归档保留天数（默认 14）。修改配置后重启对应进程。日志在本地时间跨日后的首次写入时轮换，归档名附加日期。各日志在启动和轮换时清理过期归档。

| 日志文件 | 主要内容 |
|---|---|
| `master.log` | 服务启动、批次创建、任务分配、过期租约与错误上报 |
| `host-机器名/launcher.log` | 机器容量、进程启动与退出、上报异常 |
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

## 行情数据字典

连接工作台，选择行情后点「查看行情数据字典」。在策略类声明 `market_fields = ["open", "close", "volume", "amount"]`，再在 `workflow` 里用 `data.apply(self.compute, by="partition")` 读取。平台自动带上股票标识和日期，预览时会检查声明的字段。字典内有一份可运行的示例。

三份行情中 `volume` 表示成交量，`amount` 表示成交额。`clean` 同时保留这两列，流动性及成交额放大策略使用 `amount`。省略 `market_fields` 时自定义方法可读取全部行情字段。已有自定义策略如果曾用 `volume` 计算成交额，请改用 `amount`，并同步更新 Master 和 Worker。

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
