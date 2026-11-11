# 拉取 v0.3.1 后的本地验证

先在开发电脑验证；保持现有服务器容器和数据卷不变。以下操作在仓库根目录运行。

## 1. 更新代码与依赖

```bash
git status --short
git fetch origin
git switch feat/text-draft-pipeline
git pull --ff-only origin feat/text-draft-pipeline
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock -r requirements-dev.lock
python -m pip install --no-deps -e .
ruff check .
ruff format --check .
pytest -q
```

若 status 显示有未提交改动，先保存，不执行强制重置。首次拉取分支可用 `git switch --track origin/feat/text-draft-pipeline`。使用 Python3.11/3.12 与 CI 保持一致。测试不会调用真实模型、不会发布、使用 pytest 临时数据库；v0.2.0 原始回归文件保留。

## 2. 验证默认入口，零外部费用

```bash
pytest -q tests/test_entrypoints_and_provider.py tests/test_draft_pipeline.py
automatic-work --data-dir var/local-review demo --key local-review-001
```

第一个命令运行实际 CLI/API、配置加载、Provider 创建及 HTTP 序列化代码，只模拟网页和模型传输，不替换 Engine/StageAdapter。第二个命令是独立离线 demo，预期 WF00/WF01 成功、WF02 缺能力阻塞。

模拟草稿成功应为 WF00—WF03 succeeded、运行 completed、后续仍 planned。核验文件引用应为 RunBrief / ResearchBundle / VerifiedDossier 各自真实 ID，不能互相混用。

## 3. 准备真实测试配置

真实调用须另行授权费用。先阅读 [IMPLEMENTATION.md](IMPLEMENTATION.md) 的严格摘录模式限制和来源策略。复制 `.env.example` 为本地 `.env`，保持权限600；不要贴出文件或密钥。

必须明确填写：draft、三个 real、deepseek、实际模型名、API Key、核实后的价格、来源目录、单内容/日预算。首个主题应使用本人确认的一手、可公开读取资料。未知来源或任意改写被拒绝属于当前预期边界。

不要直接把包含未正确引号的 JSON 的 `.env` 当 shell 脚本 source。Python CLI 通过受控方式加载变量，示例：

```bash
export AW_ENVIRONMENT=draft
export AW_RESEARCH_MODE=real AW_VERIFICATION_MODE=real AW_SCRIPT_MODE=real
export AW_LLM_PROVIDER=deepseek
# AW_LLM_MODEL、DEEPSEEK_API_KEY、AW_LLM_PRICES_JSON、AW_SOURCE_POLICIES_JSON
# 由本地环境/秘密管理工具设置；价格是人民币分/千token。
# 预算必须由你批准后设置，省略仍为0，不会自动付费。
automatic-work --data-dir var/live-review draft \
  --key approved-topic-001 --topic "已确认的内容主题" \
  --source "https://替换为已登记的来源地址"
```

上面网址和配置都是占位，未配置齐全不应运行付费测试。同一key相同配置重复请求复用旧运行；配置变化使用新key，保留旧账本。禁止把unknown结果通过重建目录重新发单。

## 4. 查看结果

```bash
automatic-work --data-dir var/live-review status <run_id>
automatic-work --data-dir var/live-review provider-calls --run-id <run_id>
automatic-work --data-dir var/live-review reconcile
automatic-work --data-dir var/live-review export-script <run_id> --output var/review-output
```

导出会核验对象完整性，保存 ScriptPackage.json 和 script.md；不会覆盖已有输出。导出和status等只读入口不需要模型密钥。不要同时让 CLI 执行和 HTTP 服务写同一个数据目录。

## 5. 容器验证与升级

Compose 已显式转发草稿环境变量。先用 `docker compose config -q` 检查语法，不打印含密钥的完整配置。保持 API 仅监听 127.0.0.1。容器初步测试仍建议 fixture。

CI 的 `scripts/smoke_compose.py` 只向本地 fixture 服务执行三阶段探针、验证401、幂等和重启持久化；只用于独立 CI 项目，不能替代完整生产验收。升级现有库前先备份，v2迁移不支持原地降级。生产 API/n8n 的更新继续由你明确执行，本次提交未操作服务器。
