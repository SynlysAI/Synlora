# 常驻 Bot

常驻 Bot 把可启用的智能体实例、事项、自动化、记忆与运行放在 Synlora；Plane 保留工作区接入、谁能问、grant、业务事件投递和结果落地。两端契约见 Plane 仓库的 [Bot 声明与目录 v2](https://github.com/SynlysAI/plane/blob/main/docs/contracts/agent-integration/bot-manifest.v2.md) 与 [Bot 协议 v1](https://github.com/SynlysAI/plane/blob/main/docs/contracts/agent-integration/bot-protocol.v1.md)。

## 数据与事实 Owner

- `agents.config_json.bot` 是可发布声明；`bot_instances` 保存一次启用及可见性、配额和开关。
- `bot_items` 一本账，保存完成标准 `done_means` 与关闭说明 `close_note`；`bot_item_events` 是按全局 `seq` 追加的事件流；`bot_automations` 保存定时与事件自动化，`kind=MEMORY_UPKEEP` 的行只作为记忆维护计划，存量 `LOOK_AROUND` 行保持原路径。
- business v29 的 `bot_threads`、`bot_turns`、`bot_task_briefs`、`bot_run_links`、`bot_findings`、`bot_decisions` 与 `bot_activities` 保存持续协作事实；`bot_event_snapshots`、`bot_automation_events` 与 `bot_automation_checkpoints` 保存自动化事件快照、工作项、租约、重试和检查点。Thread 关联真实用户 Turn、多个 Run 与活动；Turn 拥有遵循 `bot-collaboration.v1` 的任务简报；Run 通过 `bot_run_links` 显式关联 Thread、可选 Turn、触发来源与业务任务。Run 状态只归 AgentRun，`bot_items.run_status` 只保留旧协议兼容投影；发现保存主体、证据与结果描述而不保存命令，活动只保存 Owner 引用，决定只保存等待上下文或提案引用。
- `bot_memories` 保存当前生效记忆与生效修订号，`bot_memory_revisions` 追加保存全部修订；记忆维护只写入待审修订，确认前不更新生效正文。正文只给 owner 与绑定同一工作区的 Plane 管理员读写。
- `bot_plan_imports` 保存 Plane 旧计划到实例、自动化的稳定映射，`bot_plan_import_requests` 保存导入与回滚请求的幂等结果。
- `bot_dispatch_samples` 只保存事项 ID、人工标签和稳定原因码；`bot_alert_states` 只保存告警状态、聚合值与阈值。
- Plane 的绑定、授权、投递与收件箱仍是 Plane 侧数据，Synlora 不复制完整报告正文或用本地状态替代授权。

## 主对话与轮次上下文

`GET /api/bots/{instance_id}/chat` 与 Plane 兼容面 `GET /api/v1/bots/{instance_id}/chat` 只读取当前用户在该实例下的 `DISPATCH` 事项，按创建时间正序返回；其他成员、自动化、事件、工具调用和隐藏运行内容不进入主对话。该兼容读取面继续投影既有事项账本。新 Thread 接口按当前用户隔离创建、列出和读取持续协作投影，业务决定、发现与活动从各自 Owner 重建。

人工派发仍为旧事项账本创建兼容事项，同时在默认主 Thread 或显式指定 Thread 追加真实用户 Turn 并创建独立 AgentRun。各 Run 继续使用自己的执行会话与 runtime scope，不共享 checkpoint；容量只统计未终结的 AgentRun，等待回答的 `interrupted` Run 已由 Run Owner 终结，不占实例并发额度，也不阻断同一 Thread 的下一条 Turn/Run。Thread 历史由 Turn 简报与该 Turn 关联 Run 的权威输出消息组装，不从相邻 Run 猜测结果；现有页面仍保持旧发送交互，M5 工作台再消费完整投影。

自动化的推送和补查都先收敛为 `(instance_id, dedup_key)` 唯一的不可变事件快照，再为每个命中的自动化建立独立工作项。Plane 的 `POST .../incremental/resolve/` 使用已登记订阅、签名键集游标和稳定摘要返回缺失事件；空页只推进检查点，不创建事项或 Run。每个事件只启动一个 Run，容量不足保留待处理工作；租约过期先按请求键恢复已有事项或 Run。页内检查点只沿连续成功前缀推进，失败、取消或部分成功保留未处理范围，重试不会越过。新自动化可保存 `TaskBrief` 与 `delivery` 预绑定，并通过自动化专用 Thread 把同一交付位置传入每次运行契约；旧自动化字段保持为空，不猜测历史目标或交付。声明 `capabilities.result_kind=findings` 的实例上的事件自动化就是增量发现：没有新增快照不创建运行或事项；无发现不写结果事件，本次发现全部与 24 小时内已有发现重复时关闭为 `superseded`，发现事实按幂等键合并。

## 跨 Bot 总览

`GET /api/bots/overview/items` 与 `GET /api/v1/bots/overview/items` 只读聚合当前用户此刻可问的 `ACTIVE` 实例事项：只接受 `NEEDS_YOU` / `IN_PROGRESS`，默认 20 条、最大 100 条，响应为 `{ items: bot-item.v1[], next_cursor }`，按 `updated_at DESC, item_id DESC` 稳定分页。个人与团队实例沿用 Synlora 作用域；工作区实例在服务层按工作区分批调用 Plane `authorize-ask`，最终以 Plane 返回的可问名单为准，`plane_unavailable` 原样失败而不返回空列表。`/bots` 实例列表同样合并工作区权限请求，避免逐实例调用；列表读取只投影 `IN_PROGRESS` 事项，稳定的历史状态不再重复查询。

总览只返回当前用户负责的事项：待决策按固化的运行发起人判断，进行中按当前 `AgentRun.uid` 判断；普通实例计数中的 `needs_you` 同样只统计当前用户，Plane 工作区管理员的管理汇总仍显示其管理范围内的全部实例计数。团队成员看到其他用户发起的事项时，只保留状态和期限，不返回问题或审批参数。总览不返回记忆正文、已关闭历史、建议、计划或已删除数据。`/bots` 未选择实例时渲染同构总览；事项行通过 `?panel=items&item={item_id}` 进入所属实例，由事项面板补齐缺失首屏数据并聚焦；总览用 `sessionStorage` 记录返回页签、滚动位置与触发项。Plane Dock 的总览由 BFF 在有效工作区绑定与决策收件人校验之后再向前端返回，并额外提供「Bot 总览」「待处理 N」入口。

## 记忆审阅与自动化边界

记忆维护运行的输出通过 `apply_upkeep_output` 追加 `author_kind=upkeep` 的待审修订，不改 `bot_memories.content` 与生效修订号，因此运行注入、整理提示词和页面当前正文在人工确认前都保持旧版本。维护产出不按结果信封解析，周报角色实例的维护也不受周报信封校验约束；待审修订保留完整整理正文，不受事项摘要长度限制（仍受记忆正文上限约束）；产出为空或与当前生效记忆一致时不创建修订。`GET /memory` 返回当前生效正文与 `pending_review_revision`；修订详情返回 `pending`、`previous_revision` 与 `previous_content`（待审对比当前生效版，历史对比上一版）。

记忆维护由 `bot_memory_service` 拥有。`MEMORY_UPKEEP` 行不出现在自动化列表，自动化接口不能新建、修改、删除或立即运行它，维护事项也不能重跑；实例开关 `memory_upkeep_enabled` 是唯一入口，开启时补建维护计划，升级前被暂停的计划在开关开启时恢复领取。到期检查先读取上次水位之后新增且已由用户确认的候选：启用者写入的记忆修订、记忆审阅决定（退回时附带被退回内容摘录）、派发抽检样本（附带事项标题）、用户接受的提案的成功执行结果；无人值守自动执行的提案不算用户确认。没有候选或仍有未审修订时不创建事项、运行或修订，只在计划上记录 `no_candidates` 或 `review_pending`。维护运行零工具、不取 grant，只读取当前记忆与候选；只有维护计划创建的运行在成功终态按事项创建事件里的 `maintenance.checked_through` 推进水位且不早于已有水位，失败、取消与推迟保留候选。

`POST /memory/review` 的 `accepted=true` 把最新待审修订写入生效正文并追加 `memory.reviewed`；`accepted=false` 退回建议且保持正文不变，同样追加事件并收敛 Plane 收件箱。只有最新待审整理修订可以应用或退回；已退回、已被取代或已有人工写入时返回 `bot_revision_conflict`。升级前已经写入生效正文但尚无审阅事件的整理修订仍标记待审，界面按「已生效 · 待确认」展示并只允许确认收敛，退回返回 `bot_revision_conflict`。人工保存、撤销或新的整理修订都会直接追加新修订并取代旧待审。追加修订（含 `apply_upkeep_output` 与人工写入/撤销）和 `acknowledge_memory_review` 以 `bot_memories` 行锁串行化；`read_memory` 与 `read_memory_revision` 只读取已提交事实。

新建自动化只接受 `SCHEDULE` 与 `EVENT`；`LOOK_AROUND` 与 `MEMORY_UPKEEP` 返回 `bot_automation_kind_retired`。实例创建与更新拒绝 `look_around_enabled=true`（`bot_setting_retired`），关闭值按存量事实忽略；工作区上架入口忽略旧客户端仍传的 `look_around_enabled`，不因已退出字段让整单失败。`update_automation` 在修改结果仍为启用时重新校验目录 `automation_state=approved`、实例 `ACTIVE` 与存量四处看看开关；暂停、关闭和删除始终允许，暂停实例或撤销批准后不能重新启用或编辑仍启用的自动化。调度器仍每次检查实例状态、批准与开关（存量四处看看/记忆维护），被阻塞的自动化只推进计划并记录跳过，不创建事项。模板启用以 `bot_slug` 引用目录声明，只创建实例，不改写模板定义；界面展示版本与边界，不展示提示词或工具参数全文。

## 运行与授权

派发、定时、事件和存量四处看看先解析可见实例并创建事项；需要 Plane 数据的运行在起跑前调用 `authorize-run`，按提问者或启用者身份取得短时 grant。记忆维护运行不取 grant，也不装配本地工具或 Plane 工具。接受建议、重跑与自动化立即运行遵守实例和用户并发上限；人工派发、重跑与立即运行在容量锁后再次读取幂等事项，重放不会恢复终态或重复起跑。

`plane-agent-task.v1` 的任务键默认取实例声明的第一个角色；声明了 `administrative.query` 的实例（`plane-gfz-patrol`）在人工派发时改用 `administrative.query`，定时、事件与四处看看仍用主角色 `administrative.gfz_patrol`（接受巡检建议沿用主角色，DISPATCH 事项重跑沿用查询角色；存量实例升级定义修订前快照里仍是旧角色）。派发意图写入任务信封的 `context.intent`，并在信封 JSON 后以「用户意图（本次运行）」独立段落附上；派发未显式给出的参数沿用实例自动化参数（启用的 `SCHEDULE` 优先，其次任一 `SCHEDULE`、任一启用的业务自动化），显式键优先，缺省仍回落到 schema 默认值。

运行复用 AgentRun 的状态、lease 与输出事实，以 `run_type=bot` 隔离会话和 Workdir。终态写结果信封、关闭事项并调用 `settle`；授权失败、Plane 不可达、实例失效或并发额度不足均记录稳定错误码，不创建半成品运行。其中 Plane 实例并发授权超限（`bot_grant_in_flight`，HTTP 409）是瞬时冲突：回滚本次未提交的事项、状态与幂等源键后原样抛出，事项保持可重试，不写 `item.closed`；其余授权失败仍把事项收敛为 `failed` 并提交。已关闭事项不再进入 Plane 统一待办，失败只在 Bot 面板与通知渠道可见（待 Plane 侧发布后生效）。回答、接受建议与关闭先锁定并刷新事项行；同一人工动作重放按调用方、载荷与事项事件幂等，跨调用方或换载荷返回 `bot_request_conflict`。接受建议的 Plane 授权幂等键由 `botgrant:{item.id}` 派生，客户端换新 `request_id` 不会改变它，因此授权段的 `bot_request_conflict` 不能靠换键规避，当前不可达。人工 `run-now`（`run_automation_now`）遇可重试授权失败时不更新自动化 `last_*`（既有行为），调度与触发路径会记 `last_status=bot_grant_in_flight`。无值守 `SCHEDULE` 的可重试要等下一次调度（`next_run_at` 已提前推进并提交，回滚后既无事项也无立即重试）；`EVENT` 触发因去重记录被回滚可重投递重试。

终态信封仍按 `plane-agent-result.v1` 校验 schema 字段；`findings` 类结果可以额外携带 `report.markdown` 作为给请求者阅读的正文，`summary` 保持一两句话并继续用于通知、列表与下一轮历史。读取方可以按场景更严格：Plane 常驻 Bot 事项流接受该组合，Plane 定时计划仍只接受声明分支，正文不进入 Plane 的镜像与通知。

投影终态前对 `findings` 信封做规范化（`normalize_findings_envelope`）：`high/medium/low`、数字字符串与越界数字归一到 0–1，缺失或不可解析按 0.5；对象证据引用降为 `<object_type>:<id>`，去重截断并丢弃未知字段；没有标题或没有证据的 finding 被丢弃。原始 findings 非空却全部无效、混入 `data`、结构不合法、`run_id` 不是 `bot:{item.id}`、`task` 不属于实例声明角色，或 findings 类运行没有输出结果信封（`MEMORY_UPKEEP` 除外）时，事项以 `bot_result_invalid` 失败并结算。

业务决定在中断时固化 `required_actor_uid`，工具确认以当前 `AgentRun.uid` 为提交身份；回答或提交前服务重新确认当前用户与 Owner 记录一致。没有 canonical 记录的旧事项才从原始 requester 兼容恢复发起人。团队可问资格、实例 owner、Plane 工作区管理员或平台管理员都不能代替运行发起人批准或回答，越权返回 `bot_decision_forbidden`。管理员仍可通过管理权限取消事项，决策过期由后台关闭，均不会默认批准。

工具确认归 AgentRun interrupt，其类型、修订、期限与幂等键保存在 `agent_runs.bot_interaction_*`；问题、目标、交付、审阅人与提案接受/拒绝归 `bot_decisions`，不建立第二份待提交副本。两类等待都携带修订、期限和幂等键。提交前在事务内校验 Owner 状态、预期修订、期限与关联 Run；关联等待 Run 已关闭或决定过期时返回稳定不可执行错误，不创建 outbox call 或执行尝试。提案执行状态仍由 M3 表投影，但接受/拒绝真相与并发胜负由 `bot_decisions` 行锁决定。

无人值守写入批准由 Plane 拥有：Synlora 通过 `unattended-approvals` 列表、创建与撤销接口读写，响应按 `plane-bot-unattended-approval.v1` 严格校验。实例治理入口对 owner 与平台权限持有者开放读取（owner 只拿到状态），创建与撤销先要求 Synlora 平台级权限、再由 Plane 按平台管理员复核；实例设置只读状态，没有批准入口。无人值守运行的契约准备先按有人值守规则确定可安装能力，再按无人值守规则把有效批准命中且无强制确认规则的能力标为 `auto_execute`，其余标为 `proposal_only`；`auto_execute` 提案创建后直接登记执行尝试并排入持久队列、不创建人工决定，`proposal_only` 提案仍创建待决业务决定。批准在运行开始后被撤销时 Plane 在提案创建或执行时拒绝，下一次运行按新授权收敛为只生成提案。旧契约修订没有执行方式标注时沿用原无人值守上下文且需要人工决定；人工派发不能声明无人值守，只有自动化运行可以进入无人值守契约。

运行事件流包含模型工具参数与中断块，只允许当前 `AgentRun.uid` 本人读取；其他可见成员访问原生或 Plane 兼容运行事件接口均返回 `bot_run_not_found`，服务在读取短期事件流前拒绝。事项事件视图继续向有实例可见性的成员提供状态与审计，但决策正文按发起人裁剪。

`plane-weekly-report` 只发布 `dispatch`，`action` 默认 `save_draft`，显式 `submit` 才正式提交。Plane 按动作签发一小时独立周报 grant，并在服务端把 `tools/list` 与 `execute` 都收窄到四个固定工具；令牌只进入当前线程的 Redis TTL 键，`origin_metadata` 不保存 Provider URL，只保留 grant ID、动作、工具名、期限与签名研究上下文。模型可见工具限于本次周报 grant 允许的四个 MCP 工具与 `ask_user_question`；运行装配按配置与签名上下文重建 MCP 路由，使用封闭装配和执行入口白名单，不创建通用沙盒后端，不注入 `execute`、文件、技能、普通 MCP、记忆或子智能体，也不拼接通用文件系统与 Bot 派发提示。`execute_weekly_report_operation` 必须通过工具审批，决策期限与一小时 grant 对齐；审批表只包含该写入工具。`settle` 和 Plane 过期兜底同时撤销通用连接与周报 grant，清空密文并写 revoke 审计。

正文只能来自用户工作说明与本次授权可见材料；材料不足时提问。报告仍使用 Plane 的 revision、不可变提案、正式快照、幂等与审计，不在 Synlora 新建周报正文存储。事项结果只保存 `plane-agent-result.v1` 的摘要与 `report.markdown`，正式事实以 Plane 报告页面为准。

## 回填与旧计划迁移

声明回填命令先 dry-run，再以 `--apply` 只补缺失字段。`purpose` 取描述或名称并在缺描述或截断时置 `purpose_pending`，头像取现有可用图标或分类默认值，`surfaces` 与 `capabilities` 从 v1 清单派生；已有声明不改写。预置主智能体成为带版本的模板，`installed_from` 副本保持独立并保留来源。

Plane 导出的每项旧计划带稳定 `plan_id`、`legacy-plan-<plan_id>` 幂等键和 `source_digest`。Synlora 按 Plane 账户绑定解析唯一活跃用户，以单项保存点创建个人实例、`SCHEDULE` 自动化与映射；失败项不留下实例或自动化。导入只登记绑定 outbox，不启动运行，也不请求 Plane grant。

重复请求返回原结果；换请求键重试同一项时复用映射。回滚只暂停实例、停用自动化并标 `ROLLED_BACK`，不删除源计划、映射、自动化或历史；再次导入复用原记录恢复。`config_json.market` 不再是运行依据，旧市场接口固定返回 `410 agent_market_retired`，数据保留到回滚周期结束。

## 观测与告警

`GET /api/bots/observability` 与 v1 服务端点使用同一聚合查询，输出事项状态、运行失败率、决策响应时长、长期 `PENDING_BINDING`、派发人工抽检和按实例/来源/是否无值守分类的模型用量。Plane 的 `bot_observability_report` 与工作区观测接口默认读取该端点，和 Plane 本地授权、投递、grant 指标组成统一只读视图；不可用时只降级 `synlora` 段。人工抽检入口只记录 ID、标签与稳定原因码。

后台投影循环在阈值越界时写 `bot.alert.triggered`，恢复时写 `bot.alert.recovered`，相同状态不重复切换。Plane 观测旧授权失败率、事件投递失败率与 grant 超过 TTL 未结算；阈值由 `SYNLORA_BOT_OBSERVATION_WINDOW_HOURS`、`SYNLORA_BOT_PENDING_BINDING_ALERT_SECONDS` 和 Plane 的 `PLANE_BOT_*` 配置提供。

日志与指标只保留会话、运行、事项、实例或工作区 ID、聚合值和稳定错误码，不写消息正文、页面上下文、记忆内容或凭据。

## Plane 自动接入

原生 `POST /api/bots`、模板库个人/团队启用与草稿应用在未显式提供 `plane_workspace` 时，只为声明了 Plane 角色或工具档位的 Bot 读取当前用户的 `plane_account_links`：

- 恰好绑定一个 Plane 工作区：调用 Plane `GET /api/research/workspaces/<uuid>/synlora/workspace/` 取 slug，实例写入 `plane_workspace_id`、`plane_ask_scope=members`，状态置为 `PENDING_BINDING` 并调用 Plane `bind`。
- 绑定多个工作区、未绑定或 Plane 不可达：创建未接入实例，不阻塞创建；前端显示「未接入 Plane 工作区」与「接入工作区」动作。
- 同一 `request_id` 重放先按既有实例返回，自动接入结果变化不会报 `bot_request_conflict`。

存量实例通过 `POST /api/bots/{instance_id}/attach-workspace/` 接入；多工作区账号用 `GET /api/bots/plane-workspaces/` 选择。绑定失败保留 `PENDING_BINDING` 并由 outbox 重试。

## 生命周期与可见性

个人实例只对 owner 可见；团队实例按可见范围快照判定，范围只能引用 Plane 科研小组或「全员可见」，部门与成员名单载荷已停用。Synlora 平台管理员不会因角色获得查看或管理他人个人、团队实例的权限，主 PI、Plane 研究管理员与超级管理员只通过审批与代归档两个受控入口介入。工作区实例由当前 Plane 工作区管理员按工作区管理，平台观测仍只读聚合指标，不返回个人实例内容。

显式带 `plane_workspace` 启用或接入工作区前，服务先确认当前 Synlora 用户已有该工作区的 `plane_account_links` 映射；缺少映射返回 `plane_account_not_linked`，不先创建空实例。自动继承唯一工作区时映射已经由查询确认。临时绑定失败保持 `PENDING_BINDING` 并写入 `binding_error=binding_failed`；映射在重试期间消失时写入 `plane_account_not_linked`。绑定或撤绑 outbox 重试耗尽只记录失败，不再把实例改成 `INVALID(binding_revoked)`。

个人与团队实例的 owner 可通过 `POST /api/bots/{instance_id}/archive` 移除实例：停止新派发、接受建议、重跑与调度，撤销 Plane 绑定、写入 `archived_at` 并把状态置为 `PAUSED`。归档实例保留只读历史；定义修改、记忆写入/撤销/审阅、自动化修改/删除以及归档后新产生的整理结果都按 `bot_instance_archived` 拒绝，已有事项仍可查看和关闭。`GET /api/bots` 与 `/api/v1/bots` 默认 `archived=exclude`，owner 可用 `include` 或 `only` 读取归档历史。再次调用 `POST /api/bots/{instance_id}/reactivate`（或同作用域重新启用）复用原实例并恢复历史，不创建同名副本；原实例带 Plane 工作区但账号映射已失效时拒绝恢复并保留归档状态。工作区实例不下架到个人作用域，仍由 Plane 工作区设置管理上下架。接口不提供物理删除，事项、运行、记忆与审计全部保留。

归档后即使绑定或订阅同步仍有失败重试，列表可见性、调度领取、事件匹配、任务订阅和派发校验都会先排除 `archived_at`。数据库迁移 business schema v21 增加 `archived_at` 与 `binding_error`；历史 `INVALID(binding_revoked)` 仅作为旧数据保留并按接入失败展示，不再生成新记录。

### 可见范围、审批与代归档

- **范围快照**：创建、变更与批准时按 Plane 组织成员解析并写入 `team_member_uids`，读取与派发只用本地快照。`POST /api/bots/{instance_id}/scope/refresh` 显式刷新；快照超过 7 天在派发前按 owner 身份实时复核，失败以 `bot_scope_unverified` 拒绝派发。全员范围的快照是该 Plane 工作区已关联的 Synlora 账号，同一 Plane 账号关联多个 Synlora 账号时显式失败。存量部门与成员名单实例仍按旧语义可见，但不能再创建或扩大。
- **创建与审批**：普通成员只能直接生效自己担任 `OWNER`、`PI` 或 `UNIT_ADMIN` 的小组；超出范围与全员可见先落成 team 实例并标记 `scope_pending`，可见性收敛为 owner，同时写一条 `bot_scope_approval_requests`。待审批实例使用独立 `scope_key`，不阻塞同范围可直接生效的创建；同一实例只保留一份待裁决申请，范围变更时旧申请置为 `SUPERSEDED`。`GET /api/bots/scope-approvals` 只对主 PI、Plane 研究管理员与超级管理员开放，不带 `workspace_id` 时按账号已关联的 Plane 工作区逐个判定权限；`POST /api/bots/{instance_id}/scope-approval/decide` 批准时重新解析成员并写审计，解析结果仍是待审批或实例已不是团队可见性时拒绝。同一待审批范围再次创建会返回既有实例，若此前申请已被驳回或取代则补建一条新申请，不会让实例永久卡在待审批。
- **行政人员与非科研节点**：Plane 的 `is_research_member` 只按真实组织成员关系判定，没有科研组织关系的账号即行政人员；非管理员的行政人员请求小组范围以 `bot_scope_invalid` 拒绝，只能申请全员可见并走审批；主 PI 与管理员按平台权限豁免。引用 `unit_type` 不是 `TEAM` 的节点在申请阶段就拒绝，不会落成待审批申请。`GET /api/bots/scope-options` 用 `is_administrative` 回显该判定。批准时的作用域冲突检查包含已归档实例：`uq_bot_instances_scope` 是完整唯一约束，归档行仍占用作用域键，漏掉会把唯一约束冲突变成 500。
- **代归档**：`POST /api/bots/{instance_id}/admin-archive` 只接受个人与团队实例，必填原因（上限 500 字）并回显 `owner_uid`，归档、`operation_logs` 审计与该实例待裁决申请的取代在同一事务提交；响应只回传治理事实。已归档实例上的新请求以 `bot_instance_archived` 拒绝，也不能再刷新范围；同 `request_id` 重放保持幂等，同键换原因显式冲突；不提供代为重新启用，只有启用者本人可以重新启用原实例。`GET /api/bots/{instance_id}/governance` 只在代归档审计不早于当前归档时间时回显归档人与原因。平台权限持有者从 Bot 列表页的「实例治理」按显式实例 ID 读取治理事实并代归档或刷新范围；平台管理员不获得查看他人个人、团队实例的权限，因此设置页不提供代归档入口。
- **已批准范围的刷新**：全员可见范围由 owner 自行刷新与过期复核，只重算工作区已关联账号；小组范围需要调用者能管理该小组或具备平台权限，否则由平台权限持有者在「实例治理」里刷新，超期未刷新时派发按 `bot_scope_unverified` 拒绝。
- **候选与读取失败**：`GET /api/bots/scope-options` 只返回可管理小组与只所属小组的名称、板块与人数；只所属小组不在响应里带成员名单，读不到人数时 `member_count` 为 `null`，前端不显示人数。候选项读取失败时保留错误与重试入口，不把故障显示成「小组为空」。
- **通知同意**：Plane 侧按实例记录本人接收同意，站内、邮件与 webhook 三个渠道投递前统一过滤，同意开关在 Bot 业务页头；owner 启用时自动同意，其余成员默认未同意。该改动随 Plane 仓库发布，未部署到 92 与 93。

## 工作区绑定与生命周期命令

工作区 Bot 的授权事实由 Plane 绑定持有，Synlora 保存实例、展示副本与操作追踪。浏览器只访问 Synlora；Synlora 后端从当前用户的 `plane_account_links` 解析 Plane 身份，使用服务凭据调用 Plane 管理视图和命令端点，不接受浏览器提交的 Plane 用户身份。

Plane 绑定状态为 `PENDING`、`ACTIVE`、`PAUSED`、`REVOKING`、`REVOKED`。普通用户列表、提问授权与运行授权只接受 `ACTIVE`；`PAUSED` 保留历史但不可问；`REVOKING` 是内部阻断状态，不进入普通列表，也不授权新运行；`REVOKED` 保留历史并允许原实例重新上架。

命令统一携带 `request_id` 与 `expected_revision`：

| 命令 | Plane 状态迁移 | Synlora 协调 |
| ---- | -------------- | ------------ |
| `publish` | 无 → `PENDING`，或 `REVOKED` → `PENDING` | 创建/复用 `PENDING_BINDING` 实例 |
| `activate` | `PENDING` → `ACTIVE` | 实例先转 `ACTIVE`，再调用 Plane |
| `set_scope` | `ACTIVE` / `PAUSED` 内更新提问范围 | 更新展示副本，不作为授权依据 |
| `pause` | `ACTIVE` → `PAUSED` | Plane 成功后实例转 `PAUSED` |
| `resume` | `PAUSED` → `ACTIVE` | Plane 成功后实例转 `ACTIVE` 并同步订阅 |
| `unpublish_begin` | `ACTIVE` / `PAUSED` / `PENDING` → `REVOKING` | 先登记阻断操作，再暂停实例 |
| `unpublish_finish` | `REVOKING` → `REVOKED` | 清理订阅并完成操作记录 |

Plane 在同一事务内写入命令结果与审计，按 `(workspace, request_id, action)` 唯一；Synlora 在 `bot_workspace_operations` 按同一 `request_id` 记录阶段、Plane 绑定版本、最后错误与结果。重放相同编号与载荷返回原结果；换载荷复用返回 `bot_request_conflict`。`expected_revision` 与当前绑定版本不一致返回 `bot_binding_revision_conflict`，由界面刷新并等待用户确认。

同一工作区的其他实时管理员可以沿用原操作编号接续未完成操作；两端在返回或继续任何操作记录前都重新执行实时管理员校验。请求摘要只绑定动作、工作区、期望版本与该动作的业务字段，不因设置页补入已发现的实例 ID 或省略创建时的展示参数而变成另一项操作。失去管理员身份的绑定所有者只能读取自己的单条绑定，服务端固定移除成员列表和可执行动作。

下架开始时先写入未完成的 `unpublish` 操作，列表、订阅、调度和派发会立即排除该实例；即使 Plane 调用中断，管理员界面仍显示「已禁止新运行，下架未完成」，重试复用原编号。Plane 侧 `REVOKING` 同时阻断 `authorize-ask`、`authorize-run` 与新的事件投递；已经开始的一次性任务可在原授权边界内结束。

## 失败与恢复

- 导入的创建者未绑定、绑定歧义或用户停用时返回 `needs_attention`；Bot 缺失、未批准、作用域冲突或参数不合法也保留源计划并等重试或人工处理。
- 对 Plane 的绑定、结算和订阅同步失败进入 `bot_outbox_calls` 重试；绑定失败保留等待状态并记录稳定原因，不会把未完成调用伪装成成功或失效撤销。
- 决策缺少发起人记录或与当前运行身份不一致时按 `bot_decision_forbidden` 失败关闭；旧事项仍可从原始 requester 恢复发起人，但不能根据当前登录角色猜测。
- 运维清理失效实例使用 `backend/scripts/archive_invalid_bot_instances.py`，默认 dry-run，仅接受 `INVALID` ID，显式 `--apply` 才调用标准归档用例。
- 调度用事务锁和唯一幂等键保证同一自动化、事项或事件只消费一次；定时自动化并发或每日额度不足时记录跳过并等下一周期，增量事件保留待补查工作项，不创建空事项或空运行。记忆维护在实例忙或用户并发已满时保留候选水位并把下次检查推后 10 分钟。
- `SYNLORA_BOTS_ENABLED=false` 停止下发、接收触发和 Bot 端点，但保留账本、映射与数据，供独立回滚。

## 源码定位与验证

- 声明与回填：`backend/package/yuxi/agents/bot_manifest.py`、`backend/package/yuxi/services/bot_backfill.py`。
- 持续协作事实与决定：`backend/package/yuxi/services/bot_continuity_service.py`、`backend/package/yuxi/repositories/bot_continuity_repository.py`、`backend/package/yuxi/services/bot_collaboration_service.py`、`backend/server/routers/bot_router.py`。
- 无人值守写入批准：`backend/package/yuxi/services/bot_collaboration_client.py` 的批准调用、`backend/package/yuxi/services/bot_run_contract_service.py` 的执行方式标注、`backend/package/yuxi/services/bot_collaboration_service.py` 的自动入队、`backend/package/yuxi/services/bot_service.py` 与 `backend/server/routers/bot_router.py` 的治理入口、`web/src/components/bots/BotUnattendedApprovalPanel.vue`、`web/src/components/bots/BotUnattendedApprovalStatus.vue`。
- 账本、调度与迁移：`backend/package/yuxi/services/bot_service.py`、`bot_scheduler.py`、`bot_plan_import.py`、`backend/package/yuxi/repositories/bot_*.py`、`backend/package/yuxi/storage/postgres/manager.py`。
- 记忆审阅与自动化边界：`backend/package/yuxi/services/bot_memory_service.py` 的 `read_memory` / `read_memory_revision` / `apply_upkeep_output` / `acknowledge_memory_review` / `evaluate_maintenance` / `list_maintenance_candidates`、`backend/package/yuxi/services/bot_automation_service.py` 的事件快照/检查点/补查、`backend/package/yuxi/services/bot_service.py` 的自动化预绑定与起跑、`web/src/components/bots/BotMemoryPanel.vue`、`web/src/components/bots/BotAutomationsPanel.vue`。
- 主对话投影：`backend/server/routers/bot_router.py`、`backend/package/yuxi/services/bot_service.py` 的 `list_chat` / `_chat_history`、`web/src/components/bots/BotChatPanel.vue`。
- 生命周期：`backend/package/yuxi/services/bot_service.py` 的 `archive_instance` / `reactivate_instance`、`backend/scripts/archive_invalid_bot_instances.py`、`web/src/components/bots/BotLifecyclePanel.vue`、`web/src/views/BotArchiveView.vue`。
- 跨 Bot 总览：`backend/package/yuxi/services/bot_service.py` 的 `list_overview_items` / `_askable_instances`、`backend/server/routers/bot_router.py`、`backend/server/routers/bot_compat_router.py`、`web/src/views/BotsView.vue`、`web/src/components/bots/BotOverview.vue`。
- 观测与告警：`backend/package/yuxi/services/bot_observability_service.py`、`backend/package/yuxi/services/plane_projection_loop.py`。
- GFZ 巡检与 golden set：`backend/package/yuxi/agents/presets/plane_admin/gfz_patrol.py`、`backend/package/yuxi/services/bot_gfz_golden.py`、`backend/test/data/bot-golden/gfz-patrol`、`backend/scripts/eval_gfz_golden.py`。
- 周报 Bot：`backend/package/yuxi/agents/presets/plane_automation/weekly_report.py`、`backend/package/yuxi/services/plane_mcp_client.py`、`backend/package/yuxi/agents/tool_approval.py`、`backend/test/unit/agents/test_weekly_report_bot.py`。
- 验证：`backend/test/unit/agents/test_bot_backfill.py`、`backend/test/integration/services/test_bot_ledger.py`、`backend/test/integration/services/test_bot_continuity_facts.py`、`backend/test/integration/services/test_bot_collaboration_m3.py`、`backend/test/integration/api/test_bot_chat_api.py`、`backend/test/integration/api/test_bot_overview_api.py`、`backend/test/integration/api/test_bot_strategy_migration_api.py`、`backend/test/integration/services/test_bot_m5_migration.py`、`backend/test/integration/services/test_schema_migration_version.py` 与 Plane 仓库 M5 验收记录。
- 无人值守写入批准验证：`backend/test/unit/services/test_bot_unattended_approval_runtime.py`、`backend/test/integration/services/test_bot_unattended_approval.py`、`backend/test/integration/api/test_bot_unattended_approval_api.py`、`web/test/unit/botUnattendedApproval.test.js`。
