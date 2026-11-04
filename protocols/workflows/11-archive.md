# WF11 · 历史归档、恢复验证与生命周期

契约：ArchiveRecord@1.0.0｜角色：Archivist｜消费者：审计、恢复、内容复用和记忆治理

## 职责与触发

触发：阶段交付、运行终止、定期保留检查、备份/恢复验证或合法删除请求。输入为待归档ArtifactRef集合、运行清单、保留策略和当前引用关系。

本环节处理自己的归档事件不会再次触发自身，避免ArchiveRecord递归归档循环。归档结果本身由定期快照纳入保护。

## 标准流程

1. 收集本次精确交付及传递依赖，区分临时文件、最终稿、证据、许可和敏感数据。
2. 校验文件大小、SHA-256、引用可达性与保留权限；缺失时先恢复或阻塞，不登记“备份成功”。
3. 按策略写入独立归档位置并核对校验值，保存清单与版本ID；账本/密钥备份走独立加密流程。
4. 按计划选择恢复样本，在隔离环境验证解密、文件内容与账本关联。
5. 对到期对象生成清理候选，检查在用引用、争议保留、唯一副本和实际删除授权。
6. 完成允许的迁移或删除，逐项核对历史版本、索引与缓存，生成ArchiveRecord及必要tombstone。

## payload 交付格式

| 字段 | 类型 | 规则 |
| --- | --- | --- |
| operation | enum | archive / retention_review / restore_test / purge |
| trigger_ref | string | 事件ID、请求ID或计划ID |
| input_artifact_refs | ArtifactRef[] | 精确修订，避免含糊latest |
| manifest_ref | BlobRef | 每对象的源位置、哈希、字节、类别、目的位置、版本、权限与到期时间 |
| archived_objects | object[] | blob_id、source_uri、archive_uri、storage_version可空、sha256、verified_at |
| retained_objects | object[] | blob_id、retention_reason、retain_until可空、hold_ref可空 |
| deletion_candidates | object[] | blob_id、reason、eligibility_check、approval_ref可空 |
| deleted_objects | object[] | blob_id、deleted_at、scope、provider_receipt_ref、tombstone_ref |
| restore_test | object或null | sampled_refs、restored_checks、observed_rpo_hours、observed_rto_hours、test_environment、publish_disabled |
| missing_or_corrupt | object[] | object_ref、problem、recovery_action |
| retention_policy_ref | VersionRef | 本次适用的精确政策 |
| completed_at / next_review_at | timestamp | 计划与完成时间 |

清单中的对象至少包含blob_id、sha256、bytes、media_type、source_uri、archive_uri可空、retention_class、expires_at可空、data_classification和rights_ref可空。技术不可重现的生成输出也必须保存，不因“有seed”就认为随时可重建。

## 验收与异常

归档门槛：所需对象完整、独立副本已校验、加密密钥可恢复、保留范围合法；清理门槛：没有活跃引用、保护标记或未决副作用，且符合预批准删除政策。

归档失败→blocked/E_ARCHIVE_INCOMPLETE；保持原数据并报警。磁盘不足时先暂停新生成，不能删唯一原稿。恢复校验失败→记录实际结果并修复，禁止宣称达到RPO/RTO目标。

删除请求只在已授权范围内执行；删除标记不等于对象所有版本已删除。备份中的延迟过期必须记录，恢复时执行删除清单防止数据复活。

## 技能与资源

技能：[记忆与归档](../../skills/memory-archive/SKILL.md)、[恢复运维](../../skills/ops-recovery/SKILL.md)。成本使用已批准运维预算，与内容生成预算分账。完整规则与运行目录见 [MEMORY_AND_ARCHIVE](../MEMORY_AND_ARCHIVE.md)。
