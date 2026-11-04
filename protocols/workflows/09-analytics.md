# WF09 · 指标采集、表现分析与实验复盘

契约：PerformanceReport@1.0.0｜角色：Analyst｜下游：WF10、WF00

## 职责与输入

输入：真实PublishReceipt、关联内容/策略、指标能力登记和可选实验计划。支持两类报告：作品表现报告和生产故障/成本报告。后者可分析未发布任务，必须明确report_scope，不能伪造播放指标。

## 标准流程

1. 校验作品归属与公开时间，按平台可得粒度创建观察任务；审核中或dry_run作品不计真实播放。
2. 读取授权API或合法导出，保存原始快照，映射到版本化指标字典。
3. 执行重复、缺失、窗口、单位、修订、成本与账号归属检查；固定as_of分析截点。
4. 按相同发布年龄、赛道、长度档和发布条件选取基线；分离付费投流与自然分发。
5. 计算预登记指标，列出样本量、分母、缺失、异常和限制；实验结论按设计证据强度表达。
6. 输出观察、假设、可行动建议与反例，不直接修改策略。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| report_scope | enum | content / cohort / operations |
| receipt_refs / content_refs | ArtifactRef[] | 可跨内容；聚合报告外层content_id=null |
| as_of / generated_at | timestamp | 区分数据截点与报告时间 |
| observation_window | object | target_age_hours可空、actual_start、actual_end、maturity_status |
| metric_dictionary_ref | VersionRef | 含平台口径映射与可得性 |
| raw_snapshot_refs / normalized_table_refs | BlobRef[] | 可重算依据 |
| data_quality | object | checks CheckResult[]、coverage、missing_metrics、late_data、known_revisions |
| metrics | object[] | name、value可空、unit、numerator可空、denominator可空、window、availability、definition_version、calculation_ref |
| cohort_definition | object | inclusion、exclusion、strata、baseline_window、content_ids、n_content、n_events可空 |
| comparisons | object[] | metric、baseline、current、absolute_delta可空、relative_delta可空、method、limitations |
| experiment_result | object或null | plan_ref、assignment_unit、sample_counts、method、estimate、interval可空、guardrail_results、conclusion_strength |
| conclusions | object[] | conclusion_id、kind、statement、evidence_refs、counterevidence、confounders、suggested_change、validation_needed |
| cost_summary | object | direct_cost、allocated_fixed_cost为Money或null、unsettled_items、allocation_rule |
| human_summary_ref | BlobRef | 与结构化结果一致的Markdown摘要 |

maturity_status取pending/mature/incomplete；availability取available/delayed/unavailable/missing/not_applicable。conclusion.kind为observation/hypothesis/supported_recommendation。claim强度不得由语言模型自己生成一个百分比表示。

## 验收与异常

G6分析部分：数字可重算，分母/窗口/口径明确；缺失与0区分；累计值未重复相加；样本选择可解释；没有把观察比较写成随机实验因果结果。统计方法和边界见 [ANALYTICS](../ANALYTICS.md)。

窗口未成熟→waiting；接口不提供指标→输出unavailable并限制结论；样本不足→保留探索性报告，不强制出胜者。平台修订历史数据时产生新报告修订，并通知WF10复核依赖旧结论的经验。

## 技能与留存

技能：[指标分析](../../skills/analyze-metrics/SKILL.md)。原始和标准化快照、计算版本与报告按历史策略保留；发布后长期查询覆盖不足时依赖已合法留存的快照，不能捏造缺失历史。
