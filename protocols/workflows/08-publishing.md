# WF08 · 抖音发布与状态核对

契约：PublishReceipt@1.0.0｜角色：Publisher｜下游：WF09、WF11

## 职责与输入

输入：pass且未过期的ReleaseDecision、绑定的RenderPackage、有效RunBrief和账号能力快照。只执行经授权的发布意图并核对实际状态，不修改内容，不绕过权限和平台审核。

抖音创建视频接口需要申请权限和用户授权；当前官方页面与旧文档存在不同接口路径/Scope。接入时必须登记实际获批能力，不能硬编码旧文档权限推定可用。创建后还有审核阶段。依据见 [R08—R09](../../skills/REFERENCES.md)。

## 三种运行模式

`dry_run`：形成待发布包和检查报告，不上传或发布；回执status=staged，不进入真实表现统计。

`authorized_api`：实际账号已取得对应API能力、用途许可和必要声明能力，在有效自动发布授权下执行。

`assisted`：用户明确启用的人工确认/平台客户端流程；不称为无人值守。SDK/H5投稿与服务器API是不同能力，不能互相冒充。

没有发布能力时自动生产可继续到待发布包，但发布阶段返回blocked/E_PUBLISH_CAPABILITY；系统不能通过浏览器点击绕过平台限制。

## 标准流程

1. 检查停止开关、账号、模式、时间窗口、门禁有效期和绑定哈希；必要时重新质检。
2. 在账本中取得账号/内容发布互斥锁，登记PublishIntent并检查是否已发布或正在对账。
3. 上传绑定视频，记录返回ID与状态；使用正确适配器把审核过的文案、声明和必要平台参数提交。
4. 保存请求摘要和响应，不把HTTP200当作业务成功；按平台业务状态核对。
5. 查询审核/可见状态，只有确认公开成功才记录published。审核中转waiting，不重发创建请求。
6. 生成不可变回执修订，发出真实状态事件并安排可得数据的观察窗口。

PublishIntent字段：intent_id、idempotency_key、account_ref、content_id、release_id、render_digest、metadata_digest、requested_at、mode、state、provider_request_id可空。幂等键由平台+账号+content_id+release_id+业务动作形成，同一重试保持不变。返工后的新release_id也必须检查同content_id已有发布，默认不自动重复投稿。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| release_ref / render_ref / brief_ref | ArtifactRef | 绑定精确输入 |
| intent_id / idempotency_key / account_ref | string | 对应唯一业务意图 |
| capability_snapshot_ref | VersionRef | 含实际Scope、接口版本、用途与验证时间 |
| mode | enum | dry_run / authorized_api / assisted |
| status | enum | staged / uploading / submitted / under_review / published / rejected / unknown / blocked / cancelled / removed |
| platform_item_id / upload_id / platform_url | string或null | 仅记录真实返回或查到的值 |
| submitted_at / published_at / last_checked_at | timestamp或null | 各自实际时间，不互相替代 |
| request_digest / response_ref | string或null / BlobRef或null | 脱敏请求摘要与平台响应证据 |
| aigc_declaration_result | object | requested、submitted、confirmed、evidence_ref；unknown不可当成功 |
| reconciliation | object | status、attempts、observations_ref、next_check_at可空、deadline_at |
| error_code / error_message | string或null | 平台错误及内部分类，脱敏 |

状态改变生成回执新修订；旧响应不覆盖。平台不返回公开状态时保持待核对，不能编造链接或公开时间。

## 异常与重复发布防护

上传/创建请求超时→unknown，先按已有ID或授权查询能力核对。无法可靠核对时冻结该内容的发布意图并升级处理，禁止“再试一次”。令牌过期先受控刷新/重新授权，不使用别的账号规避。

审核拒绝保留原因，返工必须经过WF07；不批量重发碰运气。发布后发现事实错误或权利撤回，冻结相关复用和学习，按预先批准的事件处置方案发起更正/下架；未获删除授权时只提交处置请求。

技能：[抖音发布](../../skills/publish-douyin/SKILL.md)。G5要求发布状态真实且副作用可追溯，不能把staged或submitted计为已公开作品。
