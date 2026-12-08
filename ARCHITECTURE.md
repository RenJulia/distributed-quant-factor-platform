# 系统架构

平台使用 Python、HTTP 和 MySQL，把一批量化计算拆成带先后关系的任务。Master 负责分配和记录，多个 Worker 独立取数与计算，浏览器查看批次进度及结果。四种选股策略用于演示这条链路。

```mermaid
flowchart TB
    CLI["命令行：导入数据、创建批次"] -->|"写入输入、任务和先后关系"| DB[("共享 MySQL")]
    UI["浏览器工作台"] -->|"查询批次、进度与结果"| M["Master 调度服务"]
    W["Worker 计算进程"] -->|"主动领任务、提交分段成果和最终结果"| M
    M -->|"返回任务、实际输入或数据位置、已保存进度"| W
    M -->|"读取就绪任务，写入进度和结果"| DB
    W -->|"收到数据位置时，通过 Repository 读输入"| DB
```

## 执行流程

1. **导入输入。** 命令行通过 `data.records()` 读取 JSONL，或通过 `data.demo()` 生成模拟数据。 `repository.ingest()` 校验并分片，把输入说明写入 `datasets`，股票记录写入 `stocks`。
2. **创建批次。** `run` 命令调用 `repository.create()`，它读取分片数并调用 `dag.plan()`。批次、代码识别值、任务和前置关系分别写入 `runs`、`run_versions`、`tasks`、`edges`。同一输入可用于多次计算，每次用自己的批次编号。
3. **领取任务。** `worker.work()` 发起 `POST /claim`。Master 的 `Handler.do_POST()` 调用 `repository.claim()`，检查先前任务是否完成，再登记执行者。同一批次的领取操作在登记时短暂排队，登记完成后各 Worker 独立计算。首次领取的 `checkpoints` 为空，重新领取时带回已保存的分段成果。
4. **准备数据。** Master 的 `pool.dispatch()` 决定将实际数据 `value` 随任务返回，还是只给数据位置 `ref`。Worker 的 `pool.load()` 直接使用 `value`；遇到 `ref` 时，通过 `repository.read_ref()` 从 MySQL 读取。默认每项任务的输入值内联预算为 64 KiB。
5. **分段计算与提交。** `worker.execute()` 统一调用 `checkpoints.resume()`。每完成一段，通过 `POST /checkpoint` 将段号、下一位置和成果交给 Master，由 `repository.checkpoint()` 写入。整项完成后，`POST /finish` 触发 `repository.update()`，同时保存结果和完成状态。Worker 会定期报告仍在运行。长时间未报告后，其他 Worker 可以接手并从已保存的位置继续；之前的执行者不能以原提交编号覆盖它的结果。
6. **显示结果。** 浏览器通过 `GET /runs` 查询列表，通过 `GET /runs/<批次编号>` 查询详情。后端的 `repository.inspect()` 返回任务状态和最终合并结果。

## 计算依赖

原始指标按股票分片并行计算。所有分片的摘要到齐后，统计任务生成全体均值和标准差。各评分任务读取本片指标和这份统一标准，分别产出本片候选；最后一个合并任务生成全体排名。分成 S 片时，共有 2S+2 个任务。

[启动与部署](README.md) · [项目进度](PROGRESS.md)
