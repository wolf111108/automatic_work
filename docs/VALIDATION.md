# v0.3.1 审查修复验证

修复基线：`2b2688b`。当前记录为隔离环境验证；没有连接真实付费供应商、抖音账号或用户运行服务器。GitHub Actions 的最终提交状态以对应 commit 的运行结果为准。

## 本地已执行

| 项目 | 结果与范围 |
|---|---|
| pytest | 135项通过；原始 `test_runtime.py`、`test_contracts_api.py`、conftest 保持不变 |
| Ruff | `ruff check .`、`ruff format --check .` 通过 |
| 默认 CLI 草稿入口 | 真实环境配置→真实 Provider 组装→WF00—WF03；只模拟 HTTP 网页和模型传输；不注入业务适配器 |
| 默认 HTTP 草稿入口 | 与上述相同，验证 Bearer 鉴权、completed、逐调用费用及重启读取 |
| 费用 | 正费用跨阶段、日预算耗尽、显式0、未登记价格、超额全额入账、estimated不冒充confirmed |
| 不确定调用 | 超时、服务端错误、缺少usage、适配器吞异常均不释放未知预留；不自动重发POST |
| 崩溃恢复 | inflight意图、旧未结算预留和旧调用记录阻塞恢复；成功响应缓存复用不重复付费；干净恢复递增attempt |
| 事实核验 | 不相关来源、截断否定、错误比例、核心缺证据、无明确单源身份、正文hash变化均阻塞 |
| 脚本 | 合法ID装载新事实、无ID事实、丢限定词、标题/画面/发布文案越界、失效证据、空洞脚本均阻塞 |
| 引用/导出 | 输入顺序改变仍正确绑定类型与版本；计算与Markdown真实落盘；导出不覆盖已有文件 |
| 迁移 | v0.2.0/schema0 与 v0.3.0/schema1 升至2，重复打开幂等，新版库禁止旧版写入 |
| 获取边界 | 内网/元数据、重定向、域名限制、读取次数/尺寸限制；默认传输绑定已检查IP并校验TLS主机名 |

原v0.3.0的部分测试把错误资料、未落盘引用、无真实调用的费用记录当作成功输入。本轮将这些样例改为对应的拒绝测试，另建立原文相符、数值正确的正例；保留v0.2.0回归，不以删除安全断言使CI变绿。

本地环境 Python3.13.5；本地依赖并非requirements.lock的完全相同版本。GitHub CI 使用锁文件，在Python3.11/3.12分别运行全部检查，并新增独立Docker Compose构建、401、三阶段离线探针、容器重建及卷持久化验证。CI测试报告上传为Junit工件。

## 仍需用户执行

真实模型访问、运营者确认后的价格表、真实来源身份与使用范围、实际内容质量、n8n导入/集成、腾讯云升级均未由本次修复执行。仓库早期n8n模板只有静态与接口级证据；Docker离线探针不等于n8n已验收。完整D1—D5仍未完成。

严格摘录模式不提供任意自由文案的事实真值保证；直接复制来源也不能排除来源本身错误。该能力边界详见 IMPLEMENTATION。生产前仍须人工抽查与独立业务验收。


## 真实链路验收记录（2026-11-13，v0.3.1+）

环境：本地开发目录（feat/text-draft-pipeline 分支），数据目录 var/live-acceptance-001（保留）。真实只读采集 + deepseek-flash 付费生成；未部署生产、未调用抖音发布接口。

| 项目 | 记录 |
| --- | --- |
| 代码提交 | fe20c0d（远程基线）+ a054029（导航截断修复，本地验证后推送）+ 短限制句保留修复 |
| 测试 | 干净环境 pytest 138 项通过（含导航过滤与短限制句回归）；ruff check/format 通过 |
| 成功运行 | run_id 75294ec1-176d-44cd-a1fa-ed81b3dd717c（key live-acceptance-001-r3） |
| 阶段结果 | WF00—WF03 全 succeeded；run completed；WF04—WF11 planned |
| 来源 | https://api-docs.deepseek.com/zh-cn/api/list-models/（单源，primary，origin=deepseek-official-api-docs），快照与提取文本哈希留存 |
| 模型调用 | WF01 853in/1031out=1分；WF03 1791in/3871out=4分；provider=deepseek，cost_status=estimated |
| 费用口径 | 程序估算 0.05 元（价格表：输入0.2/输出0.8 分每千token，高峰未计缓存）；人工核验实付 0.04 元；两者分别保留 |
| 调试成本（单列，不计入生产） | 失败运行 r1/r2 账内 4 分（已结算关闭）；诊断直连调用 3 次约 7 分绕过账本，需与供应商账单人工核对 |
| 对账 | reconcile：unknown_costs=0，unknown_reservations=0，expired_leases=0 |
| 导出 | export-001/：ScriptPackage.json + script.md（两句原句归属转述，证据 offset 343/636 逐字命中来源快照，claim_ids ⊆ 获准集） |

过程发现并修复的缺陷：
1. 工具循环摘要取前 12 句，文档站导航文字挤掉正文 → 模型正确拒编造返回空 claims → E_SOURCE_INSUFFICIENT。修复：content_digest_text 过滤短句并保留含限制词（仅限/禁止/不得/不可/无等）的短句，语言无关、无站点硬编码（a054029 + 后续补充）。
2. 运营参数：AW_TOOL_MAX_CALLS 为抓取+模型调用合并限额，需 ≥6 才能容纳 fetch→done 循环。

已知限制（本记录不掩盖）：
- 严格摘录模式产物表达生硬，属于下一阶段表达质量问题，不以放宽事实门槛换取。
- 密钥经附件通道传输，已要求轮换；旧密钥撤销前不再执行付费测试。
- 证据单源（qualified/attribution），独立交叉核验路径未在本条验收中执行。
- 原始数据库、模型完整响应、密钥文件留在运行目录，不提交仓库。
