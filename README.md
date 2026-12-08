# 面向大规模量化因子的策略计算架构

基于 Python、MySQL 8.4 和 HTTP/JSON 的实习课题原型。一次批次对应一个截至指定交易日的股票快照。Master 建立依赖图，独立 Worker 领取任务，最终返回四组按评分排序的股票。工作台可以查看分片进度、执行机器、重试次数、错误和选股结果。

[系统架构与数据流](ARCHITECTURE.md) · [当前进度与验证记录](PROGRESS.md)

## 运行演示

需要 Python 3.10+、Docker Compose 和本地端口 33316、8765。也可以连接已有的 MySQL 8，配置方式见下文。本次开发环境已建好数据库并保留了名为 `demo-1536` 的固定模拟快照。

新环境在项目目录运行：

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m quant.configure
docker compose up -d
# 首次启动等待 MySQL 就绪
until docker compose exec -T db sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -uquant -Dquant -e "SELECT 1"' >/dev/null 2>&1; do sleep 2; done
python -m quant init
python -m quant seed demo-1536 --stocks 1536 --days 252 --chunk 32
```

已有快照可以直接复用。每个快照名唯一，重复导入会报错。打开两个终端，均在项目目录激活虚拟环境。第一个终端启动 Master：

```sh
python -m quant serve
```

第二个终端创建批次并启动四个独立 Worker：

```sh
RUN=$(python -m quant run demo-1536 --top 10)
for i in 1 2 3 4; do
  python -m quant worker "$RUN" --name "local-$i" &
done
wait
python -m quant show "$RUN"
```

浏览器打开 [本地工作台](http://127.0.0.1:8765)，输入项目根目录 `.env` 中的 `QUANT_TOKEN`。默认手动刷新，勾选“跟踪运行进度”后仅对未结束批次每四秒查询一次；已结束批次静止显示。任务完成后可查看四个策略各自的 Top K。Master 和 Worker 都能安全退出，MySQL 数据保存在 Compose 命名卷；重启 Master 后，用同一个批次 ID 启动 Worker 即可续算。

## 模块和计算流程

- **存储与 Repository**。`quant/schema.sql` 定义不可重复的快照及股票主键、批次、版本、任务和依赖外键。`quant/repository.py` 独占 SQL 和事务管理。快照通过流式分批写入，在单个事务中发布，格式错误或股票重复会整批回滚。
- **DataPool**。`quant/pool.py` 负责把任务依赖映射为输入对象。每份输入先估算库内大小，小对象再校验实际 JSON 字节数，整批内联预算默认 64 KiB。超过预算时，Master 只发快照分片或上游结果引用，Worker 经 Repository 从 MySQL 直读并在内存中计算。设置 `serve --inline-bytes 0` 可强制直读。
- **Master**。`quant/dag.py` 用拓扑排序生成执行顺序。依赖和任务一次性入库，只有所有前置节点完成后，任务才可被领取。按批次行锁协调领取、续租和结果提交，计算在事务之外执行。
- **Worker**。`quant/worker.py` 通过 HTTP 拉取工作，空闲时短暂等待。每次领取获得新的租约令牌，默认有效期 30 秒，每 10 秒续租。过期的任务在后续领取时重新入队。结果、中间统计和完成状态原子写入。迟到提交返回 HTTP 409。单个任务最多尝试三次，耗尽后批次进入失败状态，其他 Worker 退出。
- **策略**。`quant/strategy.py` 是纯计算模块。新增同类策略只需增加股票池条件及因子权重；新增描述子需同时扩展暴露计算与截面统计。策略无需读取数据库或调用网络。创建批次时绑定策略、依赖图和数据映射的源码指纹；不兼容的 Worker 会在领取前收到报错。

设有 S 个股票分片，总任务数为 2S + 2：

```text
每个 factor 分片 ───→ 全市场 stats ───┐
       └─────────────────────────────→ 对应 score 分片 ───→ merge
