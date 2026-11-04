# WF03 · 文案、脚本与分镜

契约：ScriptPackage@1.0.0｜角色：Editor｜下游：WF04、WF05、WF06

## 职责与输入

输入：RunBrief和未过期VerifiedDossier。将核准事实转化为叙事、配音稿、画面需求和发布元数据草案。只做表达和结构设计；新增事实必须返交WF02。

## 标准流程

1. 确定单一核心价值与叙事结构，选择允许使用的claim_id。
2. 编写口语化旁白、画面文字和标题，保留所有必要限定条件与来源归属。
3. 拆分镜头并分配稳定scene_id，明确每个镜头的功能、画面来源类型、动画参数需求和时长预算。
4. 列出视觉、配音、配乐、字幕、字体和许可需求；涉及示意或生成画面时规划标识位置。
5. 对照事实清单进行双向检查：文案中的事实都有依据，必须保留的限制都在文案中。
6. 输出结构化脚本和便于人类审阅的Markdown视图；冻结脚本版本。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| brief_ref / dossier_ref | ArtifactRef | 当前有效输入 |
| title_candidates | string[] | 默认≤3个；均须事实一致，禁止虚假承诺 |
| selected_title | string | 必须属于候选 |
| premise / narrative_outline | string / string[] | 核心表达与段落顺序 |
| scenes | object[] | 结构见下；scene_id唯一、顺序明确 |
| narration_full | string | 与各scene narration按顺序拼接一致 |
| glossary | object[] | term、pronunciation、approved_form、claim_id可空 |
| publication_draft | object | title、description、hashtags、attributions、aigc_declaration_plan；均为草案 |
| fact_coverage | object[] | claim_id、scene_ids、text_locations、qualifiers_present |
| asset_requests | object[] | request_id、scene_id、kind、requirements、rights_requirements、fallback |
| total_target_duration_ms | integer | 与Brief区间相符；为估计而非最终时长 |

每个scene包含：scene_id、order、purpose、target_duration_ms、narration、on_screen_text string[]、claim_ids string[]、visual_kind（licensed/original_capture/generated/diagram）、visual_brief、animation_requirements、music_mood可空、transition_intent、disclosure_text可空、source_attribution可空。animation_requirements至少说明对象、运动、解释目标、数值/图形约束；没有动画时空对象。

## 验收与异常

G2前置：全部可检验表述映射到获准claim；qualified断言保留指定措辞；没有新事实；镜头有作用；画面、文字与旁白不冲突；权利与标识需求明确。

新增断言→needs_revision/E_NEW_CLAIM并提交ChangeRequest到WF02。超出时长先删冗余再重估，不能移除重要限定。口播后真实时长超预算由WF05返工，不强制高速播放。

## 边界与技能

脚本只提出配乐与镜头意图，不绑定某个供应商JSON；旁白由音频环节实现，剪辑由WF06实现。技能：[结构化写稿](../../skills/script-llm/SKILL.md)。结构化包和审阅视图同版本归档，禁止只保存聊天文本。
