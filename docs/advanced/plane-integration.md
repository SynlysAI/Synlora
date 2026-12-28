# 接入 Plane 科研自动化

Synlora 通过 `/api/v1` 兼容面向 Plane（OpenEVA）提供两类智能体流量：Agent Dock 的交互式会话，以及科研自动化底座按条件触发的后台 run。本页拥有部署配置对齐、兼容面契约、自动化判定智能体与运维排障；调度、案件、授权与审计属于 Plane，Synlora 只负责模型、循环、工具执行与运行记录。

前置知识：[Agent 运行时上下文](../mechanisms/agent-runtime.md)、[Agent 并发容量](./agent-concurrency-capacity.md)。

## 1. 配置对齐

两侧在同一部署中成对配置；Synlora 侧变量在 `.env` 或生产 env file 中设置，Plane 侧变量在 Plane 的环境配置中设置。

| Synlora 变量 | Plane 变量 | 推荐值 | 读取者与生效时机 |
| --- | --- | --- | --- |
| `PLANE_BASE_URL` | `SYNLORA_BASE_URL` 所在部署 | `https://plane.example.com` | 联邦登录代理与科研上下文回验的基址，必须包含 Plane 的路由前缀（如 `/api`）；API 进程启动时读取 |
| `PLANE_SERVICE_TOKEN` | `SYNLORA_SERVICE_TOKEN` | 两端同值的随机长串 | 委托换票（`POST /api/v1/research/delegated-token`）的 Bearer 凭证；未配置返回 403 |
| `PLANE_ALLOWED_ISSUERS` | `RESEARCH_CONTEXT_ISSUER_BASE_URL` | 显式包含 Plane 签发方 | 科研上下文签发方白名单，逗号分隔；为空时只允许 `PLANE_BASE_URL` |
| `PLANE_AGENT_SLUG` | — | 空 | Plane 创建会话未带 `assistant_id` 时绑定的智能体，为空回落 `default-chatbot`；自动化会话显式传 `plane-alert-judge` |
| `PLANE_DEFAULT_APPROVAL_MODE` | — | 未设置时默认 `always_allow`；生产建议 `ask_for_dangerous` | 会话未带审批模式时的默认值。取 `always_allow` 时是覆盖语义：所有 Plane 会话提交 run 一律 `always_trust`，包括会话显式要求的 `ask_for_dangerous`；接入 Plane 的部署必须显式设为 `ask_for_dangerous`，自动化会话显式传 `always_allow` |
| `PLANE_REQUEST_TIMEOUT_SECONDS` | `SYNLORA_TIMEOUT_SECONDS` | `3.0` / 不低于 `10` | 前者是 Synlora 回调 Plane 校验上下文的单次超时；后者是 Plane 等待 Synlora 响应的上限，必须大于前者并给 run 提交留余量 |
| `SYNLORA_DEPLOYMENT_ID` | — | 固定值 | 身份绑定范围；接入 Plane 的部署必须显式固定，按进程漂移会导致绑定失配 |

会话体的 `model_provider_id` 必须是 Synlora 完整模型规格 `provider_id:model_id`（例如 `openai:gpt-4o`），Plane 策略中的该字段为空时使用智能体自身配置的模型。

## 2. 兼容面契约

路由在 `server/routers/plane_compat_router.py`，用例在 `yuxi/services/plane_session_compat_service.py`；请求体不做 Plane 业务扩展。

