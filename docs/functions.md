# 源码查询手册

[回到图解](strategy-walkthrough.md) · 按运行顺序查找。点击函数名打开源码。括号中是传入参数，self 和 cls 由 Python 提供，省略展示。右列同时说明返回值和写库、启动进程等动作。覆盖平台自有 Python 函数、工作台具名函数与下载模板，不含第三方库、测试和生成代码。

## 1　启动与连接

### [quant/configure.py](../quant/configure.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`main()`](../quant/configure.py#L9) | 首次生成令牌和数据库密码到 .env，已有文件原样保留 |

### [quant/config.py](../quant/config.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`setting(key, default=None)`](../quant/config.py#L15) | 根据键读取 QUANT_ 开头的环境变量，未设置则返回默认值。进程环境优先于启动时选定的配置文件 |
| [`master_url()`](../quant/config.py#L19) | 读取 QUANT_MASTER_URL，缺省连接本机 8767 端口 |

### [Client 一键启动](../scripts/start_client.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| `prepare_config(path)` | 首次生成 client.env 并退出，已有文件保持原样 |
| `validate(get, master)` | 检查配置和挂载目录，返回机器名 |
| `ssh_command(get, master)`、`tunnel(get, master, stop)` | 按配置生成转发命令并管理 SSH 进程，未指定目标时跳过 |
| [`check(master, dataset)`](../scripts/check_node.py) | 检查接口、MySQL、行情和结果目录，失败时中止启动 |
| `main()` | 选择配置文件、检查连接并启动 Launcher |

### [quant/__main__.py](../quant/__main__.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`bounded(low, high)`](../quant/__main__.py#L11) | 给定上下限，返回命令行整数校验函数 |
| [`bounded.parse(s)`](../quant/__main__.py#L12) | 把字符串转成范围内整数，越界抛错 |
| [`main()`](../quant/__main__.py#L20) | 解析进程参数，按 init、brazil、serve、launcher、worker、show 分派。show 输出批次 JSON |

### [quant/common/network.py](../quant/common/network.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| `create_app(lease=30)` | 返回注册好路由和异常处理的 FastAPI 应用，租约单位为秒 |
| `limits(req, call_next)`、`authorize(auth)` | 限制 POST 请求体为 32 MiB 以内，业务接口校验令牌 |
| `workspace()`、`workspace_script()`、`graph_script()` | 返回网页及两个脚本 |
| `stock_examples()`、`independent_examples()`、`datasets()` | 返回示例文件和源码，或行情和字段字典 |
| `runs()`、`detail(run)` | 返回历史批次列表或指定批次的任务、依赖与报告 |
| `preview(body: Batch)`、`submit(body: Batch)` | 输入行情和策略列表，预览返回图，提交返回批次号 |
| `resume(body: Resume)` | 输入原批次号和可选修正源码，返回新批次号、复用数和待计算数 |
| `register(body: Host)`、`claim(body: Claim)` | 登记机器并返回任务需求，或为 Worker 申请任务 |
| `beat(body: Lease, response)`、`report_error(body: Failure, response)` | 续租或上报错误，返回 ok。租约失效时返回 409 |
| [`request(url, path, body=None)`](../quant/common/http_client.py) | Launcher 或 Worker 发送带令牌的 GET 或 JSON POST，返回解码后的响应 |

## 2　工作台

### [quant/web/index.html](../quant/web/index.html)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`prepare(params)`](../quant/web/index.html#L301) | 标准模板返回经校验的窗口字典 |
| [`workflow(data, params)`](../quant/web/index.html#L310) | 声明并行因子和汇总，返回最终引用 |
| [`count(mom, vol, params)`](../quant/web/index.html#L320) | 两个因子表按股票和日期内连接，返回匹配行数 |
| [`summary(data, params)`](../quant/web/index.html#L324) | 把整数列表加总成报告字典 |
| [`get(path, body)`](../quant/web/index.html#L339) | 浏览器请求，带 body 时使用 POST，返回 JSON |
| [`node(tag, text)`](../quant/web/index.html#L349) | 创建带文本的页面元素 |
| [`table(headers, rows)`](../quant/web/index.html#L355) | 以列名、行数据生成表格 |
| [`render(data)`](../quant/web/index.html#L367) | 把批次快照渲染为进度、任务、图和报告 |
| [`schedule()`](../quant/web/index.html#L391) | 依据实时刷新开关和运行状态安排下一次查询 |
| [`refresh(list, selected)`](../quant/web/index.html#L396) | 可选刷新批次列表，读取选中批次详情，用版本号忽略过期请求 |
| [`showReports(show)`](../quant/web/index.html#L448) | 切换新建和报告视图 |
| [`downloadTemplate(id, filename)`](../quant/web/index.html#L464) | 把对应文本块保存为指定文件名的 .py |

### [quant/web/research.js](../quant/web/research.js)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`parameterSchema(source, name)`](../quant/web/research.js#L12) | 解析可选的参数声明，返回 schema 或 null，格式错误指出文件和字段 |
| [`renderParameters(card, schema)`](../quant/web/research.js#L44) | 为策略卡片生成输入框 |
| [`formParams(card, schema, name)`](../quant/web/research.js#L66) | 校验输入并返回一组参数对象 |
| [`fillDatasets(datasets)`](../quant/web/research.js#L81) | 设置行情下拉列表，尽量保留当前选择 |
| [`readParams(input, label)`](../quant/web/research.js#L90) | 把 JSON 文本解析为对象或非空对象数组 |
| [`collectStrategies(entries)`](../quant/web/research.js#L104) | 把每份源码和参数配对，返回配置列表 |
| [`bindResearchForm()`](../quant/web/research.js#L119) | 绑定上传、拖放、删除、预览与提交事件。表单提交时根据按钮选择请求路径 |
| [`updateActions()`](../quant/web/research.js#L136) | 按忙碌状态、行情和文件数更新按钮 |
| [`showParams()`](../quant/web/research.js#L143) | 切换独立参数与批量参数的显示 |
| [`appendStrategy({name,source,schema})`](../quant/web/research.js#L157) | 新建可移除的策略卡片，保存源码与声明 |
| [`addStrategies(selected)`](../quant/web/research.js#L174) | 读取文件或内置示例并添加卡片，处理扩展名、大小和数量 |
| [`showPreview(data)`](../quant/web/research.js#L253) | 将预览任务与边绘入弹窗，关闭时释放图实例 |
| [`renderGraph(data, run)`](../quant/web/research.js#L269) | 显示或更新指定批次的图 |
| [`zoomGraph(graph,factor)`](../quant/web/research.js#L287) | 调整缩放比例 |
| [`fitGraph(graph)`](../quant/web/research.js#L292) | 重算画布范围并限制放大倍数 |
| [`stageGraph(tasks, edges)`](../quant/web/research.js#L298) | 按 kind 聚合分片，合并重复的阶段边，返回阶段和连线 |
| [`stageElements({stages,links})`](../quant/web/research.js#L322) | 根据依赖深度给阶段排位置，生成绘图元素 |
| [`distance(id)`](../quant/web/research.js#L324) | 递归计算上游深度，确定图中的列 |
| [`drawGraph(view,tasks,edges)`](../quant/web/research.js#L369) | 创建或更新 Cytoscape 图，绑定点击和缩放 |
| [`showNode({graph,panel,titles})`](../quant/web/research.js#L421) | 显示选中阶段的分片列表及上游关系 |
| [`reportValue(value)`](../quant/web/research.js#L446) | 将报告值转换成可查看的页面元素 |
| [`appendPage()`](../quant/web/research.js#L456) | 追加下一页报告数据 |
| [`renderResearchResults(data)`](../quant/web/research.js#L472) | 按策略显示等待、错误、指标和报告明细 |

## 3　从策略到任务

### [quant/master/research.py](../quant/master/research.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`_plan(dataset, selections)`](../quant/master/research.py#L7) | 检查配置数量与行情来源，返回计划、任务、图 |
| [`preview(dataset, selections)`](../quant/master/research.py#L18) | 返回可画图的策略名、任务、边，不创建批次 |
| [`submit(dataset, selections)`](../quant/master/research.py#L32) | 写入计划、排序和边，返回新批次编号 |
| [`register(host, slots, memory)`](../quant/master/research.py#L40) | 校验主机名、槽位数和可用内存，刷新登记 |
| [`demand(available=None)`](../quant/master/research.py#L48) | 回收超时任务，返回运行与就绪任务总数 demand 和就绪数 ready |
| [`claim(host, worker, slot, memory, lease)`](../quant/master/research.py#L59) | 结合主机与进程预算，返回 wait 或带凭证的 work 任务 |
| [`detail(run)`](../quant/master/research.py#L77) | 根据上游和主机状态解释 pending，返回任务、边、策略名和报告，未知批次返回 None |

### [quant/common/strategy_loader.py](../quant/common/strategy_loader.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`strategy(source)`](../quant/common/strategy_loader.py#L4) | 执行可信 Python 源码，提取 STRATEGY，检查两个必需方法并返回实例 |

### [quant/common/workflow.py](../quant/common/workflow.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`DataRef.apply(method, *, by, label=None, **options)`](../quant/common/workflow.py#L16) | 以 data 为输入名登记一个步骤，返回 DataRef |
| [`DataRef.__bool__()`](../quant/common/workflow.py#L19) | 禁止把引用当作已算出的真假值 |
| [`Inputs.apply(method, *, by, label=None, **options)`](../quant/common/workflow.py#L27) | 按各自输入名登记一个多输入步骤，返回 DataRef |
| [`combine(**refs)`](../quant/common/workflow.py#L32) | 验证具名引用并打包成 Inputs，本身不产生计算任务 |
| [`Workflow.__init__(implementation)`](../quant/common/workflow.py#L40) | 保存策略实例和初始空步骤表 |
| [`Workflow.add(method, by, refs, label, options)`](../quant/common/workflow.py#L44) | 校验函数、范围、来源及参数签名，写入步骤表，返回引用 |
| [`Workflow.build(params)`](../quant/common/workflow.py#L76) | 调用策略 workflow，补报告节点，从报告逆向裁剪，返回阶段字典 |
| [`run_stage(implementation, plan, kind, parents, partition=None)`](../quant/common/workflow.py#L93) | 按分片读取原始表或上游结果，调用公共函数或私有方法，返回表格、普通值或报告 |

### [quant/master/planner.py](../quant/master/planner.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`build(selections, blocks, days, dataset_version)`](../quant/master/planner.py#L11) | 由策略列表、股票分区、交易日历、版本生成计划、任务字典、TaskGraph。只合并等价公共步骤 |
| [`_expand(stages, partitions, nodes, deps)`](../quant/master/planner.py#L55) | 根据 by 在传入的 nodes 和 deps 字典中写任务及前置任务名，无独立返回值 |

### [quant/master/graph.py](../quant/master/graph.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`TaskGraph.__init__(dependencies)`](../quant/master/graph.py#L8) | 保存任务到前置任务的映射，校验后生成 order |
| [`TaskGraph.nodes()`](../quant/master/graph.py#L18) | 属性，返回任务名元组 |
| [`TaskGraph.terminals()`](../quant/master/graph.py#L22) | 属性，返回没有下游的任务名 |
| [`TaskGraph.edges()`](../quant/master/graph.py#L27) | 属性，返回上游到下游的二元组列表 |

## 4　计算端

TaskSpec 描述任务所属阶段、策略序号、分片和单位数。TaskLease 将批次编号、任务名和领取令牌绑定，防止旧进程覆盖新结果。TaskAssignment 再加上执行信息、租约和内存预算。

### [quant/common/tasks.py](../quant/common/tasks.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`TaskAssignment.from_reply(reply, fallback_budget=0)`](../quant/common/tasks.py#L21) | 从领取响应构造 TaskAssignment，缺少内存预算时用后备值 |

### [quant/client/launcher.py](../quant/client/launcher.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`available_mb()`](../quant/client/launcher.py#L19) | 结合系统和容器限制，扣除预留量，返回可用 MiB |
| [`launch(url, stop, host=None)`](../quant/client/launcher.py#L31) | 登记容量，按槽位启动和回收 Worker，收到停止信号后关闭子进程 |
| [`start(url)`](../quant/client/launcher.py#L69) | 在后台启动 Launcher，返回停止事件和线程 |

### [quant/client/research_worker.py](../quant/client/research_worker.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`heartbeats(url, key, lease)`](../quant/client/research_worker.py#L24) | 在计算期间维护续租线程，退出时停止 |
| [`heartbeats.heartbeat()`](../quant/client/research_worker.py#L27) | 每隔租约时长的三分之一请求续期，凭证失效时结束 |
| [`work(url, host, slot)`](../quant/client/research_worker.py#L46) | 循环检查内存、请求任务、等待或执行 |
| [`execute(url, host, task: TaskAssignment)`](../quant/client/research_worker.py#L71) | 读取计划及上游，执行 run_stage，保存结果。普通异常上报错误，内存不足退回 |
| [`reject(lease: TaskLease, host, budget, reason)`](../quant/client/research_worker.py#L100) | 记录当前主机的预算限制，凭证失效时抛出 LeaseLost |

## 5　行情、文件与数据库

### [quant/data/brazil.py](../quant/data/brazil.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`_digest(path, name='sha256')`](../quant/data/brazil.py#L12) | 返回指定算法的文件摘要 |
| [`_bovdb(db)`](../quant/data/brazil.py#L17) | 从 SQLite 的 price 和 ticker 读股票日线，按完整股票分组逐批产出表格 |
| [`prepare_archive(directory)`](../quant/data/brazil.py#L39) | 验证归档、标记重复键、写分区并返回行情清单版本 |
| [`register(dataset, source)`](../quant/data/brazil.py#L60) | 检查行数与股票跨分区冲突，登记版本后返回标的数和行数 |

### [quant/data/storage.py](../quant/data/storage.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`root()`](../quant/data/storage.py#L13) | 返回共享根目录 |
| [`path_for(key)`](../quant/data/storage.py#L17) | 将相对键解析为目录内路径，禁止越界 |
| [`save_frame(frame, directory)`](../quant/data/storage.py#L24) | 写压缩 Parquet，返回文件键和行数 |
| [`standardize(frame, market)`](../quant/data/market.py) | 统一行情列和类型，保留各市场特有字段 |
| [`dictionary(source)`](../quant/data/market.py) | 按数据版本生成工作台行情字典 |
| [`load_bars(ref, fields)`](../quant/data/market.py) | 按策略声明读取行情列，未声明则读取全部行情列 |
| [`load_frame(ref, dates=None)`](../quant/data/storage.py#L32) | 按引用读取表格，可按日期闭区间过滤 |
| [`publish_manifest(manifest)`](../quant/data/storage.py#L39) | 补日历并按内容哈希发布清单，返回版本引用 |
| [`catalog(source)`](../quant/data/storage.py#L57) | 校验哈希，返回解析后的清单 |
| [`stock_layout(source)`](../quant/data/storage.py#L65) | 返回版本、股票分区映射和日历，旧清单缺日历时生成新版本 |
| [`trading_days(parts)`](../quant/data/storage.py#L76) | 返回交易日列表 |
| [`_sessions(paths)`](../quant/data/storage.py#L81) | 读取日期列、去重排序并缓存元组 |
| [`date_ranges(dates, count=8)`](../quant/data/storage.py#L90) | 把交易日分成连续区间，返回区间名到首尾日期的映射 |

[基础表](../quant/data/schema.sql) 保存 datasets 行情、runs 批次、research_selections 策略配置、research_stages 计算阶段、tasks 任务与 edges 依赖。[研究表](../quant/data/research.sql) 保存 research_task_specs 分片说明、research_hosts 容量与 task_rejections 内存退回记录。

### [quant/data/repository.py](../quant/data/repository.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`encode(obj)`](../quant/data/repository.py#L11) | 序列化为紧凑 JSON，拒绝 NaN 和无穷大 |
| [`transaction()`](../quant/data/repository.py#L17) | 提供数据库游标，正常退出提交，最终关闭连接 |
| [`init()`](../quant/data/repository.py#L30) | 执行两份 SQL 建表脚本 |
| [`lock_run(cursor, run)`](../quant/data/repository.py#L44) | 锁住批次行，串行化同批状态变更 |
| [`update(run, name, token, action, lease, error='')`](../quant/data/repository.py#L58) | 按有效凭证续期或登记错误，返回是否更新成功 |
| [`runs()`](../quant/data/repository.py#L73) | 返回最近 50 个研究批次 |
| [`register_market(dataset, source, asof, symbols, partitions)`](../quant/data/repository.py#L81) | 写入数据集元信息 |
| [`market_source(dataset)`](../quant/data/repository.py#L87) | 按编号取数据清单引用，无记录返回空串 |
| [`datasets()`](../quant/data/repository.py#L94) | 返回已登记的股票行情列表 |
| [`create_research_run(run, dataset, definitions, nodes, order, edges)`](../quant/data/repository.py#L123) | 在一次事务里写批次、计划、任务、优先号和依赖 |
| [`register_host(host, slots, memory)`](../quant/data/repository.py#L137) | 插入或刷新机器容量与最后在线时间 |
| [`_recover(c, run)`](../quant/data/repository.py#L144) | 回收过期任务、传播阻塞，全部结束后记录完成时间 |
| [`_active_runs(c)`](../quant/data/repository.py#L158) | 用现有游标按创建顺序查询活跃批次编号 |
| [`active_runs()`](../quant/data/repository.py#L164) | 新建事务读取活跃批次列表 |
| [`recover_and_measure(run)`](../quant/data/repository.py#L169) | 回收后统计可运行和正在运行的任务 |
| [`claim_candidates(host, slot)`](../quant/data/repository.py#L179) | 检查主机最近 10 秒登记与槽位，返回预算和候选批次 |
| [`claim_task(run, host, worker, memory, lease_seconds, token)`](../quant/data/repository.py#L187) | 按 READY 和退回记录选择一个任务，写入令牌、到期时间、尝试数并返回任务，无任务返回 None |
| [`load_inputs(run, name)`](../quant/data/repository.py#L206) | 返回当前任务所需的局部计划和按优先号排列的上游阶段与结果对 |
| [`_lock_current_lease(c, lease)`](../quant/data/repository.py#L237) | 锁住并核对正在运行且未超时的凭证，返回布尔值 |
| [`finish_task(lease: TaskLease, result)`](../quant/data/repository.py#L244) | 有效时写 done 和结果，返回是否成功 |
| [`reject_task(lease: TaskLease, host, budget_mb, reason)`](../quant/data/repository.py#L253) | 记录主机预算、撤回任务并还原尝试数，返回是否成功 |
| [`research_snapshot(run)`](../quant/data/repository.py#L266) | 按批次读取任务、边、报告、策略名和机器状态，未知批次返回 None |

## 6　策略实际计算

### [factors/__init__.py](../factors/__init__.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`clean(data)`](../factors/__init__.py#L9) | 排除冲突与无效价格，按股票计算相邻交易日收益，返回清洗表 |
| [`forward(data)`](../factors/__init__.py#L19) | 按股票取下一行收益并保留代码，返回结算表 |
| [`market_sums(data)`](../factors/__init__.py#L24) | 每个日期输出收益合计与有效股票数 |
| [`market(data)`](../factors/__init__.py#L28) | 合并各分区统计得到等权市场收益表 |
| [`_panel(data, expr)`](../factors/__init__.py#L34) | 按股票计算表达式，保留有限的 value 及股票和日期 |
| [`momentum(data, window)`](../factors/__init__.py#L38) | 窗口日收益复合得到动量表 |
| [`volatility(data, window)`](../factors/__init__.py#L42) | 滚动样本标准差表 |
| [`liquidity(data, window)`](../factors/__init__.py#L46) | 成交额窗口均值的自然对数表 |
| [`reversal(data, window)`](../factors/__init__.py#L50) | 动量取负得到反转表 |
| [`beta(data, benchmark, window)`](../factors/__init__.py#L54) | 按日期接入市场收益，以滚动协方差除以市场方差得到贝塔表 |
| [`standardize(data)`](../factors/__init__.py#L61) | 按日去均值除以截面标准差，保留有限值 |

### [factors/portfolio.py](../factors/portfolio.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`Portfolio.__init__(schema, weights)`](../factors/portfolio.py#L15) | 保存策略名、字段与权重 |
| [`Portfolio.prepare(params)`](../factors/portfolio.py#L21) | 检查未知键、整数和边界，返回补全的参数 |
| [`Portfolio.workflow(data, params)`](../factors/portfolio.py#L33) | 声明清洗、各因子、选股、匹配与回测，返回回测引用 |
| [`Portfolio.rank(params, **signals)`](../factors/portfolio.py#L51) | 按股票日期匹配因子、加权、每日取前 top 名 |
| [`Portfolio.match(picks, returns, params)`](../factors/portfolio.py#L60) | 将选股表与次日收益匹配并保留空仓日期 |
| [`Portfolio.backtest(data, params)`](../factors/portfolio.py#L65) | 按时间计算等权净收益与换手，返回天数、累计收益、回撤、夏普、换手、末日和持仓 |

### [examples/subtasks/qlib_topk.py](../examples/subtasks/qlib_topk.py)

| 调用与输入 | 返回值或执行效果 |
|---|---|
| [`Rotation.prepare(params)`](../examples/subtasks/qlib_topk.py#L26) | 复用 Portfolio 的校验并约束窗口关系和替换上限 |
| [`Rotation.workflow(data, params)`](../examples/subtasks/qlib_topk.py#L32) | 四条因子分支汇合评分，轮换后匹配收益并回测 |
| [`Rotation.score(params, **signals)`](../examples/subtasks/qlib_topk.py#L46) | 合并标准化因子，返回各股票每日得分表 |
| [`Rotation.rotate(data, params)`](../examples/subtasks/qlib_topk.py#L53) | 按日更新持仓，返回日期与股票编号表 |

[四份基础示例](../examples) 只声明参数与权重，复用 Portfolio。下载模板的 count 和 summary 是该示例自定义方法，平台只要求 prepare 与 workflow。
