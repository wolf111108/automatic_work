# L3 · Agent 工具技能与操作规程

技能基线：0.1.0｜兼容L2交付契约：1.x｜当前状态：文档设计，尚未集成测试。

本层回答“如何用具体工具完成L2规定的任务”。技能不能改变业务门槛、输入输出含义、费用授权或发布权限。所有技能均为Markdown规程；本次没有生成程序、命令脚本、n8n导出或可执行模板。

## 1. 读取与选择

先阅读目标WF及其政策引用，再选择对应技能。每次执行固定skill_id、skill_version、工具实际版本与输入引用；不在运行中追随latest。工具不满足能力登记时返回blocked或使用已批准的兼容替代，不能自由寻找未知工具执行高权限操作。

| 技能 | 主要工具或适配器 | 服务环节 | 核心副作用 |
| --- | --- | --- | --- |
| [orchestration-n8n](orchestration-n8n/SKILL.md) | n8n子工作流、任务账本适配器 | WF00及全局调度 | 创建任务、预留预算、调用执行器 |
| [research-browser](research-browser/SKILL.md) | 授权API/RSS/HTTP、Playwright | WF01 | 访问外部资料、保存合法快照 |
| [verify-evidence](verify-evidence/SKILL.md) | 来源查看器、计算器、结构化核验辅助模型 | WF02 | 获取交叉来源、写核验报告 |
| [script-llm](script-llm/SKILL.md) | 结构化输出模型；DeepSeek为候选适配器 | WF03 | 模型调用及脚本制品 |
| [visual-api](visual-api/SKILL.md) | 授权素材库、阿里云百炼万相候选适配器 | WF04 | 付费异步生成、下载素材 |
| [animation-render](animation-render/SKILL.md) | Manim；Remotion作为可选模板渲染器 | WF04 | 隔离CPU渲染 |
| [voice-music](voice-music/SKILL.md) | MiniMax TTS候选适配器、授权音乐库、对齐工具 | WF05 | 语音生成、分轨与对齐 |
| [edit-ffmpeg](edit-ffmpeg/SKILL.md) | FFmpeg、ffprobe、审核过的模板 | WF06 | 剪辑、混音、导出 |
| [release-qc](release-qc/SKILL.md) | ffprobe/解码检查、帧检查、音频检查、证据核对 | WF07 | 写门禁决定；无发布权限 |
| [publish-douyin](publish-douyin/SKILL.md) | 真实获批的抖音发布API/授权辅助流程 | WF08 | 上传、创建作品、查询审核 |
| [analyze-metrics](analyze-metrics/SKILL.md) | 授权指标API/导出、DuckDB | WF09 | 抓取指标、生成可复算报告 |
| [memory-archive](memory-archive/SKILL.md) | 记忆存储、制品注册表、腾讯COS候选存储 | WF10、WF11 | 提案、版本化、归档；受限删除 |
| [ops-recovery](ops-recovery/SKILL.md) | Docker Compose、备份与健康检查工具 | 运行控制面、WF11 | 升级、恢复、受控启停 |

表中供应商是可替换的接入候选；并不表示账号已开通、免费额度存在、许可已取得或费用已获批准。运行时预算0不能通过选择“候选工具”变成消费授权。

## 2. 技能通用记录

每次执行生成SkillRunRecord并存入审计附件：task_id、skill_id、skill_version、input_refs、tool_versions、capability_ref、started_at、finished_at可空、operations_summary、external_job_ids、side_effects、cost及cost_status、checks、output_refs、error可空、next_action。

SkillRunRecord是执行记录，业务输出仍须为目标WF规定的ArtifactEnvelope，跨阶段返回StageResult。禁止用供应商原始JSON代替标准交付物；原始响应作为脱敏附件保留，适配器负责字段映射与错误分类。

## 3. 共同前置条件与停止行为

工具、模型、模板、字体、素材与接口的版本和许可已登记；凭据仅通过credential_ref取得；TaskRequest明确操作范围、输出前缀、截止时间及费用预留。执行器只读授权输入，只写本任务命名空间。

获取外部输入先做大小、格式、来源和安全检查。模型返回字段要验证类型、引用和业务含义；格式正确不等于真实。跨服务异步任务先登记外部ID，超时先核对。技能失败返回结构化错误和已发生副作用，不能只输出“请重试”。

替代工具需满足相同输入输出契约、权限、预算和质量条件。替代导致新语义、新费用边界或新权限时走治理；不能在失败后自动降低真实性、版权或标识要求。

## 4. 版本与依据

每个SKILL的“文档核验”仅表明有官方技术依据；“账号测试”“集成测试”“生产验证”分别填写，初始均未完成。API路径、模型名、限制、许可和价格在实际接入时重新确认，写入CapabilityRecord和实现版本登记。

[REFERENCES](REFERENCES.md)保存官方来源、核验日期和适用边界。发现文档与服务行为不一致，停止受影响操作并提交适配器修订，不能修改L2交付语义来掩盖差异。
