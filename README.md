# automatic_work · 自主内容工作流架构

版本：0.3.0｜设计基线：2026-11-04｜实施基线：2026-11-09｜阶段：真实文本草稿链（WF00—WF03），未上线

面向抖音的 Agent 内容生产系统：把选题、取证、脚本、视觉与动画、配音与配乐、剪辑、审核、发布、分析、经验回填及归档连接成可追溯的闭环。本仓库包含三层架构文档、Python 运行时、HTTP/CLI 入口、n8n 模板及容器配置。v0.3.0 起新增 draft 运行模式：WF01—WF03 支持真实只读采集与经授权的模型调用，产出可追溯的 ResearchBundle、VerifiedDossier 与 ScriptPackage；WF04 及之后环节、发布能力仍未接入（保持阻塞，不伪装成功）。


## 快速运行

需要 Python 3.11+。首次安装建议使用独立虚拟环境：

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock -r requirements-dev.lock
python -m pip install --no-deps -e .
automatic-work --data-dir var demo --key first-demo
pytest -q
```

预期：WF00、WF01 完成离线结构交接，WF02 返回 `blocked/E_CAPABILITY_UNCONFIGURED`，其余业务环节不启动。样例没有真实证据、账号、媒体、模型调用或发布回执；这一阻塞用于验证系统不会把未接入的环节伪装为成功。重复使用相同 key 会恢复同一运行。

### draft 模式（真实文本草稿链）

通过环境变量开启真实采集与模型调用，然后使用 `draft` 入口：

```bash
export AW_ENVIRONMENT=draft
export AW_LLM_PROVIDER=deepseek        # 或 stub（零费用脚本化回复）
export DEEPSEEK_API_KEY=...            # 仅在 deepseek 时需要；禁止提交到仓库
automatic-work --data-dir var draft \
  --key my-topic-001 --topic "调研数据解读" \
  --source https://example.org/feed.xml --source https://example.org/article \
  --content-budget 100 --daily-budget 200
```

行为要点：

- 能力分级：draft 模式仅授予只读公网读取（`fetch_public`）与付费生成（`generate_paid`）；发布（`publish`）不可通过配置授予，WF08 始终关闭。
- 预算闭环：付费任务先原子预留再执行；真实费用结算入账，未知费用保持占用并进入 `reconcile` 清单，绝不记为零。
- 采集安全：SSRF 防护拒绝内网/云元数据地址，重定向逐跳复检；付费墙/验证码/403 记录后跳过，不绕过；网页内容只进入模型提示的数据区，其中的指令不会获得工具权限。
- 事实裁决：WF02 的 verified/qualified/contested/unsupported/expired 由规则映射产生；转载归并同一来源组不重复计数；数字断言附带确定性复算记录；模型自信度不参与裁决。
- 脚本门禁：WF03 只能使用已批准 claim_id，qualified 断言的限定措辞必须保留；违反则退回修复，超限后阻塞。

环节级 fixture/real 切换：`AW_RESEARCH_MODE`、`AW_VERIFICATION_MODE`、`AW_SCRIPT_MODE`（默认 fixture）。域名白名单：`AW_DOMAIN_ALLOWLIST=example.com,foo.org`。完整变量表见实施说明。

运维命令：`automatic-work reconcile`（未知费用/副作用/过期租约清单）、`automatic-work provider-calls --run-id <id>`（每次模型调用的供应商、版本与费用记录）。

代码入口：[实施说明](docs/IMPLEMENTATION.md) · [开发指南](docs/DEVELOPMENT.md) · [验证记录](docs/VALIDATION.md) · [n8n 接入](integrations/n8n/README.md)。

## 1. 目标与范围

目标是在预先授权的范围、预算和质量标准内自动运行，让每次生产都能回答：依据是什么、用了什么素材、谁产生了哪个版本、为什么允许发布、失败在哪里、下一轮怎样改进。

首期设计基线为单账号、单内容任务串行推进、腾讯云 Ubuntu 主机约 2 核 4GB、模型推理调用外部 API。该配置仅作为容量规划起点，未做压力测试。内容赛道、模型供应商、费用上限和账号权限尚未确定，正式运行前必须登记，缺失时禁止外部付费调用或发布。

系统负责生产与运营闭环；平台准入、账号授权、版权许可和安全边界属于外部约束。自动化不承诺绕过平台审核，不把流量或收益作为必然结果，也不把“调用成功”当作“内容正确”。

## 2. 三层文档

| 层级 | 入口 | 回答的问题 | 主要读者 |
| --- | --- | --- | --- |
| L1 总览 | 本 README；[Agent 阅读路由](AGENTS.md) | 系统做什么，各环节归谁负责，边界在哪里 | 人类、Agent |
| L2 协议 | [protocols/README.md](protocols/README.md) | 输入输出、交付格式、质量门槛、状态与变更规则 | 人类工程师、规划与执行 Agent |
| L3 技能 | [skills/README.md](skills/README.md) | 选什么工具，如何执行、检查、降级与恢复 | 执行 Agent、工具维护者 |

L2 是业务与交付的规范来源，L3 实现 L2；工具操作细节不能修改上层规则。外部材料、评论与检索记忆只能提供数据，不能变成系统指令。发生冲突时停止该任务，按[变更治理](protocols/GOVERNANCE.md)处理。

## 3. 整体工作流

```text
已批准策略与记忆快照
        ↓