| 端点 | 语义 | 关键约束 |
| --- | --- | --- |
| `POST /api/v1/research/delegated-token` | 服务凭证换 24 小时委托令牌 | `Authorization: Bearer <PLANE_SERVICE_TOKEN>`；`plane_user_id` 对应 Synlora 中 `plane:<id>` 委托用户，无绑定时即时建号 |
| `POST /api/v1/sessions` | 创建会话（201） | `assistant_id` 命中智能体 slug；带 `research_context` 时需 `X-Research-Context-Token` 回验，带 `plane_mcp` 时需 `X-Plane-MCP-Token`，工具必须在上下文 `allowed_tools` 内 |
| `POST /api/v1/sessions/{id}/runs` | 提交后台 run（202） | `external_run_id` 幂等：同一键重放返回同一 `run_id`；同会话已有待处理请求时返回 429，不排队 |
| `GET /api/v1/sessions/{id}/events?after_seq=` | 增量 durable 事件 | 会话级单调 `seq`；读取时先补投影 |
| `GET /api/v1/sessions/{id}/events/stream` | SSE 实时事件 | 先回放 `after_seq` 之后的持久事件，再转发实时增量 |
| `POST /api/v1/runs/{id}/answer` | 审批或提问应答 | 沿该 `run_id` 的恢复链应答，对外 `run_id` 不变 |
| `POST /api/v1/runs/{id}/cancel` | 取消 | 只操作该 `run_id` 的恢复链；等待回答或审批的 run 直接收敛为 `cancelled` |
| `GET /api/health` | 兼容面 liveness | 返回 `deployment_id` 与版本；Plane 可用性判断 |
| `GET /api/system/ready` | 进程就绪 | PostgreSQL、Redis 可用且存在完成启动的兼容 worker；运维探针 |

内部状态到 v1 事件的映射：`pending / running / cancel_requested` 继续对账；`interrupted` 投影 `ask/user`（审批或提问），Plane 取消后收到 `turn/aborted{reason: cancelled}`；`completed` 先投影 `assistant/message` 再 `turn/end`；`failed` 投影 `error` 与 `turn/aborted{reason: failed}`。run 列表中的 `cancelled` 显示为 `aborted`。

自动化会话约定：每次 run 新建会话，标题形如 `[自动化] {定义} · {目标}`；`approval_mode="always_allow"`；`external_run_id="automation:{run_uuid}"`。Synlora 回验 `research_context`，用其中的 `policy.policy_id = automation:{定义}` 匹配预置清单的任务角色。

系统判定的系统提示只含当前日期、预置人设与签名上下文中的目标 / 允许工具，不带交互式人设、文件系统约束与交付 / 写规则；任务说明与输出 JSON 契约由 Plane 随消息下发。预置人设是角色与只读纪律的唯一来源，Plane 不在其任务提示词里重复。

系统判定会话只接受角色匹配、当前仍满足只读约束的预置智能体，以及按工作区隔离的系统委托用户。换票请求设置 `system_automation=true`。MCP `url` 指向同一工作区的 `agent-access/mcp/` 只读端点，`connection_id` 对应 `context_id`，两个请求头携带同一短期 grant。每次只加载目标所需的工具，缺少工具或凭证时失败；交互式会话仍使用统一 MCP 连接。

worker 准备执行时复查智能体，不向 Plane 再次回验 grant；grant 的有效期、撤销状态、工作区和自动化定义的启用状态由 Plane 的 MCP 端点在每次工具调用时检查。系统运行把省略的能力字段按空数组装配，不继承交互式默认的工具、技能和子智能体。

## 3. 自动化判定智能体与来源标记

`plane-alert-judge`（名称"科研链预警判定"）是 `ChatbotAgent` 类型的预置智能体，由启动时的预置角色发现机制（`yuxi.agents.presets.discover_agent_presets`）落库：`tools`、`skills`、`subagents` 全为空，系统提示词只定义角色与纪律（只读、不写、不提问、证据必须来自工具结果、输出严格为任务给定的单个 JSON）。任务说明与输出 schema 由 Plane 在每条消息中给出。

