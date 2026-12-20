# 为 Plane 开放任务信封、目录读取与自建定时清单

状态：implemented
类型：feature
Owner：backend/package/yuxi/repositories/agent_repository.py

## 问题

[发布 Plane 可发现的智能体清单](./2026-12-18-plane-agent-manifest.md) 之后还有三处缺口。Plane 按清单角色匹配内置自动化的候选前，要用系统委托身份读目录，而认证中间件对普通接口一律拒绝这个身份（403）。判定预置的人设只说"按调用方给定的 JSON 输出"，Plane 与 Synlora 之间没有一份双方都校验的任务与结果信封，每换一种输出格式两端都要同时改。自建智能体声明 `schedule` 时在保存边界被一律拒绝，目录也不发布，Plane 的 Dock 定时没有可绑定的对象。

## 决策

### 目录读取对系统委托身份放行，其余接口不变

`GET /api/agent` 改用独立的 `get_required_directory_user` 依赖：普通用户与 Plane 系统委托身份都可读，可见性仍由目录接口的共享范围过滤决定。其余 `/api/agent/*`（读单个、读默认、创建、修改）继续用 `get_required_user`，系统委托身份仍是 403。放行只覆盖"列目录"这一个只读操作。

### 判定预置输出标准信封

`plane-alert-judge` 的人设升到 v4：消息是 `plane-agent-task.v1` 任务信封，输出是 `plane-agent-result.v1` 结果信封，结果种类为 `findings`；判定为不匹配时恰好一条，匹配时空数组。人设写明结果信封的顶层字段恰好是 `schema`、`task`、`run_id`、`summary`、`findings` 五个，`confidence`、`evidence_refs`、`category` 只出现在 finding 里。这一条是测试环境实例验收补上的：v3 只说"返回结果信封"而没列顶层字段，真实模型把旧 JSON 的 `confidence`、`evidence_refs` 和任务 `scope` 的 `target_type`、`target_id` 一并写到顶层，被 Plane 按未知字段拒绝、记为降级；本地 e2e 回放剧本在提示里直接给了字段清单，所以没有暴露。旧人设登记在 `superseded_system_prompts`，已落库的预置在下次启动时升级；管理员改过的人设不覆盖。e2e 回放剧本和断言同步改成信封形状。信封的字段表、Schema 与两端共用的示例由 Plane 仓库的契约拥有，实例对照记录见 Plane 仓库的 `docs/evidence/research-automation/agent-task-p3-joint-validation-2026-12-19.md`。

### 自建 `schedule` 只对平台管理员开放

自建清单声明 `schedule` 时，保存者必须是 `superadmin`，并且当前配置满足无人值守约束；声明内置自动化角色（`research_alert.*`、`reagent.*`、`research.topic_patrol`）仍一律拒绝。批准标记 `schedule.approved` 随记录持久化（`Field(exclude=True)`，不进目录）；存量声明没有这个标记，目录按对话入口发布并告警一次。目录对自建定时清单还要求当前配置仍满足无人值守约束，不满足时隐藏定时入口。

### 提交和执行前复查无人值守约束

新增 `validate_unattended_agent`：看智能体的**原始声明**而不是对外目录，声明了 `schedule`（自建须已批准）就要求当前配置满足无人值守约束。`submit_agent_request` 在拿到智能体后调用它，失败返回 403；`prepare_run_execution` 对非系统运行也调用它，失败时 run 以 `manifest_persist_failed` 收尾。不能用对外目录做这个判断：目录会把不合规的定时入口藏起来，藏起来不等于可以运行。

### 课题巡检作为第二个代码拥有的预置

ADR 0004 的 P5 试点把课题巡检做成预置 `plane-topic-patrol`，而不是继续用测试时建的自建智能体：预置的清单与人设由代码拥有，不需要平台管理员批准 `schedule.approved`，人设可以随版本升级（沿用 `superseded_system_prompts`）。它同时发布 `chat` 与 `schedule` 两个入口——Plane 的 Dock 只在当前对话智能体旁给出定时入口，只发布 `schedule` 的智能体在 Dock 里选不到，也就设不了定时（Plane 侧另行修复）。角色 `research.topic_patrol` 加入内置前缀，自建智能体不能占用。

P4 在测试机实例验收时的观察项是工作区级巡检的范围太大：15 条链的工作区逐条读阶段清单与事件，一次运行 17 分钟、156 条消息。人设因此把范围收窄到「回看窗口内有事件的链」、限制每条链读取的阶段数，并把回看天数与阶段上限放进 `params_schema` 交给管理员核对。不新增工具档位，仍只用 `research.read`。

试点首轮（2026-12-20）暴露了范围问题的真正根源，也暴露了一个能力边界：

- 只靠人设收窄范围不够。模型仍从 `plane_list_containers` 枚举工作区（75 条链），事件分页过大被转存成文件后，它改用本地 `execute` 工具跑 Python 解析这些文件，15 分钟才出结果。所以范围改由 Plane 在任务信封的 `context.changed_chains` 里直接给出（按创建者可见性算的回看窗口内有事件的链），人设只按列表读。
- **无人值守约束没有拦住本地工具（已修）。** `validate_headless_agent` 只要求 `tools`、`skills`、`preload_skills`、`subagents`、`mcps`、`knowledges` 为空，但 `ChatbotAgent` 的基础工具集里 `execute`、文件读写、`present_artifacts` 等是始终注册的，不在这几个字段里。也就是说一个声明了 `schedule` 的智能体在定时运行中能用沙盒命令。试点的七轮运行每一轮都调用了它（首轮 15 次用于解析转存的工具结果，之后每轮 1–4 次），没有越界，但人设里写「只用 `plane_` 开头的只读工具」也拦不住，这不是约束的本意。修法见下一节「定时运行只装配 Plane 注入的只读工具」。