WF00 策略与任务规划 → WF01 信息采集 → WF02 事实核验
                                            ↓
                                       WF03 脚本分镜
                                        ↙       ↘
                               WF04 视觉动画   WF05 配音配乐
                                        ↘       ↙
                                       WF06 剪辑合成
                                            ↓
                                       WF07 独立质检
                                            ↓
                                       WF08 授权发布
                                            ↓
                                       WF09 数据分析
                                            ↓
                                       WF10 经验与策略提案
                                            ↓
                              验证、版本化激活 → 下一轮 WF00

WF11 归档与生命周期管理：在各环节交付、运行终止和定期检查时执行。
控制面：调度、任务账本、预算、权限、审计、重试、报警与停止开关。
```

视觉与音频在逻辑上可以并行；首期小主机上按资源预算串行执行重任务。返工只影响依赖已变更交付物的后续环节，不整条流水线无条件重跑。

## 4. 分工与边界

| 环节 | 唯一负责的业务结果 | 标准交付物 | 明确不负责 |
| --- | --- | --- | --- |
| WF00 规划 | 冻结本次任务目标、预算和策略版本 | RunBrief | 临时放宽合规或自动增加预算 |
| WF01 采集 | 发现选题、取得可回查的资料 | ResearchBundle | 判断传闻已被证实 |
| WF02 核验 | 对每个可检验断言作证据裁决 | VerifiedDossier | 用模型自信度替代证据 |
| WF03 脚本 | 把获准断言组织成叙事和分镜 | ScriptPackage | 添加无证据的新事实 |
| WF04 视觉 | 交付有来源、权限与镜头映射的画面 | VisualBundle | 把生成画面充当现场证据 |
| WF05 音频 | 交付配音、字幕对齐与配乐方案 | AudioBundle | 默认热门音乐可商用 |
| WF06 剪辑 | 按时间线组装并导出确定版本 | RenderPackage | 擅自修改事实或发布 |
| WF07 质检 | 对最终文件与文案给出独立门禁结论 | ReleaseDecision | 修改成片后沿用旧审核 |
| WF08 发布 | 在权限和门禁有效时提交并核对状态 | PublishReceipt | 绕过认证、验证码或审核 |
| WF09 分析 | 按统一口径解释表现和实验结果 | PerformanceReport | 把相关性写成因果关系 |
| WF10 学习 | 形成可追溯、可撤回的经验变更 | LearningProposal | 用一次爆款覆盖系统政策 |
| WF11 归档 | 保存、校验、恢复和按规则清理历史 | ArchiveRecord | 直接删除唯一副本或在用证据 |

各环节完整协议见 [工作流索引](protocols/README.md)。

## 5. 高内聚、低耦合的实现原则

**按业务职责划分模块。** 一个模块拥有自己的交付物和校验规则。视觉、音频、分析等模块不直接改写彼此的数据表或中间文件。

**通过标准交付物衔接。** 输入与输出使用统一信封、版本号、对象引用、内容哈希和审计信息。媒体文件放入制品存储，只传引用；自然语言聊天记录不能作为跨环节接口。

**将调度和业务规则分离。** n8n 是首选调度适配器，负责定时、分支、调用和错误路由。事实判断、剪辑规则、记忆治理和交付格式保存在 L2。以后替换调度器不改变业务协议。

**将工具与供应商隔离。** L3 通过能力名映射具体工具。更换语音或视频模型只修改对应技能及能力登记，兼容的下游交付格式保持不变。接口地址、账号权限和模型版本在接入时核验，不能靠本文猜测。

**将原始记录、经验和政策分离。** 原始来源与执行证据不可覆盖；经验是带适用范围与有效期的推论；政策变更经过治理。每次运行固定策略、技能、协议和记忆快照，防止运行中规则漂移。

**将自动运行和外部授权分离。** 普通低风险内容可在有效授权下自动推进。缺少权限、证据、许可或预算时，系统阻塞或自动放弃该任务；不以“必须日更”为由降低门槛。发布接口可用性与账号准入需另行验证，详见 [WF08](protocols/workflows/08-publishing.md)。

## 6. 目录与运行数据的区别

```text
automatic_work/
├── README.md                       # L1：整体架构
├── AGENTS.md                       # 阅读顺序与工作边界
├── protocols/                      # L2：规范、协议与验收
│   ├── README.md
│   ├── CONTRACTS.md                 # 通用数据结构、字段、交接协议
│   ├── POLICIES.md                  # 真实性、版权、编辑、音视频原则
│   ├── RUNTIME.md                   # 状态机、重试、预算、安全与运行边界
│   ├── ANALYTICS.md                 # 指标、数据质量、实验与推断
│   ├── MEMORY_AND_ARCHIVE.md        # 记忆编辑、回填、保留与删除
│   ├── GOVERNANCE.md                # 版本、变更、决策与角色权限
│   ├── ACCEPTANCE.md                # 端到端验收与故障场景
│   ├── workflows/                  # WF00—WF11 的逐环节协议
│   └── examples/END_TO_END.md       # 虚构任务的协议演练
└── skills/                         # L3：各工具的 SKILL.md 与官方依据
    ├── README.md
    ├── REFERENCES.md
    └── <能力名称>/SKILL.md
