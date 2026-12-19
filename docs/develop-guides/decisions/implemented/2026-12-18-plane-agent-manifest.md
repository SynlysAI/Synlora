# 发布 Plane 可发现的智能体清单

状态：implemented
类型：feature
Owner：backend/package/yuxi/repositories/agent_repository.py

## 问题

Plane 无法根据当前 Synlora 用户发现哪些智能体适合对话或未来的定时任务。科研后台会话以一个写死的 slug 校验角色，智能体目录也不能区分能力声明与工作区授权。系统需要提供可发现清单，同时保留现有科研链预警，不扩大 SYSTEM 数据范围。

## 决策

### 实现方案

清单由 `backend/package/yuxi/agents/manifest.py` 解析和校验。预置清单由代码中的 `AgentPreset` 发布，自建清单随 `config_json.manifest` 保存并沿用 Agent 管理权限。Agent API 在既有可见性过滤后返回公开清单；清单只声明入口和能力，不授予会话或系统运行权限。子智能体不进入主智能体目录。

P1 只开放自建智能体的 `chat` 清单。自建清单声明 `schedule` 时在保存边界拒绝；旧版本已经写入的自建 `schedule` 不发布，目录回落为对话声明。系统任务绑定与定时配置留待 Plane 提供可回验的具体任务绑定后实现。

系统自动化在会话创建、每次提交和 worker 准备执行时重新读取实际 Agent。只有代码拥有的预置记录可以继承预置任务角色：`slug` 命中已登记的预置、`backend_id` 一致、是主智能体且 `created_by` 为空。预置由启动流程匿名登记，Agent API 创建的记录始终写入创建者，仓库没有其他写入 `agents` 的路径。grant 的 `policy.policy_id` 必须匹配 `automation:{role}`。

当前 Agent 配置必须满足 `ChatbotAgent` 主智能体和六项能力字段为空或缺省的无人值守约束。worker 为系统运行装配配置时把这些字段置为空，不继承交互式默认的工具、技能和子智能体。现有系统委托身份、精确 MCP 端点、共同凭据、只读工具上限和旧 JSON 输出保持不变。

worker 不向 Plane 再次回验 grant。grant 的有效期、撤销状态、工作区绑定和自动化定义的启用状态由 Plane 的 MCP 端点在每次工具调用时检查。

实现沿用现有 Agent API、Conversation、Run 和 grant 存储，不新增清单表或权限表。

## 替代方案

- 从普通目录同步所有 Agent 到 Plane：增加目录一致性开销，个人可见也无法证明获准用于后台任务。
- 清单直接授权 SYSTEM 运行：绕过 Plane 的业务范围与触发策略。
- 保留判定 slug 常量：不增加新权限，但下一种角色仍需修改执行器代码。

## 后果

- 系统运行的准入校验部分取代 [Plane 自动化判定使用既有科研只读 MCP](./2026-12-03-plane-system-judge-mcp.md)、[Plane 自动化 Agent preset 与只读能力边界](./2026-12-03-plane-automation-preset-and-readonly-boundary.md) 和 [Plane 系统判定使用专用提示词，不挂交互式脚手架](./2026-12-07-plane-system-judge-prompt.md) 中按 slug 限定判定预置、按目录触发发现期守卫、只靠 `config_digest` 发现漂移的表述。
- Synlora 可以向 Plane 发布对话入口和预置任务角色，目录发现不需要镜像 Agent 表。
- 自建清单暂时不能启动后台任务，定时能力必须等 Plane 侧绑定、快照和回验链路实现后开放。
- 同名自建记录、跨工作区 grant、缺少角色、旧存量 schedule 和入队后配置漂移都会被拒绝；系统图仍只装配当前授权的只读 Plane 工具。
- 预置 `slug` 由代码保留，包括没有清单的预置。预置行缺失时，自建智能体也改用其他 `slug`，启动登记不会沿用自建记录。
- worker 校验失败时 run 以 `failed` 收尾，`error_type` 为 `manifest_persist_failed`，执行未开始且不重试。
- 两个仓库各自校验清单和授权，跨端契约与负向回归测试需要随协议演进维护。

## 验证

- 隔离 PostgreSQL 的 Agent API、清单解析、预置发现、清单发布、兼容会话和运行清单回归：226 passed，含省略能力字段时 worker 上下文与运行清单均为空的用例，以及无清单预置的 slug 保留用例。
- Synlora 全量非慢速单测：3104 passed；工程契约校验与 64 项校验器测试通过。
- 负向证据：角色不匹配、同名自建记录、提交前配置漂移和入队后配置漂移的用例在补上校验前分别返回 201、201、201、202 或不抛错；省略能力字段的用例在校验前展开出 5 个内置工具；`deep-research`、`general-purpose` 和 `default-chatbot` 的 slug 保留用例在校验前都建出了同名记录。关闭预置来源、子智能体隐藏、漂移隐藏和保存拒绝四个守卫时，对应的 9 个用例失败。
- 隔离 Compose 的清单、兼容会话和事件集成：30 passed。
- 真实 Synlora API、PostgreSQL、worker 和确定性 replay 的科研自动化回放：3 passed；Plane 与模型为替身。回放保留原科研预警 JSON，并验证实际工具集只有授权只读工具。
- 文档 VitePress 构建：通过；构建仅报告既有 bundle size warning。
- 2026-12-19 测试环境联调：真实 Plane（11.86.0，仍按固定 slug 调用）加真实模型，升级前后各跑一轮观察模式的动作匹配判定，均为 `completed`，输入相同、输出结构一致；普通成员读到的目录里 `plane-alert-judge` 发布 `research_alert.action_match` 角色，其余主智能体为默认的 `chat`。记录在 Plane 仓库 `docs/evidence/research-automation/agent-manifest-p1-joint-validation-2026-12-19.md`。
- 2026-12-19 补齐：系统委托身份读取 `GET /api/agent` 已放行（只放行目录读取，其余 Agent 接口仍 403），判定预置改为输出标准信封，自建 `schedule` 对平台管理员开放。见[为 Plane 开放任务信封、目录读取与自建定时清单](./2026-12-19-plane-agent-task-and-custom-schedule.md)。
- 2026-12-19 测试环境验收（P2 的来源字段）：真实 Plane 11.94.0 加 Synlora `af9dca93`，Plane 的目录接口读到的 5 个对话入口都带 `origin`（4 个 `preset`、1 个 `custom`），Dock 里显示为「默认 / 预置 / 自建」；只声明 `schedule` 的 `plane-alert-judge` 不在对话目录里。记录在 Plane 仓库 `docs/verification/agent-dock-mention-p2-20261219/README.md`。
- 未验证：生产环境的升级检查。Plane 侧的定时绑定仍未实现。P2 的 Agent Dock 已在 Plane `develop` 实现（11.94.0），实例验收发现的 3 处界面缺陷当天在 Plane 11.95.1 修复并复核通过；三处都是 Plane 前端的问题，Synlora 侧没有变化。
