# n8n 接入模板

本目录提供一个手动离线探针和WF00—WF11的独立子流程模板。所有模板inactive、无凭据、无真实账号，不包含定时发布。它们已做JSON结构检查，尚未在实际n8n实例导入验收。

## 本地探针

1. 按docs/IMPLEMENTATION.md启动API与可选n8n服务。
2. 在n8n中创建HTTP Header Auth凭据，Header名为Authorization，值为Bearer加本地配置的AW_API_TOKEN。只保存在n8n凭据存储中。
3. 导入offline-probe.json，给4个HTTP Request节点绑定这个凭据。Compose网络内URL为http://api:8000；非Compose运行时，按网络拓扑修改URL，不要开放公网端口。
4. 手动执行：创建一个离线运行，依次推进3次。预期WF00/WF01成功，WF02返回blocked，WF03之后不执行。

探针主流程直接调用控制面的advance接口，用于验证连接与阻塞。它不冒充完整生产主流程，也不会调用12个业务子流程。

## 阶段子流程

`WFxx-worker.json`使用Execute Sub-workflow Trigger接收包含task_id的TaskRequest，然后调用带stage校验的任务执行入口。执行权限与输入以账本中的固定请求为准，HTTP调用方不能扩大权限。节点返回StageResult，父工作流必须按result_status路由：succeeded才继续，blocked停止/等待条件，waiting走恢复点，未知副作用进入reconcile。

后续生产主流程需在实际实例中登记子工作流ID，按依赖图调用；不要假造可跨实例复用的workflow ID。WF04/WF05逻辑并列，WF06等两者齐全；首期重任务仍串行。WF11由归档事件独立调用，自身事件不递归触发。

记录实际n8n镜像版本、节点版本、凭据引用、导入结果和端到端结果后，才标记集成通过。HTTP Request模板使用4.2、子流程触发器使用1.1；目标实例若不支持，需按实际版本迁移节点并重测。n8n导出前检查凭据名称/ID和手填认证头，不把真实配置提交Git。

## v0.3.1 配置注意

API 已统一读取环境变量；fixture 仍按上述探针在 WF02 阻塞。只有部署者登记价格、来源策略、预算及三个 real 模式后，草稿API才启用WF00—WF03。请勿把生产草稿服务与默认fixture探针的期望混用。

草稿运行完成停在WF03，completed仅代表草稿完成。父流程仍检查业务状态，不能用HTTP200作为放行依据。模型密钥位于业务服务，n8n只需要AW_API_TOKEN，无需接收模型密钥。请按docs/LOCAL_TESTING.md先做独立验证，再更新运行实例。
