# 0.2.0 系统骨架

实施日期：2026-11-09。兼容 L2 契约 1.0.0；不改变业务门槛。现阶段交付可运行的控制面和阶段接口，生产上线仍须通过 ACCEPTANCE 中的 D1—D5。

## 已实现范围

| 能力 | 实现与边界 |
| --- | --- |
| 契约 | ArtifactEnvelope、引用、TaskRequest、StageResult、Money、SourceRecord、RightsRecord、GenerationRecord、12个payload类；包含所有WF顶层必填字段 |
| 依赖 | 显式WF注册表；WF04/WF05互不依赖，WF06等待两者；WF07依赖证据和全部制作包 |
| 状态 | 创建12个任务、领取租约、心跳CAS、完成/阻塞/失败结果、停止、失效传播；过期租约只列入对账，不自动抢占重跑 |
| 持久化 | 本地SHA-256内容寻址对象；先写对象、再在事务中登记制品/结果/outbox；事务失败留下孤儿，不发成功事件 |
| 幂等 | schedule_key绑定创建意图指纹；同key不同配置拒绝；已完成任务返回同一结果并复核制品 |
| 成本 | 整数分预算；内容额度与日额度同时原子预留；unknown费用继续占用预留；已结算金额不可静默改写 |
| 冻结配置 | 运行策略、离线政策、空记忆和能力快照保存内容哈希；只引用固定版本 |
| 返工 | 失效事件保留历史对象，只标记目标和传递消费者失效；创建新修订与预算审批尚待实现 |
| WF11 | 独立归档任务入口；不作为线性末尾节点，不自递归；真实备份适配器未配置时blocked |
| 接入 | CLI、带Bearer鉴权的HTTP API、n8n手动探针与12个阶段子流程模板 |

SQLite只由一个业务服务写入。部署使用一个Uvicorn worker、一个离线执行槽。不要同时让CLI和服务执行同一数据目录的任务，也不要把SQLite放在NFS上。数据库事务支持竞争检测不等于支持多机执行。

## 离线样例的含义

WF00生成零预算的RunBrief，WF01生成明确标记fixture、无外网请求、无真实证据的ResearchBundle。WF02缺少独立核验适配器，因此blocked。WF03—WF10保持planned；WF11可通过archive命令请求，未接入备份能力时同样blocked。

这里的succeeded仅表示离线样例结构和交接成功，不能解释成真实选题或事实门禁通过。样例不构造视频占位文件冒充成片，也不制造published回执。Demo命令返回退出码0表示演练正常结束，业务状态仍需读JSON中的status。

## 尚未实现，禁止直接开启生产

- WF01真实采集、WF02事实判定、WF03脚本生成、WF04/05媒体、WF06渲染、WF07独立质检、WF08发布与对账、WF09真实指标、WF10治理激活、WF11独立备份和删除。
- payload中的部分嵌套object保留为JSON字典，语义门禁需要各适配器按L2细化；结构校验不证明版权、事实或媒体质量。当前拒绝未声明字段，新增兼容字段需要升级实现与测试。
- 付费/异步适配器、外部任务ID登记、自动重试/等待恢复、发布意图互斥、真实凭据存储、资源监控和恢复演练。预算账本已单独测试，未对接供应商计费。
- 跨运行分析窗口、记忆检索/激活、返工新修订创建、outbox消费者去重及外部传输适配器。API只提供待发送事件与确认入口，调用方必须按event_id去重，处理成功后再ack。
- n8n导入、容器构建与目标云服务器部署未验收。模板均inactive、无账号或凭据，不能直接声称无人值守。

运行器硬性拒绝非零max_cost和非空allowed_side_effects。增加真实提供商时必须先实现相应授权、预留、对账、取消和证据检查流程；不得通过改一个开关绕过这些缺项。

## 使用

```bash
automatic-work --data-dir var init
automatic-work --data-dir var demo --key local-probe
automatic-work --data-dir var status <run_id>
automatic-work --data-dir var advance <run_id>
automatic-work --data-dir var stop <run_id>
automatic-work --data-dir var archive <run_id>
automatic-work --data-dir var recovery
automatic-work schemas --output schemas
```

`schemas`生成15份结构Schema用于接口开发；Pydantic运行时还执行跨字段检查，JSON Schema不能替代完整运行时校验。输出Schema作为本地生成物；无需把真实运行数据提交Git。

设置AW_API_TOKEN后执行`automatic-work --data-dir var serve`，默认监听127.0.0.1:8000。`/docs`是本地OpenAPI说明，`/healthz`只公开健康状态。业务请求使用`Authorization: Bearer <token>`。未配置token时业务接口全部拒绝；不要在日志或仓库中保存令牌。

| HTTP接口 | 用途 |
| --- | --- |
| GET /stages | 环节、输出类型、协议路径与依赖 |
| POST /runs | 输入schedule_key、objective、deadline_minutes；创建或返回幂等运行 |
| GET /runs/{id} | 状态、任务、冻结配置与结果 |
| POST /runs/{id}/advance | 串行执行一个ready任务 |
| POST /tasks/{id}/execute | 执行账本中的固定任务；不接受调用方覆写权限 |
| POST /stages/{stage}/tasks/{id}/execute | n8n子流程入口，额外检查stage匹配 |
| POST /runs/{id}/stop | 停止新任务，保留已完成证据 |
| POST /runs/{id}/archive | 请求独立WF11任务 |
| GET /recovery/expired-leases | 只读列出需对账的租约，禁止直接重放 |
| GET /events；POST /events/{id}/ack | outbox读取与幂等确认 |

HTTP200表示请求成功处理，必须继续检查任务的result_status和run.status。blocked不会被当作工作流成功放行。

## 单机容器配置

复制`.env.example`为`.env`，在本地生成AW_API_TOKEN。`docker compose up --build -d`启动业务API。运行对象和SQLite在runtime_data卷，源码不保存运行数据。需要n8n时，另填写经过核验的精确N8N_IMAGE标签/摘要和独立N8N_ENCRYPTION_KEY，然后使用：

```bash
docker compose -f compose.yaml -f compose.n8n.yaml up --build -d
```

两个服务仅映射宿主机127.0.0.1端口；n8n内置数据库与业务SQLite位于不同卷。API进程使用非root用户，不挂Docker socket。管理界面通过SSH隧道访问；此配置不包含公网回调、真实内容处理沙箱、生产密钥备份或外部监控。

## ADR-007：Python薄服务与SQLite

复用Pydantic、FastAPI/Uvicorn和Python标准库sqlite3；不引入ORM、Redis、任务队列或Agent框架。理由是符合2核4GB、单写服务、供应商可替换的首期边界。n8n和CLI共用应用服务，业务规则不写进节点表达式。

已按实际环境生成requirements.lock；Python3.12本地验证，Python3.11兼容性由CI矩阵检查。版本升级必须重新生成依赖锁并运行故障测试。

实现依据：[Pydantic](https://docs.pydantic.dev/latest/concepts/strict_mode/)、[FastAPI应用拆分](https://fastapi.tiangolo.com/tutorial/bigger-applications/)、[sqlite3](https://docs.python.org/3/library/sqlite3.html)、[SQLite事务](https://www.sqlite.org/lang_transaction.html)、[SQLite WAL](https://www.sqlite.org/wal.html)、[n8n导入导出](https://docs.n8n.io/workflows/export-import/)。