```

每个 factor 节点计算本分片股票的原始暴露和各因子的样本数、均值、离均差平方和。stats 按样本数合成全市场均值和总体标准差。score 用相同截面尺度给四种策略打分，各分片只提交每个策略的前 K 名。merge 使用相同的排序规则合并候选，分数相同按股票代码升序排列，结果等价于对全体合格股票取前 K。工作台进度按已提交的 DAG 节点计数。因子和评分节点默认每处理 8 只股票就把这一块的计算结果与下一个输入位置一起提交到 MySQL。Worker 环境变量 QUANT_CHECKPOINT_ROWS=1 可调整为逐只保存。stats 每个描述子、merge 每个策略各保存一次。接手者读回已提交的块，从第一个未保存的位置继续，最后重新汇集各块结果。运行中的检查点暂存于 tasks.summary_json，完成时在同一事务内替换成正式摘要，无需改表。Master 与 Worker 统一使用分段保存协议。首次领取时，Master 返回空的 `checkpoints` 列表，Worker 从头分段计算；重新领取时按已保存位置继续。升级后请用新版程序创建新批次；旧版本的批次仍绑定其创建时的代码指纹。

## 策略与数据口径

这是一组 Barra 风格的截面因子选股示例。四个策略共享五个描述子：对数复权收盘价的 Theil–Sen 日趋势、日对数收益率总体标准差、股息率、账面市值比和盈利增长率。以当天全股票池做等权标准化，标准差小于等于 1e-12 时该因子贡献为零，其他 z 分数截断到 [-3, 3]。先标准化，再按策略股票池筛选。默认权重用于检验策略计算与调度链路。

- **科技成长**：科技行业，趋势 60%、盈利增长 40%。
- **红利稳健**：股息率大于零，股息率 70%、波动率 −30%。
- **价值精选**：全股票池，账面市值比 65%、盈利增长 35%。
- **低波动**：全股票池，波动率 −80%、股息率 20%。

演示快照使用固定种子和工作日序列生成，代码以 SIM 开头。行情、行业和财务指标均为模拟值。真实数据接入格式为 UTF-8 JSON Lines，每行一只股票，例如：

```json
{"symbol":"EXAMPLE","sector":"科技","dates":["2025-06-26","2025-06-27","2025-06-30"],"close":[10.1,10.0,10.3],"dividend":0.02,"book_to_price":0.7,"growth":0.12}
```

```sh
python -m quant import snapshot-20250630 stocks.jsonl --asof 2025-06-30 --chunk 32
```

快照内每只股票的日期序列须相同、严格递增，最后一天等于快照日。支持 3 至 252 个观测值。复权价格必须为正，各数值字段须有限。股息率、增长率用小数，行业分类由数据方提供。导入前由数据方按当日可得信息处理财务公告、股票池、停牌和公司行动。当前输出为因子分数和排名；收益回测、交易成本、完整 Barra 风险模型及实盘接口均属后续研究范围。

## 多机部署

1. 在 Master 所在机启动 MySQL 或指定共享 MySQL。已有 MySQL 可通过 `QUANT_DB_HOST`、`QUANT_DB_PORT`、`QUANT_DB_NAME`、`QUANT_DB_USER`、`QUANT_DB_PASSWORD` 指定连接，先创建库并授予建表和数据读写权限，再运行 `python -m quant init`。
2. Compose 默认将数据库映射到本机回环地址。跨机直读时在 Master 机的 `.env` 中设置 `QUANT_DB_BIND=内网地址` 和 `QUANT_DB_HOST=内网地址`，运行 `docker compose up -d`；通过防火墙限制为 Worker 网段。Master 用 `python -m quant serve --host 内网地址` 监听。
3. 各 Worker 安装相同版本的项目和驱动，在各自环境中配置相同的 `QUANT_TOKEN`、共享 MySQL 地址和端口，直读账号仅需对 stocks 与 tasks 有 SELECT 权限。在每台机器执行 `python -m quant worker 批次ID --master http://主机内网地址:8765 --name 唯一机器名`。机器可以中途加入。通过命令行创建批次的主机需要库写权限。
4. 此原型使用共享令牌和 HTTP，部署边界是受控内网。跨不可信网络需另配加密隧道或 TLS。Master 负责调度元数据和汇总，结果分片回传后由 Master 写库。扩容时应同时测量共享数据库吞吐、分片大小和任务领取竞争。

## 验证与复现

```sh
python -m unittest discover -v
python -m tests.recovery
python -m quant.benchmark demo-1536 --workers 4 --rounds 3
```

恢复验收创建独立数据集和批次，实际终止持有租约的进程，再关闭并重建 Master 服务。它检查旧租约被拒绝、历史完成任务的尝试次数保持为 1、中断任务的尝试次数为 2、接手者只计算剩余股票且最终排名一致，并验证小数据内联与强制数据库直读两条路径。

基准脚本在临时回环端口启动独立 Master，用同一份快照建新批次。每轮在 1 个与 4 个 Worker 之间交替运行顺序；计时包含进程启动、调度、读写、计算和 Worker 退出，排除原始数据导入、建图和 Master 启动。脚本会比较所有批次完整最终排名的 SHA-256，再输出各组耗时中位数和加速比。

### 加入任务内检查点之前的本机实测

同一台主机上的独立 Worker 进程，经 HTTP 连接 Master，共用容器中的 MySQL 8.4。固定 seed 42、1,536 只模拟股票、每只 252 个观测日、每分片 32 只、48 个分片、98 个 DAG 任务、每策略 Top 10。

| 轮次 | 单 Worker | 四 Worker |
|---|---:|---:|
| 1 | 13.008 s | 4.137 s |
| 2 | 12.030 s | 3.889 s |
| 3 | 12.364 s | 3.924 s |
| 中位数 | 12.364 s | 3.924 s |

中位数加速比 **3.15×**，六个批次的排名摘要均为 `e00366a4838f60672046bc27c50f461fcdaf7f64ec09b332ecdaa895471648fb`。最终四 Worker 批次 ID 为 `5892400fbcf14d8790996cb3ff9869a2`。恢复验收批次为 `33c465b03be64c6eb0291b1962f1ae37`。以上数据适用于本机模拟负载；真实内网多机吞吐、实际股票池规模和策略效果有待使用对应环境和数据验证。
