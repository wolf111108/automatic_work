# WF02 · 事实核验与证据裁决

契约：VerifiedDossier@1.0.0｜角色：Verifier｜下游：WF03、WF07

## 职责与输入

输入：ResearchBundle与RunBrief。输出每个断言允许如何表述、依赖何种证据和何时复核。不得用“模型觉得可信”或多个转载数量替代证据。

## 标准流程

1. 将复合句拆成可独立验证的断言，保留原claim_id关联；新拆分ID记录parent_claim_id。
2. 回到原始资料定位，检查实体、数字、分母、时间、引语上下文和研究适用范围。
3. 检索独立支持与反对材料；识别共同稿源、营销自述、相关性和因果混淆。
4. 按 [P01](../POLICIES.md)给出裁决和允许措辞；单源例外明确登记，不隐藏限制。
5. 对核心断言进行独立复核或确定性复算；设置有效期和发布前复核条件。
6. 形成可用于写稿的事实清单及禁止使用清单。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| research_ref / brief_ref | ArtifactRef | 输入精确版本 |
| claims | object[] | 逐断言记录，结构见下 |
| sources | SourceRecord[] | 包括原始和新增核验来源；用稳定source_id去重 |
| approved_claim_ids | string[] | 仅包含verified或qualified |
| excluded_claim_ids | string[] | 其余裁决；原因不能空 |
| central_thesis | string | 仅由允许使用的断言支持 |
| risk_level | enum | low / elevated / high；按政策定义，非真伪概率 |
| valid_until | timestamp | 关键事实最早有效截止时间 |
| recheck_triggers | string[] | 撤稿、冲突、变更、延期等 |
| review_checks | CheckResult[] | 记录原文定位、复算和冲突处理 |

每个claims项包含：claim_id、parent_claim_id可空、statement、kind、status（verified/qualified/contested/unsupported/expired）、support_source_ids、contradict_source_ids、origin_groups、verdict_reason、allowed_wording可空、mandatory_qualifiers string[]、usage（assert/attribute/omit）、calculation_ref可空、checked_at、valid_until、reviewer、single_source_exception可空。

single_source_exception若存在必须包含basis、scope_limit、required_attribution。numeric断言附带单位、分母、时间窗与可复核计算记录；研究结果须说明样本、条件及不能推广的范围。

## 验收与异常

G1：核心命题都有获准证据；allowed_wording不超出证据；反证已处理；不存在用未验证核心断言撑起的脚本方向。辅助断言不足可以删除并保留排除记录，核心断言不足则换题或blocked/E_CORE_CLAIM_UNRESOLVED。

若信息更新导致失效，产生新修订并触发下游失效，不修改旧裁决。真假冲突属于业务问题，不能反复请求模型直到得到“通过”。高风险主题超出自动范围时按政策跳过或升级，不假装经模型审查已具备专业审核能力。

## 技能与留存

技能：[证据核验](../../skills/verify-evidence/SKILL.md)。保留足够重现裁决的摘录、定位、复算和检查报告；原文快照受来源许可限制。核验通过不等于素材拥有版权，后者另走RightsRecord。
