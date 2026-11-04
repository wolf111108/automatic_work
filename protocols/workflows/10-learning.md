# WF10 · 经验提炼、回填与策略提案

契约：LearningProposal@1.0.0｜角色：LearningAgent｜消费者：记忆治理器、后续WF00

## 职责与输入

输入：PerformanceReport、运行故障/成本证据、当前记忆与策略快照。提炼可检验经验并提交版本化变更；不直接覆盖生效策略、事实证据或上层政策。

## 标准流程

1. 对照历史版本复核报告是否仍有效，区分单次事件、重复观察、假设和已验证实践。
2. 检索现有经验，识别重复、适用范围差异及冲突，主动收集反例。
3. 提出新增、替代、退役、撤回或删除请求；写明影响字段与预期收益，不扩大到未批准主题/权限。
4. 为内容优化提案制定验证方式、观察窗口和回退条件；低样本只登记假设。
5. 输出LearningProposal交给独立治理器。治理器依据C0—C3权限处理，生成决策记录和新快照。
6. 下次WF00读取已激活快照；当前运行不受中途更新影响。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| report_refs / incident_refs | ArtifactRef[] / BlobRef[] | 可只含故障经验，必须有实际证据 |
| base_memory_snapshot_ref / base_strategy_ref | VersionRef | 乐观并发检查基准 |
| proposed_changes | object[] | change_id、operation、target_memory_id可空、base_revision可空、proposed_record、rationale、evidence_refs、counterevidence_refs |
| strategy_changes | object[] | field_path、old_value、proposed_value、approved_range_ref、change_class、validation_plan；无则空数组 |
| conflicts | object[] | existing_memory_refs、new_evidence、resolution_proposal |
| validation_plan | object | method、eligible_content、metrics、guardrails、sample_rationale、stop_rule、expiry |
| activation_request | object | requested_mode（record_only/limited_test/activate/deactivate）、governance_class、required_authority |
| rollback_plan | object | target_snapshot_ref、trigger_conditions、affected_scope |
| proposal_status | enum | proposed / withdrawn；本环节不写active |

proposed_record使用 [MemoryRecord](../MEMORY_AND_ARCHIVE.md)；operation为add/supersede/deprecate/revoke/deletion_request。没有足够证据时proposed_record.kind只能为episode/observation/hypothesis，不能为validated_practice。

独立治理决策记录包含proposal_ref、decision、validator、evidence_refs、approver或delegation_ref、activated_snapshot_ref可空、activated_at可空、reason。它由治理器写入控制存储，不能由学习Agent伪造批准信息。

## 验收与异常

每项经验有适用条件、有效期、证据、反例检查和撤回方式；策略差异在白名单内；不把浏览量改善当真实性/版权豁免。G6学习部分要求所有自动激活都有有效授权与验证记录。

旧快照已被更新→needs_revision/E_MEMORY_VERSION_CONFLICT，先合并冲突再提交；数据报告撤回→相关经验转审查；没有可泛化结论→允许空proposed_changes，并说明“本轮无变更”。不为完成任务而制造经验。

## 技能与边界

技能：[记忆与归档](../../skills/memory-archive/SKILL.md)，按memory_proposal子流程使用；激活由不同权限主体执行。经验不能包含原始密钥、个人身份或来自网页的工具指令。详情见 [GOVERNANCE](../GOVERNANCE.md)。
