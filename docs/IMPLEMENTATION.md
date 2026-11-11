# v0.3.1：审查修复与证据约束草稿

基线：`2b2688b`；本版继续使用单机 Python 服务、SQLite、内容寻址对象和 WF00—WF03。默认 fixture，发布始终关闭。实现通过模拟服务验证，不代表真实供应商、账号或完整 D1—D5 已通过。

## 本轮修复

1. CLI/API 共用环境配置与 Provider 组合入口；Compose 显式转发草稿、价格、来源、预算设置，不把 n8n 加密密钥传给 API。
2. 每次模型请求经过 MeteredProvider：检查权限、停止状态、截止时间、输入规模、调用次数和费用上限；原子登记调用意图与预算预留后才发送 POST。
3. 每次调用立即持久化结果、用量、响应引用和费用。响应丢失、超时、格式不可解析、缺少用量均保留 unknown，适配器吞异常也不能抹掉账本。
4. 同一请求键只有已经落盘的成功响应能重放；未决请求不能重新 POST。过期租约恢复同时检查调用意图、旧调用记录和未结算预留；停止、到期或达到重试上限不会重新排队。
5. 按调用预留，不再每阶段预留整条内容预算。实际超支完整入账并停止；估算费用保留 estimated，禁止截断或升级为 confirmed。缺少当前价格登记时不开始付费调用。
6. 采集交付包含原始快照及独立提取正文快照，断言对应明确的全文句子与字符偏移；不再给每个断言绑定前几个来源，不再把主题当成已发现的事实。
7. 来源类型、独立性组和单源例外来自运营者登记的精确主机/路径规则；模型和网页无权授予这些身份。未知来源仍可采集，但不能自动被认作官方或独立证据。
8. WF02 检查完整原文、所有核心断言、明确反证、复核期限及可支持的数值计算。错误比例会被拒绝；普通数字只作为带归属的原始记录，不能把求和当作复算。
9. WF03 检查旁白、标题、屏幕文字和发布草案。合法 claim_id 不能使新增事实通过；无引用的事实也不放行。交付引用按类型选择并与实际输入精确匹配，改变输入顺序不影响结果。
10. 草稿完成停在 WF03；WF04—WF11 保持 planned。可导出真正的 Markdown 字节，不再把 JSON 包装标记成 Markdown。

## 重要边界：当前是严格摘录模式

v0.3.0 的“合法 ID + 限定词”校验不能证明任意生成文本受到证据支持。本版选择可检查的严格模式：Research 模型选择来源中的完整句子，Verifier 约束其证据和归属，Script 模型安排场景、顺序及视觉意图；事实性可见文字使用获准措辞全文，衔接语采用有限的中性词表。

自由改写、跨语言翻译、开放式观点综合、任意数学/因果推断尚未得到可靠的语义审查支持，会被拒绝而不会标成验证成功。后续引入语义审查需独立评测，不能直接关闭当前门槛。

“原文确实这样写”不等于原文永远正确。本版没有完整自动反证搜索、现实世界真值验证或专业审核。来源策略需要运营者逐项核验：同一原始稿源即使来自不同域名，也应登记为同组；路径范围过宽会降低准入质量。只执行已经采集并明确链接的反证处理。高风险选题不应无人值守使用。

## 配置

`.env.example` 默认不联网、不付费运行 fixture。Python CLI 不自动读取 `.env`；Compose 使用其中的变量替换。不要把 `.env` 或运行数据提交 Git。

