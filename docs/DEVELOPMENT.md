# v0.3.1 开发约束

真实适配器的所有模型调用必须使用 Engine 注入的 MeteredProvider，不直接调用供应商。费用账本在每次网络请求前后写入，StageOutput.generations只作描述，不能代替成本证据。不要用fixture成功代替真实验收。

来源的 extracted_text_ref 与逐断言 evidence 必须真实落盘；严格摘录模式中的事实正文不可自由改写。新增语义审查模式需要独立测试与明确的协议变更，不能通过关闭字段检查实现。

测试新成功路径必须有对应的坏输入拒绝测试：不相关证据、错误比例、有效ID承载新事实、丢失限定词、未知费用和进程中断。默认入口测试应只替换外部网络边界，禁止手动给Engine注入Provider后宣称CLI/API已接通。

CLI/API和Compose设置必须同时更新。数据库前向迁移需要旧库样例；无降级保证时在文档明确要求配套备份。所有运行数据仍在Git之外。

---

## 按环节接入业务实现

首先读取目标WF协议；L2决定交付物和门槛，`StageAdapter`只是执行接口。一个适配器只返回本环节payload、检查结果或结构化错误；制品信封、注册事务和下游调度由Engine负责。

1. 在`src/automatic_work/`下新增目标业务模块。以`TaskRequest`中的固定输入和能力快照为依据，不接受网页或模型回答授予的新权限。
2. 为目标payload的嵌套JSON结构增加明确模型和语义检查；保留所有L2字段。不要把schema_valid作为事实/版权/发布的通行证。
3. 实现`execute(request, inputs, store, config) -> StageOutput`。读取输入使用精确引用，生成文件通过store.blob写入后再放入payload；不要返回本地临时路径或带令牌的URL。
4. 在组合入口注册适配器。当前`offline_adapters()`只启用WF00/WF01样例，其他环节通过`UnconfiguredAdapter`返回blocked。保持业务模块不依赖FastAPI、n8n或其他环节的内部实现。
5. 添加正常输入、缺失能力、失败副作用、错误证据和格式错误的测试；先通过离线测试，再登记供应商/账号实际验收。不能用fixture结果批准生产能力。

付费或异步接口不能直接塞进当前同步execute实现。先扩展：受限凭据、有效授权、原子预算预留、外部任务号和请求键持久化、waiting结果、截止时间、未知副作用对账、租约心跳与恢复、幂等发布意图。对账无法证明未执行时保持unknown，不重复创建。

## 推荐实施顺序

- 第一条业务闭环：只读合法来源 → 事实裁决 → 结构化脚本。用实际来源定位和反例检查替换fixture，优先完成WF01—WF03。
- 制作闭环：确定声线/音乐/素材许可，接入WF04—WF06，增加独立WF07并绑定最终文件与元数据的哈希。
- 存储和运维：独立备份、恢复演练、资源报警、事件消费者、异步执行器与重试对账，达成D1/D2。
- 发布和学习：确认实际账号能力后接入WF08；真实回执驱动WF09，WF10提案由独立治理器审核，WF11按引用与授权归档清理。

## 开发验证

```bash
ruff check .
ruff format --check .
pytest -q
automatic-work --data-dir /tmp/automatic-work-check demo --key smoke
```

保留原始文档作为规范来源。仅改实现状态的说明放在docs，修改业务门槛时按GOVERNANCE形成明确变更。当前SQLite支持v0/v1→v2前向迁移；新增迁移必须继续覆盖旧库与重复打开。
