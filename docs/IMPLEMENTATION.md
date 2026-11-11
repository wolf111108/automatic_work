# 0.3.0 真实文本草稿链

实施日期：2026-11-09。兼容 L2 契约 1.0.0；不改变业务门槛。v0.3.0 在 0.2.0 骨架上加入 draft 运行模式与 WF00—WF03 真实文本生产链；生产发布仍须通过 ACCEPTANCE 中的 D1—D5（当前处于 D2「草稿链、发布权限关闭」阶段）。

## 已实现范围

| 能力 | 实现与边界 |
| --- | --- |
| 契约 | ArtifactEnvelope、引用、TaskRequest、StageResult、Money、SourceRecord、RightsRecord、GenerationRecord、12个payload类；包含所有WF顶层必填字段 |
| 依赖 | 显式WF注册表；WF04/WF05互不依赖，WF06等待两者；WF07依赖证据和全部制作包 |
| 状态 | 创建12个任务、领取租约、心跳CAS、完成/阻塞/失败结果、停止、失效传播；过期租约可经 reconcile 核对后恢复或转 blocked |
| 持久化 | 本地SHA-256内容寻址对象；先写对象、再在事务中登记制品/结果/outbox；事务失败留下孤儿，不发成功事件 |
| 迁移 | SQLite 前向迁移（PRAGMA user_version + schema_migrations）；v0=v0.2.0基线，v1新增 runs.environment 与 provider_calls 表；旧库原位升级有兼容性测试，不做降级 |
| 幂等 | schedule_key绑定创建意图指纹；同key不同配置拒绝；已完成任务返回同一结果并复核制品 |
| 成本 | 整数分预算；内容额度与日额度同时原子预留；真实费用按 provider_calls 记录并结算；unknown费用继续占用预留并进入reconcile清单，绝不记为零 |
| 运行模式 | fixture（默认，与v0.2.0行为一致）/ draft；draft仅授予fetch_public与generate_paid，publish不可配置授予；各环节research/verification/script独立fixture/real切换 |
| Provider | ChatProvider抽象：指令区与不可信数据区分离（提示注入隔离）、request_key幂等；内置StubChatProvider（零费用）与DeepSeekProvider（OpenAI兼容JSON输出、退避≤3、超时转unknown对账） |
| WF01采集 | RSS/Atom与静态网页只读采集；SSRF防护（仅http/https、DNS解析后拒绝内网/云元数据、重定向逐跳复检、可选域名白名单）；快照+哈希入对象存储；转载按正文摘要归并origin_group；受限工具循环限调用数/费用/时长；付费墙/验证码/403记录跳过不绕过 |
| WF02核验 | 裁决为规则映射：独立来源按origin_group计数（转载不重复计）、矛盾即contested、超P01复核窗口(6h/24h/30d)过期、无来源unsupported；数字断言附确定性复算记录（受限算术求值器）；qualified强制限定措辞与单源例外登记；核心断言无证据blocked/E_CORE_CLAIM_UNRESOLVED；模型仅辅助拆分复合句，不参与裁决 |
| WF03脚本 | 模型起草+代码裁决：claim_ids必须⊆批准集（新事实拒收并进入修复循环）、qualified限定词必须逐字保留(T06)、narration_full与分镜拼接一致、标题≤3；修复超限blocked；输出ScriptPackage+同版本Markdown视图 |
| 冻结配置 | 运行策略、离线政策、空记忆和能力快照保存内容哈希；只引用固定版本 |
| 返工 | 失效事件保留历史对象，只标记目标和传递消费者失效；创建新修订与预算审批尚待实现 |
| WF11 | 独立归档任务入口；不作为线性末尾节点，不自递归；真实备份适配器未配置时blocked |
| 接入 | CLI（demo/draft/status/advance/stop/archive/recovery/reconcile/provider-calls/schemas/serve）、带Bearer鉴权的HTTP API（新增/reconcile与/provider-calls）、n8n手动探针与12个阶段子流程模板 |

SQLite只由一个业务服务写入。部署使用一个Uvicorn worker、一个离线执行槽。不要同时让CLI和服务执行同一数据目录的任务，也不要把SQLite放在NFS上。数据库事务支持竞争检测不等于支持多机执行。

## 离线样例与draft链的含义

fixture模式（默认）：WF00生成零预算的RunBrief，WF01生成明确标记fixture、无外网请求、无真实证据的ResearchBundle。WF02缺少独立核验适配器，因此blocked。WF03—WF10保持planned；WF11可通过archive命令请求，未接入备份能力时同样blocked。这里的succeeded仅表示离线样例结构和交接成功。

draft模式：WF01执行真实只读采集并产出可追溯的ResearchBundle（来源快照、origin_group、时效摘要、受限工具循环日志）；WF02按规则裁决产出VerifiedDossier；WF03在批准断言内产出ScriptPackage与Markdown视图。每次模型调用在provider_calls表留有供应商、模型、版本与费用记录。缺来源→E_SOURCE_INSUFFICIENT，核心断言无证据→E_CORE_CLAIM_UNRESOLVED，缺预算→E_BUDGET，全部正确阻塞而非降级通过。发布在draft模式下不可授予，WF08保持关闭。

## 尚未实现，禁止直接开启生产

- WF04/05媒体、WF06渲染、WF07独立质检、WF08发布与对账、WF09真实指标、WF10治理激活、WF11独立备份和删除。
- WF01动态页面采集（Playwright）、WF02反证的主动补充检索（当前反证来自已采集来源的矛盾标记）、真实凭据存储（当前仅环境变量注入）。
- payload中的部分嵌套object保留为JSON字典，语义门禁需要各适配器按L2细化；结构校验不证明版权、事实或媒体质量。当前拒绝未声明字段，新增兼容字段需要升级实现与测试。
- 付费/异步适配器、外部任务ID登记、自动重试/等待恢复、发布意图互斥、真实凭据存储、资源监控和恢复演练。预算账本已单独测试，未对接供应商计费。
- 跨运行分析窗口、记忆检索/激活、返工新修订创建、outbox消费者去重及外部传输适配器。API只提供待发送事件与确认入口，调用方必须按event_id去重，处理成功后再ack。
- n8n导入、容器构建与目标云服务器部署未验收。模板均inactive、无账号或凭据，不能直接声称无人值守。

fixture运行器硬性拒绝非零max_cost和非空allowed_side_effects。draft运行器将副作用限制在fetch_public/generate_paid内，且必须经过预算预留、provider_calls登记与unknown对账；publish在任何模式下都不可通过配置授予。真实DeepSeek凭据仅经DEEPSEEK_API_KEY环境变量注入，禁止提交仓库。

## 使用

环境变量表：AW_ENVIRONMENT(fixture|draft)、AW_LLM_PROVIDER(stub|deepseek)、AW_LLM_MODEL、AW_LLM_BASE_URL、AW_LLM_API_KEY_ENV、AW_RESEARCH_MODE/AW_VERIFICATION_MODE/AW_SCRIPT_MODE(fixture|real)、AW_CONTENT_BUDGET_MINOR、AW_DAILY_BUDGET_MINOR、AW_TOOL_MAX_CALLS、AW_TOOL_MAX_COST_MINOR、AW_TOOL_MAX_SECONDS、AW_DOMAIN_ALLOWLIST、AW_FETCH_ENABLED、AW_FETCH_TIMEOUT_SECONDS、AW_FETCH_MAX_BYTES。

```bash
automatic-work --data-dir var draft --key topic-001 --topic "主题" --source https://example.org/feed.xml --content-budget 100 --daily-budget 200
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