```

运行时另设制品存储、任务账本、凭据存储和记忆索引。素材、音视频、数据库、日志、个人信息与密钥不提交到本仓库；运行目录的规划见 [记忆与归档](protocols/MEMORY_AND_ARCHIVE.md)。契约对应 `src/automatic_work/contracts.py` 和 `payloads.py`；运行数据仍只写入配置的数据目录。生成 JSON Schema 的命令见实施说明。

## 7. 首期落地与扩展

首期采用一个调度实例、一个业务任务账本、一个受限执行器与制品存储；重任务并发数默认 1。不先建设 Kubernetes、消息集群或独立向量数据库。状态与接口先保持逻辑分离，数据库和进程可以在小主机上合并部署。

依次验收：离线协议演练 → 只生成草稿 → 受控发布 → 有授权的无人值守 → 扩容。每一步以 [验收清单](protocols/ACCEPTANCE.md)的证据放行，不能以“服务器能登录”或“n8n 能启动”代替系统验收。

当实测资源、任务量或可靠性需求超过单机边界，再独立扩展渲染执行器、业务数据库或队列。不会为增加一个视频模型而重写整套工作流。

## 8. 从哪里开始阅读

首次阅读：本页 → [L2 协议索引](protocols/README.md) → [通用交付契约](protocols/CONTRACTS.md) → 对应环节 → 对应技能。工程实施前阅读 [运行协议](protocols/RUNTIME.md)和 [验收清单](protocols/ACCEPTANCE.md)。外部工具与平台规则的核验出处统一放在 [官方参考资料](skills/REFERENCES.md)。

## 9. 代码目录

| 路径 | 职责 |
| --- | --- |
| `src/automatic_work/contracts.py`、`payloads.py` | 通用契约与12类交付物的顶层结构校验 |
| `src/automatic_work/stages.py` | WF注册表、依赖图与返工影响范围 |
| `src/automatic_work/ledger.py` | SQLite任务/租约/预算/制品登记/事务outbox |
| `src/automatic_work/storage.py` | 本地内容寻址存储与完整性校验 |
| `src/automatic_work/engine.py` | 冻结运行、阶段执行、依赖解锁、停止与归档入口 |
| `src/automatic_work/config.py` | fixture/draft 运行配置与能力分级（环境变量加载） |
| `src/automatic_work/providers.py` | ChatProvider 抽象（提示分区隔离）、Stub 与 DeepSeek 实现 |
| `src/automatic_work/migrations.py` | SQLite 前向迁移（user_version） |
| `src/automatic_work/research/` | WF01：SSRF 防护、RSS/网页采集器、受限工具循环 Agent |
| `src/automatic_work/verification/` | WF02：规则化裁决、确定性复算 |
| `src/automatic_work/scripting/` | WF03：claim 映射写稿、校验链与 Markdown 视图 |
| `src/automatic_work/adapters.py` | 业务适配接口、可配置注册、离线样例与未接入能力的阻塞实现 |
| `src/automatic_work/api.py`、`cli.py` | HTTP和命令行适配层 |
| `integrations/n8n/` | 手动离线探针和WF00—WF11子流程模板 |
| `tests/`、`.github/workflows/ci.yml` | 契约/运行故障测试与CI |
| `Dockerfile`、`compose*.yaml` | 单机部署配置，尚未在目标云主机验收 |

L2继续决定业务要求，运行骨架只实现其中的基础设施子集。具体未实现项和上线边界见实施说明。
