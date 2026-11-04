# WF05 · 配音、配乐与字幕对齐

契约：AudioBundle@1.0.0｜角色：AudioProducer｜下游：WF06、WF07

## 职责与输入

输入：ScriptPackage、RunBrief、已授权声线和音乐库。交付配音、对应时间轴、音乐方案及权利证明。此阶段不改变已批准台词或擅自添加品牌/人物代言。

## 标准流程

1. 校验脚本和词典，选择有合法使用依据的声线；逐scene生成配音，保留脚本文本哈希。
2. 将实际声音与批准台词核对，重点复核数字、专名、单位和否定词。
3. 取得实际音频时长并生成/校准字幕对齐；自动转写只提供辅助证据，不能代替对原稿的检查。
4. 按情绪、叙事功能和权利条件挑选配乐；无法合法选曲或不需音乐时选择none。
5. 制定入点、出点、淡入淡出、旁白期间压低和音效计划，保留分轨。
6. 输出AudioBundle，并对超出镜头时长的部分提出可追溯修改请求。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| script_ref / brief_ref | ArtifactRef | 与VisualBundle一致 |
| voice_segments | object[] | scene_id、file_ref、spoken_text、text_digest、duration_ms、voice_ref、generation_ref可空、verification_status |
| alignment | object[] | scene_id、text、start_ms、end_ms；相对该scene配音起点，非全片时间 |
| subtitle_ref | BlobRef | UTF-8 SRT/ASS预合成字幕；最终全片时间由WF06映射 |
| music_mode | enum | embedded / platform_attached / none |
| music_cues | object[] | cue_id、scene_ids、asset_ref可空、platform_music_id可空、rights_id、in_ms、out_ms、fade_in_ms、fade_out_ms、ducking_intent |
| sound_effects | object[] | effect_id、scene_id、asset_ref、rights_id、position_ms、purpose |
| rights_records | RightsRecord[] | 声线、音乐、音效及必要输入权利 |
| pronunciation_report | object[] | term、expected、observed、status、evidence_ref |
| timing_revision_requests | object[] | scene_id、target_ms、actual_ms、proposed_action |
| no_music_reason | string或null | music_mode=none时必填 |
| checks | CheckResult[] | 可解码、内容一致、时序与许可检查 |

voice_ref为声线登记的VersionRef；generation_ref引用本包附件中的GenerationRecord。platform_attached仅在实际平台能力、权利和最终合成核验路径已确认时启用；首期优先embedded或none。未确认能力不得用平台音乐ID冒充已取得音频授权。

## 验收与异常

G2：每个需要旁白的scene都有合格音轨；静音镜头须显式说明；数字、专名和否定词无误；字幕时序非负、单段start<end、与声音一致；音乐与声线许可覆盖用途。

台词与原稿不符→本阶段重做；脚本过长→needs_revision/E_TIMING_OVERFLOW，不能静默删句或过度加速。没有合法音乐时允许none。没有合法声线或权限则blocked；不改用未经许可的真人克隆声音。

## 技能与留存

技能：[配音配乐](../../skills/voice-music/SKILL.md)。最终综合响度由WF06混音后测量，本阶段不虚报全片响度。分轨、词典、对齐结果和权利证明按内容归档。