### 定时运行只装配 Plane 注入的只读工具

Dock 定时计划的一次运行在 Synlora 侧由会话入口标识：`POST /api/v1/sessions` 新增 `surface` 字段（`chat` 对话、`schedule` 定时，缺省 `chat`），`create_session` 把它写进会话 metadata，`submit_run` 把它随运行写进 `origin_metadata.plane.surface`。只信 Plane 的声明不够：`surface=schedule` 时在创建会话、提交运行、worker 执行前三处核对智能体当前仍发布 `schedule` 入口，否则拒绝（403 / 执行前抛错）——没有 `schedule` 入口的智能体收到定时会话会以 Dock 对话的装配运行，带上本地工具。

装配走 `ChatbotAgent.get_graph` 的第三条路径，与系统判定图同一条边界：`resolve_configured_runtime_tools(context, unattended=True)` 只装配 Plane 统一 MCP 的只读工具，不注册配置的内置工具、`present_artifacts`、用户 MCP 和 Skill 依赖的本地工具；中间件只留 `PatchToolCallsMiddleware`、`NetworkRetryMiddleware`、`TokenUsageMiddleware`，文件、记忆、待办、子智能体、`ask_user_question` 一概不进。提示词同样不带通用交互人设与文件系统约束，`render_plane_runtime_prompt` 新增 `delivery_rules=False` 不渲染交付与写规则段落。

`validate_unattended_agent` 保留原语义不动：它约束的是智能体自己声明的字段，`unattended` 开关补的是基础工具集这一道。旧版 Plane 不传 `surface`，会话按 `chat` 处理，行为与之前一致；Plane 升级后定时会话才进入隔离装配。

## 替代方案

- 给系统委托身份放行整个 `/api/agent`：它会因此获得创建、修改和读单个智能体的能力，超出"匹配角色"所需的只读范围。
- 把信封的校验放在 Plane 一端：两端各自校验是契约的既定分工，只在一端校验会让另一端在协议漂移时静默接受。
- 自建 `schedule` 对所有管理者开放：定时任务无人值守、以创建者身份运行，出错的影响面比对话大；收窄到平台管理员与"存量声明不发布"的既定边界一致。
- 执行前复查用对外目录：会被目录的隐藏逻辑绕过，不合规的智能体照样能跑。

## 后果

- Plane 可以用系统委托身份读目录并按角色匹配候选；匹配不到时回落到出厂 slug，旧版 Synlora 不停摆。
- 判定输出切到标准信封后，Plane 先兼容旧 JSON 再切 Synlora，不需要两端同步停机。
- 自建智能体可以发布定时入口，但只有平台管理员能批准；目录、提交、执行三处都复查无人值守约束。
- `approved` 是内部标记，改配时如果用目录形状覆盖 `config_json.manifest` 会丢掉它，之后这个清单按未批准处理。管理员的正常修改走 `update()`，不会覆盖清单。
- Dock 定时运行里本地工具为零：会话入口 `surface=schedule` 由 Plane 声明、Synlora 在三处核对后进入隔离装配。代价是 Dock 里和同一个课题巡检智能体对话时仍有本地工具（入口是 `chat`），两种入口的装配不同；这是按入口区分而不是按智能体区分的有意选择。

## 验证

- 接口层集成（隔离 PostgreSQL）：`test_plane_agent_manifest_api.py` 29 条，含系统委托身份读目录正例与四个 403 负例、superadmin 发布自建定时正例、带交互工具时保存拒绝、占用内置角色拒绝、存量未批准不发布、改配后目录隐藏、提交前 403 且不写 run、执行前 `prepare_run_execution` 抛错、`surface=schedule` 会话只绑定发布 schedule 入口的智能体（没有入口 403、非法值 422）且标识随运行到 worker。改动前"系统委托身份读目录"那条正是 403「科研系统委托仅限判定会话」。
- 兼容会话与 Plane 预置：`test_plane_compat_sessions_api.py` 3 条（需给容器挂可写的 `user-data`）。
- 单测全集 `test/unit -m "not slow"`：3056 passed，58 skipped（含新增的 `unattended` 装配、定时图隔离装配、`surface` 落 metadata 与提交前复查）；余下 1 条 `test_sandbox_backends::test_context_backend_construction_does_not_sync_skill_projection` 在未改动的基线上同样失败，属容器环境问题。
- 工程契约校验 `scripts/verify_engineering_contracts.py`：通过。
- e2e 回放（`test_plane_automation_e2e.py`）本次未跑：它需要完整的 Compose 栈和 replay 服务，剧本与断言已改成信封形状，待在测试环境验证。
- 测试环境实例对照（Plane 仓库记录）：v3 人设首轮降级，v4 人设复核通过，结果与改造前一致；同时核对系统委托身份读目录为 200、其余 `/api/agent/*` 对该身份仍为 403。
