# WF00 · 策略与任务规划

契约：RunBrief@1.0.0｜角色：Planner｜下游：所有环节

## 职责与输入

将长期策略变成本次可执行任务，固定范围、版本、预算、排期和停止条件。不能自行新增账号授权、提高预算或降低审核标准。

输入为已批准的 StrategySnapshot、有效 CapabilityRecord 集合、记忆快照，以及可选 PerformanceReport。StrategySnapshot 由 VersionRef 引用，至少包含 owner、approved_at、account_ref、audience、content_pillars、excluded_topics、production_profile、budget_policy、automation_scope、experiment_allowlist、retention_policy_ref、valid_until。缺少批准记录时只允许文档/无副作用演练。

## 标准流程

1. 校验策略版本、账号身份引用、时区、权限有效期和停止开关。
2. 读取适用的有效记忆与历史表现；区分观察和已批准策略，不把分析建议直接当授权。
3. 确定一个内容目标、观众、主题边界、发布窗口和观察指标。相同排期任务按调度键去重。
4. 评估所需能力、资源和预算；冻结策略/政策/技能/记忆版本。费用未经批准则设为0，不调用付费服务。
5. 写出 RunBrief，登记运行与阶段任务；下游只使用这个快照。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| objective / audience / value_proposition | string | 明确内容要解决的问题和目标人群 |
| account_ref / platform / language | string | 首期platform=douyin；账号仅用内部标识 |
| topic_constraints | object | include、exclude为string[]；不得绕政策禁区 |
| production_profile | object | duration_min_s、duration_max_s、width、height、fps_num、fps_den、format、audio_sample_rate；数值带单位 |
| publish_window | object | earliest_at、latest_at为timestamp，timezone为IANA名称 |
| deadline_at | timestamp | 超过后停止新付费/发布，重新规划需新运行 |
| publish_mode | enum | dry_run / authorized_api / assisted；初始dry_run |
| capability_snapshot_ref | VersionRef | 声明各工具和发布能力实际状态 |
| budget | object | content_limit、daily_limit为Money；approval_ref为VersionRef；无授权limit=0 |
| resource_profile | object | heavy_concurrency默认1，api_concurrency默认2；实际需测试 |
| success_metrics / guardrails | string[] | 引用指标字典名和硬护栏 |
| experiment_ref | VersionRef或null | 没有预登记实验则空 |
| memory_selection | object[] | memory_id、revision、applicability_reason；默认≤5条 |
| stop_conditions | string[] | 至少包含证据/权利不合格、预算/权限失效与不明副作用 |

外层使用 [ArtifactEnvelope](../CONTRACTS.md)。本次参数为空不能写“按常规处理”交给下游猜。

## 验收与异常

G0：所有必须字段明确；目标在批准范围；预算和能力的状态真实；排期与证据有效期可执行。未知发布权限可以生成dry_run任务，不能标成authorized_api。

策略冲突→blocked/E_STRATEGY_CONFLICT；无付费额度→仅走已允许的零成本路径，否则blocked/E_BUDGET；时间窗口过期→cancelled并生成重新规划提案。策略变更不影响已运行任务，除非触发安全撤销。

## 技能与留存

使用 [调度](../../skills/orchestration-n8n/SKILL.md)；记忆读取遵循 [记忆协议](../MEMORY_AND_ARCHIVE.md)。RunBrief与批准依据随内容归档，保留内容到策略版本的完整映射。
