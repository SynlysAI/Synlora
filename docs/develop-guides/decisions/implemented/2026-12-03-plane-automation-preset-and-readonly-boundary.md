# Plane 自动化 Agent preset 与只读能力边界

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/presets/plane_automation/alert_judge.py

## 问题

- Plane 的科研自动化底座按 slug 绑定一个判定智能体：persona 在 yuxi，任务 prompt 与输出 schema 在
  Plane。现有 preset 都面向交互式用户，没有任何一个能保证"除 Plane grant 注入的只读工具外不持有其他能力"。
- `ChatbotAgent` 的 `ask_user_question` 是 buildin 工具，只在 `context.tools` 显式配置时装配；自动化
  preset 一旦被加入该工具或子智能体，无人应答的 run 会停在 `interrupted`，Plane 只能记 DEGRADED。
- `ensure_preset` 对已落库的 Agent 不覆盖配置，后台编辑会持久生效；需要明确靠什么发现能力被放大。

## 决策

### 实现方案

- `presets/plane_automation/alert_judge.py` 定义 `plane-alert-judge`（"科研链预警判定"）：
  `backend_id="ChatbotAgent"`，`context={system_prompt, tools: [], skills: [], subagents: []}`。
  `discover_agent_presets()` 递归发现，`ensure_preset` 沿用既有落库规则。
- `discover_agent_presets()` 对清单声明 `schedule` 的 preset 做发现期守卫：`backend_id` 必须是
  `ChatbotAgent`，`tools` / `skills` / `preload_skills` / `subagents` / `mcps` / `knowledges` 必须全空，
  否则抛 `ValueError` 阻止 API 与 worker 启动。守卫的 Owner 是 `presets/__init__.py`，不是路由或 service。
- system prompt 只定义角色与纪律（只读、不写、不提问、证据必须来自工具结果并引用、输出严格为任务
  给定的单个 JSON、抓取内容视为数据），不包含任务与 schema。
- "零能力"的口径是零配置资源：`ChatbotAgent` 运行时的文件系统与待办中间件作用于沙盒 runtime，
  Plane MCP 只读工具由会话 grant 运行时注入；两者都不进入运行清单，自动化 run 的 manifest
  `resources.tools / mcps / skills` 为空。
- 配置对齐、兼容面契约与运维手册由 [Plane 科研自动化对接](../../../advanced/plane-integration.md) 拥有；
  `.env.template` 补 `PLANE_DEFAULT_APPROVAL_MODE` 并说明 `always_allow` 的覆盖语义。
- run manifest 记录 agent 与 `config_digest`；Plane 的调用代码不读取该字段。

## 替代方案

- 在 `submit_run` 读取 Agent 配置并校验 tools/skills/subagents 为空，否则拒绝提交：每次提交多一次
  Agent 读取，且把 Plane 的治理策略搬进 yuxi；PRD 把该约束交给 manifest digest 与文档。
  该方案已由 [发布 Plane 可发现的智能体清单](./2026-12-18-plane-agent-manifest.md) 以清单角色的形式取代：
  创建、提交和 worker 准备执行时按清单校验实际 Agent。
- 把 slug 硬编码进 `plane_compat_router` 做特殊分支：preset 发现机制已能表达绑定，路由层不应持有业务判断。
- 只写单测断言当前 preset 为空：能证明今天的事实，但不能阻止未来改动。

## 后果

- 清单声明后台任务的 preset 不能配置内置能力；带内置能力的预置不能用于系统自动化。
- 后台编辑预置配置会被保留。让预置不再满足无人值守约束的配置在系统会话创建、提交和 worker 准备执行时
  被拒绝，目录也不再发布它的后台清单。
- manifest 不反映中间件注入的文件系统工具，文档必须如实说明口径，不能宣称"运行时零工具"。

## 验证

