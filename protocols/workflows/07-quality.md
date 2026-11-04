# WF07 · 独立质量审核与发布门禁

契约：ReleaseDecision@1.0.0｜角色：QualityGate｜下游：WF08

## 职责与输入

输入：RenderPackage、RunBrief、VerifiedDossier、ScriptPackage、视觉/音频包、有效能力快照。对真正要发布的成片、封面、文字和标识整体进行检查。审核者只签发决定，不改文件；制作者不能单凭自评为自己的内容放行。

## 标准流程

1. 重新读取最终文件及元数据，核对全部输入哈希和当前有效修订。
2. 技术检查：完整解码、时长/画幅/帧率、音量、字幕、同步、首尾和生成标识。
3. 内容检查：逐scene核对旁白、画面文字、封面和描述中的事实、限定条件、来源归属及视觉误导。
4. 权利与合规检查：素材/字体/音乐/声线授权、隐私遮挡、平台适用规则、必要AI声明。
5. 检查证据有效期、发布排期、账号能力与预算；超过证据有效期则返回复核。
6. 独立检查通过后签发绑定精确版本的ReleaseDecision，否则返回返工或阻塞理由。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| decision | enum | pass / needs_revision / reject / blocked |
| release_id | string | 本次门禁决定的唯一ID |
| binding | object | render_ref、master_video_ref、cover_ref、publication_metadata_ref、dossier_ref、account_ref、platform |
| checks | CheckResult[] | 覆盖G1—G4，证据不足用unknown |
| findings | object[] | finding_id、severity、scene_id可空、time_range_ms可空、description、rule_id、evidence_refs、target_stage |
| reviewer | object | executor_id、method、implementation_version、independent_context boolean |
| approved_at | timestamp或null | 仅pass有值 |
| valid_until | timestamp | 不晚于核心证据、关键权利、能力或排期的最早截止时间 |
| allowed_publish_mode | enum | dry_run / authorized_api / assisted |
| change_requests | object[] | CONTRACTS中的ChangeRequest结构 |
| decision_reason | string | 简洁说明，不保存隐藏推理 |

binding里的BlobRef与ArtifactRef使用公共定义。发布器必须比较绑定的文件、文案、封面、账号和模式；不能只检查decision字符串。

## 放行条件

critical/major缺陷为0；全部硬检查pass或有政策允许的not_applicable；证据与权利未过期；账号和发布模式匹配。低风险内容可以由独立质检执行器自动完成；检测能力缺失必须blocked，不能宣称“人工已看过”。

同一制作者提供的摘要可以作为线索，不能代替读取原始来源和成片。独立模型可辅助语义检查，但原始事实和音视频指标仍需证据与工具验证。

## 异常与复核

审核后改一个标题、替换封面、增加音乐、修改声明或重新编码，旧决定立即失效。文件哈希不一致→blocked/E_RELEASE_HASH_MISMATCH；事实过期→needs_revision到WF02；权利未知→blocked/E_RIGHTS_UNKNOWN；平台能力不可用→只能签发dry_run或blocked。

多轮审核仍不合格按返工上限停止。不能降低缺陷等级换取通过。技能：[发布前质检](../../skills/release-qc/SKILL.md)。审核记录、检查证据与决定随成片保留。
