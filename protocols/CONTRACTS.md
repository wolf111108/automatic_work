# 通用交付契约

> 实施状态：本文保留0.1.0设计基线；2026-11-09新增离线骨架。已实现范围与实际测试见 [实施说明](../docs/IMPLEMENTATION.md) 和 [验证记录](../docs/VALIDATION.md)，不代表本规范全部完成。

协议版本：1.1.0｜文档基线：0.1.0｜适用：所有 WF 和 SKILL

这是字段级设计规范，当前不提供 JSON Schema 或程序实现。实现阶段必须据此编写验证器及契约测试。字段表未标“可空/可选”即必填；示例 ID 均为虚构。

## 1. 基础约定

机器交付使用 UTF-8 JSON；供人审阅的 Markdown 是同一交付物的附属视图，不能成为另一份独立事实来源。大列表可存为 JSONL、表格快照可存为 Parquet/CSV，通过 BlobRef 引用。所有数字写明单位；金额使用整数分，不使用二进制浮点表示货币。

时间戳为带时区的 RFC3339，存储统一 UTC，例如 `2026-11-04T08:00:00Z`；本地排期同时记录 `Asia/Shanghai` 等 IANA 时区。缺失值用 null 和原因，禁止用 0、空字符串或伪造时间替代未知事实。

`run_id` 标识一次冻结配置的运行；`content_id` 标识一个内容主题实例，跨返工保持不变；`task_id` 标识一个阶段任务；`attempt` 标识技术重试次数。全新内容生成新的 content_id。分析窗口可生成独立 run_id，但必须引用原发布记录。ID 使用不包含账号、手机号等个人信息的 UUID/ULID。

同一 `artifact_id` 的修订以 `revision` 递增，历史字节不可覆盖；同一修订的哈希变化属于完整性故障。制品信封的 SHA-256 由注册表和引用保存，不写入自身，避免自引用哈希。

## 2. ArtifactEnvelope：每个交付物的外层

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| schema_version | string | 本契约语义版本，如 1.0.0 |
| artifact_type | enum | RunBrief、ResearchBundle、VerifiedDossier、ScriptPackage、VisualBundle、AudioBundle、RenderPackage、ReleaseDecision、PublishReceipt、PerformanceReport、LearningProposal、ArchiveRecord |
| artifact_id / revision | string / integer | 稳定 ID；revision≥1 |
| run_id / content_id / stage_id | string / string或null / string | 聚合报告可空 content_id，同时在 payload 列出成员；stage_id 为 WF00—WF11 |
| created_at | timestamp | 实际创建时间 |
| producer | object | `role`、`agent_id`、`implementation_version`；不能只写模型名 |
| input_refs | ArtifactRef[] | 输入精确版本；无输入时空数组 |
| policy_bundle_ref | VersionRef | 固定本次使用的 L2 政策集 |
| strategy_ref / memory_snapshot_ref | VersionRef | 固定的策略与记忆快照；没有经验时用明确的空快照版本 |
| skill_refs | VersionRef[] | 实际执行过的技能及版本 |
| payload | object | 由该 WF 的字段表定义 |
| attachments | BlobRef[] | 原始证据、媒体、报告等；允许空数组 |
| validation | object | `schema_valid` boolean、`checked_at` timestamp、`validator_version` string、`report_ref` BlobRef或null；格式正确不等于可发布 |
| data_classification | enum | public、internal、restricted |
| audit_refs | BlobRef[] | 脱敏后的执行与费用证据引用 |

## 3. 公共引用与对象

**ArtifactRef**：`artifact_id` string、`artifact_type` string、`revision` integer、`schema_version` string、`uri` string、`sha256` 64位十六进制字符串。URI 是受控制品地址；读取权限通过身份系统授予，不把带凭据的临时 URL 当永久标识。

**VersionRef**：`id` string、`version` string、`digest` string、`uri` string。用于策略、协议、技能、模板、记忆快照与能力登记。运行开始后固定这些引用。

**BlobRef**：`blob_id` string、`uri` string、`sha256` string、`bytes` 非负整数、`media_type` string、`created_at` timestamp、`access_class` enum(public/internal/restricted)、`retention_class` string、`rights_ref` string或null。版权相关素材必须关联 RightsRecord；配置和技术日志可空。签名下载地址仅在工具执行时临时生成，不写入长久交付物。不能假定对象存储 ETag 就是 SHA-256。

**Money**：`currency` string（首期 CNY）、`amount_minor` 非负整数。记录预算、预留、已计费和退款为不同字段。`cost_unknown` 时禁止用零成本结算或释放全部预留。

**SourceRecord**：`source_id`、`canonical_url`、`publisher`、`source_type`（primary/research/report/repost/user_content）、`retrieved_at`、`published_at`可空、`event_at`可空、`origin_group_id`、`snapshot_ref` BlobRef或null、`snapshot_limit_reason`可空、`locator`（章节/段落/页码/时间码）、`excerpt`（最小必要摘录）、`content_digest`、`access_basis`、`rights_ref`可空。相同 origin_group_id 不计作独立来源；快照受许可限制时保留合法的最小定位信息。

**RightsRecord**：`rights_id`、`asset_id`、`rights_holder`、`basis`（owned/licensed/public_domain/provider_terms）、`proof_ref` BlobRef、`allowed_platforms` string[]、`commercial_use` boolean、`derivative_use` boolean、`attribution_text` string或null、`valid_from`、`valid_until`可空、`territory` string[]、`restrictions` string[]、`verified_at`、`verifier`。允许下载不等于允许剪辑、商用或在目标平台发布。授权期限不明确时按 unknown 阻塞，不推定永久。

