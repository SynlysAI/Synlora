# Plane 会话改用独立 Workdir，Workspace 只负责持久化

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/plane_session_compat_service.py

## 问题

Plane 在切换页面 Route 时会清掉本地 thread 引用，并为新页面解析新的 Agent Context grant、创建新的 Synlora v1 会话；会话在新 thread 上运行，LangGraph checkpoint 为空。但 Plane 兼容层创建会话时调用 `ensure_plane_project`，按 Plane 工作区确定性创建一个 selectable Project（`Plane · <工作区>`），把同一工作区的所有会话都绑到它；`submit_run` 每轮还把会话重新绑回该项目。Synlora 原生链路则是每个顶层会话创建一个 implicit Project，runtime 相互隔离（见 [项目持久化与选择](../archived/0.7.3/06-project-lifecycle/2026-08-22-project-persistence-and-selection.md)）。

结果是新会话的沙箱默认目录就是历次 Run 共用的 Workdir：`outputs/conversation_history/` 里的会话摘要、`outputs/large_tool_results/` 里的完整工具结果和历次交付文件对 `ls`、`grep`、`read_file` 与终端 `cat` 全部可见，模型无需任何显式引用就能读到旧对话与工具调用记录。此外每次 Run 还默认把 UserWorkspace 的 `agents/AGENTS.md`、`agents/USER.md` 追加进系统提示词。Plane 已按 Run 下发 `page_context` 与 `allowed_file_ids`，通过 Plane MCP 的 `plane_read_*` 工具显式读取 Route 引用的文件；默认加载 Workspace 历史并非 Plane 契约的一部分。

## 决策

### 实现方案

| 模块 | 职责 |
|---|---|
| `services/plane_session_compat_service.py` | `create_session` 不再创建或绑定共享 Plane 项目，`project_id` 只接受请求体显式值；为空时由 `create_thread_view` 创建 implicit Project 与独立 Workdir。`submit_run` 保留 `plane_meta` 校验，但不再改写 `conversation.project_id` |
| `agents/context.py` | `prepare_agent_runtime_context` 在 `context.plane_runtime` 存在时跳过 `_append_workspace_agent_prompt`；原生运行保持工作区基础说明 |
| `agents/buildin/chatbot/prompt.py` | 文件系统约束按运行来源分叉：Plane Run 的 `/home/gem/user-data/` 条目改为只使用当前 Project Workdir、页面引用文件经 Plane 工具按需读取；原生运行仍允许读取其他 Project 目录作为参考 |

每个 Plane 会话（对应一个 Route 页面）因此拥有自己的 Project Workdir。`present_artifacts` 交付按会话自身的 Project 读取文件，Plane 课题 Workspace 的交付路径不变；Plane 继续通过 `page_context.resources` → `allowed_file_ids` → `plane_read_*` 按 Run 显式引用文件。

历史会话已绑定的 `Plane · <工作区>` 项目与目录全部保留，不迁移数据；它们继续在原 Workdir 上运行，新会话不再加入该共享目录。

## 替代方案

- 保留共享 Plane 项目，把 Run 的 Workdir 改成项目下的会话子目录：Conversation 只能绑定 Project 拥有的 Workdir，worker 执行前校验 Conversation 与 Project 身份一致，需要放宽多处不变量并改动沙箱 `workdir_path` 的生成，回归面远大于恢复原生 implicit Project。
- 保留共享 Workdir，只靠提示词或工具包装限制访问：终端 `execute` 是完整 shell，应用层无法可靠拦截绝对路径访问，隔离只是形式上的。
- 收窄 sandbox-provisioner 挂载到单个 Workdir：涉及 docker 与 kubernetes 两套后端和全部用户，属于独立的基础设施变更；当前沙箱按用户隔离，同一用户跨目录访问不是本记录要关闭的边界。
- 同时禁用 Memory 工具：Memory 默认关闭且由用户显式开启，不属于默认加载的 Workspace 上下文，保持不变。

## 后果

新 Plane 会话的默认目录只包含本会话产生的文件，旧会话的摘要、工具结果与交付物不再进入模型上下文；Plane 会话在 Synlora 侧栏归入"最近"分组，而不是 `Plane · <工作区>` 项目分组。Synlora 侧 `POST /api/v1/sessions` 返回的 `project_id` 改为每个会话独立的 implicit 项目 id；Plane 不消费该字段。Plane 会话的系统提示词不再包含用户在 UserWorkspace 维护的 AGENTS.md / USER.md，需要长期约束时应写入 Plane 页面或智能体配置。

Plane 会话改用 implicit Project 后，其 Workdir 不再出现在 Synlora Workspace 文件树的 selectable 项目分组中，产物经会话 artifacts 面板或 Plane 交付访问，与原生 implicit 会话一致。此后
[个人空间展示全部对话产物](./2026-12-14-workspace-conversation-artifacts-discoverability.md)
把包括 implicit 在内的全部 active Project Workdir 以对话标题列入个人空间「对话产物」；每会话独立 Workdir 的隔离语义不变。

沙箱仍按用户挂载整个 UserWorkspace：提示词不再引导，但模型若刻意用绝对路径进入本人的其他项目目录，平台不会阻止，这是既有的用户级隔离边界。子智能体 Run 不携带 `origin_metadata.plane`，仍会追加工作区 AGENTS.md / USER.md；让子智能体继承 Plane 运行时会同时向它开放 Plane MCP 工具，需要单独评估，不在本记录范围。

## 验证

- 单测 `test_plane_session_compat_service.py` 新增 2 项：携带 `plane_meta` 创建会话时 `create_thread_view` 收到 `project_id=None`、不查询或提交任何项目；`submit_run` 携带 `plane_meta` 后会话的 `project_id` 不变且没有重绑提交。`test_context_auth.py` 新增 1 项：`plane_runtime` 存在时不追加工作区提示词，普通运行照常追加。
- 负向案例：恢复旧的共享项目实现后，前 2 项在 `ensure_plane_project` 创建共享项目处（提交前）失败，第 3 项因追加了工作区提示词而失败；`test_chatbot_prompt.py` 新增 1 项，Plane Run 的提示词不再含“可以读取其他 Project 目录作为参考”。
- 集成 `test_plane_compat_sessions_api.py`：真实 HTTP 与隔离 Schema 的 PostgreSQL 上，同一 Plane 工作区的两个会话获得不同的 implicit Project 与不同 `workdir_path`，提交 run 后 `conversations.project_id` 不变，`plane_meta` 与签名上下文不一致仍返回 403。该文件 3 项通过。
- `pytest test/unit -m "not slow"`：除本地环境既有的 `test_builtin_skill_tool_dependencies_resolve`（`web_search` 未注册）与 `test_module_help_from_repository_and_backend_roots`（conda 自带 stdlib `test` 包遮蔽子进程导入）外全部通过。
- 未验证：经真实 worker、沙箱与 Plane 面板的 E2E（本机 Synlora 栈运行的是另一份检出，未部署本分支）。