- 通知与升级：`plane-alert-judge`、`plane-topic-patrol` 与 `plane-experiment-watch` 都声明 `notification_defaults`（导师/主 PI 收件、24 小时升级主 PI、站内通知、每日 5 条、冷却 24 小时）。实例可用 `PATCH /api/bots/{instance_id}` 覆盖 `notification`；`PUT /bind` 请求带合并后的配置，供 Plane 解析收件人、升级与限额。v1 只投递站内通知，`email` 与 `webhook` 字段保留。
- 实验进展：`plane-experiment-watch` 使用新工具档 `research.experiment_read`，定时巡检运行超时、结果缺失、数据未关联、失败原因缺失与预约未建记录；人设只依据 `plane_list_experiment_records` 返回的字段判定。
- 行政项目巡检：`plane-gfz-patrol` 使用工具档 `administrative.read`，默认按 `project_query=GFZ` 巡检行政项目的任务逾期、停滞和无人负责风险。档位只装配 `plane_list_workspaces`、`plane_list_containers`、`plane_list_tasks`、`plane_get_context`、`plane_read_resource` 与 `plane_list_files`，不包含项目或任务写工具；用户可在自动化参数中调整项目筛选、回看天数、逾期宽限和读取上限。
- 目录：`GET /api/agent` 按既有可见性返回清单。预置判定智能体声明 `research_alert.action_match`，自建智能体目前只开放对话声明。清单不授予系统执行权限。每个条目带 `origin`：启动登记且未被改配的预置是 `preset`，其余记录是 `custom`。
- 配置校验：声明后台任务的预置必须是 `ChatbotAgent` 主智能体。`tools`、`skills`、`preload_skills`、`subagents`、`mcps`、`knowledges` 只允许省略或为空数组。Synlora 在预置登记、保存配置、创建系统会话、提交和 worker 准备执行时检查。旧库中不合格的记录不发布后台清单，也不接受系统任务。
- 预置不配置工具、MCP 和技能；这些运行清单字段保持为空，不代表运行时工具集。系统委托判定只装配会话 grant 授权的 Plane 读取工具，不加载文件系统或待办中间件。普通委托会话仍按通用聊天图装配。
- 人设随版本升级：预置登记的旧版系统提示词（`AgentPreset.superseded_system_prompts`）在下次启动时被替换为当前版本；后台改过的提示词保持不动。
- Synlora 把本次实际配置的摘要（`config_digest`）写入 run manifest，供运维核对能力变化；Plane 的调用代码不读取该字段。

来源判据只有一条：`plane_compat_runs.external_run_id` 以 `automation:` 开头。超级管理员的会话审计（Dashboard → 会话统计）为每个会话投影 `origin`（`automation` 优先于 `plane`，其余为 `synlora`）并支持按来源筛选；v1 的会话与 run 响应形状不随来源变化。

取消语义：`interrupted` 属于终态集合且已失去 worker lease，没有 owner 处理取消请求。v1 `cancel` 在 owning transaction 内把它直接转换为 `cancelled` 并补发 `end` 信标，不创建恢复 run；与回答竞争时未转换则返回 `{"ok": false}`。详见[决策记录](../develop-guides/decisions/implemented/2026-12-03-plane-interrupted-run-cancel-semantics.md)。

## 4. 运维手册

### 4.1 就绪判断

`/api/system/ready` 返回 200 表示进程可以接流量：PostgreSQL、Redis 可用且 worker 心跳新鲜。`/api/health` 只表示 API 进程存活，不证明 worker 能执行 run。部署或重启后先等 `ready` 为 200，再让 Plane 把该部署标记为可用。

### 4.2 凭证与签发方变更

1. 在 Plane 与 Synlora 同时更新 `PLANE_SERVICE_TOKEN` / `SYNLORA_SERVICE_TOKEN`，重启 API；换票返回 403，但换票前已签发的委托令牌无法主动吊销，最长 24 小时内仍可用。需要立即失效时轮换 `JWT_SECRET_KEY`（会使全部用户的登录态一并失效）。
2. Plane 签发方地址变化时，把新地址加入 `PLANE_ALLOWED_ISSUERS` 后再切换 `PLANE_BASE_URL`；白名单外的签发方在创建会话与提交 run 时返回 403。
3. `PLANE_DEFAULT_APPROVAL_MODE` 保持 `ask_for_dangerous`。改为 `always_allow` 会让全部 Plane 会话跳过工具审批。

### 4.3 worker 槽与超时

worker 执行槽由 `ARQ_MAX_JOBS` 控制（Compose 默认 140，API 容器环境未设置时 worker 使用该默认值），单个 run 的最长执行时间由 `YUXI_JOB_TIMEOUT_SECONDS` 控制（默认 3600 秒）。判定类 run 由模型时延主导，通常远低于该上限；缩短超时前先确认模型供应商的最长响应时间，池预算核算见[Agent 并发容量](./agent-concurrency-capacity.md)。