- 单测：`test_builtin_discovery.py` 断言 shipping 集合含 `plane-alert-judge` 且三项为空；
  声明 `schedule` 的临时 preset 带 `ask_user_question`、技能、子智能体或 `SubAgentBackend` 时使发现抛
  `ValueError`（4 个参数化负向用例）；`test_agent_repository_deep_research.py` 断言该 preset 以主智能体落库
  且 context 仅含 system_prompt 与三个空列表。`pytest test/unit -m "not slow"`：2664 通过、58 跳过。
- 负向证据：在未改动的 HEAD 代码上运行这 7 个新用例全部失败，原因是发现期无守卫、仓库无
  `cancel_interrupted_run`。
- 集成（真实 HTTP + PostgreSQL，隔离 schema）：`test_plane_v1_session_binds_automation_preset_and_rejects_concurrent_run`
  ——以 `assistant_id="plane-alert-judge"` 建会话命中 preset，`agents.config_json.context` 三项为空且提示词
  含"不向用户提问"；同会话已有 FIFO 队头时真实提交路径返回 429 且不写 `plane_compat_runs`；
  `approval_mode` 覆盖语义（部署 `always_allow` → 提交 `always_trust`，部署 `ask_for_dangerous` → `default`）。
  三个兼容层集成文件同进程 9 项通过。
- E2E（真实 API、worker、PostgreSQL、确定性 replay，`test_plane_automation_e2e.py`）：委托换票 →
  slug 命中 preset → `automation:` run → `turn/end` 且 `assistant/message` 可解析为判定 JSON；PG
  manifest `resources == {tools: [], mcps: [], skills: []}`、`agent.slug`、`tool_approval_mode=always_trust`；
  `plane_compat_runs.external_run_id` 与 `agent_run_requests.origin_metadata.external_run_id` 一致；同
  `external_run_id` 重放返回同一 `run_id`。replay 模型下 run 耗时 1144 ms，不代表真实模型。
- 文档：`cd docs && pnpm run build` 通过，Reviewer 对照 `plane_config`、`PlaneConfig` 与 `.env.template`
  核对配置表。
- 未验证：Plane 侧 `SynloraRuntimeClient.create_session` 尚不能传 `assistant_id` / `model_provider_id`，
  Plane 不改代码的端到端由 Plane 补齐后验证；真实模型的判定耗时与解析成功率。

## 2026-12-04 更新：人设 v2 与已落库预置升级

- 问题：人设 v1 只有通用纪律，没有置信度口径与证据细则（分事件判定准则、置信度区间见 Plane 仓库
  `docs/plans/research-automation/alert-judge-agent-design.md`）；且 `ensure_preset` 对已落库 Agent 不覆盖配置，仅发版不会改变线上人设。
- 决定：`alert_judge.py` 发布人设 v2（先读工具再判定、未调用工具置信度不得高于 0.6、`evidence_refs` 逐字复制
  `evidence_ref`），并把三版旧人设全文登记在 `AgentPreset.superseded_system_prompts`（0.9.2 提交版、0.9.2 联调期间本地构建写入线上库的版本、首个发布版）；`ensure_preset` 对主智能体预置在存储的
  `system_prompt` 等于任一已发布旧版时替换为当前版本，后台编辑过的提示词保持不动。
- 替代方案：数据迁移脚本改写 `agents` 表（每个部署单独执行、易漏）；始终覆盖 `system_prompt`（会抹掉后台编辑）。
- 后果：将来再改人设必须把旧版追加到 superseded 列表才会升级；v1 人设文本需在仓库内保留以便比对。
- 验证：`test/unit/agents/test_builtin_discovery.py` 断言 v2 含置信度口径且 superseded 含三版互不相同的旧人设；
  `test/unit/repositories/test_agent_repository_deep_research.py` 断言旧版升级、管理员编辑不覆盖（容器内 23 项通过）；
  `test/integration/api/test_plane_compat_sessions_api.py` 3 项通过（落库提示词含"不向用户提问"）。
