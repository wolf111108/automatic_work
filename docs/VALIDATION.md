# 验证记录（v0.3.0 草稿链）

日期：2026-11-09。环境：隔离Linux工作区，Python3.12.14。v0.3.0 验证包含 fixture 回归与 draft 链（stub provider + mock HTTP 传输）；未部署生产、未连接抖音、未执行真实付费调用。分支 feat/text-draft-pipeline。

| 检查 | 结果 |
| --- | --- |
| `pytest -q` | 84项通过（37项v0.2.0回归 + 47项新增） |
| `ruff check .`、`ruff format --check .` | 通过 |
| `pip install --no-deps --no-build-isolation -e .` | 可编辑包构建和安装通过 |
| CLI离线演练 | WF00/WF01成功；WF02缺少能力而blocked；下游未启动（与v0.2.0行为一致） |
| CLI draft链演练 | stub provider + 本地mock源：WF00→WF03全succeeded，claim_id全链贯通，provider_calls含费用记录 |
| draft阻塞路径 | 缺来源→E_SOURCE_INSUFFICIENT；零预算→E_BUDGET；核心断言无证据→E_CORE_CLAIM_UNRESOLVED；伪造publish权限→E_CAPABILITY_UNCONFIGURED |
| 重启持久化 | 重建Engine后run快照、制品、预算预留、provider_calls全部可读 |
| 迁移兼容 | v0.2.0旧库原位升级至schema v1，旧数据可读、重复打开幂等、更新版本库拒绝降级 |
| 实际Uvicorn HTTP探针 | 健康检查、鉴权建运行、3次advance符合预期 |
| Schema导出 | 15份JSON结构Schema成功生成 |
| n8n模板静态检查 | 13份JSON可解析，连接指向存在节点，均inactive且不含凭据 |
| 容器构建与n8n实际导入 | 未执行：当前工作区没有Docker/n8n实例 |
| Python3.11 | 已配置远程CI矩阵；本地未执行 |
| 完整D1—D5验收 | 未完成；本记录不替代原38个业务验收场景 |

测试覆盖：v0.2.0全部原场景（调度幂等冲突、跨阶段依赖、持久重启、任务复用、停止、截止时间、独占租约与过期阻塞、错误心跳、对象损坏、引用伪造、路径/符号链接限制、事务回滚、outbox重读与确认、下游失效、在途撤销、归档不递归、异常脱敏、无效交付拒收、并发预算争抢、未知费用预留、结算不可改写、契约版本/金额/时区、HTTP鉴权和业务状态）；新增：draft能力门禁与publish拒绝、预算预留-结算-unknown全路径、迁移兼容性、租约恢复分流、SSRF矩阵（内网/元数据/重定向/白名单）、转载去重（T04）、提示注入隔离（T19）、工具循环限额、五种核验状态映射、限定词保留（T06）、新claim拒收、脚本修复循环与超限阻塞、端到端claim贯通、幂等重复请求、重启持久化。

与ACCEPTANCE对应的基础设施证据包括T02/03/12/14/15/16/17/18/22的部分场景；新增T04（转载同源）、T05（核心断言无证据阻塞）、T06（限定词删除失败）、T19（网页指令注入隔离）。没有声称全部T01—T38通过；媒体沙箱（T20相关）仍待WF04+实现。

已知非阻断提示：当前Starlette TestClient对httpx发出迁移到httpx2的弃用提示，测试仍通过；后续升级测试客户端时需核验官方迁移接口。

所有样例是合成输入。原始运行数据库、对象和日志未提交；可通过README中的命令重新运行。远程CI结果以仓库Actions实际状态为准。
