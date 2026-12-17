# 巴西股票因子计算工作台

研究员选一个行情版本、添加 1 至 8 份 Python 策略配置，点击「开始计算」。同批策略共用一张 DAG，双边框标记共享阶段。点击报告节点高亮全部上游，点击阶段查看分片、状态和 Worker。图上减少的任务数按各策略单独建图之和计算，耗时还受机器与存储影响。

[从上传到报告的流程图与策略接口](docs/strategy-walkthrough.md) · [逐函数输入输出](docs/functions.md) · [Topk-Dropout 试跑与复现](docs/strategy-walkthrough.md#demo)

## 代码目录

| 目录 | 用途 |
|---|---|
| [quant/master/](quant/master/) | Master 创建批次、合并策略、构建 DAG 和调度任务 |
| [quant/client/](quant/client/) | Launcher 管理本机进程，Worker 领取和执行任务 |
| [quant/common/](quant/common/) | HTTP 通信、任务对象、策略加载与计算流程 |
| [quant/data/](quant/data/) | MySQL 读写、建表脚本、行情导入与 Parquet 文件访问 |
| [quant/web/](quant/web/) | 工作台页面、脚本和 Cytoscape.js |
| [factors/](factors/) 与 [examples/](examples/) | 公共算子、组合计算模板和示例策略 |

[命令入口](quant/__main__.py) 与配置仍在 `quant/` 下。策略需要合并多个输入时使用 `from quant.common.workflow import combine`。项目根目录的 `data/` 存放本地行情和计算结果，与存放读写代码的 `quant/data/` 分开。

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

打开 [工作台](http://127.0.0.1:8767/)，输入本机 .env 中的 QUANT_TOKEN，连接 Master，选 brazil-v1，点击「载入四个股票策略」并提交。也可以多选 examples 目录里的文件。所有进程须安装同版代码，使用同一 MySQL、令牌与共享读写目录（默认 data/shared，可设置 QUANT_DATA_ROOT）。异机部署时配置对应数据库地址、网络访问和文件挂载，运行 `python -m quant launcher --master http://主机:8767 --host 机器名`。仅向可信内网及可信研究员开放，上传源码会在 Master 和 Worker 执行。

## 共享数据清单

每个股票数据版本在 `data/shared/catalog/` 下有一份按内容哈希命名的 JSON 清单，保存股票分区列表和从行情提取的交易日历。多个批次共用同一份清单。MySQL 的 `research_submissions.definition` 只保存清单引用 `dataset_version`、本批日期分段 `dates`、策略配置和计算阶段。

升级时请让 Master 和 Worker 同步使用新版代码，并确保 Master 能写入共享清单目录。已有的 `brazil-v1` 无需重新导入。首次提交时，若原清单缺少交易日历，Master 会生成带日历的新清单并把它的版本号写入新批次，保留原清单、数据集登记和历史批次。备份或迁移时请连同共享目录一起保留。

## 四个示例

权重作用于当日每个因子各自有效股票的截面标准分。每个策略只对所需因子均有效的股票排序。参数可独立改动。

|策略|默认评分|
|---|---|
|[动量](examples/momentum.py)|0.6 动量60 − 0.2 波动60 + 0.2 流动性20|
|[低风险](examples/low_risk.py)|−0.6 波动60 − 0.4 贝塔252|
|[反转](examples/reversal.py)|0.5 反转5 + 0.3 流动性20 − 0.2 波动60|
|[多因子](examples/multi_factor.py)|0.3 动量60 − 0.2 波动60 − 0.2 贝塔252 + 0.2 流动性20 + 0.1 反转5|

动量为窗口复合收益，反转取负，波动用日收益样本标准差，流动性取日均成交额的自然对数，贝塔为与等权市场的滚动协方差除以市场方差。每日等权选前 30 只，同分按标的 ID 排序。选股后匹配次日收益，按调仓前漂移权重计算单边换手，默认每单位换手扣 10 个基点，首次建仓计入成本。按 252 日年化夏普，无风险利率设为零。最后一天仅列持仓。

此演示用于验证计算复用。股票范围沿用源分类，价格用 close/factor，排除冲突键、无效价格和不相邻交易日收益，单日价格比在 [0.5, 2] 之外的收益记缺失。持仓缺失次日收益按 0 处理。未完整处理分红、拆并股、停牌、退市和成交约束，尤其反转策略可能产生极高的模拟收益。不同窗口的回测起点不同。示例只实现风格因子选股与回测，未估计完整 Barra 风险模型。

参见 [架构与策略接口](ARCHITECTURE.md)。验证命令为 `python -B -m unittest discover` 和 `node --check quant/web/research.js`。