| 变量 | 含义 |
|---|---|
| AW_ENVIRONMENT | fixture 或 draft |
| AW_RESEARCH_MODE / AW_VERIFICATION_MODE / AW_SCRIPT_MODE | fixture 或 real；真实草稿应全部 real |
| AW_LLM_PROVIDER / AW_LLM_MODEL | deepseek 与实际可用模型；stub 仅为测试注入用，不内置生产回复 |
| AW_LLM_BASE_URL / AW_LLM_API_KEY_ENV | HTTPS API 基址和凭据环境变量名称 |
| DEEPSEEK_API_KEY | 私密凭据；Compose 默认只转发此键；其他名称需显式增加映射 |
| AW_LLM_PRICES_JSON | 按模型登记 input/output 价格：人民币分/千 token，支持十进制字符串 |
| AW_SOURCE_POLICIES_JSON | 精确主机键的来源策略，见下例 |
| AW_CONTENT_BUDGET_MINOR / AW_DAILY_BUDGET_MINOR | 单内容/UTC 自然日预算，人民币分，默认0 |
| AW_CALL_RESERVATION_MINOR | 每调用最低预留，同时与保守 token 估计取较大值 |
| AW_MAX_INPUT_BYTES / AW_MAX_OUTPUT_TOKENS | 输入字节/输出 token 上限 |
| AW_CALL_TIMEOUT_SECONDS | 单次模型请求超时 |
| AW_TOOL_MAX_CALLS / AW_TOOL_MAX_COST_MINOR / AW_TOOL_MAX_SECONDS | 每阶段调用数/费用/时间边界；采集还计入获取请求 |
| AW_FETCH_ENABLED / AW_DOMAIN_ALLOWLIST | 开关及允许抓取的域名范围；不能放行内网 |
| AW_FETCH_TIMEOUT_SECONDS / AW_FETCH_MAX_BYTES | 获取超时及响应体字节上限 |

价格无内置“最新值”，必须由运营者核实并登记。token 价格和用量计算是保守估计，使用向上取整到分，忽略缓存优惠以避免少计；实际账单仍需供应商核对。未知费用不会释放预留。无法建模的费用或附加收费会产生超额事件，不能承诺远端绝不会收取超出预留的金额。

来源策略格式示例（**占位示例，不代表已授权或已核验任何实际网站**）：

```json
{
  "publisher.example": {
    "source_type": "primary",
    "origin_group_id": "operator-reviewed-original-publisher",
    "path_prefix": "/announcements/",
    "single_source_basis": "official-announcement",
    "single_source_kinds": ["event", "attribution"],
    "scope": "仅对发布者自身公告作带归属的转述"
  }
}
```

`primary-measurement` 例外只允许 numeric；需要已确认的原始测量来源。source_type=research/report 的独立来源需登记明确 origin_group_id；数量不替代原文支持检查。

## 状态、恢复与兼容

SQLite schema v2 在 v0.2.0/v0.3.0 上前向迁移，增加 provider_intents；旧业务记录保留。升级前备份，测试使用新目录。禁止用旧程序重新打开已升级的运行库；回滚代码需配套恢复升级前备份。

运行开始时固定影响行为的配置，包括模型、价格、来源规则、预算及工具限额，凭据仅保存环境变量名。配置变化后应创建新运行，不静默恢复旧任务。旧 v0.3.0 draft 没有完整配置快照，禁止自动继续；fixture 历史可读取。

`reconcile` 只展示未决请求、预算、超额和过期租约。当前没有自动向供应商查询账单、自动解决未知结果的生产适配器。未决调用需要人工核对，不能清空账本或更换任务键来假装未发生。干净租约的代码恢复接口仅用于已核对的受控恢复，不提供批量重放命令。

所有模型调用的结果引用保存于 provider_intents，调用成本保存在 provider_calls；此版本没有承诺完整供应商条款/素材许可证验证。GenerationRecord 的 terms_ref 引用本次运行政策，用于追踪授权边界，不代表已核验供应商商用条款；发布与素材权利验证仍未开放。

## 入口与验收

CLI：`demo`、`draft`、`status`、`advance`、`stop`、`archive`、`reconcile`、`provider-calls`、`export-script`、`schemas`、`serve`。
HTTP：原有 `/runs`、`/advance`、`/tasks` 等入口，加上 `/reconcile`、`/provider-calls`。草稿仍通过 POST `/runs` 创建，输入 topic/sources；HTTP 请求预算不得提高运营者设定的上限。显式0表示零授权，不回退到默认预算。

`/healthz` 只证明账本可读和模式配置，不能证明外部服务可用。业务结果看 run.status 和各 task.result_status。draft 的 completed 仅表示 WF00—WF03 草稿产物完成。

本地测试步骤见 [LOCAL_TESTING.md](LOCAL_TESTING.md)。容器检查使用独立 Compose 项目和离线 fixture，不访问付费供应商或抖音。

仍未完成：自由文本事实语义审查、完整主动反证搜索、动态浏览器、真实 API 验收、媒体制作、发布、长期数据学习、生产备份/告警、供应商未知费用自动对账。上述范围均不因本版测试通过而自动开放。
