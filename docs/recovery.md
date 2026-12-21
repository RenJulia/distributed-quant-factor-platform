# 分片、故障续算与双节点演示

## 先展示现成批次

连接本地工作台，在「计算画布」查看全局计算依赖。以下链接直接选中相应批次。

1. [中证 500 · Qlib](http://127.0.0.1:8767/#run=694b199efa1e4a389c89a8f129441e38) 中点「日收益清洗」。16/16 表示 16 个股票分区任务全部成功。点第 16 个小节点看它在哪个 Worker 上执行。再点击标准化，按交易日切成 8 段。同一天的股票放在一起，整体计算只有一个任务。
2. [原故障组](http://127.0.0.1:8767/#run=6d9fd32c5714452c809aded5934e0710) 中点橙色的低风险报告，再点「查看上游失败」。在红色的贝塔阶段，点一个分片看错误摘要、Worker 和尝试次数。独立分支已完成，直接或间接依赖失败结果的任务会受阻。
3. [续算结果](http://127.0.0.1:8767/#run=22f326bd55c9456391003f820a9ee678) 中查看 8 份报告。图下方两组进程执行了 38 和 28 个任务。两组都在同一台电脑上。211 个复用任务没有本次 Worker 分配。
4. [正常对照组](http://127.0.0.1:8767/#run=66121a6575434e56b112eb902ac86962) 的 8 份报告与续算结果一致。

## 现场重新操作

本机工作台已经在 8767 端口启动时，保留它。在项目目录另开终端启动第二组进程，演示结束按 Ctrl+C 停止第二组。

```bash
source .venv/bin/activate
POLARS_MAX_THREADS=1 QUANT_WORKER_CAPACITY=2 python -m quant launcher --master http://127.0.0.1:8767 --host demo-node-B
```

如需从零启动，先按 [README](../README.md) 启动数据库和工作台。每台机器名须唯一。启动后到工作台操作，机器分配数量随当时空闲情况变化。短任务可能只由一组领取。

在原故障组失败分片下点「查看修正选项并续算」。按图选好三个文件，再点「创建续算批次」。低风险和多因子共用错误贝塔公式，两处都要改。成交额策略主动抛出异常，也要换回正常版本。

![修正代码选择](assets/recovery.png)

- 临时异常消除后，可以不换文件直接重试。演练中的负窗口和主动抛错会复现，不能靠重复提交修复。
- 续算以已结束批次为单位，沿用当时的行情版本和处理后的参数。选中哪个失败节点都能进入同一个批次的修正窗口。不会在旧批次上改写结果。仅上传可信代码，修改后的 prepare 需要能接收已保存的参数。
- 新批次会重新建图，按拓扑顺序验证每个成功分片。任务、分片、计算阶段及输入必须匹配，依赖的所有上游都须能复用。公共函数检查注册版本与参数。修改过的策略会重跑私有方法。演练中 11 个失败、45 个受阻、10 个成交额私有备数任务合计 66 个。复用的 Parquet 仍引用原文件，勿单独清理原批次目录。
- 请保持各进程代码和依赖版本一致。续算只检查文件存在性，不能检测原文件内容被替换或外部依赖变化。外部数据或算法有未记录的变化时请重新提交完整批次。

## 换成真正的两台电脑

### 电脑 A 保持原来的服务

保留 Master、MySQL 和本地 Worker。示例使用 A 的默认监听端口 8767 和 33317。在可信网络中为 B 的账户提供 A 的 `data/shared` 共享目录，允许读行情和读写 results。需要自动转发时，在 A 上为该账户启用 SSH 登录。只运行可信的策略源码。

### 电脑 B 首次准备

1. 安装与 A 相同版本的项目代码和 Python 依赖。Mac 或 Linux 在项目目录执行 `python3 -m venv .venv` 和 `.venv/bin/python -m pip install -r requirements.txt`。Windows 使用 `py -m venv .venv` 和 `.venv\Scripts\python.exe -m pip install -r requirements.txt`。不用运行 quant.configure、建库或导入行情。
2. 挂载 A 的共享目录。请在 A 创建一个临时文件，让 B 读到它，再在 B 修改该文件并让 A 确认。两台机器必须读写同一份文件。可在操作系统中设置登录时自动挂载。
3. 双击根目录的 [start-client.command](../start-client.command) 或 [start-client.cmd](../start-client.cmd)。Linux 用 `sh start-client.command`。第一次会从 [client.env.example](../client.env.example) 生成 `client.env`，提示填写后退出。已有文件不会被覆盖。
4. 用纯文本编辑器打开 B 的 `client.env`，按下表填写。每行一个 `KEY=value`，等号两侧不加空格，路径含空格也不用引号。请勿提交、分享或截图包含真实凭证的文件。

| 字段 | 如何填写 |
|---|---|
| QUANT_TOKEN、QUANT_DB_PASSWORD | 安全取得 A 使用的两项凭证。若 A 使用了其他数据库用户名或库名，同步调整 QUANT_DB_USER 和 QUANT_DB_NAME |
| QUANT_CLIENT_HOST | 例如 machine-B，集群中须唯一。留空自动取电脑名称 |
| QUANT_DATA_ROOT | A 的 data/shared 在 B 上的实际挂载路径，例如 /Volumes/shared |
| QUANT_WORKER_CAPACITY、QUANT_RESERVE_MB | 默认最多 2 个 Worker，预留 512 MiB 内存 |
| POLARS_MAX_THREADS | 每个 Worker 的 Polars 线程上限，默认 1 |
| QUANT_CHECK_DATASET | 可选。填准备演示的行情编号，留空时检查第一份已登记行情 |

**选择一种连接方式即可。**

- 自动 SSH 转发。将 `QUANT_SSH_TARGET` 填为 A 的实际 SSH 登录地址，例如 `julia@192.168.1.100`。B 需要有 ssh 命令。保持模板的 `QUANT_MASTER_URL=http://127.0.0.1:18767`、`QUANT_DB_HOST=127.0.0.1` 和 `QUANT_DB_PORT=43317`。脚本通过 SSH 转到 A 上的 8767 和 33317。如果 A 的端口不同，调整 QUANT_SSH_MASTER_PORT 和 QUANT_SSH_DB_PORT。按提示核实主机指纹并登录，SSH 密码不写入配置。
- 已有隧道或可直接连接。留空 `QUANT_SSH_TARGET`，将 QUANT_MASTER_URL、QUANT_DB_HOST、QUANT_DB_PORT 填为 B 已能访问的地址和端口。使用 A 默认回环监听时，B 无法通过 A 的局域网 IP 直接连接。已有隧道时请保持原隧道开启。

### 日常启动与停止

确认共享目录已挂载，再次双击启动脚本。脚本检查 Master、MySQL 批次、所选行情的分区表头和 results 临时文件读写。检查通过后会启动 Launcher。提交一个有多个分片的批次，在「资源监控」的机器列表中确认两个机器名都有完成记录。检查脚本无法单独证明两台机器挂载了同一个目录。

保持终端开启。批次结束后按 Ctrl+C，脚本会停止本节点的 Worker 和它创建的 SSH 转发。自动转发中断后需要重新启动脚本。避免重复启动同名节点。

一键脚本选择 `client.env`，Worker 继承相同配置，不会改写 A 的 `.env`。已有环境变量优先于文件。直接运行 `python -m quant launcher` 默认仍读取 `.env`，也可在该文件中填 QUANT_MASTER_URL 和 QUANT_CLIENT_HOST。显式传入的 --master 和 --host 优先。直接运行 launcher 不负责建立隧道或执行预检查。

## FastAPI 如何替代手写 HTTP 解析

启动命令仍是 `python -m quant serve`。[main()](../quant/__main__.py) 把单次任务超时秒数传给 [create_app()](../quant/master/http_server.py)，得到一个登记了所有接口的应用。Uvicorn 负责监听端口。应用启动时同时启动超时回收，客户端断开后仍可检查未完成的任务。

### 跟一次「提交计算」

旧版把所有 POST 请求都交给 `Handler.do_POST()`。下面摘出提交相关的几行，省略其他分支和错误处理。

```python
n = int(self.headers.get("Content-Length", 0))
body = json.loads(self.rfile.read(n))
# 经过其他接口的路径判断
if self.path == "/runs":
    self.reply({"run": research.submit(body["dataset"], body["strategies"])}, 201)
```

新版把网页发送的数据结构和处理函数分别写出来。

```python
class Selection(BaseModel):
    source: str
    params: dict = Field(default_factory=dict)

class Batch(BaseModel):
    dataset: str
    strategies: list[Selection] = Field(min_length=1, max_length=8)

@api.post("/runs", status_code=201, summary="提交策略，创建计算批次")
def submit(body: Batch) -> dict[str, str]:
    return {"run": research.submit(body.dataset, [s.model_dump() for s in body.strategies])}
```

| 读到哪一行 | 实际发生什么 |
|---|---|
| `@api.post("/runs", ...)` | 登记方法和路径。网页查历史也访问 /runs，但使用 GET，会进入 runs()。 |
| `body: Batch` | FastAPI 读取 JSON，交给 Pydantic 按 Batch 检查。行情编号是字符串，策略有 1 到 8 份，每份有源码，省略 params 时补空字典。缺少源码时请求在这里被拦下。 |
| `s.model_dump()` | 把每份校验过的策略对象转回原来 Master 接收的字典。 |
| `research.submit(...)` | [Master](../quant/master/research.py) 调用 _plan，读取行情布局、运行策略的 prepare 和 workflow、建图、写库，返回批次号。若策略窗口不合理，仍由策略的 prepare 检查。 |
| `return {"run": ...}` | FastAPI 把字典编码为 JSON，按登记的 201 表示批次已创建。此时计算可能还没有开始。 |

### Worker 什么时候参与

[客户端](../quant/client/http_client.py) 仍向 `POST /research/claim` 发送机器名、进程名、槽位、槽位总数和可用内存。FastAPI 组装成 Claim 对象，接口把这些值和 Master 配置的单次任务超时秒数交给 `research.claim()`。哪些节点已就绪、谁能领取、结果如何落库，继续由调度和数据层决定。

通用工作由框架完成，平台仍定义访问令牌、32 MiB 上限、错误提示和租约规则。例如 Worker 报告错误时，数据库若不再认可这份租约，接口必须返回 HTTP 409 和 `{"ok": false}`，让旧客户端识别租约失效。接口使用普通 def，同步数据库操作由 FastAPI 在线程池中调用。

### 在本机查看一次真实请求

1. 打开 [接口文档](http://127.0.0.1:8767/docs)，点击 Authorize，填写本机 .env 的 QUANT_TOKEN 值，省略 Bearer 前缀。
2. 展开 `GET /runs/{run}`，点 Try it out，填入 `95f24631d0474584a5a5fd44595a6289`，点击 Execute。查看 tasks 和 results，也能打开[原批次网页](http://127.0.0.1:8767/#run=95f24631d0474584a5a5fd44595a6289)。两份策略都统计行情行数，第二份汇总故意抛错，22 个任务成功，1 个失败，1 个受阻。
3. 换成 `a26f74fc473747ec933c57733188dbd6`，查看[修正后的批次](http://127.0.0.1:8767/#run=a26f74fc473747ec933c57733188dbd6)。第一份策略复用 12 个任务，替换源码的第二份重算 12 个，两份报告均为 1,169,319 行。以上 GET 操作只查询数据。执行 POST /runs 会真的新增批次。

参考 [FastAPI 请求体与参数校验](https://fastapi.tiangolo.com/zh/tutorial/body/)、[同步函数的处理方式](https://fastapi.tiangolo.com/async/) 和 [OpenSSH 端口转发说明](https://man.openbsd.org/ssh.1#L)。
