# 个人空间展示全部对话产物，工具结果落盘文件名可读

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/workspace_service.py

## 问题

每个对话绑定一个 Project，Project 拥有 `projects/<时间>_<id>` Workdir，对话产生的文件、
`outputs/large_tool_results/`、`outputs/conversation_history/` 与 `uploads/` 都保存在其中。
但用户在产品里无法建立这条链路：

- 个人空间文件树只列出 selectable Project 的目录（[Plane 会话独立 Workdir](./2026-12-03-plane-session-isolated-workdir.md)
  的后果也写明 implicit 目录不出现在文件树），用户看到 `projects/` 却找不到任何一次对话的产物，
  误以为对话产物没有保存。
- `outputs/large_tool_results/` 下的文件由 deepagents `FilesystemMiddleware` 以 LangChain
  `tool_call_id` 命名（`chatcmpl-tool-<hex>`，无后缀），从名称看不出属于哪个工具、是什么内容。
- `agents/` 只含 `AGENTS.md`/`USER.md`/`MEMORY.md` 与 `skills/`，用户不清楚它是 Agent 上下文
  目录而非智能体定义，也不知道如何增加文件；`saved_artifacts/` 只在用户主动保存交付物时创建，
  与 `projects/` 的区别没有任何界面说明。

## 决策

### 实现方案

| 模块 | 职责 |
|---|---|
| `services/workspace_service.py` + `repositories/project_repository.py` | `/api/workspace/tree` 的 `projects/*` 可见性为"绑定任一 active Project 即可见，只隐藏未绑定的孤儿目录"；`include_unbound_project_dirs=true`（项目选目录器）保持全量且不做展示标注。非 recursive 列表为根目录 `agents`/`projects`/`saved_artifacts` 与 `/projects/<dir>` 装配 `title`、`description`（`<智能体名称> · N 个对话`）及 `thread_id`、`conversation_count`、`conversation_updated_at`，并按最近更新时间倒序。可见对话与 `list_history_candidates` 同口径（本人、active、非 invocation 来源），按 Workdir 路径合并共享同一目录的多个 Project，取跨 Project 最近的一条对话；没有对话时回退项目名并标为"尚无对话" |
| `services/viewer_filesystem_service.py` | `/api/viewer/filesystem/tree` 响应附带个人空间相对的 `workdir_path`；`outputs`、`outputs/large_tool_results`、`outputs/conversation_history`、`uploads` 附 `title` 与 `description` |
| `agents/backends/paths.py` + `agents/backends/composite.py` + `agents/backends/tool_result_eviction.py` | `YuxiFilesystemMiddleware` 覆写 `_process_large_message`/`_aprocess_large_message` 与 `_resolve_capture`：新落盘文件名为 `<工具名>--<tool_call_id>.json\|.txt`（工具名非法字符折叠为 `-`，空名为 `tool`，两段各截断到 96 字符；内容以 `{`/`[` 开头、≤1 MiB 且可解析为 JSON 时取 `.json`）。替换消息沿用上游提示文本与首尾预览，路径与写入路径一致；消息装配函数在 `tool_result_eviction.py` 本地保留，不导入上游私有标识 |
| `web/src/components/workspace/WorkspaceSidebar.vue`、`views/WorkspaceView.vue`、`components/workspace/WorkspaceFileList.vue` | 个人空间新增「对话产物」入口指向 `/projects`；面包屑把 `projects`/`saved_artifacts`/`agents` 显示为对应中文名；`/saved_artifacts` 与 `/projects` 提供解释性空状态；文件列表主行显示 `title`、次行显示 `description · 更新于 <相对时间>`，tooltip 给出真实目录名；Agents 说明弹窗改为"Agent 上下文目录，不是智能体定义"并说明增加文件的方式 |
| `web/src/components/AgentPanel.vue` | 对话目录树用 `title` 显示目录、tooltip 展示真实名称与说明；树顶部说明当前目录是对话工作目录及其在个人空间中的位置 |

不改变：存储布局、每会话独立 Workdir、`saved_artifacts/` 的手动保存语义、`agents/` 的注入规则；历史 `chatcmpl-tool-*` 文件不迁移。
后续更新：工具结果 JSON 判定不再受 1 MiB 限制，summary 归档统一使用 `<工具名>--<tool_call_id>.<json|txt>`，
见 [Agent 工具执行结果与失败收口](2026-12-29-agent-tool-execution-contracts.md)。
已知例外：上下文溢出后的尾部裁剪（deepagents `_clip_overflow_tail`）仍在内部按 `tool_call_id`
落盘，本决定不为它复制整段上游逻辑，界面文案已注明历史/兜底文件可能仍是原始调用 ID。

