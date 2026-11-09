# L2 · 业务协议与标准交付

> 实施状态：本文保留0.1.0设计基线；2026-11-09新增离线骨架。已实现范围与实际测试见 [实施说明](../docs/IMPLEMENTATION.md) 和 [验证记录](../docs/VALIDATION.md)，不代表本规范全部完成。

版本：0.1.0｜状态：设计基线｜读者：人类工程师、规划 Agent、执行 Agent

本层规定各环节的责任、输入、输出、质量门槛、失败行为和变更方式。文中的“必须”“禁止”为硬约束；“默认”为本项目起始配置，可经治理调整；“建议”为非强制优化。所有数值阈值若未注明平台来源，均为项目设计值，不代表平台官方限制或已经实测。

## 公共协议

| 文档 | 规范职责 |
| --- | --- |
| [CONTRACTS](CONTRACTS.md) | 信封、引用、类型、任务请求、结果、变更请求及交接 |
| [POLICIES](POLICIES.md) | 真实性、版权、内容编辑、配乐、剪辑与质量门槛 |
| [RUNTIME](RUNTIME.md) | 状态机、幂等、预算、资源、授权、安全和可观测性 |
| [ANALYTICS](ANALYTICS.md) | 指标口径、数据质量、比较与实验方法 |
| [MEMORY_AND_ARCHIVE](MEMORY_AND_ARCHIVE.md) | 历史文件、经验回填、编辑、过期、备份和删除 |
| [GOVERNANCE](GOVERNANCE.md) | 规则权限、版本兼容、变更审批与架构决策 |
| [ACCEPTANCE](ACCEPTANCE.md) | 文档与未来系统的验收场景 |

## 环节注册表

每个 WF 文档中的字段表定义该交付物的 `payload`。外层信封统一由 CONTRACTS 定义，不得各环节自行发明。

| ID | 协议 | 主要输入 | 唯一主交付物 | 主要消费者 |
| --- | --- | --- | --- | --- |
| WF00 | [策略规划](workflows/00-strategy.md) | 已批准策略、能力与记忆快照 | RunBrief | WF01—WF11 |
| WF01 | [信息采集](workflows/01-research.md) | RunBrief | ResearchBundle | WF02 |
| WF02 | [事实核验](workflows/02-verification.md) | ResearchBundle | VerifiedDossier | WF03、WF07 |
| WF03 | [脚本分镜](workflows/03-script.md) | VerifiedDossier | ScriptPackage | WF04、WF05、WF06 |
| WF04 | [视觉动画](workflows/04-visuals.md) | ScriptPackage | VisualBundle | WF06、WF07 |
| WF05 | [配音配乐](workflows/05-audio.md) | ScriptPackage | AudioBundle | WF06、WF07 |
| WF06 | [剪辑合成](workflows/06-editing.md) | 脚本、视觉、音频包 | RenderPackage | WF07、WF08 |
| WF07 | [质量审核](workflows/07-quality.md) | 成片及全链路证据引用 | ReleaseDecision | WF08 |
| WF08 | [平台发布](workflows/08-publishing.md) | ReleaseDecision、RenderPackage | PublishReceipt | WF09、WF11 |
| WF09 | [数据分析](workflows/09-analytics.md) | PublishReceipt、指标快照 | PerformanceReport | WF10、WF00 |
| WF10 | [经验回填](workflows/10-learning.md) | 分析报告、失败记录与旧记忆 | LearningProposal | 记忆治理器、WF00 |
| WF11 | [归档管理](workflows/11-archive.md) | 任意交付或终止事件、保留策略 | ArchiveRecord | 恢复流程、审计 |

默认主路径为 WF00→WF01→WF02→WF03→(WF04、WF05)→WF06→WF07→WF08→WF09→WF10。WF11 为跨环节服务，归档失败不得伪造生产成功。已发布内容的分析和学习可以分多个观察窗口独立触发，不锁住下一条内容生产。

## 共同的阶段流程

接收任务 → 校验身份、输入与版本 → 检查能力和预算 → 领取任务租约 → 执行业务 → 本环节验收 → 写入不可变交付物 → 注册制品与结果 → 发出可去重事件。

交付有效的条件是：格式合格、所有引用可解析、哈希吻合、硬门槛通过、必要证据未过期、权限和副作用被记录。缺少任何一项，不允许下游通过猜测继续。

流程中的 `blocked` 表示外部条件未满足；`needs_revision` 表示需要返工；`failed` 表示本次执行失败。三者不可混用。详情见 RUNTIME。

## 完整性检查

新增环节至少写清：职责与非职责、前置条件、逐步流程、字段类型、必填条件、样例或验收案例、质量门槛、重试/超时/降级、输出消费者、数据保留、技能映射。缺少标准输出的节点不进入主流程。

演练入口：[END_TO_END](examples/END_TO_END.md)。