**GenerationRecord**：`provider`、`model_or_tool`、`version`、`template_ref`可空、`prompt_ref` BlobRef或null、`prompt_digest`、`parameters` object、`seed`可空、`provider_job_id`可空、`generated_at`、`input_asset_refs` BlobRef[]、`usage_cost` Money或null、`cost_status`（estimated/confirmed/unknown）、`terms_ref` VersionRef。保存配置用于追踪，不承诺非确定性模型逐字节重现。

**CheckResult**：`check_id`、`status`（pass/fail/unknown/not_applicable）、`severity`（critical/major/minor）、`evidence_refs`、`measured_value`可空、`expected_rule`、`reason`、`checker`、`checked_at`。unknown 不能折算为 pass；not_applicable 必须有明确理由和政策允许。

**CapabilityRecord**：`capability_id`、`provider`、`account_ref`、`mode`（api/assisted/offline）、`status`（unknown/available/unavailable/expired）、`operations` string[]、`scope_names` string[]、`limits` object、`allowed_use`、`documentation_ref`、`verified_at`、`expires_at`、`smoke_test_ref`可空。文档核验与真实账号测试分别记录。

## 4. TaskRequest：跨环节调用

| 字段 | 类型 | 约束 |
| --- | --- | --- |
| request_version / task_id / run_id / content_id / stage_id | string | 内容可空的规则同上 |
| input_refs | ArtifactRef[] | 只接受目标协议规定的类型和兼容版本 |
| policy_bundle_ref / strategy_ref / memory_snapshot_ref | VersionRef | 与运行账本一致 |
| capability_snapshot_ref | VersionRef | 只开放本任务所需操作 |
| idempotency_key | string | 同一业务意图重试时保持不变 |
| attempt / max_attempts | integer | 从1计数；不得自行无限增大 |
| deadline_at | timestamp | 超过后禁止新发付费和发布请求 |
| budget_reservation_id | string或null | 付费前必须存在有效预留 |
| max_cost | Money | 未授权时为0 |
| allowed_side_effects | string[] | 如 fetch_public、generate_paid、publish；禁止默认全权限 |
| output_namespace | string | 本任务唯一可写制品前缀 |

## 5. StageResult：成功、等待和失败都必须交付

字段：`task_id`、`run_id`、`stage_id`、`attempt`、`result_status`、`output_refs` ArtifactRef[]、`checks` CheckResult[]、`cost` Money或null、`cost_status`、`side_effects` object[]、`error` object或null、`next_action`、`completed_at`可空。

`result_status` 取 succeeded / waiting / blocked / needs_revision / failed / cancelled。成功要求该阶段全部必需输出和检查齐全。waiting 用于异步任务或平台审核，并返回 `resume_after`、`external_job_ref` 和截止时间；不能把半成品交给依赖最终结果的消费者。

`side_effects` 每项包含 `kind`、`provider`、`request_key`、`external_id`可空、`state`（confirmed/unknown/failed）、`observed_at`。error 包含 `code`、`category`、`retryable`、`message`（脱敏）、`evidence_ref`可空。next_action 取 continue / retry / reconcile / revise_upstream / await_capability / stop / escalate。

## 6. 返工与失效传播

**ChangeRequest** 字段：`change_id`、`from_stage`、`target_stage`、`affected_refs`、`reason`、`requested_delta`、`checks_to_repeat`、`cost_estimate`、`created_at`。由调度器确认预算后创建新修订。消费者必须对照任务账本中的有效引用，不能选择名为 latest 的文件。

更改事实证据会使脚本及其下游失效；更改一个画面通常使对应视觉包、成片、审核失效；更改发布标题或 AI 声明也使旧审核失效。审核通过后不得静默改字、重新编码或替换文件。

失效采用注册表追加事件标记，原始交付物仍可用于审计。禁止改写旧文件中的状态来伪造历史。

## 7. 交接提交协议

先写任务临时前缀 → 校验结构与哈希 → 发布不可变对象 → 在任务账本事务中注册制品和阶段结果 → 写出待发送事件 → 分发消费者。账本失败时对象为未引用孤儿，延后清理；对象上传失败时禁止成功事件。重复事件按 event_id 去重，任务领取依赖账本状态，不能仅靠消息“只发一次”。

事件记录 `event_id`、`event_type`、`task_id`、`run_id`、`artifact_refs`、`occurred_at`、`producer`、`schema_version`。本规范可由单机数据库加轮询实现，不要求立即引入消息中间件。

## 1.1.0 实现扩展

v0.3.1 新产生的 ArtifactEnvelope 使用1.1.0，读取兼容1.x旧制品，但新增业务执行仍需有效证据。SourceRecord增加可选 `extracted_text_ref: BlobRef|null`，指向实际用于定位的 UTF-8 正文；真实核验要求该字段存在且 SHA-256 与 content_digest 一致。原始snapshot_ref保留，不能以模型复述替代原文。

WF01 `claims_to_check[].evidence` 保存 source_id 与完整quote；WF02输出证据记录增加 text_ref、start/end字符偏移与locator。引用必须按制品类型唯一选择，payload引用须与信封input_refs精确一致。计算记录使用真实BlobRef；不能写入未保存的虚构计算引用。

当前严格摘录生产配置是实现能力子集，不降低P01/P02等政策门槛。任意语义改写仍需要额外审核。