## 替代方案

- 侧边栏单独列出历史对话并点击进入目录：需要另一套列表接口与 UI，而 `projects/` 已经是同一事实的
  唯一物理位置；改为给它标题与入口。
- 每轮对话结束把交付物自动复制到 `saved_artifacts/<对话标题>/`：复制文件并把"自动产生"与"主动保存"
  两种语义合并，未采用。
- 只在界面给 `chatcmpl-tool-*` 加显示标签：磁盘上与 Agent 自己 `ls` 时仍不可读，且需要前端维护
  `tool_call_id → 工具名` 映射；改为在落盘 Owner 命名。
- 扩大 `agents/` 注入范围或同步智能体定义到 `agents/`：改变模型可见输入或引入数据库→文件同步，
  与本问题无关，未采用。

## 后果

- implicit Workdir 对本人可见不改变隔离边界：可见性仍按 `Project.uid` 查询，另一用户看不到；
  Sandbox 仍按用户挂载整个 UserWorkspace，与此前一致。
- `/projects` 在长周期用户下会有大量目录，依赖对话标题与更新时间辨认，不做分页。
- 覆写 deepagents 私有方法 `_process_large_message` 与 `_resolve_capture`；上游升级若改变签名会在
  导入或单测处暴露。消息装配函数在上游私有模块之外本地保留一份，单测钉住替换消息的文本与身份字段，
  上游格式变化时需要同步更新。
- 历史文件保持旧名，界面同时存在两种命名，直到旧对话自然淘汰。
- 全局文件搜索（`/api/workspace/search`）仍返回所有目录的文件，不经可见性投影；它在本决定前后行为一致。

## 验证

- `pytest test/unit/services/test_workspace_project_visibility.py test/unit/services/test_workspace_service.py`：
  implicit 与 selectable 目录可见、孤儿隐藏、`include_unbound_project_dirs` 全量、根目录/对话目录/对话目录内部的
  约定目录标题装配、按最近更新倒序、无对话回退项目名、recursive 不标注，通过。负向：把仓库方法换回 selectable
  口径后 implicit 用例失败。
- `pytest test/unit/backends/test_sandbox_backends.py`：JSON→`.json`、文本→`.txt`、空名/非法/超长工具名、
  含 `/` 的调用 ID、异步路径、阈值边界（恰好等于阈值不淘汰）、`Command` 内嵌消息、身份字段与媒体块保留、
  `execute` capture 路径与消息路径一致，通过。负向：删除覆写后断言 `<工具名>--<id>` 的用例失败。
- `pytest test/unit/services/test_viewer_filesystem_service.py`：`workdir_path` 与约定目录标题，12 项通过。
- `pytest test/integration/api/test_workspace_tree_api.py`：真实 HTTP + 隔离 Schema PostgreSQL，
  新对话的 implicit Workdir 以最近对话标题出现在本人 `/projects`、对话数排除 archived 与 invocation 来源、
  副标题使用智能体名称、根目录带说明、本人未绑定的孤儿目录隐藏、另一用户 Workspace 内的同名目录不可见，
  1 项通过；Schema 在 `finally` 中删除。
- `pytest test/unit -m "not slow"`：2883 passed，58 skipped。
- `pnpm run lint:check`、`pnpm run test:unit`（449 passed）、`pnpm run build` 通过；新增
  `web/test/unit/workspaceConversationArtifacts.test.js` 源码断言 4 项。`cd docs && pnpm run build` 通过。
- `python3 scripts/verify_engineering_contracts.py` 与其自测：本记录与其他本次文件无问题；同一工作树中另一
  开发者的 proposed 记录 `2026-12-14-research-space-grouping-and-reader.md` 当时未通过校验，不属于本决定。
- 本机 dev 栈浏览器验证（admin，Chromium headless，浅色与深色）：个人空间 › 对话产物以对话标题列出 4 个
  implicit 目录、按最近更新排序、副标题显示智能体名称与更新时间；进入对话目录后面包屑显示对话标题，`outputs`
  显示为「对话自动产物」；`saved_artifacts` 显示解释性空状态；对话目录顶部显示工作目录位置，
  `large_tool_results` 显示为「工具结果存档」，示例文件
  `plane_list_tasks--call-example.json` 所示格式以 JSON 图标展示；Agents 说明弹窗文案已更新。
- 对话切换时立即清空工作目录提示，新提示和目录树通过同一个会话与刷新代次检查后一起提交。
  `node --test test/unit/agentPanelFilesystemPolling.test.js` 模拟旧会话请求最后返回，验证当前会话路径保持正确。
- 未验证：真实 Agent 运行后由中间件产生的新命名文件（以单测与手工放置示例文件代替）。
