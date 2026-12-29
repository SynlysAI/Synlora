# Agent 工具执行结果与失败收口

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/toolkits/buildin/result_reader.py

相关行为由 `agents/backends/tool_result_eviction.py`、`agents/middlewares/summary.py`、`agents/middlewares/tool_error_guard.py`、`knowledge/utils/url_fetcher.py` 和 `services/model_message_audit_service.py` 共同拥有；文档入口是 [工具系统](../../../agents/tools-system.md)。

## 问题

大型工具结果只给出沙盒文件路径时，Agent 会用 `execute`、Python 或文本命令继续解析。它增加了模型轮次和审批，且同因失败后只能依靠提示词让模型停止重复调用。研究 Skills 还会指示用 `curl` 深入网页，使公网读取绕过受控搜索工具；工具返回的最终 `completed` 状态也不能区分模型耗时和首 token 等待。

## 决策

### 实现方案

- 大结果淘汰和上下文压缩消息都给出受管 `result_ref`，模型通过始终可见的只读 `read_tool_result` 按文本行或 JSON 记录分页读取。引用只能是当前 Workdir 的 `outputs/large_tool_results/` 文件名，不接受路径；JSON 返回 JSON Pointer 形式的 `child_path`，长字符串与超长文本行按字符偏移续读。游标绑定结果引用、内容摘要和路径，拒绝续读时更换结果或选择器。
- `fetch_url_document` 承担受限网络读取，`web_fetch` 仅使用该入口。`web_search` 启用时一并注册 `web_fetch`；未启用公开网页能力时不装配。连接层复用现有 DNS 解析一次、拒绝非公网和元数据地址的 SSRF backend，逐跳校验重定向，限制 80/443、凭据、响应类型和两兆大小。它只读无登录的 HTML、文本、Markdown、XML 和 JSON，不解析 PDF。
- 研究类内置 Skills 改为使用 `web_fetch`，不再要求 `execute` 和 `curl` 访问公网。
- `ToolErrorGuardMiddleware` 为异常消息保存由工具名、规范化参数计算的哈希、Run 作用域和稳定失败类别；相同调用在同一 Run 中因同类原因连续失败两次后，第三次调用在执行前被运行时阻止。成功调用会清除该调用指纹，新 Run 不复用旧 Run 的失败状态。参数、原始报错和凭据不进入指纹元数据。
- 模型审计元数据记录首个文本增量的等待时间 `first_text_delta_ms`。前端复用现有 `tool-started/tool-finished` 事件显示当前工具，并在生成超过 10 秒时说明关闭页面后任务继续；不新增 Run 状态、队列或 SSE 协议。
- 现有 Run 持久化和异常时保存部分回答的逻辑保持不变。不把预算耗尽伪装成完整成功，也不为降低等待感增加新的执行状态。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 只修改提示词，要求模型分段读取并用正式工具 | 模型仍可能在同因失败后重复调用，也无法在运行时保证路径和网络边界。 |
| 对所有工具结果做跨 Run 缓存 | 多数结果没有稳定的来源版本，跨 Run 复用会返回过期事实或绕过当轮权限判断。 |
| 让 Agent 继续用 `execute` 下载公网内容 | 使普通查看依赖代码执行和审批，并把 SSRF、凭据与协议限制交给模型自行处理。 |
| 增加一个“后台/暂停/部分完成”的新 Run 状态 | 现有 worker 已持续执行且页面离开不取消；新增状态会扩散到队列、恢复、API 和 UI，却没有新增业务事实。 |
| 对失败调用直接提高步数或加重试次数 | 对同因失败增加重试只会延长等待和消耗，不能改善输入或依赖。 |

## 后果

- 普通 Agent 和子 Agent 始终可以读取受管的大结果，但不会因此获得任意文件、执行或网络能力；工作区范围继续由后端 sandbox scope 校验。
- `web_fetch` 的可用性与公开网页搜索能力共同启停。未配置网页搜索环境时，研究 Skill 不再通过沙盒网络访问作为静默替代。
- 熔断作用域是当前 Run；审批恢复或新用户轮次会得到新的 Run 标识，不继承旧 Run 的失败阻断。同一 Run 内同一调用因同一原因连续失败最多实际执行两次；成功调用清零计数，不同失败类别不累计。
- 新增字段只进入已有消息元数据和工具结果，不修改 Schema、不迁移历史数据，也不改变业务 operation 或审批回执。
- 本决定部分取代[工作区对话产物可发现性](2026-12-14-workspace-conversation-artifacts-discoverability.md)中工具结果 JSON 仅嗅探 1 MiB 与 summary 归档固定 `<tool>-<digest>.txt` 的约定；存储布局与其他约定不变。

## 验证

- `test/unit/toolkits/test_result_reader.py`、`test/unit/toolkits/test_public_web_fetch.py`、`test/unit/knowledge/test_url_fetcher.py` 覆盖文本按行与超长行内续读、JSON 记录与长字符串分页、大于 1 MiB 与顶层 JSON 字符串归档为 `.json`、旧 `.txt` JSON 兼容、游标绑定结果引用与内容摘要、JSON Pointer 转义、路径越界、非法游标、HTML 提取、凭据/端口/控制字符拒绝、私网与元数据拦截、逐跳重定向、响应类型、大小边界与整体超时。
- `test/unit/middlewares/test_tool_error_guard.py` 使用真实 `create_agent` 循环验证第三次同因失败在执行前被拦截、新 Run 不被旧 Run 阻断，并覆盖不同失败类别不熔断、成功调用清除计数、工具直接返回 error ToolMessage 的同因/异因区分，以及元数据不包含原始参数或错误文本。
- `test/unit/backends/test_sandbox_backends.py`、`test/unit/middlewares/test_summary_middleware.py` 验证 `read_tool_result` 不参与再次淘汰、淘汰与上下文压缩均生成受管 `result_ref`、结构化 JSON 归档保留 `.json` 后缀，且压缩不会再次归档 `read_tool_result` 页面。
- `test/unit/services/test_agent_run_service.py` 验证 `verbose=false` 紧凑 SSE 仍保留工具事件的 `namespace`，供前端区分父子智能体的同名调用。
- `test/unit/agents/test_builtin_discovery.py` 验证仅勾选 `web_search` 时同步装配 `web_fetch`。
- `test/unit/services/test_model_message_audit_service.py` 验证首 token 耗时写入 Model 审计元数据。
- 后端完整 unit `3264 passed, 59 skipped`；最终相关子集 `354 passed`；相关真实运行事件、Run 生命周期和沙盒集成用例 `9 passed, 4 skipped`；定向 ruff check 与 format check 通过。
- 前端定向 Node 单测验证 activeTools 生命周期与命名空间隔离，`lint:check` 和生产构建通过。完整前端单测 `526 passed, 1 failed`；唯一失败是既有的 `model_context_catalog_sync.test.js` 在容器内读取不存在的 `/backend/package/.../model_context_catalog.json`，与本改动无关。
- 开发栈真实页面通过临时 JWT 进入 `/agent`，页面无 console/page error；开发环境没有可用聊天模型，因此未在真实页面触发长任务观察活动工具与后台继续提示，也未为 `AgentChatComponent` 的等待文案补组件 DOM 断言；等待态逻辑由 composable 状态单测覆盖。
- 工程信任检查通过（109 decisions），`scripts.test_verify_engineering_contracts` 64 项通过。
- `docs` 的 VitePress 生产构建通过。
