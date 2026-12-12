# 面向大规模量化因子的策略计算架构

基于 Python、MySQL 8.4 和 HTTP 的策略计算平台。研究员提交 Python 策略、日行情数据集和参数。工作台显示从计算、可选的后续评估到汇总结果的任务依赖，以及每个节点的进度。

## 研究员演示

以下命令使用已配置的 Python 环境和 MySQL。

```sh
pip install -r requirements.txt
python -m quant init
python -m quant french49 french49-demo --start 1980-01-01 --end 2024-12-31
python -m quant serve
```

打开 [研究工作台](http://127.0.0.1:8765)，填入 `QUANT_TOKEN` 并连接。选择数据集 `french49-demo`，上传 [双均线策略文件](examples/dual_ma.py) 或点「载入双均线示例」，填写参数后点「开始计算」。参数可写成 JSON 对象，也可以用对象数组为同一策略提交多组参数。多个策略文件可用一个公共对象，或者指定等长的参数对象数组。依赖图每秒更新，可缩放并点击各节点查看详情。

示例沿用 [Backtesting.py 的双均线交叉思路](https://kernc.github.io/backtesting.py/doc/examples/Quick%20Start%20User%20Guide.html)，以 [Kenneth French 49 个行业组合的公开日收益率](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_49_ind_port.html) 为输入。每个行业使用前 70% 的交易日选参数，后 30% 评估。以当日收盘信号决定下一交易日仓位，扣除配置的换仓成本。输出每个行业的均线窗口、样本外收益、最大回撤和夏普比率。导入时在数据集来源中保留下载文件的 SHA-256。可用 `--archive /path/to/download.zip` 复用同一份归档。

## 策略文件接口

研究员提交一份 Python 源码、一个已导入的数据集和一组 JSON 参数。使用其他策略时，文件应在模块顶层导出名为 `STRATEGY` 的对象，并实现下列两个必需方法。源码上限为 256 KiB。Master 和 Worker 都会执行上传文件的顶层代码，因此入口面向可信研究员。策略使用的第三方依赖须预先安装在 Master 和执行机上。

### 必需方法

- **`prepare(params, min_rows) → (prepared_params, total_units)`**。Master 在提交时调用。输入是研究员填写的参数字典，以及所选数据集中各标的行情条数的最小值。这里适合补默认值、校验参数和检查最短行情是否够用。返回可 JSON 序列化的计算配置，以及**单个标的**要完成的工作量。工作量必须是正整数。例如双均线返回 576 组窗口作为每个标的的总量。
- **`compute(data, params, blocks, save) → dict`**。Worker 执行单标的计算任务时调用。这里的 `params` 是 `prepare()` 返回的计算配置。`data` 是该标的按交易日升序排列的行情列表，每行含 `instrument_id`、`trade_date`、`close_price` 和 `daily_return`。价格或收益率都可能为空，策略应检查它实际使用的字段。返回可 JSON 序列化的字典，平台会补上 `instrument_id`。

### 可选方法和属性

- **`evaluate(data, params, upstream) → dict`**。为每个标的增加一个评估节点。`data` 和 `params` 与该标的计算节点一致，`upstream` 是该标的 `compute()` 的输出字典。适合用已选窗口做样本外评估。
- **`summarize(results) → JSON 值`**。平台为每组策略建立一个最终汇总节点。若定义此方法，`results` 是所有标的的结果列表。有评估阶段时传入评估结果，否则传入计算结果。可在这里做截面排名或选前 K 名。省略该方法时，平台直接返回这个列表。
- **`title`**。工作台显示的策略名称。

### 检查点与可运行的工作流

`blocks` 是该任务已经提交的 `(end_offset, value)` 序列，按累计完成位置排序。首次执行时为空。计算过程可调用 `save(end_offset, value)` 提交一个可 JSON 序列化的块结果。位置必须是递增整数，且不超过 `total_units`。续算时，策略需要读取此前的块结果，从最后一个位置继续。未提交检查点时，接手的 Worker 会从头计算这个节点。

平台目前生成「每个标的独立计算 → 可选的同标的评估 → 全部标的汇总」这两种路径。双均线参数扫描和「先算每个标的的动量，再全市场排名」可以直接接入。跨标的计算可以在最终汇总里进行。如果要「先汇总市场统计量，再把统计量发回各标的继续计算」，现有接口无法表达这条依赖。建图依据各方法是否存在和选择的数据集，平台不会从 Python 函数体推断任务依赖。

### 最小示例

可将下例直接保存成 `.py` 文件上传。它从每个标的最近 `window` 条日收益率计算累计收益，最后按动量排序，返回前 `top` 个。选择有完整日收益率的数据集，例如 `french49-demo`。页面参数可填 `{"window": 20, "top": 5}` 或使用默认值 `{}`。

```python
from math import prod


class Momentum:
    title = "日收益率动量"

    def prepare(self, params, min_rows):
        window = params.get("window", 20)
        top = params.get("top", 5)
        if type(window) is not int or not 1 <= window <= min_rows:
            raise ValueError("window 必须为正整数且不能超过最短行情长度")
        if type(top) is not int or top < 1:
            raise ValueError("top 必须为正整数")
        return {"window": window, "top": top}, 1

    def compute(self, data, params, blocks, save):
        if blocks:
            return blocks[-1][1]
        returns = [row["daily_return"] for row in data[-params["window"]:]]
        if any(value is None for value in returns):
            raise ValueError("动量计算需要最近窗口内的完整日收益率")
        result = {
            "momentum": prod(1 + value for value in returns) - 1,
            "top": params["top"],
        }
        save(1, result)
        return result

    def summarize(self, results):
        top = results[0]["top"]
        return sorted(results, key=lambda row: (-row["momentum"], row["instrument_id"]))[:top]


STRATEGY = Momentum()
```

需要样本外评估和多块续算时，可参考[双均线策略](examples/dual_ma.py)。

### 导入行情

`python -m quant import-market <数据集名> <CSV文件>` 导入日行情。必填列为 `instrument_id,trade_date`，每行至少提供 `close_price` 或 `daily_return` 中的一项，收益率用小数表示。日行情表 `daily_bars` 使用 `(dataset_id, instrument_id, trade_date)` 作为主键。French 数据保留日收益率，双均线在计算时自行构造净值序列。

## 多机与容量

Master 默认启动本机启动器。`serve --no-local-workers` 可将计算交给其它机器。远程机器配置相同令牌和共享 MySQL 连接后，执行 `python -m quant launcher --master http://<Master地址>:8765 --host <唯一机器名>`。执行机通过 HTTP 主动领取和续租，检查点与结果直接写共享 MySQL。节点恢复时只重算最后一个已提交块之后的工作。

在 Mac 的 Docker Desktop 上，可以用容器模拟第二个执行节点。让本机 Master 和 Compose 的 `db` 服务保持运行。以下命令适用于 Master 监听 8766 的演示环境。

```sh
docker compose --profile docker-demo up -d --no-deps demo-worker
```

Compose 将项目 `.env` 中的令牌和数据库密码传给容器。容器通过 `host.docker.internal:8766` 访问同一 Master，并通过 Compose 网络访问现有 MySQL。它会以 `demo-docker` 登记，开放最多 2 个 Worker 槽位。Master 如果使用其它端口，可在启动命令前设置 `QUANT_DEMO_MASTER_URL`。打开工作台新提交双均线批次，在「任务与 Worker」中查看本机名和 `demo-docker/` 两种前缀。用 `docker compose --profile docker-demo stop demo-worker` 可只停止容器节点。两个节点共享同一台 Mac 的硬件，适合演示任务分发。

用 `QUANT_WORKER_CAPACITY` 为每台机器配置固定的 Worker 上限（0 至 128，默认为可用 CPU 数与 8 中的较小值）。有就绪任务且内存有余量时，启动器补满进程。启动器和 Worker 根据操作系统及可用的 cgroup v2 内存信息检查余量，预留值由 `QUANT_RESERVE_MB` 设置（默认 256 MiB）。触及预留线时暂停领取新任务，内存恢复后自动继续。已经运行的任务可以继续提交检查点和结果。计算遇到 `MemoryError` 时释放租约，等该主机内存余量增加或由其他主机接手。进程被操作系统终止时，等租约过期后从已提交的检查点续算。

## 安装与批次查询

新环境先执行 `python -m quant.configure` 生成连接配置，再用 `docker compose up -d` 启动 MySQL。已有批次可通过 `python -m quant show <批次ID>` 查看。
