# WF06 · 剪辑、混音与成片导出

契约：RenderPackage@1.0.0｜角色：Assembler｜下游：WF07、WF08

## 职责与输入

输入：同一ScriptPackage版本对应的VisualBundle、AudioBundle和RunBrief。按批准叙事组装成片，保留可重建时间线。禁止静默修改事实、台词、生成标识或授权范围。

## 标准流程

1. 核对脚本修订、scene_id覆盖、全部文件哈希和RightsRecord；任一不匹配停止组装。
2. 按实际旁白时长生成全片时间线，明确转场重叠、镜头区间、字幕区间、音乐入出点。
3. 生成低清预览，检查节奏、构图、安全区、配音与字幕；需改叙事则走ChangeRequest。
4. 混合旁白、配乐和音效，完成旁白期间压低、淡入淡出及最终响度测量与处理。
5. 输出主视频、封面、最终字幕和发布元数据文件；按实际适用标准保留/重建生成标识并检查。
6. 对最终文件做完整解码及技术检查，写入不可变制品并计算哈希。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| script_ref / visual_ref / audio_ref / brief_ref | ArtifactRef | 必须版本兼容 |
| timeline_ref | BlobRef | 结构化时间线，字段见下 |
| master_video_ref / cover_ref / subtitles_ref | BlobRef | 最终发布文件与配套文件 |
| publication_metadata_ref | BlobRef | UTF-8 JSON字节；包含title、description、hashtags、attributions、aigc_declaration、music_attachment可空 |
| technical_profile | object | 实测width、height、duration_ms、fps_num、fps_den、video_codec、audio_codec、audio_sample_rate、bytes |
| audio_measurement | object | integrated_lufs、true_peak_dbtp、max_av_offset_ms；未知用null及原因 |
| source_asset_refs | BlobRef[] | 所有实际参与导出的资产，不能只列主要视频 |
| rights_ids / aigc_inventory | string[] / object[] | 关联全部实际使用素材和生成成分 |
| render_provenance | object | tool_versions、template_refs、parameters_ref、started_at、finished_at |
| technical_checks | CheckResult[] | 完整解码、黑帧/静帧、字幕、音频、标识检查 |

时间线固定fps_num/fps_den，以整数帧表示全片轨道：每项含track_id、kind、scene_id、asset_id、timeline_in_frame、timeline_out_frame（右开区间）、source_in_ms、source_out_ms、transform、gain_or_opacity、transition_ref可空。字幕保留毫秒文本时序及帧映射。转场区间明确计入重叠，禁止直接累加镜头标称时长冒充成片时长。

publication_metadata_ref的哈希基于实际文件字节，后续审核和发布使用同一文件，不依赖不同程序对JSON重新序列化后产生的哈希。

## 验收与异常

G3：文件可完整解码；比例、帧率、时长、音频与目标档相符；文字未遮挡；图像/旁白/字幕语义一致；实际响度和同步满足政策；版权与标识链完整。检测工具的可疑黑帧/静帧需结合镜头意图判定，合法留白不能机械认作错误。

缺素材→返WF04；发音/配乐问题→返WF05；含义变化→返WF03/WF02。渲染OOM允许按已批准方案降低并发、分段渲染再合成，不能静默降低交付档或丢字幕。重编码形成新RenderPackage修订。

## 技能与交接

技能：[FFmpeg剪辑](../../skills/edit-ffmpeg/SKILL.md)、必要时[动画渲染](../../skills/animation-render/SKILL.md)。本阶段完成只表示技术交付，不授予发布权。最终文件、元数据、时间线和依赖清单一起归档。
