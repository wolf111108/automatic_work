# 系统骨架（离线开发版）

本次实现是架构文档的初始代码骨架，供本机演练和后续接入，不是生产服务。根 README、L2 协议和各 WF 文档仍是业务规则来源。离线 `run spec` 是骨架自己的启动配置，不是完整的 TaskRequest 或 RunBrief；示例中的版本引用是虚构标识，不代表已经校验快照内容或授权。

## 已实现

- WF00–WF11 的阶段名称、主交付物和依赖登记。WF11 作为跨环节服务预留；WF09/10 可在后续扩展为独立观察运行。
- SQLite 本地账本：以事务创建运行和 12 个任务、请求键去重、持久化任务阻塞结果与审计。相同键和不同参数会拒绝；单机使用，不是多写服务。
- 本地内容寻址 JSON 对象存储：以 SHA-256 命名，不覆盖已有对象，读取时核对哈希。对象存储目前独立于账本注册；尚无制品信封或每个 WF payload 的完整验证和事务性交接。
- 最小启动配置验证、零预算和 dry_run 限制、调度器无关入口和命令行适配器。全部阶段返回明确的 `blocked/E_NOT_IMPLEMENTED`，不会产生成功制品、调用模型、抓取、生成媒体或发布。
- 账本中的 artifacts 与 outbox 是预留结构，**事件发送、去重消费和对象与账本的交接尚未实现**。

## 运行

需要 Python 3.10+；运行代码无第三方依赖。无需安装：

```bash
export PYTHONPATH="$PWD/src"
python -m automatic_work --data-dir /tmp/automatic-work-demo stages
python -m automatic_work --data-dir /tmp/automatic-work-demo create-run examples/offline-run.json --key demo-001
# 将上一步返回的 run_id 替换到下方
python -m automatic_work --data-dir /tmp/automatic-work-demo inspect RUN_ID
python -m automatic_work --data-dir /tmp/automatic-work-demo execute RUN_ID WF00
python -m unittest discover -s tests -v
```

同一个 `--key` 和相同输入返回原运行；输入不同会报错。演练目录只用于测试，不作为生产数据或备份。

## 尚未实现的边界

租约和心跳、任务依赖校验与完整状态机、预算预留和对账、停止开关、权限和能力快照的真实性检查、事实与版权门禁、完整合同及 WF 专属 schema、ChangeRequest 失效传播、原子交接和 outbox 分发、n8n 接口、媒体处理、发布、指标、记忆治理和归档恢复均未实现。当前版本不能满足 D1/D2 验收，也不能用于生产或无人值守。

后续顺序：完成契约与可解析版本快照及逐 WF 验证 → 实现安全的制品注册/账本/outbox 原子交接与租约恢复 → 实现可复现的离线 WF00–WF07 fixture → 接入 n8n 控制面接口及真实工具 → 在实际授权和验收后再启用发布、分析和学习。完整硬门槛以 `protocols/ACCEPTANCE.md` 为准。
