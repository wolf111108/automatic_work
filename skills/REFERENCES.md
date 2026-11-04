# 官方参考资料与核验边界

资料核验日期：2026-11-04。本文记录设计所依据的公开官方文档，不证明本项目账号已开通、接口已实测、软件已安装或生产能力已验收。软件与平台文档会更新；实际接入需记录所用版本、账号能力、条款和检查日期。

表内编号供L2与SKILL引用。部分官方链接会重定向到新文档结构，以官方实际跳转页为准。所有资源阈值、费用上限、保留期限、响度、安全区和实验门槛，除明确引述外，均为本项目设计值。

| ID | 官方来源 | 此次核对的用途与边界 |
| --- | --- | --- |
| R01 | [n8n 子工作流](https://docs.n8n.io/flow-logic/subworkflows/) | 子工作流调用与输入定义；不因此获得本项目契约验证或事务保证 |
| R02 | [n8n 错误处理](https://docs.n8n.io/flow-logic/error-handling/) | Error Trigger、错误工作流与主动失败；外部副作用对账仍由本项目负责 |
| R03 | [n8n 二进制数据](https://docs.n8n.io/hosting/scaling/binary-data/)；[队列模式](https://docs.n8n.io/hosting/scaling/queue-mode/) | 大二进制内存风险及单机/队列存储差异；部署前按版本和授权核实，不能把filesystem模式直接迁到队列 |
| R04 | [Docker Compose](https://docs.docker.com/compose/) | 服务定义与生命周期管理；本次不生成Compose配置 |
| R05 | [FFmpeg 滤镜文档](https://ffmpeg.org/ffmpeg-filters.html) | 官方章节检索覆盖字幕、混音、压低配乐与loudnorm等能力；未在用户主机确认构建/滤镜/字体支持 |
| R06 | [ffprobe](https://www.ffmpeg.org/ffprobe.html) | 媒体探测与结构化输出；探测不代替全片解码和语义审核 |
| R07 | [Playwright 浏览器管理](https://playwright.dev/docs/browsers) | 库与浏览器二进制版本匹配；不意味着任何网站允许自动访问 |
| R08 | [抖音创建视频](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/video-create)；[上传视频](https://developer.open-douyin.com/docs/resource/zh-CN/dop/develop/openapi/video-management/douyin/create-video/upload-video) | 创建需要申请能力与用户授权，后续存在审核；本次页面显示创建Scope为video.create.bind，旧文档中的Scope/路径不能直接套用 |
| R09 | [抖音发布能力使用规范](https://developer.open-douyin.com/docs/resource/zh-CN/dop/operation-standard/platform-capabilities/useclue) | 能力准入及使用边界；SDK/H5用户投稿与服务器API不是同一种授权/执行方式 |
| R10 | [抖音单个视频基础数据](https://open.douyin.com/platform/resource/docs/openapi/data-open-service/video-data/get-basic-data/)；[权限说明](https://open.douyin.com/platform/resource/docs/accession-guide/type-and-permission) | 指标接口有授权、覆盖、更新时间和查询窗口限制；不能推定所有账号能取得完播、曝光或精确小时快照 |
| R11 | [国家网信办：人工智能生成合成内容标识办法](https://www.cac.gov.cn/2025-03/14/c_1743654684782215.htm) | 2025-09-01起施行；用户主动声明、平台标识及禁止恶意删除/隐匿等要求，具体义务按主体和业务适用 |
| R12 | [国家标准：GB 45438—2025](https://openstd.samr.gov.cn/bzgk/std/newGbInfo?hcno=F32EA2A561F1886CD8D606513512D547) | 核对标准名称、编号与实施信息；本次未实施其文件标识方案或做合规测试，实施前须核对适用条款 |
| R13 | [DeepSeek JSON Output](https://api-docs.deepseek.com/guides/json_mode/) | JSON输出模式的提示与请求要求；仍需检查空输出、截断、schema和事实内容 |
| R14 | [阿里云百炼：文生视频API](https://help.aliyun.com/zh/model-studio/text-to-video-api-reference) | 异步任务创建/查询及模型、地域、参数的匹配；模型版本、价格、输出期限和权利需接入时复核 |
| R15 | [Manim 输出与配置](https://docs.manim.community/en/stable/tutorials/output_and_config.html) | 预览质量、输出配置与渲染流程；模板、字体、LaTeX依赖需单独检查 |
| R16 | [Remotion 渲染](https://www.remotion.dev/docs/cli/render)；[许可说明](https://www.remotion.dev/docs/license) | 可选参数化视频模板渲染器；商业及自动化使用不能直接推定免费或无条件许可 |
| R17 | [腾讯云COS版本控制](https://cloud.tencent.com/document/product/436/19884) | 对象历史版本、删除标记及相关存储行为；版本控制不能独立替代完整备份/恢复与删除闭环 |
| R18 | [MiniMax 同步语音合成](https://platform.minimax.cn/docs/api-reference/speech-t2a-http) | 声线、音频参数、发音词典和返回结构；返回音频编码须按实际参数解析，声线许可另核实 |
| R19 | [DuckDB CSV读取](https://duckdb.org/docs/stable/data/csv/overview) | 本地表格读取与类型控制；生产指标口径和推断方法由L2定义 |
| R20 | [n8n备份与恢复](https://docs.n8n.io/deploy/host-n8n/keep-n8n-running/backup-and-restore)；[加密密钥](https://docs.n8n.io/hosting/configuration/configuration-examples/encryption-key/) | 完整恢复需数据库、必要文件/配置及加密密钥；只导出工作流不能视为完整备份 |

## 实施时的复核清单

能力登记应区分 documentation_checked、account_verified、integration_tested、production_verified；本次仅提供公开文档依据。对每个候选工具重新核对：真实账号权限、接口/模型版本、地域可用性、输入输出限制、价格和费用控制、许可证、数据处理条款、失败语义、查询/取消能力及必要标识能力。

没有真实证据的能力保持unknown。文档提及某能力不构成授权；成功HTTP响应不等于业务成功；样例结果不构成生产验证。接入所产生的账号资料与密钥不提交到本仓库。
