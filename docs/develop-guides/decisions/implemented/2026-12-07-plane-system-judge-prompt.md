# Plane 系统判定使用专用提示词，不挂交互式脚手架

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/agents/buildin/chatbot/prompt.py

## 问题

Plane 科研自动化的 `plane-alert-judge` 是零配置资源的判定预置：只使用 grant 运行时注入的只读 Plane 工具，
按任务给定的单个 JSON 输出判定。构图已为系统运行走专用路径（不注入通用中间件工具，见
[Plane 自动化判定使用既有科研只读 MCP](./2026-12-03-plane-system-judge-mcp.md)），但提示词仍走交互式
聊天路径：`build_prompt_with_context` 无条件前置通用 "交互式智能体 Synlora…尽可能详细地回答问题" 人设与
文件系统约束（uploads / outputs / skills 目录、"不得在 Workdir 之外创建文件"），`render_plane_runtime_prompt`
再追加 "Delivery & write rules"（调用 `present_artifacts` 交付、经 `plane_prepare_research_operation` 写入）。

判定员拿到的系统提示因此描述了一组它并不具备、也被人设禁止的能力，与"只读、只输出任务给定的单个 JSON"
自相矛盾：既浪费 token，也增加它围绕 JSON 附加解释或尝试交付的概率。生产上该预置尚无一次真实运行，
问题在首轮启用前的代码审阅中发现。

## 决策

系统判定与交互式会话在提示词上走同一条边界：只保留日期、预置人设与签名上下文中的目标 / 允许工具。

### 实现方案

- `build_prompt_with_context` 在 `system_automation_context(context.plane_runtime)` 非空时直接返回
  `_build_system_automation_prompt`：`当前日期` + `context.system_prompt`（预置人设）+
  `render_plane_runtime_prompt(plane_runtime)`，不拼通用 `PROMPT` 与文件系统约束段，也不要求 Workdir 路径进入提示词。
- `render_plane_runtime_prompt` 在 `research_context.subject.scope_kind == "SYSTEM_AUTOMATION"` 时，
  `# Plane Research Context` 只输出目标行与允许工具行，跳过 `## Context summary` 与
  `## Delivery & write rules`；判定系统调用的识别沿用 `system_automation_context`，不新增判断依据。
- 交互式 Plane 会话（Agent Dock）与非 Plane 会话的提示词不变。

人设本身（角色、只读、不提问、证据、JSON 契约）仍只由预置 `plane-alert-judge` 的 `system_prompt` 拥有；
任务级输出契约由 Plane 随消息下发。两侧不互相复制。

## 替代方案

- 只在预置人设里再加一句"忽略文件与交付规则"：让模型自行调和矛盾指令，依赖模型鲁棒性，且继续为无效段落付费。
- 为系统判定另建一个独立 Agent backend：构图已经复用 `ChatbotAgent`，差异只在提示词装配，新 backend 会复制
  模型加载、checkpoint 与中间件装配。
- 把"是否系统判定"作为参数从 service 传到 prompt：`plane_runtime` 已携带签名后的 `research_context`，
  再加一个布尔参数会出现两个可能不一致的来源。

## 后果

- 系统判定的系统提示从"通用人设 + 文件系统约束 + 预置人设 + 交付 / 写规则"收敛为"日期 + 预置人设 + 目标与允许工具"。
- 后台编辑预置人设仍会被带入系统提示；让预置不再满足无人值守约束的配置在系统会话创建、提交和 worker 准备执行时被拒绝，见 [发布 Plane 可发现的智能体清单](./2026-12-18-plane-agent-manifest.md)。
- `## Context summary` 对系统判定不再渲染：其内容只是 Plane 的 `automation {definition} run {id}`，对判定没有信息量。

## 验证

- `test_chatbot_prompt.py`：以 `SYSTEM_AUTOMATION` 上下文构图，断言提示词以日期开头、含预置人设、目标行与
  允许工具行，且不含 "交互式智能体"、"文件系统约束"、`outputs/`、`Context summary`、`Delivery & write rules`、
  `present_artifacts`、`plane_prepare_research_operation`；以普通 `RESEARCH_CHAIN_NODE` 上下文构图，断言交互式
  会话仍带通用人设、文件系统约束、摘要与交付 / 写规则。
- `test_plane_mcp_client.py`：`render_plane_runtime_prompt` 对 `SYSTEM_AUTOMATION` 上下文的输出逐行等于
  标题、数据声明、目标行、允许工具行四行。
- 负向证据：在未改动的 `origin/yuxi-develop` 上运行上述系统判定用例，因提示词含通用人设与交付规则而失败。
- 未验证：真实模型在新提示词下的判定耗时与解析成功率，需在 Plane 观察模式积累。