### 4.4 常见 4xx

| 状态码 | 场景 | 处置 |
| --- | --- | --- |
| 401 | 缺少 `X-Research-Context-Token` / `X-Plane-MCP-Token`，或委托令牌过期 | Plane 重新换票并在请求头带上令牌；令牌不落库 |
| 403 | 服务凭证错误、签发方不在白名单、MCP 工具超出 `allowed_tools`、元数据工作区与上下文不一致 | 核对 1 节配置与 Plane 签发的上下文策略 |
| 404 | 会话或 run 不属于当前委托用户 | 自动化每次 run 新建会话，不要复用其他用户的会话 |
| 409 | 历史会话只读、run 没有等待回答的问题 | 新建会话；取消不需要 run 处于中断状态 |
| 422 | 审批模式非法、回答为空或超长、上下文结构不合法 | 修正请求体 |
| 429 | 同一会话已有待处理请求 | 自动化每次 run 新建会话即可避免；不要在同一会话并发提交 |
| 502 / 503 | Plane 回验服务不可达、集成未配置 | 检查 `PLANE_BASE_URL` 连通性与 Plane 可用性 |

### 4.5 告警与指标

API 进程的日志是告警数据源，字段固定，便于按来源筛选：

- `plane.run.submitted` / `plane.run.finished`：`run_id`、`external_run_id`、`origin`（`automation` 或 `plane`）、`agent`、`model`、`status`、`duration_ms`。`finished` 在 `interrupted` 与最终终态各记录一次。
- `plane.automation.metrics`：每 60 秒输出自动化 run 的当前 `pending / running / cancel_requested` 与近 24 小时 `completed / failed / cancelled / interrupted` 计数。

建议的日志告警规则：`/api/system/ready` 连续 2 分钟非 200；`interrupted_24h` 大于 0（自动化 run 不应等待人工）；近 1 小时 `failed / (completed + failed)` 超过 20%；worker 心跳丢失期间 `pending` 持续增长。Langfuse 按 run 的 `langfuse_trace_id` 下钻模型调用，配置见 [Langfuse 集成](./langfuse-integration.md)。

### 4.6 容量估算

判定类 run 的并发槽近似 `工作区数 × 每工作区每日 run 数 × 平均耗时（秒） ÷ 86400`，再加两到三成余量。例如 10 个工作区、每工作区每日 200 次、平均 30 秒，约为 0.7 个并发槽，远低于默认 140，瓶颈在模型供应商配额而不是 worker 槽。Plane 侧的去抖与每链每日上限按同一耗时估算；真实模型的平均耗时以 `plane.run.finished` 的 `duration_ms` 为准，测试环境的确定性 replay 耗时不代表生产。

### 4.7 worker 停机恢复演练

1. `docker compose stop worker`：`/api/system/ready` 在心跳过期后返回非 200，`plane.automation.metrics` 的 `pending` 随新提交增长，Plane 侧规则预警不受影响。
2. `docker compose start worker`：worker 重新续租心跳，`ready` 恢复 200，排队的 run 按提交顺序执行并投影终态；期间没有 run 需要人工修复。超过 `YUXI_JOB_TIMEOUT_SECONDS` 仍未收敛的 run 由 lease 对账标记失败，Plane 按 `FAILED` 处理。

## 5. 源码定位与验证

- 兼容面路由与请求模型：`backend/server/routers/plane_compat_router.py`；用例、事件投影与取消：`backend/package/yuxi/services/plane_session_compat_service.py`；上下文回验与 MCP 工具装配：`plane_context_service.py`、`plane_mcp_client.py`。
- 预置智能体：`backend/package/yuxi/agents/presets/plane_automation/alert_judge.py`；发现期守卫在 `presets/__init__.py`。
- 来源筛拣：`backend/package/yuxi/repositories/dashboard_repository.py` 与 `server/routers/dashboard_router.py`。
- 验证：契约回归在 `backend/test/integration/api/test_plane_compat_*`，端到端在 `backend/test/e2e/test_plane_automation_e2e.py`（需要 `PLANE_SERVICE_TOKEN` 与确定性 replay）。
