# WF04 · 视觉素材与动画制作

契约：VisualBundle@1.0.0｜角色：VisualProducer｜下游：WF06、WF07

## 职责与输入

输入：ScriptPackage、RunBrief、可选已授权素材库引用。交付能够按分镜使用的画面与动画，不负责配音、全片剪辑或事实裁决。与WF05共享同一脚本版本，逻辑独立。

## 标准流程

1. 将每个scene的视觉需求拆成素材槽，先检索自有/已授权资产，避免无意义生成。
2. 依据用途选择原始资料、模板动画或生成视频：图表/公式优先可控动画，氛围镜头可用生成模型。
3. 检查输入素材权利、模板许可、模型能力和预算，生成低成本预览。
4. 核对构图、数值、文字、主体一致性、语义和标识；合格后生成最终素材。
5. 对每个文件进行实际探测、哈希计算、权利登记及生成记录登记。
6. 将素材按scene_id绑定，输出VisualBundle和未满足需求说明。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| script_ref / brief_ref | ArtifactRef | 与并行音频包使用同一脚本版本 |
| assets | object[] | asset_id、scene_id、slot_id、kind、file_ref、source_ids、rights_id、generation_record可空、technical、disclosure |
| scene_coverage | object[] | scene_id、asset_ids、coverage_status、fallback_used、notes |
| rights_records | RightsRecord[] | 包括字体、模板和输入素材等相关授权 |
| generation_records | GenerationRecord[] | 生成/动画导出参数与工具版本 |
| preview_refs | BlobRef[] | 用于质检的低分辨率预览 |
| checks | CheckResult[] | 字体、数值、画面一致性、版权与标识检查 |

kind为image/video/animation/diagram/capture。technical包含width、height、duration_ms（静态图可空）、fps_num/fps_den（静态图可空）、has_alpha、codec可空、color_space。disclosure包含is_generated、is_reenactment、visible_label、metadata_label_status、required_final_labels。file_ref为BlobRef，rights_id必须在rights_records中可解析。

## 验收与异常

G2：所有必须素材槽覆盖，scene_id映射完整；尺寸比例足够；素材可打开；许可有效；图形和数字与脚本一致；生成/示意性质未被掩盖。

生成失败可改用预先允许的静态图或模板动画，但要满足同一表达意图与权利要求并记录fallback。不能把示意图替换成伪造现场照片。需要改变叙事或断言时返回WF03/WF02。

异步生成已获得任务ID后只查询任务，不再次创建。达到预算或返工上限时blocked/E_VISUAL_BUDGET；缺少授权时blocked/E_ASSET_RIGHTS。失败候选保留按历史策略限定的期限。

## 技能与资源

技能：[生成视觉](../../skills/visual-api/SKILL.md)、[动画渲染](../../skills/animation-render/SKILL.md)。首期渲染并发1；所有媒体经制品引用交接，不把二进制塞入n8n的JSON结果。
