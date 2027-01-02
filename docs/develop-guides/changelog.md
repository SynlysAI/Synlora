# 版本变更记录

本页记录各版本的新增功能、修复、兼容性变化和升级注意事项。

同一版本的多次更新按功能归并。后续修复某项功能引入的问题时，直接更新原条目，避免同一问题在多个位置重复出现。当前版本的条目优先说明用户影响、操作变化和验证边界；实现细节只保留对升级、排障或贡献有帮助的部分。

## v0.44.0.dev1

### Bot 领域迁移：报告与科研任务统一能力提案

- 报告 `plane.report.save_draft@1`/`plane.report.submit@1` 与科研任务 `plane.chain_task.create@1`/`complete@1`/`cancel@1` 通过 Plane 能力目录装配为统一能力工具，只创建不可变提案；用户接受后由 Synlora 执行层调用领域命令。周报预置在工具面提供报告能力时改用通用提案路径，默认保留草稿意图；服务层仅在任务明确声明 `params.action=submit` 时允许创建正式提交提案。
- 删除周报专用派发表单、工作台 `chat.dispatch_form` 投影和对应前端适配器，所有实例共用任务简报表单；旧 Plane 兼容用的周报 MCP、周报读取/周期映射/作废和预警专用动作保持原路径。运行终态不再按 `research.weekly_report` 模板角色强制校验专用结果信封，运行详情不再按旧 `look_around` 种类生成“巡检无效/无变化”或重跑分支，统一使用结果适配器和发现语义。
- 不修改 Plane 仓库、`bot-instance.v1` 等冻结契约或数据库 Schema；版本升到 `0.44.0.dev1`，同步后端包、Web 包、Compose 与 `uv.lock`。后续周报读取/变更、预警专用动作和 M6 全量退出仍待后续切片，不部署 92/93。
- 验证边界：后端完整单测 `3485 passed, 59 skipped`；M3/表单/投影真实 PostgreSQL/HTTP `43 passed`，M6-A/M4-D 定向账本回归 `23 passed`；`test_bot_contract_schemas.py` `9 passed, 1 skipped`，`bot-instance.v1` 与 Plane 17.5.0 快照相等。Web 全量 `710` 项中 `709 passed, 1 failed`（既有 `model_context_catalog_sync.test.js` 容器缺少 `/backend` 路径），`lint:check` 与构建通过；Microsoft Edge 在 1280/390 与浅深色下验证真实 dispatch-only 周报清单参数、报告提交、科研任务创建、键盘入口、无溢出与控制台无错误。真实模型、真实 Plane 写接口和 92/93 未验证。

## v0.43.0.dev1

### Bot 工作台通知选择、待启动队列与 Worker 技术详情

- “通知与升级”现在读取 Plane 当前成员与角色目录，用可搜索、可移除标签的选择器替换逗号输入，并展示当前可投递对象与失效成员的稳定跳过原因。启用者可在具体事项上查看跳过原因；系统不会改投同角色其他人。实例通知按既有 `bot-instance.v1` 接受具体成员 `users`，声明默认值仍保持原有限制，不修改冻结契约或 Plane 仓库。
- 新增只读 `GET /api/bots/{instance_id}/notification-settings`、`POST /api/bots/{instance_id}/notification-settings/resolve` 与 `GET /api/bots/items/{item_id}/notification-settings`；权限在产品侧仍以 Synlora 管理资格和 Plane 实时复核为准，不可见实例返回 404、越权管理返回 403，响应不包含凭据、Prompt、头像、记忆正文或宿主路径。
- 新增只读 `GET /api/bots/{instance_id}/execution-queue` 与 `GET /api/bots/items/{item_id}/execution-detail`。待启动队列来自 `bot_outbox_calls(kind=start_run)`，Run 技术详情来自不可变 `agent_run_attempts`，展示等待原因、尝试次数、下次重试、Worker 身份前缀、heartbeat、lease、outcome 与稳定错误分类；不显示 outbox 载荷、意图、Prompt、`error_message` 或模型用量。运行抽屉增加等待启动入口，事项展开增加排队详情和通知跳过原因。
- 本轮不新增表、列、配置项或 Schema，不修改 `bot-instance.v1`、`bot-item.v1`、`bot-run.v1` 等冻结契约，不部署 92/93。`bot-instance.v1` 与 Plane 17.5.0 当前快照 JSON 相等；既有非实例 vendored 快照漂移与本轮无关。
- 验证边界：后端完整单测 `3480 passed, 59 skipped`；通知/执行定向单元 `30 passed`、真实 PostgreSQL/HTTP `3 passed`、M4-D 记忆维护与通知合并回归 `12 passed`；`bot-instance.v1` 契约序列化通过。前端全量 `714` 项中 `713` 项通过（既有 `model_context_catalog_sync.test.js` 因容器内缺少 `/backend` 路径失败），`lint:check` 与构建通过；Chromium 在 1280/390 宽度、浅色/深色下执行 123 项检查（含失效成员保存阻断），控制台无错误。真实 Plane 通知 HTTP 投递、真实模型运行、独立 Worker 进程与 92/93 部署未验证。

### Bot 工作台目录表单、产物入口与结果适配

- 对话与自动化编辑器新增统一任务简报表单，覆盖范围、目标、交付、时间窗与运行参数、写入策略。新增只读 `GET /api/bots/{instance_id}/task-brief-form` 与 `POST .../task-brief-form/resolve`，按调用者可见性或实例管理权限读取 Plane 目录、范围、目标和交付解析结果；候选、字段展示名、截断、不可用原因、风险、可逆性和强制确认规则均由服务端给出。
- 时间窗复用清单已有的 `automation_defaults.params_schema` 与 `params`，没有声明时返回 `time_window_not_declared`；预览与保存/派发采用同一类型、枚举、长度和数值边界语义。不修改 `bot-instance.v1`、`bot-collaboration.v1`、Plane 仓库或数据库 Schema。自动化保存会在服务端重新解析表单选择，客户端自报的 Plane 交付引用不会落库；已有 Thread 产物在仅修改参数时继续保留，目标变化后旧项目文件引用必须重新解析。
- 新增统一结果适配器与产物卡：对话、事项、运行和提案只消费适配后的正文与已提交产物，显示所属项目、规范位置、访问范围、版本、更新时间以及真实可用的打开、下载或复制引用动作。内部 JSON 不再进入回答正文；未确认的 `outputs/...` 与相对项目路径继续只作警告，脚本地址、`file:` URI、UNC 路径、`~/` 路径、宿主机路径和失效产物的动作被移除。
- 原有五个主入口、七组设置、周报派发表单、M4-D 记忆整理和 `?panel=runs`、`?panel=items&item=…`、`?tab=…` 深链保持可用。M5-C 的通知成员/角色、队列与跳过原因、Worker/Run 技术详情由本版本后续条目纳入；M6 领域迁移不在本版本。
- 验证边界：后端完整单测 `3462 passed, 59 skipped`；M5-B 表单单元 `16 passed`，真实 PostgreSQL/HTTP `7 passed`，自动化写入口、Thread 自动化、四处看看安全约束、人工无人值守拒绝与当前 Thread 绑定相关集成回归 `15 passed`；M4-D 记忆维护回归 `11 passed`；`bot-instance.v1` 契约测试通过；前端全量单测 `708` 项中 `707` 项通过（既有 `model_context_catalog_sync.test.js` 因容器内缺少 `/backend` 路径失败），`lint:check` 与构建通过；真实页面覆盖 1280/390 宽度、浅深色、五个入口与七组设置的键盘路径、无横向溢出、报告/科研任务表单、Thread 默认交付、旧深链、产物动作和未确认路径。真实模型运行、真实 Plane 写入/事件流与 92/93 部署未验证。

### Bot 工作台统一五个主入口与七组设置投影

- 常驻 Bot 详情统一为对话、任务、自动化、记忆与资料、设置五个主入口；运行不再与主入口并列，运行列表与单运行详情改从对话和任务打开的技术详情。对话内过程面板、任务内运行过程展开，以及 `?panel=runs`、`?panel=items&item=…`、`?tab=…` 旧深链继续可用。
- 设置页按基本资料、可见与可用、能力与默认目标、自动化与限额、通知与升级、高级运行、实例管理七组呈现；旧 `access`、`workspace`、`limits` 地址映射到新模块。夜间记忆整理设置移到「记忆与资料」，`memory_upkeep_enabled` 仍是唯一开关；设置页不再提供第二个入口。
- 新增只读 `GET /api/bots/workbench-projection`，按调用者可见性返回单个或批量投影；服务端拥有入口/模块适用性、稳定原因、Plane 依赖事实、角色与工具档位展示名、目录能力、目标/交付要求、强制确认、风险、可逆性、无人值守策略和生命周期。仅人工派发实例不显示自动化入口并带 `automation_not_declared`；能力目录不可安装项保留稳定原因，没有目标要求的能力不显示目标配置；默认目标与交付偏好返回 `default_target_not_persisted`。批量投影最多 100 个实例且不读取外部目录，非管理员只返回「可见与可用」与原因。
- 前端删除角色前缀、工具档位映射与内置角色判断，周报派发表单改由投影声明挂载，公共组件不再按 Bot 名称或模板角色分支。自动化编辑器的事件键与标签保持不变；M5-B 与 M5-C 已并入本版本，M6 的领域迁移不在本版本内。
- 本版本不修改 `bot-instance.v1`、`bot-collaboration.v1`、`bot-trigger.v1`、`bot-automation.v1`、Plane 仓库或数据库 Schema，不需要配置迁移。版本升到 `0.43.0.dev1`，同步后端包、Web 包、Compose 与 `uv.lock`；未部署 92/93。取舍见 [工作台骨架决策](./decisions/implemented/2027-01-02-bot-generic-workbench.md)。
- 验证边界：后端完整单测 `3444 passed, 59 skipped`；工作台投影真实 PostgreSQL/HTTP `6 passed`，单元 `7 passed`；M4-D 记忆维护回归 `11 passed`；`bot-instance.v1` 序列化与 Plane 17.5.0 快照一致。前端 `lint:check` 与构建通过，单测 685 项中 684 项通过（`model_context_catalog_sync.test.js` 因容器内缺少 `/backend` 路径既有失败）；真实页面覆盖 1280/1024/600/390 宽度、浅色与深色、键盘入口与设置分区、目录能力、记忆整理、旧深链和非管理员只读收窄；本地 Plane 17.5.0 真实目录读取与 Synlora 投影命令通过。配置 Plane 目录后的全量快照比对仍有既有的 `bot-automation.v1`、`bot-item.v1`、`bot-trigger.v1`、`synlora-bot-manifest.v2` 漂移，本切片未修改这些冻结契约。未验证真实模型运行、真实 Plane 写入/事件流与 92/93 部署。

## v0.42.0.dev1

### 四处看看改为增量发现，夜间记忆整理移到 Bot 维护

- 自动化创建只接受 `SCHEDULE` 与 `EVENT`；`LOOK_AROUND` 与 `MEMORY_UPKEEP` 返回 `bot_automation_kind_retired`，实例创建与更新不再接受 `look_around_enabled=true`（`bot_setting_retired`），开关不再补建四处看看自动化。设置页、创建对话框与自动化编辑器移除对应入口，存量四处看看自动化仍可暂停、恢复、编辑和删除。
- 声明 `result_kind=findings` 的实例上的事件自动化就是增量发现：事件推送与周期补查共用快照、去重与检查点，没有新增快照不创建运行或事项；无发现不写结果事件，本次发现全部与 24 小时内已有发现重复时关闭为 `superseded`，发现事实按幂等键合并。人工派发与非发现实例的运行不受影响。
- 夜间记忆整理由记忆维护接管：`MEMORY_UPKEEP` 行只作为维护计划，不出现在自动化列表，自动化接口不能新建、修改、删除或立即运行它，维护事项也不能重跑；实例开关 `memory_upkeep_enabled` 是唯一入口，开启时补建维护计划，升级前被暂停的计划在开关开启时恢复领取。
- 记忆维护的待审修订保留完整整理正文，不再受事项摘要 2000 字符限制（仍受记忆正文上限约束）；事项摘要仍按原长度截断。维护产出不按结果信封解析，周报角色实例的记忆维护不再受周报信封校验约束。
- 记忆维护只读取上次水位之后新增且已由用户确认的候选（启用者写入的记忆修订、记忆审阅决定、派发抽检样本、用户接受的提案的成功执行结果；退回的审阅附带被退回内容摘录，抽检附带事项标题，无人值守自动执行的提案不算用户确认）；没有候选或仍有未审修订时不创建事项、运行或修订，产出与当前记忆一致时不创建待审修订；水位只在维护计划创建的运行成功后推进，失败、取消与推迟保留候选。
- 存量 `LOOK_AROUND` 自动化、事项与 `look_around` 运行保持原路径与原语义，不新增运行种类与触发来源；工作区上架入口忽略旧客户端仍传的 `look_around_enabled`，不因已退出字段让整单失败。不需要 Schema 迁移。取舍见 [策略迁移决策](./decisions/implemented/2027-01-01-bot-strategy-migration.md)；未部署 92 与 93。
- 验证：后端完整单测 `3437 passed, 59 skipped`；Bot 账本 143 项、策略迁移 HTTP 2 项、持续协作 16 项、M3 29 项、对话 5 项、总览 3 项与无人值守批准 20 项真实 PostgreSQL/HTTP 通过；`test_bot_m5_migration.py` 与 `test_schema_migration_version.py` 31 项在全新 Schema 库通过。Web 674 项中 673 项通过（`model_context_catalog_sync.test.js` 因容器内缺少 `/backend` 路径失败，与本次改动无关），`lint:check` 与构建通过；真实页面在 1280 与 390 宽度的浅色与深色状态验证自动化面板、编辑器、设置页、创建对话框与事项面板。真实模型维护运行、真实 Plane 事件流与 92/93 Not run。

## v0.41.0.dev1

### 无人值守写入批准：自动化只自动执行已批准的精确命令

- 自动化运行在预绑定目标与交付上创建提案时，已获平台管理员批准且不带强制确认规则的精确命令自动进入执行，不再需要用户确认；未获批准、批准绑定其他目标或范围关系不匹配、或带强制确认规则的命令只生成提案，等待用户接受。
- 实例治理新增无人值守写入批准的读取、创建与撤销，以及按确切能力版本选择命令的能力目录；启用者在实例设置中只读批准状态，没有批准入口；创建与撤销要求 Synlora 平台权限，并仍由 Plane 按平台管理员复核。
- 批准由 Plane 拥有，Synlora 按 `plane-bot-unattended-approval.v1` 严格校验响应；批准在运行开始后被撤销时，Plane 在提案创建或执行时拒绝，本次运行不产生写入：提案创建被拒时能力工具调用失败并按工具错误处理，已入队的执行尝试直接终止，都不会降级为只生成提案。下一次运行按新授权收敛为只生成提案；运行开始后才出现的批准不改变已冻结契约的执行方式。
- 时间线区分「自动进入执行」与「用户已接受」，契约修订与接受事件记录依据的批准标识，可追溯到具体批准；人工派发不能声明无人值守，旧契约修订沿用原无人值守上下文且一律需要人工决定。
- 本版本不需要 Schema 迁移，需配套已提供 `unattended-approvals` 接口的 Plane 版本。取舍见 [无人值守写入批准决策](./decisions/implemented/2027-01-01-bot-unattended-write-approval.md)；未部署 92 与 93。
- 验证：后端完整单测 `3437 passed, 59 skipped`；无人值守批准 runtime 18 项、真实 PostgreSQL + Plane HTTP stub 15 项、真实 HTTP 5 项通过，M3 29 项、持续协作 16 项、Bot 账本 131 项、范围治理 27 项与总览 3 项回归通过；Web 671 项中 670 项通过（`model_context_catalog_sync.test.js` 因容器内缺少 `/backend` 路径失败，与本次改动无关），`lint:check` 与构建通过；浏览器在组件夹具上覆盖 1280 与 390 宽度的浅色与深色状态。真实 Plane 联调与 92/93 Not run。

## v0.40.0.dev1

### 持续协作事实与自动化增量

- business Schema 升到 v29：v28 新增 Thread、Turn、任务简报、Run 关联、只读发现、唯一业务决定与活动；v29 新增不可变事件快照、自动化工作项和检查点。`BotItem` 继续作为业务任务，Run 状态只归 AgentRun，事项 `run_status` 只保留旧响应投影。
- 同一 Thread 可关联多个 Turn、Run 和后台活动；等待决策的 Run 不阻塞后继 Turn，各 Run 继续使用独立执行线程和 runtime scope。问题和目标等交互归业务决定，工具确认继续归 Run interrupt；Run 关闭、决定过期或修订不符时入口在创建执行尝试或 outbox 前失败关闭。
- 自动化事件按 `(instance_id, dedup_key)` 保存不可变快照；推送与补查共用稳定去重和工作项。检查点只沿连续成功前缀推进，空页不创建事项或 Run，失败和部分成功保留未处理范围。自动运行可预绑定任务简报与交付位置，并在每次运行契约中沿用。
- 新增 Plane 通用事件增量接口 `POST /api/research/workspaces/{workspace_id}/synlora/bot-collaboration/incremental/resolve/`，按已登记订阅和签名游标返回快照及摘要；`bot-collaboration.v1` 与 `bot-trigger.v1` 保持冻结。
- 迁移从 business v27/v28 幂等升级到 v29，全新空库走完整迁移链；不伪造历史 Turn，不猜测历史目标、交付或自动化关系。部署新版前先运行 `storage-migrator` 并同步 Plane 17.5.0；未部署 92 与 93。取舍见 [持续协作事实层决策](./decisions/implemented/2027-01-01-bot-continuity-facts.md) 和 [自动化与增量决策](./decisions/implemented/2027-01-01-bot-automation-incremental.md)。
- 验证：后端完整单测 3419 项通过（59 项跳过）；持续协作事实 16 项、Bot 账本 131 项、M3 集成 29 项、迁移 25 项通过；Plane 增量与领域契约 40 项通过；文档构建、工程契约与 Ruff 通过。

## v0.39.0.dev1

### 通用协作 Agent Bot：可信执行、提案确认与目录消费

- 新增 Plane 能力目录消费与精确版本协商：按 `capability_id + version` 校验协议、Provider 适配器、输入 Schema 和强制确认规则；缺失组件或未知版本失败关闭。协作运行只装配契约中的能力工具，不把原始 Plane MCP 写工具交给模型。
- 新增追加式 `bot_run_contract_revisions` 与 business Schema v27（`bot_collaboration_proposals`、`bot_execution_attempts`）：记录范围、目标、交付、有效能力、授权引用、策略/目录修订、规则版本和期限；修订只追加，worker 执行前再次校验期限、适配器和规则。
- 新增提案接受与持久执行链路：提案只保存引用和展示投影，用户接受后才通过 Plane `proposals/{id}/execute/` 执行，不再次调用模型；确认绑定提案版本、输入摘要、目标、交付、执行者和规则，运行契约变化会使旧提案失效。并发接受、重复投递和过期 worker lease 恢复只产生一个业务结果。
- 执行尝试使用稳定操作指纹和幂等编号；容量冲突在 `bot_outbox_calls` 中持久退避，权限拒绝、目标/策略变化、提案过期和能力撤销直接终止；取消会移除排队调用并阻止 worker 复活。
- 普通工具确认与强制规则分离：新建实例普通可选工具默认“完全允许”，已有实例保留原值；周报角色不再锁定普通工具确认方式，`always_trust` 不能绕过 `plane.report.submit.confirmation.v1` 或 `plane.chain_task.cancel.confirmation.v1`。前端通用提案卡展示差异、确认和结果，不按 Bot 名称或领域增加分支。
- 新增提案查询/接受/拒绝、运行契约查询与恢复端点，以及实例级提案查询；契约、提案、快照、日志、错误和事件不保存 service token、MCP token、Cookie 或宿主路径。
- 需配套 Plane 17.4.0 使用；部署新版 API 前先运行 `storage-migrator` 将 business Schema 升到 27。详细边界与证据见 [通用协作 Agent Bot 工程实施计划](./bot-collaboration-agent-delivery.md) 和 [可信执行决策](./decisions/implemented/2026-12-31-bot-collaboration-trusted-execution.md)；未部署 92 与 93。
- 验证：后端单测 3473 项通过（1 项跳过），M3 PostgreSQL/HTTP 集成 29 项、Bot 账本 122 项、迁移集成 22 项通过；Web 定向 19 项、`lint:check` 与生产构建通过，Web 全量 658 项通过；business v27 全新迁移链创建三张表。

## v0.38.0.dev1

### 通用协作 Agent Bot：共享契约、只读发现与排队恢复

- 新增 `bot-collaboration.v1` 共享运行契约、规范 Schema、21 项正负向量与 2 项规范摘要向量；Synlora 以 Pydantic 模型与同内容快照校验同一输入，拒绝未知字段、Provider 凭据、无时区期限与错误摘要，并冻结 UTF-8/UTC `Z` 的跨服务摘要规则。
- 四处看看结果收敛为只读发现：历史 `SUGGESTED` 通过幂等迁移转为发现并追加 `item.closed` 事件，旧“接受建议”入口不再启动模型；授权容量不足在持久外呼队列中排队并由 worker 恢复，恢复前重新校验实例开关、并发、无值守批准与每日额度，容量仍满继续等待，开关/权限/额度失效则收敛关闭。
- 结果信封不再原样进入回答正文或事项列表；未经文件服务确认的 `outputs/...` 路径在对话、事项列表与运行页统一标记为未确认；摘要、报告和结论文本里的路径合并检查，对象型结果不再显示为 `[object Object]`。
- 取消排队事项与 worker 采用相同的 call → item 锁序，避免并发取消与恢复互相等待；对话、事项列表与运行页复用同一安全展示规则。
- 需配套 Plane 17.4.0 使用（Bot 协作领域事实、项目文件真实写入、通知角色与科研任务命令）。详细边界与已验证范围见 [通用协作 Agent Bot 工程实施计划](./bot-collaboration-agent-delivery.md)；未部署 92 与 93。

## v0.37.0.dev1

### 周报 Bot 支持周期纠正与作废申请

- `plane-weekly-report` Bot 新增人工派发的 `change_period`、`void` 动作：Agent Dock 主对话只为周报 Bot 显示周报动作与来源/目标周期、说明字段，默认仍为保存草稿；Plane 在签发一小时周报 grant 前解析唯一来源报告并校验目标周期、占用、未来周期与 revision，把报告、来源/目标、期望 revision 与固定 `client_request_id` 绑定到本次运行。
- 周报 Bot 运行期只装配预览、申请、读取三个变更工具，申请与撤回进入 HITL 强制确认；Dock 审批卡展示可读的周期变化与原因，周报类审批期限与一小时 grant 对齐。模型不能批准申请，运行也不能撤回或改换报告、目标与申请键；无值守和自动化运行仍被拒绝。
- `preview_weekly_report_change` / `request_weekly_report_change` 的 prompt 与工具描述明确 items 字段为 `source_period_key`（或 `report_id`）、`target_period_key`（仅周期映射）与 `expected_revision`（仅 request），避免模型猜测 `period_key` 或 `from_period_key`。
- 周报 Bot 结果信封提取容忍 `report.markdown` 等字符串内的未转义换行，仍严格校验 `plane-agent-result.v1` 顶层字段与 `report.markdown` 结构，避免模型格式小瑕导致已成功的变更申请被判 `bot_result_invalid`。
- 有提交历史的周报申请进入 Plane 审阅队列，草稿且无提交历史的变更由 Plane 自动生效；周报令牌不进入持久审批元数据、事项或日志。
- 存量 `plane-weekly-report` 智能体的旧人设（0.33 及更早）通过 `superseded_system_prompts` 在下次启动时自动升级；存量 Bot 实例的 `manifest_snapshot` 仍固定在旧修订，需经 `POST /api/v1/bots/{instance_id}/definition/upgrade`（或 Plane 统一 MCP 的 `plane_set_bot_definition_revision`）升级后才能派发 `change_period` / `void`，新建实例直接使用新声明。
- 需配套 Plane 17.3.0 使用；2026-12-31 已在 92 测试机部署验证（Plane 17.3.0 + Synlora 0.37.0.dev1，含存量周报 Bot 定义修订升级、change_period/void 真实派发与 HITL、审批/恢复、专用 MCP opt-in 与 Dock/审批中心 UI）；93 未部署。决策见 [周报变更的专用 MCP 与 Bot 接入](./decisions/implemented/2026-12-31-weekly-report-change-bot.md)。

## v0.36.0.dev1

### GFZ 巡检的任务契约、确定性查询与 golden set

- 人工派发到声明 `administrative.query` 的巡检实例时，任务键改用 `administrative.query`；定时、事件与四处看看仍使用 `administrative.gfz_patrol`，接受巡检建议沿用主角色，DISPATCH 事项重跑仍走查询角色。存量 GFZ 实例要在 Bot 设置里升级定义修订后任务键才切换。派发意图写进任务信封 `context.intent`，输入末尾的「用户意图（本次运行）」独立成段（兼容性变化：此前是 `用户意图：…` 一行）；dispatch 类重跑与接受建议同样回显 `context.intent`。
- 派发未显式给出的参数继承实例自动化参数（启用的 `SCHEDULE` 优先，其次任一 `SCHEDULE`、任一启用的自动化），显式键优先，缺省仍用 schema 默认值；`params` 不是对象时按 `bot_automation_invalid`（422）拒绝。实例自动化里配置的项目筛选不再被派发回落到模板默认；同一 `request_id` 重放只比较调用方显式参数，自动化参数事后变化不报冲突。
- `plane-gfz-patrol` 人设重写：归因前先经 `plane_list_workspace_members` 核验身份并按 `actor_id` 过滤；巡检用 `plane_patrol_scan` 的确定性命中（不再用 priority 推断停滞或无人负责）；查询用 `plane_search_comments`；列表与检索跟 `page.next_cursor` 翻页并在截断时写明「已读 X / 共 Y 个任务（截断）」；时间按 Asia/Shanghai 展示；`confidence` 改为 0–1 数字。旧版 v2/v3 人设逐字登记在 `superseded_system_prompts`，下次启动时升级。
- 投影终态前对 findings 信封做代码层校验与归一（`normalize_findings_envelope`）：`high/medium/low` 与数字字符串归一到 0–1，缺失按 0.5，对象证据引用降为 `<object_type>:<id>`，去重截断并丢弃未知字段；没有标题或没有证据的 finding 被丢弃。原始 findings 非空却全部无效、混入 `data`、结构不合法、`run_id` 不是 `bot:{item.id}`、`task` 不属于实例声明角色，或 findings 类运行没有输出结果信封（纯文本/缺 schema，`MEMORY_UPKEEP` 除外）时，以 `bot_result_invalid` 失败并结算。92 两次派发因文字置信度被 Plane 丢弃结果的问题不再静默。
- 新增 GFZ golden set（成员查询、色谱柱逾期、身份陷阱、截断扫描四个场景与参考信封）和 `scripts/eval_gfz_golden.py`，按 precision、recall、身份准确率、覆盖率与 task 匹配计分；prompt 改版需保留四个场景依赖的规则锚点。
- 未部署 92 与 93；92 的 Synlora 仍是 business schema v24，本轮未做迁移；93 的存量 GFZ 实例定义修订未升级，切换 `administrative.query` 前需先在 Bot 设置里升级定义。
- 决策见 [GFZ 巡检的任务契约、确定性查询与 golden set](./decisions/implemented/2026-12-30-gfz-patrol-task-contract-and-golden.md)。

## v0.35.0.dev1

### 常驻 Bot 行政人员判定与范围审批健壮性

- 行政人员（不在任何科研组织的人）由 Plane 的 `is_research_member` 判定：非管理员的行政人员请求小组范围直接以 `bot_scope_invalid` 拒绝并回显 `administrative`，只能申请覆盖整个工作区并由主 PI 或管理员审批；主 PI 与管理员按平台权限豁免。`GET /api/bots/scope-options` 新增 `is_administrative` 供前端提示。
- 组织范围端点契约升到 `research-bot-scopes.v2`（兼容性变化：新增 `is_research_member`，错误体统一为 `error_code` + `details`，准入放宽为工作区成员即可读）。Synlora 与 Plane 必须同版本部署；版本不符或缺字段时 Synlora 按 `plane_unavailable` 显式失败，不会把不完整响应当成科研成员。
- 引用非科研小组（`unit_type` 不是 `TEAM`）在申请阶段就拒绝，不再落成待审批申请、留到批准时才失败。
- 同一待审批范围再次创建命中既有实例时，若此前申请已被驳回或取代，会补建一条新的待裁决申请，实例不再永久卡在待审批。
- 已批准的「全员可见」范围可由 owner 自行刷新与过期复核：刷新只重算工作区已关联账号，不再要求平台权限；此前普通成员的全员实例会在快照过期后无法复核、派发被阻断。
- 批准时的作用域冲突仍包含已归档实例：唯一约束是完整约束，排除归档行会撞唯一冲突并变成 500；错误回显 `conflict_archived` 并提示先让 owner 重新启用原实例或改用其它范围。
- 代归档原因读取不再把 `operation_logs.details` cast 成 JSONB（该列混有非 JSON 文本，依赖 planner 过滤顺序），改为按操作名与字面量收窄后在应用层解析校验。
- 代归档原因超过 500 字被拒绝；同 `request_id` 换原因、或范围申请命中已裁决的历史 `request_id` 时显式冲突；代归档同时把该实例的待裁决申请置为已取代，响应只回传治理事实；治理事实只在代归档审计不早于当前归档时间时回显代归档人。已归档实例不能再刷新范围。
- 组织范围端点的错误映射显式区分工作区级 404（`bot_forbidden`）、科研模块未启用（`plane_unavailable`）与小组越权（`bot_forbidden` + `details.denied`），不再把工作区级 404 报成实例不存在。
- 前端：Bot 列表页新增「实例治理」入口，与「范围审批」共用同一次权限判定；按显式实例 ID 读取治理事实，并按服务端事实提供「刷新范围」与「代为归档」，审批列表每一行也能直接跳到治理面板。代归档原因必填且限 500 字、二次确认；成功后采用代归档响应里的治理事实，缺失时重读，仍读不到则标记过期并禁用动作。创建对话框、设置面板与草稿卡显示行政人员提示；候选项读取失败不再伪装成「小组为空」；只所属、读不到成员名单的小组不再显示成「0 人」。
- 版本说明：0.x 阶段按次版本承载不兼容变更，本次不升 1.0.0。
- 决策见 [常驻 Bot 可见范围治理、审批与主 PI 代归档](./decisions/implemented/2026-12-30-bot-scope-governance-and-admin-archive.md)。

## v0.34.0.dev2

### 常驻 Bot 授权并发超限可重试

- Plane 实例并发授权超限（`grant_in_flight`）不再把事项永久关闭为失败：新增稳定错误码 `bot_grant_in_flight`（HTTP 409），回滚本次未提交的事项、状态与幂等源键后原样返回，事项保持可重试（接受建议回到建议态，派发、重跑与无值守不留事项）。其余授权失败仍按 `failed` 收敛并提交。
- 409 按 Plane 响应体的 `code` 分派：`bot_request_conflict` 原样透出，未知 409 仍按 `bot_run_busy` 处理（不再表示 Plane 并发授权超限），事项按失败收敛。
- 事件触发在同一会话里遇到可重试授权失败后，后续实例仍能起跑并各自记账；无数据库迁移。
- Plane 侧统一待办不再收录已关闭且无待审记忆修订的 Bot 事项，失败只在 Bot 面板与通知渠道可见（待 Plane 侧发布后生效）。
- 决策见 [已关闭 Bot 事项退出统一待办与授权并发超限可重试](./decisions/proposed/2026-12-30-bot-closed-todo-and-retryable-grant.md)。

## v0.34.0.dev1

### 常驻 Bot 可见范围治理、审批与主 PI 代归档

- 团队 Bot 的可见范围改为引用 Plane 科研小组或「全员可见」，部门与成员名单载荷不再接受（兼容性变化：仍提交旧名单的调用方会收到 `bot_scope_invalid`）。普通成员只能直接生效自己担任 `OWNER`、`PI` 或 `UNIT_ADMIN` 的小组；超出范围与全员可见先落成待审批申请，批准前只有 owner 可见。
- 版本说明：0.x 阶段按次版本承载不兼容变更；本次只影响仍提交旧部门与成员名单载荷的调用方，随本版本同步改造的前端不再发送该载荷。
- 只有主 PI、Plane 研究管理员与 Synlora 超级管理员能批准或驳回申请、直接创建全员可见实例，并可按显式实例 ID 代 owner 归档（必填原因、写审计、不可代为重新启用）。owner 在 Bot 设置里看到生效范围、待审批状态与代归档原因。
- 范围按快照判定并需要显式刷新，超过 7 天在派发前实时复核，复核失败拒绝派发；全员范围只覆盖与该 Plane 工作区已关联的 Synlora 账号。业务库升到 v25，新增范围列与 `bot_scope_approval_requests`。
- Bot 列表页新增「范围审批」入口与面板；不带工作区参数时按账号已关联的 Plane 工作区逐个判定权限。
- 通知按实例同意投递的 Plane 侧改动（同意开关、三渠道过滤、待办去回落）随 Plane 仓库发布，未部署到 92 与 93。
- 决策见 [常驻 Bot 可见范围治理、审批与主 PI 代归档](./decisions/implemented/2026-12-30-bot-scope-governance-and-admin-archive.md) 与 [常驻 Bot 通知与待办按实例同意投递](./decisions/implemented/2026-12-30-bot-notification-recipient-consent.md)。

## v0.33.0.dev1

### 常驻 Bot 对话的结构化回复与阅读体验

- `plane-agent-result.v1` 允许 `findings` 结果额外携带可选 `report.markdown` 正文；Plane 常驻 Bot 事项流接受该组合并在校验前丢弃正文，定时计划读取方保持严格；Plane 镜像与通知不保存正文，Synlora 事项结果仍保存整封信封。
- Synlora Bot 页与 Plane Dock 的对话回复改为「结论 + markdown 正文 + 发现卡片 + 依据 + 可展开过程」；正文超过 20000 字符截断并提示，跨源图片与链接降级为文本，可执行预览省略。
- 课题巡检、实验记录巡检与 GFZ 巡检三个预置的人设默认不写正文，只有派发运行规则放开可选 `report.markdown`，全部已发布人设已登记、旧环境在下次启动时升级；非人工派发运行在投影终态时剥离 `findings` 附带的正文，`plane-alert-judge` 与声明为 `report` 的分支不受影响。
- 已在 92 用真实运行与页面验证：人工派发的巡检回复带 markdown 正文（含表格）、发现卡片与依据，Synlora Bot 页与 Plane Dock 渲染一致，依据 chips 不可点击。
- 决策见 [常驻 Bot 对话的结构化回复与阅读体验](./decisions/implemented/2026-12-30-bot-chat-structured-reply.md)。

## v0.32.0.dev2

### 常驻 Bot 创建后侧栏列表自动刷新

- 创建或启用常驻 Bot 后侧栏「常驻 Bot」列表立即出现新条目，不再需要整页刷新；市场「启用 Bot」与两处「草稿已应用」入口在跳转前强制刷新列表。
- 侧栏刷新失败时保留旧列表（列表为空时显示重试入口），仍可进入新实例详情；智能体副本不刷新常驻 Bot 列表。
- 决策见 [常驻 Bot 创建后侧栏列表自动刷新](./decisions/implemented/2026-12-30-bot-list-refresh-after-create.md)。

## v0.32.0.dev1

### 阶段评估观测与材料批读取消

- `token_usage` 新增 `model_wall_ms`，覆盖模型请求到完整响应返回的墙钟（含首输出前等待）；Plane MCP 数值计时写入白名单化 Tool artifact，不进入模型正文。
- Run 取消会取消在途材料批读 HTTP 请求；不新增模型调用、全局执行队列或 Run 状态。
- 阶段评估紧凑输出与材料批读契约由 Plane `15.17.0` 拥有；无数据库迁移。
- 决策见 [模型墙钟与 Plane 材料读取观测](./decisions/implemented/2026-12-29-stage-evaluation-observability-and-bounded-tools.md)。

## v0.31.0.dev1

### Plane 交互式周报与评估工作流契约

- Plane 页面上下文升级为 `agent-page-context.v2`，附带版本化页面帮助 `plane-page-help.v1` 与周报看板/详情快照；Synlora 按数据渲染，不硬编码产品规则。
- 周报页面的普通交互会话复用当前用户有效的个人周报连接：令牌只经请求头进入 Synlora 并写入 Redis，不进入运行元数据；`execute_weekly_report_operation` 继续进入人工审批，Bot 运行的封闭工具面不变。
- 研究评估运行携带版本化 workflow 契约（`workflow_key`/`workflow_version`/`input_version`/`output_contract_version`）；Plane 的 `plane_read_resource` 支持 `resource_ids` 批量读取材料，评估输出可省略固定判据标题并由 Plane 补齐。
- 决策与验证见 [Plane 交互式周报、页面帮助与评估工作流契约](./decisions/implemented/2026-12-29-plane-runtime-context-and-workflow-contract.md)。

### Agent 工具结果、公开网页读取与等待态

- 大型工具结果通过受管引用交给始终可见的只读 `read_tool_result` 按文本行或 JSON 记录分页续读，不再要求模型用 `execute` 或脚本解析沙盒文件；上下文压缩后的归档同样给出该入口。
- 启用搜索能力时同时装配受控的 `web_fetch`：只读取无需登录的公网 HTTP(S) 页面，拒绝私网、云元数据、凭据、非标准端口和二进制内容，不解析 PDF；研究类内置 Skill 改用 `web_fetch`，不再以 `execute` + `curl` 绕过。
- 同一 Run 内相同工具调用因相同原因连续失败两次后，运行时在执行前拦截第三次调用；成功调用会清除对应指纹，参数和原始报错不进入指纹元数据。
- 模型审计新增首个文本增量耗时 `first_text_delta_ms`；对话等待态显示当前执行工具，长任务提示可离开页面并在后台继续，不新增 Run 状态或 SSE 协议。
- 决策与验证见 [Agent 工具执行结果与失败收口](./decisions/implemented/2026-12-29-agent-tool-execution-contracts.md)。

### 工作区市场最小闭环

- 恢复一个面向工作区内的“市场”，同时承载智能体与常驻 Bot；模板库不再作为独立发现入口，显式模板显示为官方作品。
- 官方 Bot 预置在启动初始化后同步到市场并直接创建引用原声明的实例，保留固定角色与审批规则；市场“使用”只创建个人结果，工作区实例仍走统一创建流程。
- 分享保存不可变修订，来源修改不会直接影响已发布版本；作者可以更新元数据、明确发布新版本或取消分享。
- 智能体使用后得到可继续编辑的独立副本，常驻 Bot 使用后得到没有历史记忆和自动化批准的个人实例；资源权限在使用时由后端重新校验。
- 首期只有指定成员、部门和当前工作区三档范围，不引入公开市场、审核队列、评分或实时共同编辑。决策见[工作区市场最小闭环](./decisions/implemented/2026-12-29-market-minimal-loop.md)。

### Plane 兼容主对话读取

- 新增只读 `GET /api/v1/bots/{instance_id}/chat?limit=50`，直接复用既有主对话服务，按当前用户的 `DISPATCH` 事项正序返回私密轮次。
- 兼容面沿用当前用户认证与隔离规则，不合并其他成员事项、自动化或隐藏运行内容，不新增消息表、写接口或数据库迁移。
- 决策与验证见[常驻 Bot 主对话的 Plane 兼容读取面](./decisions/implemented/2026-12-29-bot-chat-compat.md)。

### 常驻 Bot 统一创建与初始化

- 「新建 Bot」先选择对话创建或配置创建；配置创建可复用已发布模板、导入无 Bot 声明的普通对话智能体，或从常用职责新建专用智能体。对话草稿、模板与直接配置最终进入同一份完整配置和确认页。
- 初始化一次覆盖资料与头像、能力、可见性、审批、自动化与记忆、并发和每日限额、通知升级及高级运行参数；模板初始化保留自身的记忆与通知默认值。
- 常驻 Bot 管理页改为与对话智能体一致的卡片网格，工作约定默认折叠；侧栏入口统一为「智能体扩展」。普通新 Bot（含未被固定规则锁定的模板实例）默认「完全允许」，周报正式提交等固定规则继续锁定为「关键审批」。
- 导入现有智能体只接受没有 Bot 声明的普通智能体，复制其能力配置并按当前权限重新校验，不修改来源。决策与验证见[常驻 Bot 统一创建与完整初始化](./decisions/implemented/2026-12-29-bot-unified-creation.md)。

### 智能体与 Bot 入口收口

- Bot 详情页头只保留“工作区”和对象级“更多”，刷新与设置收进菜单；桌面不再重复显示工作区关闭按钮，移动端抽屉继续保留关闭与焦点归还。
- 侧栏 Bot 分组进入协作总览，总览与管理页共用“新建 Bot”，管理卡不再重复“打开对话”；已移除实例保留独立恢复入口，市场继续承接模板详情和个人独立实例创建，工作区实例在已选工作区上下文中从模板创建。
- 决策与验证见[智能体与 Bot 的入口归属](./decisions/implemented/2026-12-29-agent-bot-navigation-ownership.md)。

### 手机端导航与 Bot 工作区适配

- 手机导航改为全宽单滚动区，管理页签保持单行浏览，Bot 列表与详情优先展示身份、状态和主要操作；职责与工作约定按需展开。
- Bot 工作区改为全屏面板，手机上避免输入框聚焦缩放，并在矮横屏下为消息区保留空间。决策与验证见[手机端导航与 Bot 工作区响应式适配](./decisions/implemented/2026-12-29-mobile-responsive-navigation-and-bots.md)。

## v0.30.0.dev1

### 工作区 Bot 配置与生命周期统一

- 模板库可按工作区上架，Bot 设置展示当前工作区、实时管理员状态与提问范围，并提供上架、暂停、恢复、下架与重新上架；失去管理员身份的绑定所有者只读保留自己的绑定。
- 新增 `bot_workspace_operations` 操作账本（business schema v23）：上架分两阶段、下架分三阶段并支持 `REVOKING` 阻断，稳定 `request_id` 与绑定版本校验可恢复中断和响应丢失，同一工作区的另一位实时管理员可接续未完成操作。
- 工作区访问改为专用绑定命令：`/bind` 与原生更新接口拒绝直接修改 `plane_workspace`、`ask_scope`、`ask_user_ids`、工作区可见性与工作区实例状态；每次命令与重放都实时校验 Plane 工作区管理员。
- 通知快照移除 `channels`：只保留 `recipients`、`escalation` 与 `limits`，站内、邮件与 Webhook 投递渠道统一由 Plane「工作区设置 › 通知」的 `WorkspaceBotNotificationPolicy` 控制。
- 迁移：启动时自动应用 business v23（新增工作区操作账本表），不修改既有实例；配套 Plane `15.15.0`。决策见 [工作区 Bot 配置统一到 Synlora](./decisions/implemented/2026-12-28-workspace-bot-config-migration.md)。

## v0.29.0.dev1

### 常驻 Bot 定义修订历史

- 新增 `bot_definition_revisions` 表（business schema v22）：按 Agent 记录每次已发布声明的修订哈希、快照与来源；创建实例、修改自建 Bot 定义时幂等落库，查询修订列表时对尚未落库的当前发布补记一次。
- 新增 `GET /api/v1/bots/definitions/{bot_slug}/revisions`、`GET /api/v1/bots/definitions/{bot_slug}/revisions/{revision}` 与 `POST /api/v1/bots/{instance_id}/definition/upgrade`：实例可钉住到某个已发布修订（升级或回滚），按 `request_id` 幂等、按实例 `revision` 乐观并发，未知修订返回 `bot_definition_revision_not_found`。
- 实例详情新增 `latest_manifest_revision`（目录当前发布修订）与 `definition_pinned`（实例是否停在旧修订）；旧消费端可忽略这两个字段。
- 迁移：启动时自动应用 business v22（新增定义修订表），不修改既有实例快照；配套 Plane 15.14.0。

## v0.28.0.dev2

### 常驻 Bot 幂等并发与总览空态修复

- 派发、回答、接受建议、关闭、重跑与自动化立即运行按调用方和载荷校验幂等，重放不重新起跑、不恢复终态、不重复追加事件；回答、接受建议与关闭使用事项行锁串行化，并为接受建议与重跑补齐用户及实例并发限制。
- 工作区 `authorize-ask` 合并为批量请求，Bot 列表只投影仍在运行的事项。
- 跨 Bot 总览在仍有后续游标时显示「前几页暂无可显示的事项」与继续查找，游标耗尽后才展示终态空文案，并保留头像、键盘入口和单一主操作。
- 真实 PostgreSQL 回归与 Edge 浏览器夹具覆盖并发冲突、幂等重放和连续空页；无数据库迁移，配套 Plane `15.6.1`。

## v0.28.0.dev1

### 常驻 Bot 同事式协作（Phase 0–3）

- 新增跨 Bot 总览 `GET /api/bots/overview/items`（兼容 `/api/v1/bots/overview/items`）：只读聚合当前用户可见实例的待你处理与进行中事项，支持状态过滤、游标分页、深链聚焦与返回恢复；工作区实例仍逐项校验 Plane 授权，Plane 不可达时显式失败。
- 单 Bot 空间补齐工作约定、首任务与完成标准、状态回执、可读工作时间线、可读依据与技术详情；15 秒静默刷新在页面隐藏时暂停，失败保留已加载内容，有未保存草稿时不覆盖输入。
- 夜间整理改为追加待审修订，确认前不覆盖当前生效正文，也不进入运行注入；记忆页提供待审 diff、应用/退回、历史版本对比、草稿保护与过期冲突刷新。升级前已生效的整理修订显示「已生效 · 待确认」，只允许确认收敛。
- 自动化在启用态修改时重新校验目录批准、实例 `ACTIVE` 与四处看看/夜间整理开关；模板库展示来源、语义化版本和治理规则，启用确认明确只创建独立实例且不会自动运行。
- `GET /memory` 增加 `pending_review_revision`，修订详情增加 `pending`、`previous_revision`、`previous_content`，`POST /memory/review` 支持应用与退回；无数据库迁移，旧消费端可忽略新增字段。
- 登记 `administrative.read` 工具档位并新增 `plane-gfz-patrol` 官方预置模板：默认每天 09:00（Asia/Shanghai）巡检行政项目，只展开行政项目只读工具，实际数据范围仍由 Plane 成员资格与 `authorize-run` 收窄。
- 决策见[同事式协作 Phase 1](./decisions/implemented/2026-12-28-bot-collaboration-phase1.md)、[Phase 2](./decisions/implemented/2026-12-28-bot-collaboration-phase2.md)、[Phase 3](./decisions/implemented/2026-12-28-bot-collaboration-phase3.md) 与 [行政项目只读档位](./decisions/implemented/2026-12-28-mcp-administrative-read-tier.md)。

## v0.27.0.dev1

### 常驻 Bot 自动接入与入口合并

- 已绑定 Plane 的用户在 Synlora 创建依赖 Plane 角色或工具档位的个人/团队 Bot 时，自动继承唯一 Plane 工作区并调用 Plane `bind`；通用 Bot 不自动接入，多工作区、未绑定或 Plane 不可达时保持未接入。
- 新增 `POST /api/bots/{instance_id}/attach-workspace/` 与 `GET /api/bots/plane-workspaces/`；存量未接入实例可在 Bot 页一键接入，多工作区账号先选择工作区。
- 接入工作区仅由实例所有者发起，保留暂停状态，并在绑定后同步事件订阅。
- `GET /api/bots` 增加 `plane_account_linked`，侧栏与 Bot 页据此显示「未接入 Plane」提示。
- 侧栏合并为单一「智能体」入口，内部分对话智能体、常驻 Bot、模型供应商与定时任务；保留 Bot 快速列表与「模板库/新建 Bot」。
- 周报 Bot 的 `automation_state=none` 时隐藏自动化页签；设置页显示「周报正式提交始终需要审批」。

### Bot 主对话与设置模块

- Bot 首页改为对话优先：主对话直接展示当前用户与实例的派发轮次，输入区直接发送；事项、自动化、记忆与运行收进可收起的右侧工作区，窄屏使用支持焦点圈定和 Escape 关闭的抽屉。
- 新增 `GET /api/bots/{instance_id}/chat`，由服务端按当前用户隔离 `DISPATCH` 事项；后续轮次只承接最近六个已完成轮次的用户原文与最终摘要，不携带工具过程或他人的事项。
- Bot 设置拆成六个独立模块，每个模块只保存本模块字段；周报 Bot 的审批模式保持锁定，通知切换模式后清理不再适用的旧角色。
- 验证见[主对话优先与设置模块化](./decisions/implemented/2026-12-28-bot-chat-first-and-settings.md)。

## v0.26.0.dev1

### 专用个人周报 Bot

- 模板库新增「个人周报」：只发布人工派发，默认 `save_draft`，`read` 只读，显式 `submit` 才正式提交；周期只限本周与上周。
- Plane 的单次周报令牌只进入带 TTL 的 Redis，不进入 `origin_metadata`、事项或日志；工具面固定为上下文、准备、执行与恢复，执行强制经过工具审批。
- 周报正文继续由 Plane 的 revision、不可变提案、正式快照和审计拥有；模型只能使用用户工作说明与本次授权材料，材料不足时提问。
- `authorize-run` 新增可选 `weekly_report` 契约块；旧 Plane 与旧 Synlora 不受影响。本版本无数据库迁移。
- 93 已按授权备份并部署，配合 Plane `15.4.1` 完成默认草稿与显式正式提交：正式快照 `SUBMITTED/v1`，两次真实工具审批均 `readback=verified`，同键重放不重复，授权与连接全部结算。真实链路 `34/34`、浏览器 `103/103`、控制台错误 `0`；完整证据见 Plane `docs/verification/weekly-report-bot-93-20261227/README.md`，M4 一周观察窗口仍未结束。
- 决策见 [专用周报 Bot 接入既有周报 MCP](./decisions/implemented/2026-12-27-weekly-report-bot.md)。

## v0.25.0.dev2

### 常驻 Bot 取消后的授权结算修复

- 人工关闭运行中的事项、直接取消运行或决策过期自动取消时，取消入口立即登记 `cancelled` grant 结算；事项先关闭不再导致 Plane grant 与 MCP 连接只能等待 TTL。
- 结算仍复用既有 `settle:<run_grant_id>` 幂等 outbox，不新增表、状态或配置；没有 Plane grant 的实例保持原行为。
- 真实 PostgreSQL 回归覆盖普通取消与决策过期取消；M4 一周观察窗口仍在进行，本版本不宣称观察通过。
- 决策见 [常驻 Bot 取消后的授权结算](./decisions/implemented/2026-12-27-resident-bots-cancel-settlement.md)。

### Synlora 事项深链修复

- 打开已关闭事项，或聚焦事项在当前页转为已关闭时，自动展开「已关闭」分组与运行过程，不再只更新地址栏而看不到目标事项。
- 组件测试覆盖首次加载、路由聚焦与原地关闭三个入口；93 真实页面覆盖 Plane/Synlora 深链、浅/深色与三组视口。

## v0.25.0.dev1

### 常驻 Bot 起跑失败与关闭语义修复

- 起跑失败：`dispatch`、`accept`、`rerun` 与自动化 `run-now` 在运行创建失败时不再只返回 422 并留下看不见的已关闭事项；改为 `201` 返回该事项，事项为 `CLOSED/failed`，并在响应与事项读取上带 `start_failed: true` 与稳定 `error_code`。同一 `request_id` 重放仍返回同一失败事项。
- 错误码：`chat_model_not_found`、`model_not_accessible` 等上游带 `code` 的业务错误原样保留并沿用其 HTTP 状态，不再拍扁成 `bot_invalid_request`；未知内部错误使用 `bot_run_start_failed` 并只记录服务端日志。
- 重复关闭：对已关闭事项发起新的关闭请求返回 `409 bot_item_already_closed`，首次 `close_note` 不被覆盖；同一 `request_id` 的重放仍返回原事项。
- 契约：`bot-item.v1` 新增可选 `start_failed` 与 `error_code`；`item.closed` 事件在关闭动作带 `request_id` 时携带该字段，用于区分重放与新请求。
- 升级：business schema v19 → v20，为 `bot_items` 补 `start_error_code`；真实 PostgreSQL 迁移测试覆盖 v15 → v20，重复执行幂等。
- 边界：M4 一周观察窗口仍在进行，本版本不宣称观察通过。
- 决策见 [常驻 Bot 起跑失败与重复关闭](./decisions/implemented/2026-12-27-resident-bots-start-failure-and-close.md)。

## v0.24.0.dev2

### 常驻 Bot M5 收尾

- 事项：`bot-item.v1` 新增可选 `done_means` 与 `close_note`。派发时写完成标准，关闭时写关闭说明；`item.created` 与 `item.closed` 事件携带同名字段，Plane 镜像与两端界面同步展示。
- 表单：Bot 首页派发可直接填写完成标准；忽略/取消事项时内联填写关闭说明。两端均提供相同入口，空值不发送字段。
- 观测：Plane 可通过服务端 `/api/v1/bots/observability` 读取本端全局指标，形成与 Plane 本地授权/投递/grant 的统一只读视图；模型用量窗口改为 `finished_at`，与运行失败率口径一致。
- 升级：business schema v18 → v19，为 `bot_items` 补 `done_means`、`close_note`；真实 PostgreSQL 测试覆盖 v15 → v19 全链路，重复执行幂等。
- 边界：M4 一周观察窗口仍在进行；本版本不宣称观察通过。
- 部署：92 从 business `18` 升到 `19`，93 从 `0.21.0.dev6` 停机迁移到 `0.24.0.dev2`（business `15 → 19`）；两端均先备份并校验，93 首次构建因 `ghcr.io` 代理重置在数据库迁移前失败，回滚旧版本恢复服务后用镜像源重试成功。存量非主助手会话按 M3 设计只读归档。
- 决策见 [常驻 Bot M5 收尾](./decisions/implemented/2026-12-26-resident-bots-m5-followup.md)。

## v0.24.0.dev1

### 常驻 Bot M5

- 声明回填：新增 `python -m yuxi.services.bot_backfill`，默认 dry-run，`--apply` 只补缺失字段并输出报告。`purpose` 取描述或名称，空描述/截断写 `purpose_pending`；头像、入口和能力从存量图标与 v1 清单确定性派生。预置转带版本模板，`installed_from` 副本保持独立；已有字段和原始配置不删除。
- 旧计划迁移：`import-plans` 按稳定 `plan_id`、幂等键和摘要创建个人实例与 `SCHEDULE` 自动化，单项保存点保证失败无半成品，重复或部分失败重试不重复创建。导入只登记绑定 outbox，不启动运行、不取 Plane grant；新增 rollback 端点，只暂停实例并停用自动化。
- 市场退场：旧市场接口固定返回 `410 agent_market_retired` 与 `Deprecation: true`；`config_json.market` 不再参与目录、保存、模板与授权，原值保留供回滚。模板库只发布显式模板，已安装副本继续独立管理。
- 观测与告警：新增管理员观测接口、v1 服务端只读聚合、人工派发抽检、长期 `PENDING_BINDING` 状态与阈值切换日志；模型用量按实例、来源和是否无值守拆分。新增 `SYNLORA_BOT_OBSERVATION_WINDOW_HOURS` 与 `SYNLORA_BOT_PENDING_BINDING_ALERT_SECONDS`。
- 升级：business schema v17 → v18，创建计划导入请求/映射、人工抽检与告警状态表；重复执行幂等，不删除旧表、旧计划或历史。旧市场和新的不兼容边界要求按 `0.24` 升级，回滚使用前一发布与备份。
- 边界：M4 一周观察窗口仍在进行，本版本不宣称其通过。本版本成文时未部署 93；后续 `0.24.0.dev2` 已按授权完成 92/93 部署，见上条。

## v0.23.0.dev1

### 常驻 Bot M4

- 周期：工作日、多星期与 IANA 时区继续可用；新增 `times` 表达一天多个明确时点，四处看看默认工作日 `08:00/12:00/16:00/20:00`，夜间记忆整理默认每天 03:00 后等实例空闲。开启对应开关且没有同类自动化时自动生成默认项。
- 事件：`chain_ids/project_ids/statuses/severity` 两侧统一校验与匹配；Plane 订阅整体替换、HMAC 投递、退避重试与对账继续生效；24 小时内并发重复事件用数据库锁和事项去重收敛，事件风暴受每日配额、实例并发与单用户 5 并发约束。
- 自动化：四处看看保持只读并在无发现时直接完成，24 小时内重复建议转为 `CLOSED(superseded)`；夜间整理无工具、不取 Plane grant，只装配空工具面。
- 记忆：`memory.updated` 事件补充 `author_kind`（修订列自 M1 已存在），新增 `memory.reviewed` 事件与 `/memory/review` 端点；确认审阅、后续新修订（人工或 Bot 写入）或撤销都会清除待审状态。
- 通知：Plane 按收件人应用每日上限与冷却，无发现不提醒，失败与超时按规则通知或升级；记忆待审只通知 owner，收件箱只对 owner 与管理员可见。
- 兼容：新增字段与事件在同一 v1 文档内扩展，两端契约快照同步更新；严格按旧 schema 校验的消费端需同步升级；v1 无法表达的周期仍不发布定时入口。本版本无数据库迁移。

## v0.22.0.dev1

### 功能

- 常驻 Bot M1：契约与底座，不含界面。`agents` 记录的 `config_json.bot` 即 Bot 声明；目录（`GET /api/agent`）同时发布 `bot` 与 `automation_state`。声明自动化但不满足无人值守约束的整条不发布，自建未批准只发布对话入口；工作日与多星期周期在 v1 清单无法表达时省略 `schedule` 与 `task`，旧 Plane 继续按 v1 清单工作。
- 常驻 Bot M2：课题巡检消费 Plane 预计算的变更链与窗口；Bot 首页按待你处理、进行中、建议、计划、已关闭展示事项与决策卡，支持回答、忽略、重跑和查看运行过程；运行、审批与重跑继续绑定真实事项账本。
- 常驻 Bot M3：侧栏与 Bot 首页补齐自动化、记忆修订、运行和精简设置；模板库替换市场，支持 24 个内置头像与 PNG/SVG/JPG 上传；主助手可用 `bot_draft` 生成不落库草稿卡，确认后原子创建 Agent 与实例；实例可见性、团队、谁能问、定义与高级参数、记忆和自动化进入统一管理面。
- 主会话与派发：主对话固定主助手，不再按智能体切换；`@Bot` 只插入派发标记，由主助手调用 `bot_start`；M3 前创建的旧智能体会话只读回放，M3 后新建的程序化直连线程仍可供既有 run API 使用。
- 账本：实例、事项、事项事件、自动化、记忆、记忆修订、对外调用队列七张表，业务 schema 升到 v16；`agent_runs.run_type` 增加 `bot`。启用实例时向 Plane `bind`，运行前向 Plane `authorize-run` 取只读 grant，终态回调 `settle`；对 Plane 的失败调用进 `bot_outbox_calls` 按 60 秒重试，`bind` 10 次失败后实例转 `INVALID(binding_revoked)`。
- 一等运行：主会话用 `bot_start`、`bot_await`、`bot_status`、`bot_cancel` 派发，不切换智能体；Bot 运行有独立会话、Workdir 与 runtime scope，可提问（`needs_you`）与续跑。无值守运行只装配 Plane 注入的只读工具、以启用者身份授权，不提问不审批；运行创建失败一律把事项收敛为 `CLOSED(failed)`。
- 调度与事件：定时自动化按到期领取；`POST /api/v1/bot-triggers` 接收 Plane 的事件推送（HMAC 签名，密钥 `PLANE_BOT_TRIGGER_SECRET` 缺省复用 `PLANE_SERVICE_TOKEN`），按订阅匹配并去重后起事件运行。「四处看看」在 M1 落地为 `SUGGESTED` 事项。
- 记忆与草稿：实例级 Markdown 记忆只追加修订，可撤销到指定修订；`POST /api/bots/drafts` 生成 30 分钟 Redis 草稿。
- 接口：原生 `/api/bots`（实例、模板库、草稿、事项与决策、运行、自动化、记忆）与 v1 兼容 `/api/v1/bots*`、`/api/v1/bot-items*`、`/api/v1/bot-runs*`、`/api/v1/bot-triggers`。总开关 `SYNLORA_BOTS_ENABLED`（默认开）关闭时不下发 `bot`、不收触发、Bot 端点返回 404。
- 预置 `plane-topic-patrol` 与 `plane-alert-judge` 带 Bot 声明。

### 边界

- 升级含 schema 迁移（business v15 → v17）：M1 创建 Bot 账本并升到 v16，M2 为实例补通知配置列并升到 v17；M3 不再改 schema。开发环境先停 `api` 与 `worker` 再更新代码，`docker compose up -d api worker` 会先跑 `storage-migrator`；`scripts/deploy.sh test` 会拒绝 schema 不一致的日常更新。
- 目录可见性与 `authorize-ask` 的 30 秒缓存按进程生效，多 worker 之间可能各自缓存；只影响可见性延迟，不影响授权。
- 决策见 [常驻 Bot M1](./decisions/implemented/2026-12-25-resident-bots-m1.md) 与 [常驻 Bot M3](./decisions/implemented/2026-12-25-resident-bots-m3.md)；92 实例验收与真实模型下的运行见验收记录。

## v0.21.0.dev6

### 优化

- 智能体市场与「我的」卡片：能力摘要改为一行纯文字计数，去掉每项前的图标；子智能体行只留头像链与名字，不再写「可派发」；卡片底部不再显示安装量，安装量保留在详情抽屉里。分类筛选只列出有智能体的分类。
- 「我的」页卡片的共享范围徽标改为「共享：只读全局」「共享：只读用户(1)」「仅自己」，避免「只读全局」被误读成能力上的只读。
- 市场详情抽屉的「能力」从一组带边框标签改为一段文字。
- 编辑弹窗「能力清单」：没有定时入口保存权限的用户不再看到那个开关，只保留一句说明；参数表单和入口提示默认收起，标题带计数；去掉开关下的副标题说明。
- 纯前端调整，接口与数据不变。

## v0.21.0.dev5

### 功能

- 智能体市场：复用共享范围，不加表。每个智能体带 `market: {status, category}`（存 `config_json.market`），普通用户在「我的」里「申请上架」，管理员在「市场」页签顶部看到待审横幅并「通过」（状态 `published` + 共享范围全局）或「拒绝」（必填原因）。市场只列已上架且全局的智能体，支持分类筛选、搜索、仅可定时。「安装」把已上架的智能体复制一份到我名下：副本私有、剥掉市场状态与定时入口、记 `installed_from`，可自由修改，不跟随原版更新。六个接口：`GET /api/agent/market`、`GET /api/agent/market/pending`、`POST /api/agent/{slug}/market/{submit,approve,reject}`、`POST /api/agent/{slug}/install`；每步写 `OperationLog`。
- 能力摘要：`GET /api/agent` 与 `GET /api/agent/{slug}` 的每个主智能体带派生的 `capability_summary`（工具、技能、子智能体、知识库数量、基础工具、只读标记），按已保存配置与请求者可见范围解析；它只描述，不授权。智能体列表卡片、「我的」和市场都用它显示一行能力计数与可派发的子智能体头像链。
- 编辑弹窗新增「能力清单」分组（仅自建主智能体的管理者可编辑）：对话 / 定时入口开关、定时默认值、参数表单、入口提示，表单化编辑清单，不再需要直接写 `config_json.manifest`。定时入口只对平台管理员开放；预置的清单由代码拥有，分组不显示。
- 普通成员进入「智能体」页默认落到「市场」页签。

### 边界

- `capability_summary` 只承诺「按保存配置」，运行时还会合并 Skill 依赖工具和 Plane 注入工具，不保证与实际装配一致。
- 上架审核没有通知，管理员靠市场页常驻的待审横幅发现。
- 决策见[智能体市场与能力摘要](./decisions/implemented/2026-12-21-agent-market-and-capability-summary.md)。

## v0.21.0.dev2

### 功能

- 智能体清单：`GET /api/agent` 为每个可见智能体返回 `manifest`，声明对话或后台任务入口、所需的只读工具档位和预置任务角色。预置 `plane-alert-judge` 发布 `research_alert.action_match` 角色。预置 `slug` 由代码保留，自建智能体使用预置 `slug` 时改用其他 `slug`。
- 智能体目录带来源：`GET /api/agent` 的每个条目新增 `origin`，启动登记且未被改配的预置是 `preset`，自建（含同名自建记录）是 `custom`，供 Plane 的 Agent Dock 标出来源。
- 科研后台授权按清单角色匹配：`SYSTEM_AUTOMATION` 会话在创建、提交和 worker 准备执行时，要求实际智能体是声明了 grant 对应角色的可信预置，且配置满足无人值守约束（`ChatbotAgent` 主智能体，工具、技能、预加载技能、子智能体、MCP、知识库为空或缺省）。跨工作区、同名自建记录和让预置不再满足约束的配置都会被拒绝；worker 校验失败时 run 以 `failed` 收尾，`error_type` 为 `manifest_persist_failed`。

- 系统委托身份可读目录：`GET /api/agent` 对 Plane 的系统委托身份放行，供它按清单角色匹配内置自动化的候选；其余 `/api/agent/*` 对该身份仍返回 403。
- 判定预置输出标准信封：`plane-alert-judge` 的人设升到 v4，输入是 `plane-agent-task.v1` 任务信封，输出是 `plane-agent-result.v1` 结果信封（`findings`），顶层字段限定为 `schema`、`task`、`run_id`、`summary`、`findings`（测试环境实例验收发现真实模型会把旧版顶层字段写进信封）。已落库的预置在下次启动时升级，管理员改过的人设不覆盖。
- 自建后台任务：平台管理员可以给满足无人值守约束的自建智能体发布 `schedule`，目录带出定时入口和 `params_schema`；其他管理者保存时返回 422，占用内置自动化角色一律拒绝。存量声明没有批准标记，仍按对话入口发布。提交和执行前都会复查无人值守约束，改配后的运行不执行。
- 课题巡检预置：新增代码拥有的 `plane-topic-patrol`，发布对话与定时两个入口，角色 `research.topic_patrol`；人设只巡检回看窗口内有事件的科研链并限制每条链读取的阶段数，`params_schema` 暴露回看天数与阶段上限。自建智能体不能占用该角色。
- 定时运行只装配 Plane 注入的只读工具：`POST /api/v1/sessions` 新增 `surface`（`chat` 对话、`schedule` 定时，缺省 `chat`），Plane 的 Dock 定时计划按 `schedule` 创建会话。这类会话的运行不注册任何本地工具（命令执行、文件读写、交付、记忆、待办、提问），只装配 Plane 统一 MCP 的只读工具；创建、提交、执行前三处核对智能体当前仍发布 `schedule` 入口，否则拒绝。试点验收发现无人值守约束只约束智能体声明的字段，拦不住基础工具集，这一条补上该边界。

### 边界

- Dock 对话会话的装配不变。Plane 侧的定时计划绑定、调度与结果落地见 Plane 仓库 ADR 0004 的 P4/P5。决策见 [发布 Plane 可发现的智能体清单](./decisions/implemented/2026-12-18-plane-agent-manifest.md) 和 [为 Plane 开放任务信封、目录读取与自建定时清单](./decisions/implemented/2026-12-19-plane-agent-task-and-custom-schedule.md)。

### 修复

- 统一模型上下文窗口解析：模型配置 `context_length` > models.dev 供应商目录 > LangChain profile > 全局目录 > 100K。自动压缩阈值、Token 用量快照、overflow 裁剪、模型列表和状态面板使用同一结果；自定义供应商模型（如 GLM 5.4）留空时按目录值生效，不再显示“--”或空圆环。模型列表与配置弹窗显示生效上下文及来源，旧线程刷新时按同一 Run 的 manifest 补齐缺失字段。

## v0.16.0 (2026-12-13)

### 功能

- 科研空间文件预览：`/workspace` 选中数据文件后在右侧详情面板内嵌预览；对话右侧栏文件行提供预览图标并打开全屏预览。支持 PDF、图片、文本/Markdown/CSV/JSON/XML/YAML，docx/pptx/xlsx 经 LibreOffice 转 PDF；外部链接和不支持格式显示提示。
- 新增 `GET /api/v1/plane/data-nodes/<node_id>/preview`：经 Plane 11.78.0 的原件端点读取，逐次 ACL、20 MB 上限、扩展名白名单，并写预览台账与审计。
- 输入框 `@` 弹窗新增「科研空间」分组：可搜索课题、阶段和数据文件，选中后把引用原文插入当前光标；空查询显示前 20 项，搜索最多 50 项。仅当 `PLANE_DATA_REFERENCE_ENABLED` 与 `PLANE_WORKSPACE_TREE_ENABLED` 同时开启时显示，引用开关关闭时不暴露分组。
- 树内新增「批量引用」：勾选多个课题/阶段/文件后一次插入全部引用；`/workspace` 跳到对话，对话右侧栏直接追加到当前输入框。
- 一条消息里有多个引用时，提示词要求 Agent 逐个读取每个引用，不要只处理第一个。

### 配置

- 预览、`@` 引用和批量引用均要求 `PLANE_DATA_REFERENCE_ENABLED` 与 `PLANE_WORKSPACE_TREE_ENABLED` 同时开启；预览依赖 Plane 11.78.0 的内容端点，旧版 Plane 返回明确的升级提示。

### 边界

- 预览上限 20 MB；HTML/SVG/旧版 Office 不提供预览；docx/pptx/xlsx 转换失败返回 `422 plane_preview_unsupported`，其他渲染异常返回 `503 plane_preview_failed`，不再抛 500；不改消息请求模型与持久化结构，无数据库迁移。

## v0.15.0 (2026-12-13)

### 功能

- `/workspace` 侧栏收敛为「科研空间 + 个人空间」两级：个人空间可折叠，收纳全部文件、智能体文件与保存的产物；上传与新建文件夹只在个人空间出现。
- 科研空间范围由 Plane 的 `viewer` 块决定（Plane 11.76.0）：只显示当前用户可打开的范围，仅一个范围时不显示切换条，首次加载前不猜测范围；默认范围沿用 Plane 口径（主 PI → 全组、导师 → 我指导的、其他 → 我的），默认范围不可用时落在最后一个可用范围，并记住上次手动选择。
- 树按阶段重新编组：阶段材料挂到所属阶段，实验外链与实验附件挂到所属实验，其余数据归入固定分组且为空不渲染；未开始且没有材料的阶段折叠成一行；阶段名中文化；行高、字号与右侧元信息对齐侧栏口径，就绪度只显示「仅存储 / AI 可检索 / AI 可读 / 可分析 / 已验证」。新增按课题、负责人、文件名的搜索；`/workspace` 与对话面板共享同一份快照，快照按用户隔离，换号或退出登录时清空。实验附件节点按实验记录的对象 ACL 过滤（Plane 11.76.0）。
- 详情面板按节点类型展示负责人、阶段进度、大小、版本与就绪度，技术 ID 收进折叠区；课题与阶段支持「复制范围引用 / 去对话引用」，可跳转的节点提供「在 Plane 中打开」。
- 对话右上角「文件」入口改名「科研空间」，空会话也可打开；面板只有一个分区时不再重复标题行。
- 引用文本统一带 `node=` 解析句柄：数据节点生成 `[数据: 名称 | node=… | version=…]`，课题与阶段生成 `[课题: 名称 | chain=…]` 与 `[阶段: 名称 | chain=… | stage=…]`；输入框上方新增引用栏，用户消息里的引用渲染为 chip，删除 chip 即移除对应文本。
- 原生对话可解析科研空间引用：已绑定 Plane 的用户在 Synlora 新建的对话里装配 `plane_read_data_node` 与 `plane_list_chain_data` 两个只读工具，经 Plane 服务端点按目标用户重算可见性后读取有界正文；只带 `asset_id + version` 的旧引用按规则拼成 `asset_id:<uuid>` 读取；子智能体与 Plane 发起的会话不装配，后者沿用 MCP 数据工具，提示词只按该会话真正授权的工具描述读法。

### 修复

- 科研空间树请求未把范围、版本与刷新参数编进查询串：此前切换范围后服务端始终返回默认范围的数据，线程级树入口同样受影响。
- 首次进入科研空间时直接采用了服务端按默认参数返回的「我的」，`viewer.default_scope` 没有生效；现在没有记忆范围时会按 Plane 的默认范围重取一次。

### 配置

- 新增 `PLANE_DATA_REFERENCE_ENABLED`（默认关闭，需与 `PLANE_WORKSPACE_TREE_ENABLED` 同时开启）：开启后为已绑定 Plane 的原生对话装配引用工具。依赖 Plane 11.76.0 的树响应 `viewer` 块与 `GET /api/research/workspaces/<id>/synlora/data-nodes/<node_id>/`。
- 新增 `PLANE_WEB_URL`（可选）：浏览器可达的 Plane Web 源，用于「在 Plane 中打开」，缺省回落 `PLANE_BASE_URL` 的源。`GET /api/system/config` 增加只读 `plane_data_reference_enabled` 与 `plane_web_url`。

### 边界

- 范围切换只是界面，越权范围由 Plane 按 ACL 过滤，不放大可见性；外部系统链接只返回元数据。
- 阶段默认隐藏「未开始且没有材料」的阶段，可用「显示未开始阶段」展开；旧版 Plane 不返回 `viewer` 时回落为三个固定范围。

## v0.14.0 (2026-12-12)

### 功能

- 「科研空间」常驻 `/workspace`：左侧导航原「个人空间」改为「科研空间」，页面默认展示 Plane 可见研究树（我的 / 我指导的 / 全组），选中节点可查看详情，数据资产支持「复制引用」与「去对话引用」（跳到对话并预填 mention）；原个人文件管理保留为「个人文件」入口。
- 对话右侧栏的树 scope 改为「对话目录 / 科研空间」，移除「个人空间」文件树；科研空间对所有对话常驻，未绑定 Plane 的账号显示引导空态。
- 新增 `GET /api/v1/plane/research-space`：按当前用户的 Plane 账户绑定读取科研空间树，不依赖具体会话；结果按用户、工作区、scope、`tree_version` 与 depth 缓存，过期时重取最新快照并标记 `stale`。

### 配置

- 依赖 Plane 11.73.0 的只读服务端点 `GET /api/research/workspaces/<workspace_id>/synlora/workspace-tree/`，使用现有共享 `SYNLORA_SERVICE_TOKEN` / `PLANE_SERVICE_TOKEN` 与 `X-Plane-User-ID`；Plane 每次请求重算成员关系与 ACL。
- `PLANE_WORKSPACE_TREE_ENABLED` 继续作为总开关；`GET /api/system/config` 增加只读 `plane_workspace_tree_enabled` 供前端 gating。

### 边界

- v1 取最近一条 Plane 账户绑定，暂不提供多工作区切换；未绑定账号不自动建绑。
- 线程级 `GET /api/v1/plane/workspace-tree` 端点保留，兼容既有 Plane 会话与测试。

## v0.13.0 (2026-12-12)

### 功能

- 私有模型授权与错误诊断收尾：Agent 配置的模型字段必须是当前用户可访问的 chat 模型；定时任务保存时校验 `model_spec`；全局模型状态检查只向管理员回显内部诊断，私有模型所有者保留脱敏后的状态码与错误码。
- 新建对话默认记住当前用户最后一次成功发送使用的模型；偏好按用户隔离保存在浏览器本地，模型不可用时清除并回退智能体默认模型。

### 修复

- `POST /api/chat/call` 的 `meta.model_spec` 为非字符串时返回 422，不再因缓存查找抛 500。
- 私有模型流式调用失败时同样不回显 URL 与响应体。
- 定时任务幂等重放不再因模型下线而重新校验失败。

## v0.12.0 (2026-12-12)

### 功能

- Plane 数据引用从只展示升级为服务端落库：工具结果投影时调用 `plane_record_data_citation`，把回答中的固定资产版本引用写回 Plane；按 `(asset, source)` 幂等，失败只告警不阻塞对话。
- 交付产物回流为 `DATA_PRODUCT`：`present_artifacts` 交付成功后调用 `plane_create_data_product`，用本轮引用作为 `input_asset_ids` 血缘；同一 run 的多个产物按交付 ID 区分。
- 新增需审批的 Plane 写工具装配：`plane_link_data`（绑定数据）与 `plane_request_index`（请求索引）；仍受 `PLANE_WRITE_TOOLS_ENABLED`、会话 `allowed_tools` 与审批中间件约束。

### 配置

- 新增 `PLANE_DATA_BACKFLOW_ENABLED`，默认关闭。开启后服务端用线程 MCP 凭证调用引用落库与产物回流；需要 Plane 连接为动态科研 `read_write`，且 Plane 侧启用 `RESEARCH_MCP_WRITE_ENABLED` 与工作区 `research_mcp_write_enabled`（Plane 11.66.0 起提供对应写工具）。

### 边界

- 访问账本由 Plane 读操作自动写入，Synlora 不重复调用 `plane_record_data_access`；外部 SpecLabOS 引用没有 `asset_revision_id`，不伪造引用。
- 引用与产物回流是旁路：MCP 凭证缺失/过期或 Plane 不可达时跳过并告警，不影响对话与交付状态。

## v0.11.1 (2026-12-12)

### 文档

- 修正决策记录中的 Plane 版本口径：`plane_meta.actor` 角色旗标随 Plane `11.65.0` 提供（此前误写为 `11.64.0`）；旧版本仍回落 `mine`，导师/PI 需手动切换 scope。

## v0.11.0 (2026-12-12)

### 功能

- Plane 会话新增「科研空间」树：AgentPanel 在线程绑定 Plane MCP 且 `PLANE_WORKSPACE_TREE_ENABLED` 开启时增加第三个树 scope，按 Plane 可见范围展示课题、阶段、实验和数据资产，支持「我的 / 我指导的 / 全组」三档范围、版本与过期刷新。
- 回答新增数据引用 chip：从 `plane_read_instrument_data` 与 `plane_get_data_asset` 的工具结果提取引用，在来源面板展示并可复制资产 ID；本版本只展示，不写 Plane 引用或访问账本。
- 选中科研空间资产节点可把 `[数据: ...]` 引用文本带入当前对话。
- `plane_search_data` 加入只读工具前缀，Plane 会话可以装配该工具；写工具仍受 `PLANE_WRITE_TOOLS_ENABLED` 和审批中间件约束。

### 配置

- 新增 `PLANE_WORKSPACE_TREE_ENABLED`，默认关闭；关闭时端点返回 404，新建会话不显示「科研空间」，已有会话仍显示该入口但请求会返回 404。

## v0.7.3 (2026-09-09)

以下变更以 `v0.7.2` 正式 tag 为基线。0.7.3 新增定时智能体任务和主动上下文压缩，完善推理与工具结果展示、执行审计及后台任务恢复，并优化并发与解析依赖。CLI 沿用 0.1.4，本次应用更新不发布新的 CLI 包。本版本发布前生效的全部工程决策记录已归档至[0.7.3 发布决策变更记录](./decisions/archived/0.7.3/CHANGELOG.md)。

### 升级注意事项

- MCP 仅支持远程 SSE / Streamable HTTP，移除内置 `mcp-server-chart`，所有历史 stdio 配置停用；新增远程 DeepWiki，默认待管理员启用。MySQL 报表技能改用 Markdown 表格。自定义角色或 Skill 对旧图表 MCP 的引用需调整，详见 [MCP 集成](../agents/mcp-integration.md)。

- 数据库一次迁移 business 2 → 7、knowledge 1 → 2，无需经过未发布的中间版本。先停机并成套备份，再运行迁移器，最后协调重启 API 与 worker；旧知识文件的无 owner 处理中间态会标记失败，需要显式重试。操作见[生产部署与升级](../advanced/deployment.md)。
- 移除 LITE 模式，部署统一包含知识库、图谱和评估能力；原 LITE 实例须补齐完整拓扑资源。
- Sandbox 默认使用 `core` 规格；网页自动化部署须配置 `SANDBOX_RUNTIME_PROFILE=browser`，需要 Jupyter、code-server 等完整服务时使用 `full`。配置方式见[升级指南](../advanced/deployment.md)。
- 移除内置内容安全检查能力及其配置入口；需要内容审核的部署须自行接入相应策略。
- 默认对话模型和快速响应模型改为硅基流动 `deepseek-ai/DeepSeek-V4-Flash`，管理员已保存的模型选择保持优先。
- History 接口独立返回 `runs`，移除消息上的 `run_started_at` / `run_finished_at`；外部客户端须通过消息的 `run_id` 读取对应 Run 的 `timing`，前后端需同步发布。契约见[线程阅读数据](../mechanisms/agent-runtime.md#线程阅读数据)。
- MinIO 镜像改为本地构建，首次 `docker compose up` 需要联网下载二进制（约 97 MB，之后由 Docker 层缓存复用）；完全离线的部署须先在联网机器上构建并导出镜像，见[部署说明](../advanced/deployment.md)。

### 功能与修复

- 修复官方 MinIO 镜像下架导致的部署与 CI 中断：MinIO 在 Docker Hub 与 quay.io 上的镜像已不再公开分发，`dl.min.io` 返回 410。两份 Compose 改为按 `docker/minio/Dockerfile` 构建该镜像，构建时从官方 GitHub Release 下载固定版本的二进制并校验 sha256，运行与下架前完全相同的 MinIO 二进制；数据卷、凭据、端口与 `command` 不变，离线导出的脚本会先构建再打包。
- 深度研究 Skill 不再依赖 `html-preview`，默认在当前 Workdir 的 `outputs/` 目录生成独立、响应式的 HTML 阅读文档并作为交付物展示；宽屏可使用侧栏目录，窄屏隐藏或折叠侧栏，并可按内容需要使用外部图片等公开资源。来源在 HTML 中以普通链接呈现；用户明确指定其他格式时仍以用户要求为准。
- 新增用户定时智能体任务（Beta），支持 cron、时区、独立 Project 和立即运行；重叠执行跳过，错过的触发合并处理。边界见[定时任务决策](decisions/archived/0.7.3/11-background-tasks/2026-08-26-user-agent-scheduled-tasks.md)。
- 支持空闲线程主动压缩上下文；达到预算 85% 时提示操作。自动压缩统一使用一个阈值，大工具结果保留完整文件及模型可读摘要，检索预览保留来源信息。
- 完善 Model/Tool 增量审计和按 Run 分组的调试时间线，收紧审计与普通聊天记录的隔离；审计接口返回最新 500 条并明确标记截断，详见[审计接口决策](decisions/archived/0.7.3/10-audit-debug/2026-09-03-unify-message-audit-read-api.md)。
- 修复硅基流动、OpenCode 与 GLM Coding Plan 推理内容在流式输出和历史回读中的丢失；旧记录仅恢复已保存内容。OpenCode/Go 请求补齐稳定会话头，修复 `MissingSessionID`；同时修复首块工具调用不显示及处理过程布局。配置差异见[推理适配决策](decisions/archived/0.7.3/14-frontend-ux/2026-09-07-provider-reasoning-adapter.md)。
- 修复普通 HTTP 环境创建 API Key 无响应（[#998](https://github.com/xerrors/Yuxi/issues/998)），重试沿用同一幂等请求 ID；公网部署仍须配置 HTTPS。
- 修复知识库统计刷新命中过期缓存（[#997](https://github.com/xerrors/Yuxi/issues/997)）及带时区字段处理错误（[#988](https://github.com/xerrors/Yuxi/issues/988)）。
- 修复共享智能体编辑时误删不可见的既有资源选择；运行时仍只使用当前用户有权访问的资源。新建托管 Project 使用可读目录名，既有 UUID 目录保持有效。
- 修复子智能体禁用工具后仍可调用后端执行的问题；禁用状态在执行端拒绝工具访问（[#1001](https://github.com/xerrors/Yuxi/pull/1001)）。
- 修复书籍分块偶发遗漏短文档标题、将不同节错误合并的问题；标题识别使用无放回抽样，短文档保留全部段落。
- 修复 PDF 预览偶发误报「无法加载 PDF 文件或文件格式受损」：生产 Nginx 为 `.mjs` 静态资源补充 JavaScript MIME，pdf.js Worker 不再被浏览器拒绝；前端区分渲染组件、网络与文件损坏错误，并修复快速切换文件时的过期加载竞态；CMap 字体映射改为随应用本地发布，不再依赖 jsDelivr CDN。

### 运行与维护

- 通用后台 Task 使用 PostgreSQL 持久执行意图与 ARQ worker，按 owner、heartbeat 和 lease 执行与收敛失联任务；知识库执行器和 Milvus 同步调用移出共享事件循环。
- 优化任务领取、checkpoint 连接与模型请求前的等待，连接池可按 API/worker 分别配置；SSE 自适应轮询，取消改为 Redis key 轮询与 PostgreSQL 兜底。Sandbox 在首次文件或命令操作时创建，纯文本 Run 免去容器冷启动，首次工具调用仍可能等待启动。
- AgentRun 持久保存准备完成、首次模型请求及首次输出时间，结果与历史统一派生阶段耗时；缺失指标保持为空。完成、取消和恢复按同一 Run 收敛 checkpoint、消息、审计与执行清理，保持同线程 FIFO 和 Workdir 持久化边界。
- Office 解析使用 Docling slim，移除无消费者的解析依赖及 NLTK；PDF 解析路径保留。更新依赖审计负向控制，避免漏洞 fixture 被误当作生产依赖。
- 精简测试中的重复准备、低信息量断言和无引用夹具，保留不同观察边界的 unit、真实 provider 探针与 E2E；测试运行器使用 readiness gate。并发评测统一为 `python -m backend.test.performance`，既有实测与环境限制见[并发优化决策](decisions/archived/0.7.3/12-concurrency/2026-09-07-agent-concurrency-optimization.md)。
- 更新文档首页、导航和并发配置说明，补齐迁移基线、模型配置与运行机制文档。

## v0.7.2 (2026-09-02)

::: warning Beta 升级说明
从 v0.7.1 或更早版本升级时，仍须先完整备份 PostgreSQL、MinIO 和文件卷，并按[生产部署与升级](../advanced/deployment.md)执行停机迁移；不要只恢复其中一项。
:::

- Project Workdir 内的 `write_file` 与 `edit_file` 在默认审批模式下可自动放行；Project 外写入和 `execute` 继续要求审批，Sandbox 文件权限边界不变。
- 修复文件夹上传未保留相对目录结构和文件统计的问题，并完善知识库真实文件夹管理、历史虚拟目录迁移与大规模列表性能。
- Agent 交付物支持选择保存目录，Office/PDF 预览链路和对话绑定模型优先级得到修复；调试面板按真实 Run 分组并可精确跳转 Langfuse trace。
- Dashboard、用户管理分页、知识库 OCR 配置和数据库 schema 迁移入口完成收敛，减少大数据量和升级场景中的不一致。
- pnpm 升级到 11.24.0、uv 升级到 0.12.6，并刷新 Web、docs、backend 与 CLI 锁文件；生产依赖审计无已知漏洞。
- Vue 图标依赖从已废弃的 `lucide-vue-next` 迁移到官方 `@lucide/vue` 1.34.0，现有图标名称、尺寸和样式保持兼容。
- CLI 新增 `yuxi agent list` 与 `yuxi agent show <slug>`：登录用户可以列出服务端授权可见的主 Agent、描述和默认标识，并查看指定 Agent 的模型、Skills、系统提示词、工具等角色过滤后的配置；命令支持 remote 选择和 JSON 输出，服务端 discovery 同步声明对应能力。

## v0.7.2.beta1 (2026-08-23)

::: danger Beta 版本与数据风险
v0.7.2.beta1 包含不可逆的数据与文件布局迁移，主要影响历史对话线程、附件、Agent 产物和运行状态。本版本用于验证升级路径，不建议在重要、生产或缺少可恢复备份的环境中运行。
:::

::: warning 升级前检查与迁移
1. 自动迁移只支持从 v0.7.1 正式版或当前 v0.7.2 schema 升级；运行过未发布 Workdir 中间 schema 的实例会被明确拒绝，不能直接原地升级。
2. 安排维护窗口并停止业务写入，在同一停机时点完整备份 PostgreSQL、MinIO 和 `docker/volumes/yuxi`，并确认备份可以成套恢复。迁移会修改 Conversation/Project 关系、附件路径、旧 thread 文件布局及持久目录所有权。
3. 检出 `v0.7.2.beta1` 后，先使用与重启时完全相同的 Compose、env file 和 profile 参数运行 `bash scripts/migrate-storage.sh ...`；迁移成功前不要启动新 API 或 worker。完整命令见[生产部署指南](../advanced/deployment.md)。
4. 迁移按 Workdir、系统配置、共享 Skill 和运行身份分阶段提交。任一阶段失败后保持 API/worker 停止，保留完整日志，修复冲突后重跑同一命令；需要回滚时，检出 v0.7.1 并从同一停机时点成套恢复 PostgreSQL、MinIO 和文件卷，禁止只恢复其中一项。
5. 每个历史顶层 Conversation 会获得 implicit Project，子 Conversation 继承所属 Project；旧 `threads/<thread-id>/user-data/uploads|outputs` 会导入 UserWorkspace 的 `projects/<uuid>`，相关附件和 artifact 路径会被重写。每一类旧源只在自身目标提交并回读成功后清理。
6. 迁移会把非终态 AgentRun 收敛为可观察失败。v0.7.1 SQLite LangGraph checkpoint 不迁移，升级前尚未完成的审批、中断、摘要或执行状态无法继续恢复；请先完成或终止重要运行，并保存所需结果。
7. 持久 UserWorkspace、Skill source/projection 的所有权会统一为 `1000:1000`，目录和普通文件权限会分别收紧到 owner-only。依赖其他宿主机用户直接读取这些目录的自定义脚本需要提前调整。
8. v0.7.1 的 `config/base.toml` 与共享 Skill 由同一次迁移切换到 PostgreSQL 和新 Skill source；个人 Skill 保留在各用户 UserWorkspace，不会进入共享投影。
9. 历史知识库 Markdown 与 `public` bucket 图片不会自动迁移到私有 bucket；升级后这些旧 URL 仍可能匿名可读。重要知识库应重新解析生成私有图片，并在核对新结果后清理旧公开对象。
10. 管理员此前创建的 stdio MCP 会被禁用且无法重新启用。请迁移为 SSE 或 Streamable HTTP，或直接删除；代码内置的系统 stdio MCP 不受影响。
11. 重建或升级 Redis 后需重启 worker，并等待 `/api/system/ready` 恢复后再接入流量。
:::

- 锁定 Neo4j 5.26.29 与 Redis 7.4.10 镜像版本，补充第三方组件许可证、镜像再分发义务与商业部署边界；完整镜像许可证以实际软件物料清单为准。
- API 与 worker 的日志及 Office 预览缓存改用各自容器本地运行目录，不再写入共享 `saves`；管理端日志接口与调试面板明确只展示 API 进程日志。历史日志和预览缓存不迁移，worker 日志由容器日志查看。
- LangGraph checkpoint 固定使用 PostgreSQL，删除 SQLite saver、后端选择环境变量、本地 checkpoint 挂载和旧 SQLite checkpoint 自动迁移。
- 新增 Project 资源并作为 Workdir 归属 Owner：Conversation 只保存不可变 `project_id`；默认对话创建 implicit Project，用户可创建绑定既有 Workspace 目录的 selectable Project。多个 Project 可共享目录，但顶层 Conversation 的 runtime 仍相互隔离。
- 根 Conversation 与全部子 Agent 共用稳定 `runtime_scope_id` 和 Workdir；不同顶层 Conversation 即使绑定同一目录也使用独立 runtime。Viewer、附件与 artifact 通过持久化 `Workspace` 与 `Workdir` 访问同一 POSIX 字节，不再创建 file-bridge Sandbox。
- Workspace 路径与 no-follow 文件访问迁至顶层 `yuxi.workspace`；Viewer API 统一使用当前 Workdir 相对路径并复用 Workspace 的预览与有界扫描。删除开发期 Thread 文件浏览接口及 Mention Redis 文件索引，不为 0.7.2 开发快照保留兼容层。
- `uploads/outputs` 改为首次使用时创建，Sandbox provisioner 不再预建目录或递归修改整个 UserWorkspace 权限。附件上传只保留 MinIO 临时上传、可选解析、确认一条链路；Agent 每轮通过当前用户消息获得线程历史附件路径，不再修改系统提示词或维护 `uploads` state。Conversation 附件 JSON 不再复制 Markdown、hash 和派生 URL；确认批次逐项处理且不限制数量，未确认临时对象在后续上传时清理超过 24 小时的分组。
- `storage-migrator` 在停机证明后分阶段迁移 v0.7.1 的 `base.toml`、共享 Skill 与 thread `uploads/outputs`，为历史 Conversation 建立 Project Workdir；每类旧源在自身目标提交并回读成功后清理，失败后可在保持停机的前提下幂等续跑。未发布的 Workdir 中间 schema 不进入兼容范围。
- 建立 Agent-first 工程信任系统：高风险主张在语义 Owner 处绑定负向 oracle、CI gate 与决策记录；API 分离 liveness/readiness，LITE 只宣告真实能力，Run 输出、取消、lease 和失联收敛由 PostgreSQL 事实闭合。
- AgentRun 新增 write-once 运行清单指纹和持久化 RunAttempt 历史，记录实际模型、工具、Skill、关键配置与每次执行占有结果；敏感值、用户正文和宿主机路径不进入清单。
- 升级 DeepAgents 到 0.7.7+ 与新版 LangChain 底座：每个 Run 使用独立 CompositeBackend，文件读取与 grep 提供结构化分页/截断语义，Summary 适配新版会话和内联媒体 offload；未纳入审批设计的 delete 工具保持关闭。
- Agent 配置新增 Skill 预加载：指定 Skill 的根级说明和依赖工具从首轮模型请求起可用，默认空配置继续渐进加载；预加载严格受当前用户授权、Agent Skill 列表和 LITE 能力边界约束。
- 新增用户级 Memory：开启后仅主 Agent 可读取和受限更新 UserWorkspace 的 `agents/MEMORY.md`，并可按需搜索当前用户的普通历史对话；SubAgent、关闭开关和非法 Run owner 均不能使用该能力。
- Sandbox 异步 `read_file` 改用 agent-sandbox 原生文件 API，保持同步读取的路径授权、类型错误和分页语义；图片流式执行大小限制并编码，HTTP client 由每次读取显式关闭。
- AgentPanel 统一承载文件树、文件预览与子智能体线程 Tab，并按 Workdir、Workspace、artifact 三种身份选择读取接口；文件刷新只在可见运行期轮询，终态补读最终持久字节。
- Web 补充流式文本平滑、知识库结果按真实文件身份分组、紧凑片段弹窗及首页/工作区展示优化；超级管理员可开启对话 Debug 模式，在 Agent 侧栏按后端消息顺序查看、筛选、复制和展开原始消息 JSON，并从 Run 分组精确跳转到对应 Langfuse trace；历史大块文本和 Run 终态仍立即收敛到完整内容。
- API Key 创建支持并发与响应丢失后的安全重放；删除用户、OIDC 恢复和旧库升级均保留不可复活 tombstone，API/CLI 创建与删除按 User 行锁串行化。三项安全密钥不可复用，Bash/PowerShell 均有原生负控。Web 错误对象不再携带任意服务端上下文。

- 清理测试套件冗余：删除 5 个自证式/假绿/重复覆盖的测试文件（`test_hash_utils`、`test_skills_backend_error_handling`、`test_graph_router_list`、`test_agent_sync_e2e`、`test_viewer_filesystem_e2e`），合并约 50 个文件的重复场景与参数转发断言，抽取 eval 与 e2e 共享 helper；净减约 2,900 行测试代码，真实回归覆盖不变。

- 完善 Agent Token 用量统计：state 同时保留近似上下文与主 Agent 模型返回的 Provider `usage_metadata`，实际用量拆分为最近调用、当前 Run 和线程累计；前端只读取 state，终态 chunk 不传递用量，worker 在 Run 终态时将父线程中 Run ID 匹配的 state 快照写入 AgentRun。支持 OpenAI priority/flex 缓存明细；L2 摘要内部调用暂未计入完整账单口径。
- 对话输入草稿按线程保存：输入内容实时写入 localStorage（按线程 ID 区分），切换对话时保存旧线程草稿并还原新线程草稿，新建对话使用独立草稿、发送创建线程后自动清理，刷新页面后草稿仍可还原，删除对话时同步清理对应草稿。
- Agent 侧边栏文件面板与工作区新增文件搜索：按文件名递归匹配（Agent 面板限当前对话 viewer 命名空间，工作区限个人工作区），弹窗样式与对话搜索一致，支持关键词高亮与键盘操作，命中文件可直接打开预览；侧边栏 outputs/uploads 目录为空时不再展示，workspace 目录默认展开。
- 统一全局搜索弹窗：对话搜索与工作区文件搜索合并为同一组件，侧边栏入口默认搜索对话并可在「对话 / 工作区文件」间切换，工作区与 Agent 面板入口默认搜索对应文件；侧边栏搜索到工作区文件后跳转工作区并自动打开预览。
- 对话消息补充时间信息：历史接口为 assistant 消息附上关联 run 的 started_at/finished_at；复制按钮右侧以纯文本显示消息完成时间，点击切换为执行耗时（如"耗时 5s"）再点切回，无背景色块与时钟图标；时间按相对规则展示（今天 HH:mm、昨天、一周内周几、更早显示日期、跨年补全年份）。流式生成时 loading 旁实时显示已执行时长，loading 指示器去除背景色块并改为轻微呼吸的文字样式。
- 修复 Agent 产物 Word 文件无法预览：查看器文件预览路径（outputs、uploads、沙盒文件）与工作区一致，docx/pptx 先经 LibreOffice 转换为 PDF 再预览，转换失败返回明确错误，不再判定为二进制文件拒绝预览。
- Agent 文件预览的 HTML 预览新增缩放比例调节（默认 90%，范围 60%–150%，步进 10%）：内联、顶部工具栏与全屏预览均提供缩小/放大按钮并实时显示百分比，切换文件时重置为默认比例，预览/源码模式切换仅在预览态显示缩放控件。
- 修复公开图片上传的存储型 XSS 风险：头像与用户图片不再信任客户端 MIME 或文件名后缀，服务端校验真实图片内容且仅接受 PNG、JPEG、WebP、GIF，对象名使用识别出的固定安全后缀，拒绝伪装成图片的 SVG。
- 修复后续知识库解析图片的公开访问风险：新解析或重新解析产生的图片写入私有 `kb-images` bucket，并通过带知识库读权限校验的后端代理读取；历史 Markdown 和旧 `public` 对象不自动迁移，需重新解析并人工清理才能消除既有匿名 URL。
- 登录新增 IP 级失败限速并修复锁定计数残留：`/auth/token` 按「IP+账号」与「IP 全局」在 Redis 滑动窗口内累计失败（10 分钟内 10/30 次，跨 worker 与重启有效），超限返回 429 与 Retry-After，与账号级锁定叠加；账号锁定到期后首次访问清零失败计数，解锁后首次失败不再立即重新锁定；登录成功清除对应 IP+账号失败记录。
- 修复个人 Skill 列表权限解析错误：个人 Skill 不再进入共享配置解析，所有者获得管理权限，其他用户不可访问；同时修正数据库 UTC-naive 时间的序列化，子智能体运行时间不再错误偏移 8 小时。

- 优化知识库文档列表性能：根目录虚拟目录分组改用部分索引（`idx_kf_kb_parent_segment` 按路径首段聚合），平铺文件筛选与排序用 `idx_kf_kb_parent_flat` 支撑，避免大知识库全表扫描与 46MB 磁盘排序溢出；文件统计聚合结果增加 10 秒 Redis 短缓存，列表、统计、子目录计数与创建人查询并行执行，前端自动刷新轮询间隔同步调整为 10 秒。36 万文件知识库列表接口耗时由约 1.3s 降至约 300ms。
- 修复 MCP 管理接口可通过 stdio 启动任意本地进程的问题：用户配置仅允许 SSE/Streamable HTTP，运行时拒绝加载历史用户 stdio 记录，系统内置 stdio 的连接参数改为仅由代码维护；前端移除用户 stdio 配置入口，文档补充内置 stdio 的代码添加与验证方式。
- 收窄知识库状态边界：读取模型统一收口至 `read_models.py`；创建、列表、详情与更新由 Manager 统一返回 `KnowledgeBaseSummary/Detail`，Router 只转换 HTTP 响应；Manager 协调查询配置、主记录与聚合统计，Repository 在行锁内合并统计投影；executor 接收 frozen `KnowledgeBaseConfig`，负责类型资源、文档操作与类型专属一致性检测，不再写知识库主记录。
- 修复 Agent worker 知识库运行配置不一致：`get_kb_config` 从 Redis 读取最小 Config 快照，未命中时在 KB 级分布式锁内回源 PostgreSQL，Redis 连接故障时只读请求直接回源且不回填；更新与删除先可靠失效缓存再提交数据库，避免旧请求回填过期配置。查询参数在数据库行锁内合并，并发保存不再互相覆盖。
- 精简知识库文档内容接口响应：`GET /api/knowledge/databases/{kb_id}/documents/{doc_id}/content` 不再返回分块内部的实体 ID 与抽取结果，避免向文档预览请求传输仅供知识图谱构建使用的数据。
- 清理未使用的共享访问级别常量模块，移除 Agent、Skill 与知识库中的冗余导入和别名；共享范围校验继续由统一权限模块负责。
- 统一 Agent、Skill 与知识库共享权限：配置拆分读取/管理范围并统一解析 `none/read/manage`；启动时将旧 `share_config` 幂等迁移为 v2 且只回填只读范围、不追溯授予管理权，运行时代码仅接受 v2；创建者与超管保留管理权。非管理员创建或编辑 Agent 时共享范围与 Skill 一致收敛为仅个人可见，避免越权扩大到部门或全局；共享 Skill 仅管理员可安装，普通用户固定安装到个人 Skill 持久源。知识库路由统一按 READ/MANAGE ACL 校验，配置弹窗按基础信息、权限、检索分栏，非检索保存不再覆盖检索参数，编辑表单不再残留已移除的“自动生成问题”开关；用户编辑不允许修改角色身份。同步修复 Agent/Skill `share_config` 列实际类型为 `json` 而非预期 `jsonb` 导致迁移语句报错、后端无法启动的问题。
- 收敛消息型 AgentRun 提交：Web Chat 与 Agent Call/Eval 共用 `run_submission_service.submit_run_command`，Call/Eval 拆为独立 Router；Request/Run 固化 `source/channel/external_id/origin_metadata` 来源快照，Eval 评估上下文继续透传到 worker 与 Langfuse，保留现有接口与响应兼容性，Resume、Subagent 生命周期不变。
- 新增个人 Skill：安装确认可选择个人或共享位置；个人 Skill 保存在 UserWorkspace 的 `agents/skills/<slug>` 且不入库，元数据按用户缓存 5 分钟并在安装、删除、手动刷新后立即更新；Card List 与 Agent 运行时统一按个人版本覆盖同名共享版本，卡片与聊天技能选择列表共用 slug 到 Lucide 图标映射；共享与内置版本复制到 uid 级 `/home/gem/skills` 只读投影，个人版本直接从 `/home/gem/user-data/agents/skills` 读取。
- 统一后端真实路径根目录校验：Skill、工作区和沙盒复用 `ensure_within_root`，保持原有越界拒绝语义并减少重复安全判断。
- 统一前端单元测试目录为 `web/test/unit`，测试脚本仅收集该目录；测试规范同步说明主应用与独立 CLI 包的目录约定，避免同一子项目混用 `test` 和 `tests`。
- Skill 推荐区升级为套件卡片，首批提供 Anthropic 文档处理套件；统一选择、短时加载、生效范围和结果四步弹窗，远程仓库与全局搜索保持在同一弹窗，选择页标签居中并以桌面三列网格展示，技能列表支持纵向滚动；确认页支持移除、范围摘要及失败草稿清理；公共扩展卡片采用紧凑 gray 样式；上传入口共用普通请求流程，支持部分失败与重试。
- 远程 Skill 来源策略迁移到 PostgreSQL，并在「基本设置」提供精确域名白名单配置；默认允许 GitHub 与 ModelScope，空列表会关闭远程安装。远程 Skill CLI 改用无环境凭据的一次性 Sandbox，删除失败时也清理一次性连接缓存；Kubernetes 不挂载 ServiceAccount token；数据回流严格校验相对路径并限制文件数、目录深度和总大小，同时统一命令与 HTTP 超时，修复 #895 并缩小 #855 的风险面。
- 新增 PDF 解析前置页树校验：PDF 进入 PyPDFLoader、MinerU 或 OCR 引擎前会用 PyMuPDF 逐页加载页槽，提前识别加密、空文档、null 页槽和非 Page 对象等结构异常，并返回可操作的中文错误，避免解析服务内层延迟失败。
- 修复真实 API 测试资源清理：integration 与 E2E 会在测试会话前后通过公开接口删除名称以 `pytest`（兼容旧 `py_test`）开头的评估基准、评估运行和知识库，并删除带显式 E2E 标记的对话、临时智能体及独立沙盒目录；知识库删除改用列表真实返回的 `kb_id`，清理失败会明确中止测试，避免测试数据污染最近对话或长期残留。
- CLI 新增 `yuxi chat` 本地网页调试入口：临时服务仅监听 `127.0.0.1`，使用本地保存的 remote 与 API Key 代理 Agent Call 和 Run SSE，浏览器可连续对话并实时显示文本增量；API Key 不进入页面，支持指定智能体、remote 及仅打印地址。
- 新增纯文本 Channel 入口：`/api/agent-invocation/channel/messages` 统一接收 CLI/未来 IM 消息，普通文本复用 `submit_run_command` 并默认使用 `steer`，首版支持 `/state` 查询线程状态与 `/approve` 恢复工具审批；`yuxi chat` 已切换到该入口，并将工具审批中断显示为等待 `/approve` 的正常状态，页面采用无侧边栏的微信 PC 对话布局与色块头像，暂不处理 `ask_user_question`。同步修复测试模块重名、Subagent Run 来源快照错误，并在 HTTP 与共享提交边界拒绝超长来源字段。
- 优化知识图谱构建：以持续队列并发执行 LLM 抽取、结构写入和向量索引，失败自动重试并持久化进度；已有结果支持断点恢复，新增按最近 Chunk 查询失败样例和向量 reconcile 接口，任务与前端分别展示抽取、结构、向量进度，索引面板支持键盘操作。
- HTML 辅助可视化迁移为内置 `html-preview` Skill：默认 Chatbot Prompt 不再常驻注入 `html:preview` 专属说明，Agent 改为通过统一的 Skill 描述发现并按需读取静态 HTML/CSS 的适用场景、布局和安全边界；未显式配置 Skills 的 Agent 按现有默认规则自动获得该能力，使用显式 Skills 允许列表的 Agent 需选择 `html-preview`；保留前端既有围栏清洗、sandboxed iframe、自适应高度和流式占位行为，普通 HTML 源码继续使用 `html` 代码块。`deep-research` 独立生成 Workdir HTML 文件，不依赖该 Skill。
- 模型供应商的单个 chat 模型配置新增“模型请求参数 JSON”：管理员可为每个模型独立保存、回显、修改和清空思考参数，未配置或空对象保持原行为；运行时模型缓存会携带该配置，测试模型连接与正式聊天/Agent 调用统一在模型加载入口合并。该字段仅面向 OpenAI/OpenRouter 等 OpenAI 兼容供应商，并通过 `extra_body` 透传；出于安全考虑，顶层字段采用白名单机制，当前支持 `enable_thinking`、`thinking_budget`、`thinking`、`reasoning` 和 `reasoning_effort`，对象内部结构交由供应商校验。
- 新增通用管理员配置 Options 模块：系统运行时配置迁移到 PostgreSQL，API 与 worker 通过带版本失效的 Redis 短缓存共享最新值，Redis 故障时回源数据库；旧 `base.toml` 只补充缺失字段且读取失败后可重试。LangGraph checkpoint 默认使用 PostgreSQL，跨进程串行初始化且异常解锁时销毁持锁连接；附件正式文件迁移到 MinIO，本地按需缓存，Run 在提交数据库快照后恢复附件，避免重复查询和长事务。
- 修复部署配置：开发与生产 Compose 中的 Milvus 现在复用对应环境文件里的自定义 MinIO 凭据，避免对象存储认证失败导致服务无法健康启动；Web 生产镜像会统一将静态资源目录设为 `755`、文件设为 `644`，避免 Nginx 因构建产物权限过严返回 403。
- 补充模型选型参考信息：接入 `@opencode-ai/models` 内置 snapshot，补充模型上下文、能力和价格等信息；模型选择器移除价格悬浮提示并关闭搜索自动完成，底部增加“配置模型”入口；模型供应商候选列表支持美元与人民币价格切换，默认美元，人民币按固定汇率 `1 USD = ¥7` 换算，并明确 models.dev 数据与固定汇率仅供参考；候选模型工具栏统一靠右排列搜索、币种和类型筛选控件，类型文案改为“对话 / 向量 / 重排”。DashScope 中国站内置标识修正为 `alibaba-cn`，`alibaba` 改为使用 `dashscope-intl.aliyuncs.com` 的国际站定义。
- 优化 Agent 会话与设置页多项交互细节：修复文件侧栏重新展开丢失预览、审批模式改为本地记忆最近选择、下拉面板点击外部区域自动收起、输入框添加内容入口改为 `+` 并可直接引用知识库与 Skill、Skill 图标统一为 Lucide `WandSparkles`、账户设置合并 Memory 开关等；侧栏导航“智能体管理”简化为“智能体”，路由由 `/model-manage` 重命名为 `/agent-manage`；智能体卡片增加共享范围标签，并将“去对话”调整为紧凑文字入口；文件预览标签的关闭按钮补充紧凑圆角悬浮、按下和键盘聚焦状态；同步优化首页首屏视觉细节。
- 新增 Agent backend 工具审批与完全信任模式：Agent 配置可定义默认模式，聊天 run、Agent Call 与评估请求可用 `tool_approval_mode` 做单次覆盖，实际模式固化到 `AgentRun` 并由 resume/子智能体继承；默认审批仅拦截 `write_file`、`edit_file`、`execute`，只读 filesystem 工具直接执行，完全信任保持自动执行。前端输入框左下角新增线程级“请求审批 / 完全信任”选择器，支持刷新恢复显式选择；智能体配置页将带选项的 `string` 字段正确渲染为选择控件，模式解析按“线程显式选择、智能体显式配置、本地最近选择、系统默认值”依次回退，避免本地缓存覆盖智能体配置。同轮多个工具调用按顺序一次展示一项，参数默认只显示单行摘要，点击后带轻量动画在卡片内展开完整内容，展开区最大高度为 300px。审批卡进一步调整为直接覆盖输入区，按工具类型优先展示命令或目标路径，操作固定为“拒绝 / 允许”，审批期间底层输入控件不可交互。默认模式下子智能体隐藏敏感 backend 工具，避免绕过主线程审批。补充模式解析、middleware、run 继承、事件压缩、子智能体过滤、前端状态恢复测试，并在真实页面验证刷新恢复、逐项批准或拒绝、参数点击展开与完全信任自动执行。模式解析合并为单次 context 共享（resolve_agent_run_config）避免 run 创建/intake 重复加载上下文；resume 与子智能体继承统一读取固化快照，前端审批弹窗参数序列化改为 computed，并清理 `reviewConfigs` 等未消费状态。resume 解析 tool_approval_mode 时对旧版本固化、缺少该字段的 interrupted 运行回退默认值而非报错，避免历史中断会话升级后无法恢复。
- 新增智能体请求队列（Phase 1/2/Steer）：同一线程运行中提交的新请求默认持久化排队，并按 FIFO 顺序自动执行；新消息或已有排队项也可设为 Steer，在当前步骤结束后的下一次模型调用前停止旧 Graph，再复用 completed 接力优先执行。支持实时查看排队位置、单条取消和刷新恢复，也可通过 `reject` 策略保持“不能立即执行就拒绝”。聊天、Agent Call 和评估统一接入该队列，前端会分开展示排队请求与当前回复，并修复连续请求交接时的流状态和消息顺序问题；排队请求区域改为紧贴输入框的附属列表，移除冗余标题与表格式分割线，保留顺序和删除操作但弱化次要信息。同步 Agent Call 遇到忙线程时会直接返回拒绝结果，不再因缺少 `run_id` 进入等待逻辑并返回 500。failed/cancelled 时已有积压请求会明确进入暂停状态，用户可手动继续 FIFO 队头；队列为空后的新请求可正常执行。interrupted 必须先完成 resume，前端会禁用普通消息发送，后端也会在持久化 Message/Request 前返回 `run_interrupted` 冲突，不能被继续动作或绕过前端的请求破坏恢复顺序；completed 自动接力的故障窗口会在 worker 重试和启动恢复时补齐。Phase 2.1 进一步使用 Conversation 行锁串行化 intake、resume、continue 和自动接力，保证并发 enqueue 仍严格遵守 FIFO；`pending` AgentRun 作为持久化投递意图，completed job 重试和 worker startup 会优先重新投递已有 run，不再依赖重启修复提交后 ARQ 投递失败；终态写入增加单赢家语义，后到的 cancelled/failed/completed 不再造成 AgentRun、Message 与 SSE 状态分裂；request_id 幂等绑定 uid、agent、thread、source 和 queue policy，跨作用域复用返回结构化冲突。并发 `reject` 现在会在锁定 FIFO 队头后确认当前请求确实能够立即派发，竞争失败的请求原子转为 rejected；终态 run 缺少 `finished_at` 时显式暴露数据不变量，实时进入 interrupted 后也会立即刷新队列提示。Request SSE 恢复时会复用已有连接，开发容器也会在有长连接时按时完成热重载。审批中断改为在消息和 Agent 状态写入事件流后再发布中断终态，resume 时保留排队 Request SSE；交付物按 `present_artifacts` 所在对话渲染，避免连续审批必须刷新和后续消息错位。Steer 增加无工具模型轮次的 `aafter_model` 兜底检查，含工具调用时仍等待完整批次，并由 worker 接力和启动恢复保证持久化意图不丢失。新增《Agent 请求队列与调度设计》文档，说明调度目标、策略、状态、异常处理和当前范围。补充队列、取消、暂停恢复、消息排序、流交接及接口测试。
  普通发送遇到 `run_interrupted` 冲突时会从 checkpoint 重载中断载荷、恢复审批框，并回填后端未持久化的文本与图片草稿；恢复过程按线程和请求版本隔离，避免旧请求污染当前草稿或重新显示已处理的审批，状态读取失败时明确提示刷新重试。
- 知识库列表直接读取 PostgreSQL 中的概览和持久化统计，不再为展示卡片同步初始化 Milvus 等知识库实例，避免首次进入知识库页面时卡片长时间不可点击。
- 新增知识库 external API 与 `yuxi kb` 查询类命令：后端在 `/api/knowledge/databases/external/*` 下暴露列库、文件搜索、检索、打开和文件内查找接口，统一走认证身份校验；CLI 新增 `yuxi kb list/files/query/open/find`，补充后端 external API 集成测试与 CLI client/命令测试。管理端同步新增 `GET /api/knowledge/databases/{kb_id}/documents/search`，复用底层文件名搜索能力供前端调用；知识库详情页工具栏新增「搜索文件」按钮，打开命令面板式弹窗（与历史对话搜索弹窗同风格），输入关键词按文件名搜索并在结果列表展示状态/大小/更新时间，placeholder 明确标注仅匹配文件名、不搜索文件内容，点击结果可直接打开文件详情。搜索请求增加序号校验，连续回车与快速重搜时丢弃过期响应，避免后发先至覆盖当前关键词结果。文件名搜索改为数据库侧按 filename/status 过滤、`updated_at desc` 排序与 count 统计，避免大知识库超过仓储单页上限时静默漏结果；管理端搜索先做当前用户可见性校验再判断文档能力，external open/find 统一清晰处理只读源与预期参数错误；CLI 查询结果从 `metadata.score` 读取并展示检索得分。
- 新增 `download_kb_file` 知识库工具：通过 `file_id` 调用 `knowledge_base.get_file_download(variant="original")` 从 MinIO 拉取原始二进制（pdf/docx/xlsx 等），落盘到沙盒 `outputs` 目录并返回沙盒内可见的虚拟路径，供后续代码工具以文件对象方式读取（`openpyxl.load_workbook`、`pdfplumber.open` 等），弥补 `query_kb`/`open_kb_document` 只返回文本切片、丢失原始文件结构的不足。复用会话可见知识库校验与 `ocr_parse_file` 的落盘范式，支持 `save_as` 指定文件名（剥离目录防穿越，重名追加 `_N` 后缀），工具只搬运不解析、不自动登记交付物。工具已登记到 knowledge-base 内置 Skill 的 `tool_dependencies`，并在 SKILL.md 可用工具段补充说明；只读源拦截下沉到 `manager.get_file_download` 内部，与 `open_document`/`find_in_document` 落点一致，工具/router/CLI 所有调用方统一获得 dify 等只读检索源的拦截；返回的 `size_bytes` 与落盘统一用下标访问 `data["content"]`，避免回退掩盖契约异常。
- 内置网页搜索工具新增豆包联网搜索支持：新增 `WEB_SEARCH_PROVIDER`（`doubao`/`tavily`）与 `DOUBAO_SEARCH_API_KEY` 配置，未显式指定时按已配置的 API Key 自动识别 provider；两种 provider 统一注册为工具名 `web_search`，`deep-research` Skill 依赖同步从 `tavily_search` 改为 `web_search`。
- 只读用户知识库开放图谱与知识导图查看：非管理权限用户也能打开“知识图谱”“知识导图”页签查看已构建内容，但隐藏配置抽取器、开始索引、生成/重新生成/增量更新等写操作；空状态提示改为等待管理员构建。
- 模型供应商编辑表单优化：API Key 密码框关闭浏览器自动填充识别，避免被误判为登录用户名/密码；供应商处于停用状态时，保存按钮拆分为“仅保存”与“保存并启用”，后者保存后自动启用，避免漏开启。
- 新增内置模型供应商 OpenCode Go（`opencode-go`），Base URL 与模型发现地址指向 `https://opencode.ai/zen/go/v1`，配置方式与 OpenCode 一致。
- 模型供应商列表优化：卡片移除右下角启用/禁用开关，供应商按启用状态拆分为「已启用 / 未启用」两组展示；已启用供应商保留 Base URL、能力与「管理模型」入口，未启用供应商只展示图标与名称的小卡片，不再展示 Base URL 与管理模型按钮。
- 知识库卡片补充共享权限标签：参考 Skill / 智能体卡片，在现有类型与嵌入模型标签之外新增共享范围标签（如「只读全局」），与 Agent 卡片保持一致的灰色样式。
- 收敛 Ruff CI 行为：Pull Request 与 push 到 main 均只检查、不修改仓库内容，发现问题直接标红并提示本地运行 `make format`；工作流仅保留 `contents: read` 权限，不再自动提交或创建修复 PR。
- 优化知识库详情页自动轮询：轮询从固定 1s `setInterval` 改为链式调度，等上一轮知识库信息与文件列表请求全部返回后再排下一轮，慢接口下不再出现请求堆积重叠；全库 `processing_count` 持续不变时按退避因子拉长间隔（上限 30s），连续多轮无进展即自动停止轮询；离开详情页时 `onUnmounted` 主动清理定时器。
- 统一工具调用展示名称映射：知识库工具显示名改为后端 `display_name` 定义，前端拉取完整工具元数据；工具卡片与折叠摘要按「工具列表 display name → middleware 兜底映射 → 工具 id」统一展示。
- 侧边栏对话列表新增 Thread 运行状态：以 `AgentRun` 为事实来源，后端把每个线程最新顶层 chat/resume Run 聚合成 `thread_status`（进行中显示 loading、已终态未查看显示 ready 点、已查看或无 Run 为 done），列表接口一次窗口查询完成聚合、不逐项请求；`Conversation` 新增 `last_viewed_run_id` 持久化查看边界，`POST /api/chat/thread/{id}/viewed` 幂等标记已读。前端打开线程、当前线程收到终态/中断事件时自动标记已读，发送或恢复 Run 时置为 loading，侧边栏可见时低频轮询刷新后台线程状态；历史线程上线时按各自最新顶层 Run 一次性回填为已读，新建线程写入未读哨兵避免回填误清新产生的未读点。
- 修复 Thread 运行状态两个正确性问题：终态/中断事件仅在事件线程等于当前打开线程时才自动标记已读，后台线程完成保留 ready 点直至用户打开；无 chat/resume Run 的历史会话（agent_call / agent_evaluation 调用、从未对话过的线程）在回填时写入未读哨兵，使回填探测条件收敛为 false，避免每次启动都重复对 `agent_runs` 做全表聚合。
- 优化侧边栏对话列表操作渐隐：`.actions-mask` 三态（默认/悬浮/激活）渐隐统一为线性延伸至操作按钮左边缘（距右缘 28px）再转为实色，修复悬浮时渐隐铺满整条遮罩导致按钮下方文字残留鬼影、以及三处渐隐宽度不一致的问题。
- QA 分块重写 `_extract_pairs_by_prefix`：接收完整 markdown 文本并识别 ` ``` ` 与 `~~~` 代码围栏（同标记成对），围栏块内形似 `Q:`/`A:`/标题的行不切边界；标题行先剥 `#` 再按 Q/A 前缀判断，`# Q:`、`## 问题:` 与裸 `Q:` 走同一前缀路径，纯 `#` 标题仅作分节符、不进答案；问题出现前的孤儿 `A:`/`Answer:` 行直接忽略，不再拼入后续问答对。`.md/.markdown/.mdx/.docx` 合并分支：前缀提取优先 → 标题提取兜底 → 表格叠加；`.txt` 改为分隔符优先 + 前缀兜底。新增超长 chunk 切分（>4000 字符）：保留问题按段落/行逐级切分答案（行切分保留代码缩进），问答分隔定位紧邻答案前缀的 tab（问题本身含 tab 不被截断），问题本身超限时整条硬切。
- embed.py 在 `encode`/`aencode` 请求前以 `logger.warning` 记录超过 4000 字符输入的 index 与长度，便于定位具体哪条 chunk 超长触发 embedding 失败；日志不输出 chunk 内容，避免知识库文本进入应用日志。

## v0.7.1 (2026-07-17)

### 安全

- 生产 Compose 不再回退到公开的 Neo4j、MinIO 和 PostgreSQL 默认凭证，并要求显式配置 JWT 随机密钥与实例标识；相关配置缺失时会在解析阶段拒绝启动并提示具体变量名。管理员初始化、创建用户、创建部门管理员及修改用户密码在前后端统一要求密码不少于 8 位。
- 修复沙箱执行边界：每个动态 Docker 沙箱使用只与 provisioner 相连的独立网络，沙箱之间不能互访，也不再加入业务 `app-network` 或发布随机宿主机端口；provisioner 重启后会重新接入已有沙箱网络，清理时只删除自身创建且标签匹配的网络。API/worker 使用至少 32 字符的 `SANDBOX_PROVISIONER_TOKEN` 调用 provisioner，并通过认证代理访问沙箱文件与命令接口，代理在应用生命周期内复用 HTTP 连接池。生产 Compose 同时移除 PostgreSQL 和解析服务的宿主机端口，阻断沙箱对其他租户、业务数据库、对象存储和无鉴权 provisioner 的横向访问。
- 公开头像和 Agent 图片改用同源 `/minio/public/...` 地址，由开发 Vite 和生产 Nginx 只读代理 `public` bucket；MinIO `9000` 对象 API 与 `9001` 管理控制台无需对外开放，私有 bucket 不进入前端代理。
- Markdown 渲染兼容历史 PDF 解析结果中的 `http(s)://<host>:9000/public/...` 图片链接，在展示时转换为同源 `/minio/public/...`，无需批量重写 MinIO 中已有的 `.md` 文件或重新解析文档。

### 破坏性变更

- 沙箱 provisioner 现在强制要求 `SANDBOX_PROVISIONER_TOKEN`。升级前运行初始化脚本自动补生成，或手工使用 `openssl rand -hex 32` 生成并写入 `.env` / `.env.prod`；API、worker、provisioner 必须使用同一个值，但不能把它写入 `sandbox.env`。已有动态沙箱会因网络不匹配被 provisioner 删除并按新网络重建。
- API Key 收紧到具体用户：`api_keys.user_id` 收紧为非空，启动 schema 演进会先清理 `cli_auth_sessions` 中对未绑定 API Key 的引用，再 `DELETE FROM api_keys WHERE user_id IS NULL`，最后 `ALTER COLUMN user_id SET NOT NULL`。**升级前请在 0.7.0 库执行 `SELECT id, name, department_id FROM api_keys WHERE user_id IS NULL;`**，决定每个未绑定 Key 的归属用户并手动 `UPDATE`，未绑定的 Key 升级后会被静默删除且无法恢复；清理前后端日志会输出 `Schema migration will delete N unbound API key(s)` 告警以便回溯。
- Dashboard 收紧到 superadmin：所有 `/api/dashboard/*` 端点从 `get_admin_user` 收紧为 `get_superadmin_user`，前端路由同步收紧。0.7.0 中创建过 `role='admin'`（非 superadmin）的运维用户升级后将失去 Dashboard 访问权限，且应用内无自助提权路径；升级前请在数据库中将需要继续访问 Dashboard 的 admin 用户 `UPDATE users SET role='superadmin' WHERE uid=...`。首装场景的首个管理员始终是 superadmin，新部署不受影响。
- CORS 生产环境默认拒绝跨域：CORS 改为通过 `YUXI_CORS_ORIGINS` 显式配置允许来源；`YUXI_ENV=production` 且未设置该变量时返回空列表（拒绝所有跨域），显式设为 `*` 时会自动关闭 credentials。**前后端跨域部署的运维请在升级前设置 `YUXI_CORS_ORIGINS=https://your-frontend.example.com`**，否则浏览器跨域请求将被拒绝；同源部署（前端与 API 同源）不需要额外配置。
- 系统配置接口权限下放：`GET /api/system/config` 由 admin 收紧到任意登录用户可读，便于普通用户读取 `default_ocr_engine` 等运行时配置；接口会暴露 `sandbox_provisioner_url`、`sandbox_virtual_path_prefix`、默认模型 ID 等基础设施信息（不包含任何密钥/Token），如有更高保密要求请通过反向代理限制该路径。

### 开发记录

- 修复 Milvus 知识图谱子图查询忽略 `max_depth` 的问题：查询会按请求深度展开路径，并完整返回路径中的中间节点与关系；排除 Chunk 时同时限制整条路径，避免通过 Chunk 间接扩展。路径结果继续遵循现有节点和边数量上限。

- 修复线程文件接口的同步文件 I/O 阻塞：交付物预览仅异步读取媒体类型识别所需的 512 字节文件头，不再同步加载完整文件；线程文件全文读取和目录扫描下沉到工作线程，避免大文件或大目录并发访问时阻塞 API 事件循环。
- 修复应用 lifespan 关闭时未释放共享 Neo4j driver 的问题，避免同进程重载或重复启动后残留图数据库连接。
- 修复删除 Milvus 知识库阻塞事件循环：`MilvusKB.delete_database` 恢复异步基类契约，并将同步的主集合与图集合清理下沉到工作线程，避免删除期间阻塞其他对话和 SSE 推送。
- 修复 Agent 对话流式输出时的前端性能问题：自动滚动改为监听 `conversations` computed 的顶层引用变化，不再对完整对话与消息树执行深度 watch，避免每个 token 到达时递归遍历全部历史消息。
- 修复删除知识库文件图谱时清理范围过宽：Neo4j 仅删除本次文件 `MENTIONS` 边触及且已无任何 `MENTIONS` 引用的实体，不再顺带删除同知识库内其他文件遗留的孤儿实体。
- 对照当前解析器、知识库工具和 Agent 运行链路重整正式文档：补充默认 OCR、文件级处理参数、工作区 `AGENTS.md` / `USER.md` / `MEMORY.md`、知识库 `knowledge-base` Skill、`search_file`、`ocr_parse_file`、子智能体进度和图片 OCR 回退语义；更正知识库工具使用 `kb_id`、MCP 配置按数据库实时读取等过时描述；移除正式文档中的问答式栏目。
- 统一用户菜单的设置入口：管理员与普通用户均显示“设置”，打开后默认进入账户设置；管理员专属的基本设置、用户管理等标签继续按原权限展示。
- 工作区 `agents` 目录新增 `USER.md` 与 `MEMORY.md` 上下文文件，并与 `AGENTS.md` 一起在 Agent 运行开始时加载；三个默认文件首次创建时均写入对应标题和说明，不再生成空文件，已有内容保持不变。
- 新增 Summary 上下文压缩实时状态流式同步：`YuxiSummarizationMiddleware` 触发压缩时通过 `langgraph.config.get_stream_writer()` 推送 `yuxi.context_compression` 自定义事件（started/completed/failed），复用 DeepAgents 已有 `_summarization_event` 作为完成数据源；`base.py` 通过 `astream_events(version="v3")` 的 `CustomTransformer` 透传 custom 流，`chat_service`/`agent_run_service` 将事件映射为 `context_compression` chunk 并透传到前端；前端收到 `started` 时将"正在生成回复"加载态文案切换为"正在压缩上下文"，压缩结束（`completed`/`finished`）即切回，不额外渲染分隔符、不保留压缩完成态。为避免摘要 LLM 调用的 token 流被 LangGraph messages stream 捕获并广播成 phantom 摘要消息，重写 `_create_summary`/`_acreate_summary` 在摘要模型 invoke 的 config 上挂 `TAG_NOSTREAM`，让流式层在源头跳过该调用，主 messages 流天然只含用户可见回复，无需 `chat_service` 下游过滤（参考 DeerFlow 实现）。异步 L2 压缩路径的 `_aoffload_to_backend` 与 `_acreate_summary` 改回 `asyncio.gather` 并发执行，与 DeepAgents 父类一致，避免串行等待一次文件 I/O 与一次摘要 LLM 调用；两路复用 `_SUMMARY_SANITIZED_MESSAGES` 的 id 缓存。L1-only 调用若仍触发 provider context overflow，会回落到 L2 summary 后重试；`summary_tool_result_token_limit` 默认改为 300，并同时作为 L1 工具结果 offload 阈值和预览上限，L2 只消费 L1 视图，不再对工具结果做第二轮 offload；L2 摘要模型的待摘要历史输入上限改为与 `summary_threshold` 对齐，避免固定 4000 token 裁剪丢失早期历史；新增 `summary_l2_trigger_ratio` 管理 L1 后进入 L2 的比例阈值，默认 `0.4`。

- 知识库文件列表新增文件级 Token 内容量与创建人头像、用户名展示，内容量悬浮可查看 Chunk 数量；创建人复用全局用户头像解析规则，长用户名省略且悬浮可查看完整名称。
- 知识库编辑配置表单移除“自动生成问题”开关，不再由前端编辑或提交该配置。
- 知识库详情页新增整页内容加载态：切换或首次进入详情时，在知识库信息返回前仅展示居中 loading，避免标题、标签页和文件区域先渲染旧数据或空状态。
- 修复知识库文件处理中频繁刷新时，旧目录请求覆盖当前子目录列表并造成列表抖动的问题。
- `InfoCard` 新增统一的 `card-more-action-corner` 菜单插槽，并在组件内部固定渲染横向三点按钮；更多操作从卡片绝对定位改为进入 header 的正常 flex 布局，与图标、标题和 `status` 共享同一垂直中心线，业务页面只能提供菜单内容；智能体、知识库和用户管理卡片均改为复用该组件与菜单能力，用户部门/角色标签使用现有 `status` 插槽展示在标题区右侧，菜单图标与文字使用统一行高居中，知识库菜单支持复制 ID、直接打开编辑弹窗，以及确认后删除并刷新列表。
- 智能体管理页的普通智能体卡片新增“去对话”入口，点击后进入新建对话并预选对应智能体；子智能体卡片不展示该入口。
- 修复 API/Worker Docker 镜像构建失败：后端项目要求 Python `>=3.12,<3.14`，Dockerfile 基础镜像与 `.python-version` 同步到 `python:3.13-slim`，并将 `docker/api.Dockerfile` 的 `COPY` 源路径改为相对仓库根目录的 `backend/...`，与 `docker-compose` 中 `build.context: .` 保持一致；同时移除 `uv sync` 对 BuildKit `--mount` 的依赖并启用 `--no-cache`，避免分别因 Python 版本不兼容、`../backend/...` 越出 build context、未启用 BuildKit 或 uv 缓存残留导致镜像构建失败或体积膨胀。
- 新增用户级配置：保留现有全局配置链路不变，新增 `user_config` 表、`UserConfigSchema` 与无缓存的 `UserConfig` PostgreSQL 读取/保存入口；新增 `/api/user/config`，所有登录用户可读写自己的配置。首个字段为 `enable_memory`（是否启用 Memory），作为预留开关仅持久化与展示，不接入运行逻辑；设置弹窗新增“用户配置” Tab 展示并保存该开关。
- 优化 Skills 管理页展示文案：补充推荐 Skills 与内置 `mysql-reporter` 的卡片描述，避免短描述在两行卡片布局下显得过空。
- 新增 PaddleOCR 云端 API OCR 解析器：支持 `paddleocr_vl_1_6` 调用 `PaddleOCR-VL-1.6` 输出版面 Markdown，支持 `paddleocr_pp_ocrv6` 调用 `PP-OCRv6` 输出纯 OCR 文本；解析器复用 PaddleOCR jobs 提交、轮询与 JSONL 下载逻辑，健康检查仅校验 `PADDLEOCR_API_TOKEN` 配置状态，不创建真实 OCR 任务；知识库上传与临时附件解析弹窗同步增加两个 OCR 选项。
- 优化对话消息代码块交互：助手消息中的 Markdown 代码块右上角新增简约复制按钮，支持点击快速复制代码内容并显示短暂“已复制”反馈。
- 新增 Markdown `html:preview` 辅助可视化预览：仅显式标记的围栏会渲染为 sandboxed iframe，普通 `html` 继续展示源码；预览使用清洗后的静态 HTML/CSS `srcdoc`，按内容自适应高度并最高限制为 700px，超高时保留 iframe 内滚动，流式输出期间复用预览节点避免闪烁；内置 Agent Prompt 同步约束 Markdown 仍为回答主体，HTML 只补齐指标、对比、时间线、关系结构等可视化短板，不承载大段叙事、完整报告或正文解释。
- 新增历史对话搜索：侧边栏增加“搜索对话”入口，打开命令面板式弹窗，支持默认最近对话、新对话入口、搜索中骨架屏、结果列表、方向键选择与 Enter 跳转；后端新增 `/api/chat/threads/search`，按当前用户 active 对话中的非工具消息 `content` 检索并按对话聚合返回命中片段，同时将侧边栏导航项高度统一调整为 32px。
- 模型供应商管理前端开放 Anthropic provider type：Provider Type 下拉仅保留 OpenAI Completions API 与 Anthropic Messages API 两种可选项，保存值继续使用后端枚举，并在供应商卡片中展示友好类型名称。
- 优化 Agent 状态面板子智能体弹窗：弹窗消息列表复用对话消息渲染路径，打开运行中的子智能体时会展示主 run SSE 已路由到 child thread 的流式消息，并在生成中保持与主对话一致的处理态；修复当前 run 的历史半成品消息与 ongoing 流式片段叠加导致同一个子智能体在主对话中重复展示的问题，子智能体状态查询工具不再渲染成独立 Agent 卡片，弹窗会随子智能体条目补齐 run_id 后订阅对应 SSE，并复用主对话的流式平滑输出与底部跟随滚动控制；已完成的子智能体改为直接读取持久化 Message 历史，不再从 Redis run event 重放渲染。
- 增强异步子智能体 `subagent_status`：状态查询会从子 run 的 Redis 事件流反向提取最近 3 条可读进度摘要，并在工具卡中优先展示，终态结果读取语义保持不变；同时移除模型侧 `subagent_events` 工具，Redis 原始事件流继续仅供运行基础设施与前端 SSE 使用，避免包含重复 metadata、query 与嵌套 payload 的事件信封进入模型上下文并被写入 `large_tool_results`。
- 优化任务中心（Tasker）定位为「后台作业实体 + 只读进度面板」。前端修正失效的任务类型标签、状态判断收敛、任务详情补充参数/结果，并把轮询收敛到 store 修复抽屉关闭后角标不更新；取消操作提交后提示“取消请求已提交”，不再将请求受理误报为任务已取消。后端 `TaskContext` 暴露 `payload` 消除私有穿透，进度更新按增量节流降低写放大，新增终态任务保留上限自动裁剪内存与数据库，`_load_state` 恢复历史任务使任务中心重启后仍可见。修复运行中任务关闭时 `shutdown()` 持有状态锁等待 worker、worker 又等待同一锁写入取消状态形成的死锁；生命周期操作改用独立锁串行化，等待 worker 前释放状态锁，并区分服务关闭取消与任务协作式取消，确保关闭能够完成且普通任务取消不会损失 worker。后台任务增加默认 6 小时且可通过 `TASKER_DEFAULT_TIMEOUT_SECONDS` 调整的执行上限，入队时可按单任务覆盖；超时会取消并等待业务协程清理后释放 worker，知识库文件与评估任务同步退出“处理中”状态。
- 知识库访问能力迁移为内置 Skill：新增 `knowledge-base` Skill，绑定 `list_kbs`、`query_kb`、`find_kb_document`、`open_kb_document`、`get_mindmap` 等知识库工具；内置 Agent 不再默认挂载知识库工具，改为读取并激活 Skill 后按需加载，同时保留 `knowledges` 作为知识库资源范围与权限边界。Agent 配置页在启用知识库但显式未选择 `knowledge-base` Skill 时实时展示提示，保存时不阻断。修复 Skill 依赖工具的可执行性：`create_agent` 中「模型可见工具」与「ToolNode 可执行工具」是两套，仅靠 `awrap_model_call` 动态追加工具只会绑定给模型、不进 ToolNode，导致激活 Skill 后调用 `list_kbs`/`query_kb` 报 `not a valid tool`；现由 `resolve_configured_runtime_tools` 统一把所有可见 Skill 依赖的本地工具随基础工具一起注册进 ToolNode（可执行），`SkillsMiddleware` 运行期再按 Skill 激活状态门控模型可见性（保持按需加载）。新增 `search_file` 工具支持按文件名关键词跨/指定知识库搜索文件，并已加入 `knowledge-base` Skill 的依赖工具；其分页统计基于全量扫描结果计算 `total`/`has_more`，避免按 `limit+offset` 截断导致计数失真。
- 增强知识库工具结果豁免：`open_kb_document` 工具结果加入 Summary 卸载豁免名单，避免大文档窗口被摘要后丢失上下文。
- 新增 Yuxi Python CLI 首版底座：新增独立 `packages/yuxi-cli` 包，提供 `remote add/use/list/ping`、`login --browser`、`login --api-key`、`whoami`、`status`、`logout`；配置统一写入 `~/.yuxi/config.toml`，remote URL 只保留实例入口并派生 `/api` 请求路径。后端新增 `/api/auth/cli/sessions` device flow 授权接口与 `cli_auth_sessions` 持久表，浏览器确认后为当前用户创建一次性返回的 API Key；新增公开 `/api/system/discovery` 声明服务端版本、API 前缀、CLI 能力和关键端点，CLI 登录前校验服务端版本至少为 `0.7.1`（`0.7.1.dev*` 按 release tuple 兼容）及对应能力；前端新增 `/auth/cli/authorize` 授权确认页。补充 CLI 本地单测与后端服务/路由单测。
- 安全与健壮性加固：token 兑换接口改为 `POST /api/auth/cli/sessions/token`，`device_code` 改走请求体，避免凭据出现在访问日志的 URL 路径中；兑换与批准会话时对会话行加 `with_for_update` 行锁，防止并发/重试导致重复签发 API Key；CLI 浏览器登录轮询区分瞬时错误（网络层错误、5xx）与终止错误，瞬时错误继续重试而非中断整个登录；`config.toml` 以 `0600` 原子创建并对名称等写入值做引号/反斜杠转义，避免明文凭据短暂可读及特殊字符破坏配置；API Key 认证在绑定用户失效时改为直接拒绝，不再 fallback 到部门管理员或 superadmin，创建 API Key 时校验部门与关联用户一致，用户软删除会同步禁用其 API Key；进一步要求 API Key 必须绑定具体用户，启动 schema 演进会清理历史未绑定用户的 API Key 并将 `api_keys.user_id` 收紧为非空；Dashboard 管理接口与前端入口改为仅 superadmin 可访问；用户软删除脱敏名改用用户主键生成，避免短哈希碰撞触发唯一索引冲突；前端授权页新增确认提示与对结构化错误 `detail` 的兼容渲染。
- 收敛 API Key 生成逻辑：移除独立 API Key 生成服务，统一通过 `AuthUtils.generate_api_key()` 生成 CLI 授权与用户管理中的 API Key。
- 收敛认证模块命名：CLI 浏览器授权路由合并到 `auth_router.py`，授权会话服务迁移到 `auth_service.py`。
- 为 CLI 知识库上传补齐后端接口边界：discovery 新增 `cli.kb_upload` 能力声明；普通文件上传接口在传入 `kb_id` 时先校验知识库存在且支持文档，校验通过后才读取文件或写 MinIO；新增同步 `POST /api/knowledge/databases/{kb_id}/documents/add`，用于把已上传的 MinIO 文件添加为知识库文档记录但不解析、不入库、不进入 Tasker；新增 `GET /api/knowledge/databases/{kb_id}/documents/exists?filename=...`，用于上传前按文件名或相对路径检查知识库内是否已有同名文件；旧 `/documents` ingest 入口保留兼容，但在 enqueue 前补充空 items、非 MinIO URL 与缺失 content hash 的请求级校验。
- 新增 `yuxi kb upload` 上传命令：默认仅包含 `.md/.txt/.docx/.html/.htm`，省略 `--kb-id` 时会从 remote 拉取并只展示支持文档上传的知识库，支持非全屏的方向键单选知识库与多选文件类型；支持 `--include-ext/--exclude-ext` 与 `--concurrency` 控制本地并发队列，并发默认 10、上限 300；交互终端上传阶段显示进度条，非交互输出保留文本进度；每个并发单元默认会先按相对路径调用 `/documents/exists` 检查知识库中是否已有文件，存在则直接跳过，传入 `--force-upload-file` 时跳过该预检并完全依赖上传接口的重复文件校验；单文件上传成功后立即调用 `/documents/add` 添加该文件记录，不触发解析/OCR/入库；目录上传通过 `source_paths` 保留相对路径，后端创建文件记录时使用该路径作为展示文件名以保持前端目录层级；上传接口返回“同内容文件已存在”时按已上传过跳过，不再作为错误展示；大批量上传调度改为有界提交，避免数十万文件时一次性创建全部 future 导致资源峰值过高。
- 发布 `yuxi-cli` 到 PyPI，并新增 GitHub Release 触发的 PyPI Trusted Publishing 工作流；文档新增命令行工具使用说明；CLI 运行访问 remote 的命令前会先输出当前 CLI 版本、remote 名称和 URL。CLI 输出测试在断言前去除 ANSI 样式，避免 GitHub Actions 的强制彩色输出拆分版本号、URL 与参数名并误阻塞 PyPI 发布。
- 修复知识库文件入库/解析成功却被统计为失败（#793）：成功的文件元数据会固定携带 `error: None`，而后台任务此前以「结果中是否存在 `error` 键」判定失败，导致成功项也被计入失败数并在全部成功时仍抛出「处理完成，失败 N 个」。改为统一通过 `_is_failed_item` 按「显式 `status == failed` 或非空 `error`」判定，覆盖入库、解析、单独解析/入库三处统计。
- 修复 Windows 初始化脚本自动生成 JWT 配置失败（#804）：`init.ps1` 改用 Windows PowerShell 兼容的 `RandomNumberGenerator.Create().GetBytes(...)` 生成随机字节，避免旧 .NET 环境缺少 `RandomNumberGenerator.Fill()` 导致按 Enter 自动生成时报错。
- 优化 Bash 与 Windows 初始化脚本：目标镜像标签已存在时直接跳过重复拉取；已有 `.env` 会逐项检查必填 API Key、JWT 密钥、实例 ID 和 Sandbox Provisioner Token，缺失或为空时提示输入，安全配置支持回车生成，并避免写入重复键。
- 优化知识库文件列表状态流转与文件预览边界：`uploaded/parsed/error_parsing/error_indexing` 状态分别展示解析、入库或重试操作；源文件预览与解析后的 Markdown 查看分离，txt/图片/Markdown/HTML/PDF/代码类按源文件类型预览；Office 源文件仅支持 `.docx/.pptx`，点击预览时按需生成并缓存 PDF 预览内容，由同一个预览接口直接返回，不再把解析 Markdown 产物当作源文件预览。
- 收敛知识库分块策略选项来源：后端以单一 `CHUNK_PRESETS` 配置派生 preset id、描述和选项列表，并新增 `/api/knowledge/chunk-presets`；前端分块策略选择器改为通过接口读取选项，避免前后端重复维护同一份文案。
- 优化大规模知识库文件列表加载：知识库详情接口默认不再返回全量 `files`，新增按 `parent_id/path_prefix/page/page_size/status` 查询的轻量文件列表接口；前端文件管理页改为目录懒加载与服务端分页，后端按 `source_path`/路径型文件名聚合虚拟目录，列表项只保留交互所需字段，顶部统计改用后端聚合结果，避免数十万文件场景下前端全量建树和传输压力。工作区知识库文件浏览统一改用同一套分页懒加载查询，支持真实目录和虚拟目录页码分页，非文档型知识库不再出现在工作区文件源中；文件浏览组件和后端列表接口均不再承载文件名搜索，后续搜索能力由独立后端接口和组件实现；文件列表展示抽出共享 `FileBrowserTable`，知识库详情和工作区共用展示层，并移除原知识库文件列表拖拽移动入口。
  修复二级目录点击“全部文件”仍沿用当前 `parent_id` 的问题，显式根目录导航会清空目录上下文并重新加载根目录。
- 优化知识库启动元数据加载：服务启动时不再把全部 `knowledge_files` 记录加载进 `self.files_meta`，文件解析、入库、预览、下载、打开内容等单文件操作改为按 `file_id` 从数据库懒加载；文件状态流转改为通过数据库窄字段更新和状态条件更新完成，移除进程内处理队列修复逻辑，避免 api/worker 多进程下出现虚假的状态修复；文件统计刷新改用数据库聚合，文件大小补全从启动阶段移入显式统计修复任务，并收敛处理参数合并日志，避免大规模文档场景下启动内存和日志压力随文件数线性放大。
- 调整知识库待处理统计卡行为：文件管理顶部“待解析/待入库”统计卡从状态筛选改为提交对应后台处理任务；新增按待处理状态批量解析/入库接口，任务内按 500 条游标分页读取文件 ID，避免前端一次拉取和提交海量 ID；显式选中文件解析/入库接口增加 1000 个 ID 的单次上限。
- 修复大规模知识库统计修复失败：`repair_missing_file_stats` 不再对未入库文件查询 chunk 表，未入库文件残留的 chunk/token 统计会归零；chunk repository 的批量 `IN` 查询统一分批执行，避免 asyncpg 单条 SQL 参数超过 32767。
- 优化思维导图构建接口设计，支持增量构建和更新：新增 GET /mindmap/diff 接口检测文件变更，POST /mindmap/generate 新增 incremental 参数支持增量更新；纯删除场景无需 AI 调用（递归树手术），新增文件时 AI 整合进现有分类结构；思维导图文件加载改为显式 repository 查询，增量 diff 会按已追踪 file_id 补查分页外文件，避免把分页文件列表误当全量文件集；前端导图 Tab 新增"增量更新"按钮和变更数量 badge。修复删除文件后知识导图仍展示旧内容：单文件删除接口成功后调用 `remove_file_from_mindmap`、批量删除接口成功后调用 `batch_remove_files_from_mindmap`，同步移除导图快照中对应叶子节点，无需用户再手动增量更新。
  导图文件查询改为覆盖知识库全部目录中的非文件夹记录，根目录为空但子目录有文件时也可正常生成和增量检测。
- 优化文档结构与智能体运行说明：项目简介去除对 LangGraph 具体版本的强调；中间件文档按当前内置 Agent 链路重写，补充知识库工具、Skills 激活、附件/文件系统、子智能体 task、Summary 上下文压缩与工具结果卸载机制；知识库文档补充知识导图与示例问题生成机制；Langfuse 集成文档从“智能体开发”移动到“高级配置”分组。
- 移除知识库普通上传接口遗留的 `allow_jsonl` 参数，上传类型判断统一依赖 `SUPPORTED_FILE_EXTENSIONS`；评估数据集 JSONL 继续通过独立评估接口上传。
- 修复 Dependabot esbuild 告警：web 与 docs 统一锁定 `esbuild@0.28.1`，docs 同步升级 Vite/Vue 插件 override 并固定 pnpm 版本，避免旧锁文件继续解析到存在漏洞的 esbuild 版本。
- 修复 CORS 与依赖安全告警：后端 CORS 改为通过 `YUXI_CORS_ORIGINS` 配置允许来源，开发环境默认仅允许本机前端端口，生产环境未配置时不开放跨域，显式使用 `*` 时会关闭 credentials；同步刷新前后端锁文件，将 `aiohttp`、`cryptography`、`langchain`、`langchain-anthropic`、`pypdf`、`python-multipart`、`starlette`、`pyjwt`、`torch`、`torchvision`、`dompurify`、`js-yaml`、`markdown-it`、`vite` 升级到安全版本。
- 修复添加/编辑 MCP 弹窗中环境变量无法新增的问题：环境变量编辑器存在 rows -> object -> rows 的双向同步回环，`modelValue` 变化时会完全根据已有 key 重建行，导致只填了 key 的行（含刚点击「添加变量」生成的空行）被过滤掉而无法新增；现在仅当传入值与组件自身 emit 的内容不一致时才重建行，避免回声覆盖未填 key 的行。
- 修复模型与知识库后端导入循环：`yuxi.models` 改为惰性导出模型选择函数，知识库可见范围和知识库工具延迟读取全局 `knowledge_base` 实例，避免单测、热重载或轻量导入知识库包时因模块尚未完成初始化而失败。
- 修复知识库创建权限持久化一致性：创建知识库时由 Manager 归一化 `share_config/created_by` 后作为受控记录字段随首次知识库元数据插入写入数据库，避免先插入基础记录再二次更新权限字段产生短暂不一致。
- 修复 HTML 预览 iframe 高度问题：侧边预览模式改为 `height: 100%` 适应父容器，避免底部内容裁切；全屏预览模式移除 `min-height: calc(80vh - 40px)`，避免短内容下方白边；iframe 设为 `display: block` 消除行内基线间隙导致的底部白边；全屏渲染改用独立 `srcdoc`（不注入 `zoom`）按 100% 显示，侧边预览仍保持 0.75 缩放。
- 对话消息图片支持点击全屏预览：对话中用户上传的图片支持点击放大查看，复用文件预览的全屏蒙层交互（Teleport 蒙层，点击图片/空白处或按 Esc 关闭），不引入额外依赖。
- 新增 Agent token usage 状态快照，在状态面板中作为普通可折叠分组展示完整 `messages`、当前传给 LLM 的 `messages`、system/tools 构成、输入构成堆叠条和上下文窗口占用估算。
- 优化 Agent token usage 状态面板展示：后端补充 LLM 内容消息与工具消息的 token/count 拆分字段，前端将内容消息、工具消息、系统消息与工具定义分开展示，并修正上下文窗口/剩余信息换行与对话流式输出期间的底部跟随滚动。
- 收敛 Agent `read_file` 多模态边界：仅 UTF-8 文本和图片可读，PDF/Office 文档会引导使用 `ocr_parse_file` 转为 Markdown，音视频及未知二进制不再注入模型消息；OpenAI 兼容链路的 tool-role 图片桥接从私有 payload 覆盖迁移到公开模型中间件，Provider 明确拒绝图片输入时会自动调用 `ocr_parse_file` 提取文字，并在后续请求中移除同一张历史图片，避免文本模型重复报错。
- 新增默认 OCR 解析引擎配置 `default_ocr_engine`，普通登录用户可读取系统配置；知识库上传弹窗与临时附件解析弹窗默认选中系统默认 OCR，解析入口仅在未显式传入 `ocr_engine` 时使用该默认值。修复读取该配置时因反向导入知识库模块导致配置初始化循环、并中断后续配置加载的问题；OCR 注册表改为轻量模块，知识库单例迁移到显式 runtime 入口，解析器调用方直接导入真实定义模块，包初始化不再加载运行对象。
- 新增 Agent 内置 `ocr_parse_file` 工具：只允许解析 `/home/gem/user-data/{workspace,uploads,outputs}` 下的沙盒虚拟路径文件，使用指定或系统默认 OCR 引擎生成 Markdown，并把结果写入 `outputs/ocr/*.md`；工具返回结果文件路径、字符数和短预览，不写入知识库 MinIO，也不创建知识库文件记录。
- 收敛 Agent Invocation 服务边界：新增 `agent_invocation_service.py` 承接 agent-call/eval 的外部调用语义、同步等待、异步响应与 OpenAI-compatible 响应装配；`agent_invocation_router.py` 收敛为 HTTP 适配层，`agent_run_service.py` 只保留通用 AgentRun 生命周期能力，`subagent_run_service.py` 改为调用公开 AgentRun 创建 API，不再穿透私有函数。
- 修复 Agent 状态读取与消息落库在重新读取 LangGraph checkpoint 时未传入运行时 context 的问题，避免主智能体或子智能体线程因系统默认模型已不可用而查询状态/保存历史失败；模型供应商管理页新增默认模型保护，阻止删除、停用默认模型所属供应商或移除当前默认模型。
- 评估数据集自动生成支持断点续跑：生成过程中按 `YUXI_DATASET_PERSIST_BATCH_SIZE`（默认 1）批量持久化已生成的题目，任务失败或中断后可从已持久化进度继续生成；新增 `POST /api/evaluation/databases/{kb_id}/datasets/{dataset_id}/resume` 接口与前端"继续生成"按钮。修复生成器先收集后产出导致批量持久化在生成中途不生效的问题：改为 worker 产出即流式回报、消费端按 attempt_no 重排输出，异常或取消时已产出未落库的题目（含队列中未消费与 buffer 残余）一并保存；恢复接口改用原子化入队，消除并发恢复创建重复任务引发的唯一约束冲突。失败数据集支持查看已持久化题目：数据集详情接口状态限制放宽为 completed/failed 白名单，前端放开失败数据集的点击查看，下载与发起评估仍仅限生成完成。
- 优化 Agent 上下文压缩：Yuxi 的 DeepAgents summary adapter 在生成 summary 与写入 conversation history 时，会先对本次模型调用的临时消息视图执行 L1 结构精简，截断旧 `write_file`/`edit_file` 大参数，并把超过阈值的大 `ToolMessage.content` 写入 `outputs/large_tool_results` 后替换为路径和有限预览；L1 不修改 LangGraph state 原始消息，L1 后若上下文低于入口阈值的 40% 则直接调用模型，不生成 summary event，仍超过时才进入 L2 summary。L2 继续使用 DeepAgents `_summarization_event.cutoff_index` 重建 effective messages；Summary 阈值判断改为使用 Yuxi 自己的近似 token 计算结果，不再根据 provider `usage_metadata.total_tokens` 或 usage scaling 提前触发；首次写入 `conversation_history` 前读取旧文件的 sandbox 404 会按 `file_not_found` 处理，不再产生误导性 warning；`present_artifacts` 会拒绝展示 `large_tool_results` 与 `conversation_history` 等工具调用阶段文件。新增管理员可配置项 `summary_keep_messages`、`summary_prompt`、`summary_tool_result_token_limit` 与 `max_execution_steps`，分别控制摘要后保留消息数、摘要提示词、summary 阶段工具结果预览上限和 LangGraph `recursion_limit`。
- 收敛普通聊天模型加载链路：`select_model` 保留旧 `.call()` 调用契约，内部改为通过 LangChain chat model adapter 复用 Agent 侧模型加载器，统一 OpenAI-compatible、Anthropic 与 Gemini 等 provider 的运行时适配；移除旧 `OpenAIBase` wrapper，默认重试策略迁移为 LangChain provider 参数。
- 统一 Redis 客户端管理：新增 `yuxi.storage.redis` 作为 Redis 配置、短生命周期同步客户端、共享异步客户端与 ARQ RedisSettings 的唯一基础设施入口；运行队列、系统配置快照同步、模型缓存和 worker 不再各自散落读取 `REDIS_URL` 或直接创建 Redis 客户端，Redis 连接失败日志统一使用脱敏 URL。
- 新增系统配置 Redis 快照同步：管理员配置以 PostgreSQL `config_options` 为唯一持久化来源，成功写入后更新 Redis 缓存版本；API 与 worker 按需读取同一配置，Redis 不可用时回到 PostgreSQL。存储域与 sandbox 配置仍属于启动期环境变量，修改后需重启保证生效；移除无运行时调用点的 `enable_reranker` 与 `default_agent_id` 配置字段。
- 优化 FastAPI 请求链路并发能力：Milvus 知识库检索中的同步 embedding、向量/BM25/混合检索调用，以及图谱查询中的同步 Milvus/Neo4j 读操作（含连接建立）统一通过有界 `asyncio.to_thread` 在线程中执行，避免阻塞 API 事件循环；并发上限按事件循环懒加载信号量控制，不改变检索默认行为与参数上限。
- 修复 AgentRun worker 在 LLM 流式响应期间长期占用 PostgreSQL 连接：chat 与 resume 在完成运行时解析、会话和附件等预处理后，进入流式执行前显式提交事务并归还业务连接，最终消息保存时再按需获取连接。
- 修复异步文档解析阻塞 API 事件循环：DOCX、PPTX、XLS/XLSX、DOC、CSV 与 HTML 的同步转换统一下沉到工作线程，文本读取改用异步文件 I/O；Docling 单例转换增加线程互斥，避免并发解析共享转换器，并补充事件循环可继续调度的回归测试。
- 改进 OpenAI 兼容提供商流式工具调用兼容（替代 v0.7.0 的按 provider 禁流式处理）：根因是 LangGraph v3 流式累积对 tool_call 字段“后值覆盖”，SiliconFlow、阿里云百炼等在参数续片里把 `name`/`id` 下发为空字符串覆盖首片真实值。改为 `_ToolCallChunkFixChatOpenAI` 把续片空串 `name`/`id` 归一化为 `None`，对所有 OpenAI 兼容 provider 通用生效且保留流式，移除原 `_NON_STREAMING_TOOL_CALL_PROVIDERS` 名单。
- 新增 Agent 评估运行入口：`POST /api/agent-invocation/eval/runs` 会创建正常对话与 AgentRun，复用 worker 执行链路，并以 `source=agent_evaluation` 与 `agent_invocation_meta.evaluation` 标记写入 conversation、AgentRun 输入消息与 Langfuse trace；接口阻塞至运行结束后直接返回最终结果（状态、最终 assistant 输出、Langfuse trace id），并支持通过 `include_trajectory_summary` 按需返回轻量工具调用轨迹摘要。`yuxi-cli` 新增 `yuxi agent eval` 命令，用于从 Langfuse 数据集读取输入并回传实验输出
- 对话消息点赞/点踩反馈接入 Langfuse score：本地 `MessageFeedback` 保存成功后，如助手消息已关联 Langfuse trace，则同步写入 `user-feedback` score，点赞为 `1`、点踩为 `0`，点踩原因写入 comment，便于在 Langfuse 中按用户反馈筛选 trace。
- 新增外部系统 Agent 调用入口：独立 `agent-invocation` router 提供 `POST /api/agent-invocation/agent-call/runs` 与 `POST /api/agent-invocation/agent-call/runs/result`，字段沿用 Yuxi 命名（`agent_slug/thread_id/request_id/model_spec`），复用 AgentRun 队列和结果读取能力；支持非流式同步等待或 `async_mode=true` 立即返回 `run_id`，Agent Call 不允许通过 `agent_call_meta.context` 覆盖 Agent context，运行时模型覆盖只允许走独立 `model_spec`；修复无 `thread_id` 且模型校验失败时提前提交空对话，导致孤儿对话和 `request_id` 失败重试非幂等的问题；Agent Call 的 `messages[].content` 兼容 OpenAI 风格的 `text`/`image_url` 多模态数组，纯文本数组不再误报 422，图片输入会保留原始 LangChain 多模态消息供 AgentRun worker 恢复；Agent Eval 与 Agent Call 统一通过 conversation-backed invocation helper 创建 run，后续定时任务等入口只需做请求解析和结果出口适配。
- 修复 Agent Invocation 创建的 eval/call 对话进入用户对话导航的问题：侧边栏最近对话与对话搜索会按 conversation metadata `source` 排除 `agent_evaluation` 与 `agent_call`，保留 run/conversation 持久化与结果追踪能力。
- 下沉 AgentRun 基础能力：将「读取某个 run 的最终结果」（`get_agent_run_result`/`load_agent_run_result`，含状态、最终 assistant 输出、Langfuse trace id 与错误）与「阻塞至 run 终结再取结果」（`await_agent_run_result`，复用有限事件流、无额外轮询）提升进 `agent_run_service`，供 chat/eval 及未来定时任务统一复用；eval 运行入口改为非流式复用该能力（不再做 SSE 封装），移除其私有结果构建逻辑（结果不变）。
- 重构 AgentRun 接口底座：`agent_run_service` 拆出内部 `create_agent_run`、`enqueue_agent_run` 与 `request_cancel_agent_run`，保留现有 `/api/agent/runs` 行为并新增 `/api/agent/runs/{run_id}/result` 结果读取接口；`AgentRunRepository` 增加按 `parent_agent_run_id` 查询 child run 的能力，为后续异步 subagent 生命周期控制预留统一入口。
- 修复子智能体流式事件兼容：Yuxi task middleware 的 DeepAgents 子智能体 transformer 改用专用 `yuxi_subagents` projection，避免与 LangChain `create_agent` 默认注册的 `subagents` projection 冲突导致运行流式消息时报错；子线程路由收集优先读取 Yuxi projection，并保留原 `subagents` fallback。
- 重构 AgentRun 与子智能体运行链路：保留现有 `/api/agent/runs` 行为并新增 `/api/agent/runs/{run_id}/result` 结果读取接口；子智能体新增 `subagent_start/status/cancel/await` 工具，支持后台启动、轻量进度查询、等待结果、取消运行和已完成 child thread 续跑；同一用户、同一子智能体、同一 conversation thread 存在运行中 run 时返回 busy，不做隐藏排队。
- 修复子智能体同步等待超时语义：`await_agent_run_result` 在有限 SSE 等待结束后会校验 run 终态，非终态时抛出明确等待超时；`task` 与 `subagent_await` 不再把仍在运行的子智能体误报为“已完成但无文本结果”，同步 Agent Call / Eval 入口遇到等待超时返回 504 和当前 run 快照。
- 收紧子智能体运行创建边界：`SubagentRunService` 显式拒绝以子智能体 run 作为父 run 创建新的子智能体，固化“不支持孙子智能体”的架构约束。
- 修复 AgentRun busy 检查的并发窗口：为同一用户、智能体和 conversation thread 的非终态 run 增加数据库部分唯一索引，并在插入冲突时返回现有 `run_busy` 结构，避免不同 `request_id` 并发启动绕过忙碌检查；AgentRun 创建冲突改用局部 savepoint 处理，避免 `_create_agent_run` 在共享 session 上 rollback 撤销调用方刚创建的子智能体线程关系或输入消息。
- 收敛 AgentRun 数据模型与输入语义：运行记录统一使用 `agent_slug`、`conversation_thread_id`、`created_by_run_id`、`input_message_id` 等字段，子智能体通过 `subagent_threads` 关系表维护 parent/child conversation 归属；补齐旧库升级时 `agent_runs` 旧字段到新字段、`subagent_threads.subagent_slug/created_by_run_id` 的静默回填与约束收敛，并在创建部分唯一索引前终结重复活跃 run，避免早期分支库保留 nullable schema 或历史重复活跃数据阻塞升级；Agent 状态中的 `subagent_runs` 改为以 `run_id` 作为执行身份，`resume` 请求字段明确为 `Command(resume=...)` 输入载荷。
- 精简旧链路与失败语义：恢复审批统一走 `POST /api/agent/runs` 的 `resume` 载荷，移除旧 `POST /api/chat/thread/{id}/resume` 流式接口和已废弃的 `chat_service.agent_chat`；子智能体运行缺少必要线程上下文时直接报错，状态查询只在真实缺失或无权访问时返回 404，内部运行记录格式异常返回 500。
- 统一流式事件线程 ID 提取契约：新增共享 `extract_thread_id` 工具，`BaseAgent`、聊天服务和 run worker 统一只读取规范化事件的一层稳定路径，并通过显式 fallback 处理父线程归属，避免递归扫描嵌套 metadata 导致父/子线程事件路由分歧。

## v0.7.0 (2026-06-13)

### 破坏性变更

- Provider 与模型配置收敛：移除旧版 v1 模型配置与 Ollama 支持，运行时模型统一使用 `provider_id:model_id` 与独立 provider 模块；自定义 provider 实现逻辑从文件移动到数据库，并从 config 文件迁移到 provider 模块。
- 智能体运行时语义收敛：用户可见的 `AgentConfig` 收敛为数据库持久化的一级 `Agent`，内置 Python Agent 改为智能体后端；聊天、运行任务、恢复审批和文件预览均从线程绑定的 Agent 解析运行时上下文，前端只提交 `agent_id`。
- 知识库能力边界收敛：移除 Upload 与 LightRAG 知识库/图谱能力，知识库类型收敛为 Milvus 与只读连接器；知识库 API 统一使用 `/databases/{kb_id}/xxx` 形式，并整合 mindmap / eval 等子接口。
- Agent 资源默认选择与权限过滤：未显式配置工具、知识库、MCP、Skills、子智能体时默认启用当前用户可访问/可用的全部资源，显式选择后按允许列表过滤；Agent 创建前统一完成最终资源权限过滤、知识库 `kb_id` 可见范围派生和 Skill prompt/readable 依赖闭包派生。
- Skill 安装与权限模型收敛：Skill 元数据使用 `source_type/share_config/enabled` 表达来源、生效范围与启用状态；内置 Skill 启动或同步时自动写入数据库并默认全局启用，上传和远程添加统一改为解析草稿后确认安装，不保留旧直接安装兼容路径。
- 历史兼容层精简：移除 sandbox provisioner `local` 后端别名、ask_user_question 单问题旧协议、JWT 历史默认密钥特殊判断、内置 Skill `SKILLS.md` 文件名回退、运行事件数字 seq 兼容和前端旧字段回退。
- 用户身份命名收敛：原业务登录标识统一改为 `uid`，Agent/LangGraph runtime、conversation、agent_run、sandbox 路径和前端用户态均使用字符串 `uid`；`user_id` 仅保留给外部响应中的数值 `users.id` 或真实外键场景。

### 开发记录

- 发布版本号更新至 `0.7.0`，同步 package、Docker 镜像标签与快速开始分支引用。
- 新增内置「深度研究」多智能体：编排器 Agent（`deep-research`，ChatbotAgent 后端）负责澄清、拆解、并行调度子智能体与综合成稿，配套两个子智能体 `research-explorer`（围绕单个子问题多轮检索网页/知识库并返回带引用发现）和 `fact-verifier`（对抗式核验关键论断、标注冲突与置信度）；完整研究方法论沉淀为新增内置 Skill `deep-research`（依赖 `tavily_search`），编排器运行时读取并据此调度。三者随 `lifespan` 启动通过 `AgentRepository.ensure_deep_research_agents` 幂等落库（已存在不覆盖管理员修改）。
- 新增内置 `general-purpose` 通用任务子智能体：使用 `SubAgentBackend` 与空运行配置，作为 `task` 工具的通用委派目标，由启动初始化自动写入数据库。
- 收敛 MCP 创建与编辑入口：前端移除整段配置文本入口和模式切换器，仅保留表单字段提交；后端 MCP 创建/更新请求拒绝额外配置字段，避免绕过表单约束。
- 调整内置 MCP 默认项：移除 `sequentialthinking` 的系统内置同步，启动同步时清理历史系统内置记录，保留用户手动创建的同名 MCP。
- 图片生成能力迁移为 Skill：Qwen-Image 从内置 Python 生成工具迁移到内置 Skill `image-gen`，模型调用与图片下载在 Agent 沙盒中完成，生成结果保存到 outputs 并通过 `present_artifacts` 展示，为多图片生成模型接入复用同一产物展示链路。
- 优化前端头像加载兜底：用户与智能体头像优先展示已配置图片，加载失败后回退到基于 ID 的 DiceBear 默认头像；离线或默认头像不可达时显示名称前两个字和稳定背景色。
- 降低知识库路由与工具模块复杂度：示例问题生成迁移到知识库 utils，文件上传统一 100 MB 限制，URL 预处理入库路径与旧 `content_type=url` 行为收敛，并修复 uid、导出 MIME 与异常透传等路由问题。
- 重构智能体配置语义：用户可见的 `AgentConfig` 收敛为数据库持久化的一级 `Agent`，内置 Python Agent 改为智能体后端；新增 `/api/agent` 管理与运行接口，聊天、运行任务、恢复审批和文件预览均从线程绑定的 Agent 解析运行时上下文，前端只提交 `agent_id`，并在模型配置页新增“智能体”管理页签。
- 删除 Upload 与 LightRAG 图谱/知识库能力：知识库类型收敛为 Milvus 与 Dify，只保留 Milvus 知识库内图谱构建/展示/检索，移除独立 `/graph` 页面和默认上传图谱工具。
- 收敛只读知识源连接器：新增 `ReadOnlyConnectors` 基类，Dify 改为声明自身创建参数与校验规则，新增 Notion Data Source 只读知识库并支持 Search/Find/Open；知识库类型接口返回创建参数 schema，前端新建表单按类型动态渲染非 Milvus 配置并统一保存到 `additional_params`。
- 新增知识库 Chunk 持久化：Milvus 知识库索引/更新流程会将 chunks 双写到 PostgreSQL `knowledge_chunks` 表与 Milvus，文件内容查看优先查询 PostgreSQL，并为位置信息、图谱实体关联、标签和抽取结果预留结构化字段；chunk 入库改为分批 embedding 与分批写入，避免大文件一次性写入触发 gRPC 消息大小限制；入库成功后将单文件 chunk 数与 token 数写入文件元数据，并将知识库级总 chunk 与总 token 汇总保存到 metadata，前端文件管理页展示该统计并支持一键修复历史文件缺失的统计值。
- 完善 Milvus 知识库图谱构建：修复 Chunk 图谱写入返回值、Neo4j 同步写入阻塞事件循环、重复构建任务竞态、图谱查询提前终止、Neo4j 连接复用、LLM 抽取超时重试和前端错误详情展示等问题；图谱构建会将 entity/triple 本体与 chunk 引用写入 PostgreSQL，并为唯一 entity/triple 建立 Milvus 语义索引，单文件删除时同步清理图谱引用和孤儿向量。
- 优化图谱抽取器配置：未配置时在图谱中心展示配置入口，抽取方案收敛为 LLM，前端仅保留“更多拓展中”占位；LLM 抽取器使用固定 Prompt + 自定义 Schema，并支持模型参数与并发队列数；已配置后允许修改参数并提示重置重抽风险。修复上传并入库新文件时旧内存 metadata 覆盖数据库图谱配置的问题。
- 新增 Milvus 图谱检索链路：Query 可召回图谱实体和三元组，结合 Chunk 命中实体构造 seed entity，读取 Neo4j 2-hop 子图后用 igraph 执行 PPR，最终以 Chunk 为产物并通过 RRF 与原 Chunk 召回融合；检索配置改为 dataclass 元数据生成，支持 `depend_on` 控制重排序和图检索参数展示。
- 收紧用户管理部门隔离：普通管理员创建用户时固定归属本部门，用户列表、访问选项、详情、更新和删除接口均限制在本部门范围内。
- 修复用户管理列表超过 100 人时被默认分页截断的问题：前端按 `skip/limit` 分批加载用户，并在用户卡片列表中补充分页渲染。
- 调整 Agent 资源默认选择与运行时上下文：未显式配置工具、知识库、MCP、Skills、子智能体时默认启用当前用户可访问/可用的全部资源，显式选择后按允许列表过滤；Agent 创建前统一完成最终资源权限过滤、知识库 `kb_id` 可见范围派生和 Skill prompt/readable 依赖闭包派生，聊天运行时与文件系统预览复用同一结果。
- 重构 Skills 权限与安装流程：Skill 增加 `source_type/share_config/enabled`，内置 Skill 作为启动同步入库的全局资源，不再保留前端安装/更新状态，支持启停但不允许删除；上传和远程添加统一为解析草稿后确认生效范围，安装 slug 优先读取 `SKILL.md` 的 `slug` 字段并保留 `name` 展示名，压缩包名称不参与 slug 校验；管理端支持编辑生效范围与启停；Agent 运行时按当前用户可访问 Skills 派生 prompt/readable 依赖闭包并限制挂载/激活，Skills prompt 改为模型请求级注入以避免污染 runtime context；主智能体恢复 `install_skill` 工具，允许当前用户安装私有 Skill 并激活当前会话，子智能体配置和运行态均禁用该工具。
- 精简历史兼容层：移除 sandbox provisioner `local` 后端别名、ask_user_question 单问题旧协议、JWT 历史默认密钥特殊判断、内置 Skill `SKILLS.md` 文件名回退、运行事件数字 seq 兼容和前端若干旧字段回退。
- 重构知识库共享权限：`share_config` 改为全局共享、部门共享、指定人可访问三档，部门共享必须包含当前用户部门，指定人可访问必须包含当前用户，并补充权限过滤测试。
- 移除知识库沙盒文件系统映射：不再通过 `/home/gem/kbs` 暴露知识库文件树，Agent 继续使用 `query_kb` 与 `open_kb_document` 访问知识库内容。
- 修复 MinerU 文档解析配置说明：文档处理指南原先指引启动 `openai-server`（30000 端口，仅提供 `/v1/chat/completions`），与解析器实际调用的 `/file_parse` 接口不匹配导致 `mineru_ocr` 不可用；更正为使用项目内置的 `mineru-api` 服务（30001 端口），并补充镜像构建与显存调优说明。
- 规范 Agent 知识库 Search/Find/Open 工具协议：`resource_id` 统一表示知识库 `kb_id`，Search 返回结构化 `resource_id/file_id/chunk` 结果，新增 `find_kb_document` 在已知文件内做关键词或正则定位，Open 默认窗口扩大到 1800 行。
- 收敛知识库分块配置：分块预设仅表达策略选择，通用分块参数统一通过 `chunk_parser_config` 传递；移除 `chunk_size`、`chunk_overlap`、`qa_separator` 等旧 root 字段兼容。
- 收敛知识库文件解析参数：文件级 `processing_params` 统一保存 `ocr_engine` 与 `ocr_engine_config`，解析阶段直接使用该结构并保留分块参数快照。
- 修复知识库文件大小显示为 0 的问题：文件上传时 `file_sizes` 参数未正确传播或历史数据缺失导致 DB 中 `file_size` 为 `None`；新增 `MinIOClient.stat_file/astat_file` 获取文件大小方法，`add_file_record` 在 `size` 缺失时从 MinIO 回补，`_load_metadata` 加载元数据后自动为缺少 `size` 的文件从 MinIO 补全并持久化。
- 优化评估基准自动生成：生成任务支持配置队列并发数，默认 10，范围 1-20。
- 完善模型供应商类型：普通聊天模型运行时新增 Anthropic provider type 适配，并清理不再支持的旧 provider type 入口。
- 重梳理知识库评估存储：评估数据集、题目、评估运行和逐题结果统一入库，JSONL 仅作为导入/导出格式；后端和前端 API 统一使用 dataset/run 语义；评估运行支持用户命名，历史记录按名称展示，综合评分只聚合检索指标。
- 扩展知识库上传来源：添加“从工作区上传”模式，后端将当前用户工作区文件预处理上传到 MinIO，前端沿用现有 `addDocuments` 入库链路提交 MinIO URL、内容哈希和文件大小。
- 重构知识库详情页布局：`DatabaseInfo` 改为顶部详情 header + 左侧功能 tab 侧边栏 + 右侧内容区，Milvus 默认进入文件管理，并将检索测试、知识图谱、知识导图、检索配置、RAG 评估和评估基准统一纳入侧边栏导航；只读连接器保留检索测试与检索配置。
- 整合知识导图接口：移除独立 mindmap router 与前端 API 模块，思维导图生成、查询和文件列表接口统一收敛到知识库 API 下。
- 收敛独立模型配置模块运行时：运行时 chat / embedding / rerank 均统一从 provider 模块与模型缓存读取 `provider_id:model_id`；旧版静态模型配置、v1 slash spec、旧模型列表接口和 Ollama 适配已移除；内置 provider 模板补充 XiaomiMiMo、XiaomiMiMo Token Plan CN 与 Kimi Code（`kimi-for-coding`）。
- 调整智能体模型配置默认值：`BaseContext.model` 默认保持为空，运行时按“请求模型 > 智能体配置模型 > 系统默认模型”解析；子智能体未配置模型时继承主智能体当前运行模型，避免把系统默认模型固化进每个智能体配置。
- 调整智能体配置归属与字段权限：`AgentConfig` 从部门共享改为按 `uid` 隔离，所有登录用户可管理自己的配置；`BaseContext` 支持字段级 `auth` 元数据，后端按用户角色过滤可见与可保存的配置项。
- 新增用户级沙盒环境变量：增加 `agent_envs` 表与 `/api/user/agent-env` 接口，设置面板支持当前用户维护 Agent 沙盒环境变量；创建新沙盒时与全局 `sandbox.env` 合并注入，用户变量优先。
- 收敛用户身份命名：原业务登录标识统一改为 `uid`，Agent/LangGraph runtime、conversation、agent_run、sandbox 路径和前端用户态均使用字符串 `uid`；`user_id` 仅保留给外部响应中的数值 `users.id` 或真实外键场景。
- 工作区知识库分类显示：知识库侧边栏按创建者分组为“我的知识库”和“共享知识库”，自己创建的知识库显示在“我的知识库”下，非自己创建的显示在“共享知识库”下；`knowledge_bases` 表新增 `created_by` 字段记录创建者 uid。
- 工作区文件上传支持多选：`/workspace/upload` 与 Viewer 工作区上传统一使用 `files` 多文件字段，一次最多上传 50 个文件，批量上传失败时清理本次已写入文件。
- 聊天附件新增 MinIO tmp 临时上传、可选 PDF/图片解析、确认后加入线程附件的流程；前端改为弹窗内上传、解析与确认。
- 修复智能体对话上传透明 PNG 后图片失真的问题：多模态图片处理在导出 RGB 前会先按白底合成 alpha 通道，避免透明像素中的隐藏颜色被直接转为可见像素；交付物预览优先按文件头识别 MIME，避免 `.jpg` 文件名包裹 PNG 内容时前端按错误格式加载；Agent run 输入消息会持久化为 `multimodal_image`，刷新历史后仍能显示用户上传图片。
- 优化智能体对话页细节：状态面板隐藏空 section，待办名称限制为 20 个中文汉字以内，模型选择器展示供应商名称，并收紧附件状态标签与文件编辑浮动操作样式；
- 标准化 Agent run/SSE 执行链路：run 创建时持久化输入消息并提交后入队，worker 统一写入 Redis Stream envelope，SSE 输出 `event/data/id`、心跳注释、`Last-Event-ID` 回放和终止 `end` 事件；前端强制使用 run API 并支持 ask_user_question 中断后以 resume run 恢复；事件 envelope 构造收敛到统一 helper，前端优先使用 envelope 一级 `thread_id` 路由。
- 修复 AgentRun 恢复与取消边界：无显式 `request_id` 的 resume run 改为按父 run 与恢复载荷派生稳定幂等 key，避免恢复重试创建重复 run；取消请求先提交数据库状态再发布 Redis 取消信号，避免 worker 在提交窗口内读到旧状态。
- Agent run SSE 新增 `verbose=false` 精简模式：默认仍返回完整事件载荷；精简模式仅在 SSE 输出前重建最小 payload，跳过 `metadata` 和空 `yuxi.agent_state`，将同一 data 内的 `request_id` 外提为单个字段，移除 chunk 中重复的 `meta`、`metadata`、`thread_id`、`response`、空 `namespace` 和图片 base64 等调试字段，保留消息增量、工具调用、工具结果、非空 Agent state、终止状态和 SSE 游标，前端订阅默认使用精简模式。
- 修复 SiliconFlow MiniMax 与阿里云百炼工具调用流式兼容：二者的 OpenAI 兼容流经 LangGraph v3 event stream 累积工具调用时会丢失关键字段（MiniMax 在参数增量 chunk 返回空 `function.name`，百炼丢失 `tool_call.id`），空值被写入 checkpoint 后会导致工具执行失败或工具结果无法按 `tool_call_id` 关联、工具状态永远停留在“进行中”；这两类提供商默认对工具调用禁用流式模型响应（正文回答仍流式），保留 LangGraph v3 运行事件并拿到完整 tool_call。该缺陷属 LangChain v3 流式协议上游问题（参见 langchain#37420、langchainjs#10937、langgraphjs#2496），截至 langchain-core 1.4.4 仍未修复，待上游修复后可移除对应提供商的禁流式处理。
- 收敛后端模块边界：文档解析从 `plugins.parser` 移动到 `knowledge.parser`，内容审查从 `plugins.guard` 移动到 `services.guard`。
- 收敛文件服务边界：文件预览判断抽为独立服务，Viewer 文件系统的 workspace 分支复用用户 workspace 服务，线程运行时上下文解析从泛化 `filesystem_service` 拆出为 agent runtime helper。
- 升级 DeepAgents 到 0.6.7 并适配新版文件系统协议：SubAgentMiddleware 改为显式 subagent spec，Skills prompt 补齐新版占位符；sandbox/skills backend 复用新版 `ReadResult`、`GlobResult`、`GrepResult` 等协议类型，文件权限在 backend 层明确区分 skills、uploads、outputs 与 workspace，保留最小 `CustomCompositeBackend` 以避免非 route glob 误扫其他 route；Agent 上下文压缩改为复用 DeepAgents SummarizationMiddleware，历史摘要与大工具结果统一 offload 到 outputs。
- 优化聊天输入 @ 文件提及：未创建 Thread 时可搜索用户 workspace，创建 Thread 后按当前对话文件优先、workspace 兜底的来源顺序搜索，并拆分 workspace/thread 缓存避免假 thread 与跨用户缓存污染；输入框与用户消息支持将 raw mention 渲染为带类型图标的引用单元，文件仅显示文件名且保留原始沙盒路径文本。
- 重构子智能体为 Agent-backed 形态：移除旧 `subagents` 表与 `/api/system/subagents` 管理链路，子智能体改为 `agents.is_subagent=true` 且使用 `SubAgentBackend`，创建/编辑统一走 Agent 管理入口；内置后端收敛为 `ChatbotAgent` 与 `SubAgentBackend`，Context 分为 `BaseContext`、`ChatBotContext` 与 `SubAgentContext`；主 Agent 通过 Yuxi task middleware 启动真实子 Agent graph，子智能体不再嵌套调用子智能体。沙盒文件装配当前仍拆分为 child checkpoint thread、父对话 uploads/outputs 与用户级 workspace；共享/内置 Skills 文件改为同 uid 授权全集的统一只读投影，个人 Skill 保留在 UserWorkspace，父子各自选择仅控制 Prompt 和工具激活；主线程状态记录 `subagent_runs` 并在前端 task 工具中展示子智能体名称、执行状态、child thread 和产物，task 工具结果会暴露 child thread ID 且支持传回 `thread_id` 继续既有子智能体线程；子智能体执行复用 `agent_runs(run_type=subagent)` 记录父 run、child thread 与状态，child thread state 查询以 `agent_runs` 关系为准，不再解析 thread ID 反推父线程；真实流式 E2E 覆盖子智能体输出文件可由父线程文件/Viewer API 读取。流式链路参考 DeepAgents event streaming，后端将 LangGraph v3 raw event 归一化为 Yuxi semantic stream event，按父/子线程归属隔离 run SSE chunk，并支持通过 child thread state 拉取子智能体中间过程。
- 修正评估综合得分计算：`overall_score` 改为有答案准确率时取各题准确率平均，否则取各题 `recall@10` 平均，不再把 recall/f1/各 k 检索指标混合平均；历史已存运行不回填。
- 清理无效鉴权中间件：移除启动时未实际校验令牌的 `AuthMiddleware` 和公开路径残留判断，后端认证边界明确收敛到路由依赖；`/api/auth/me` 改为强制登录并补充未登录访问返回 401 的集成测试。

## v0.6.2 (2026-05-22)

### 新增

- 新增个人工作区预览与管理：提供独立于对话 thread 的用户级 workspace API，并增加“工作区”页面，用于浏览、预览、编辑、上传、下载、删除个人 workspace 文件；默认创建 `agents/AGENTS.md`，并在 Agent 执行时将其内容追加到系统提示词。
- 新增独立模型配置模块：增加 `model_providers` 表、独立管理接口和“模型配置”页面，支持 provider 基础信息、远端候选模型、enabled models 配置和手动添加模型能力。
- 新增远程 Skill 批量安装能力：后端新增 `install_remote_skills_batch()` 与 `POST /remote/install-batch`，前端补充批处理安装 API 和 UI 逻辑。

### 优化

- 下放扩展管理权限：普通管理员现在可进入扩展管理并完整管理 Tools、MCP、SubAgent、Skills；同步放开 Skill 管理接口权限并补充权限测试。
- 调整 Agent 知识库默认选择：未显式配置知识库时默认启用当前用户可访问的全部知识库，显式保存空列表仍表示不启用知识库。
- 优化评估基准自动生成：仅支持 commonrag/Milvus 知识库，默认参考 chunks 数量改为 1；多 chunk 场景复用知识库向量检索选择相似 chunks，不再对全量 chunks 重新计算 embedding。
- 优化 Agent 输入框文件 mention：用户级 workspace 文件候选改为从独立 workspace API 递归加载，不再依赖 active thread；插入时仍转换为 `/home/gem/user-data/workspace/` 沙盒虚拟路径。
- 调整知识库思维导图后端结构：将思维导图路由文件重命名为知识库语义更明确的 router，并把文件列表整理、提示词构建、AI JSON 解析等纯逻辑下沉到知识库 utils。
- 收敛知识库评估后端结构：将评估指标、单题评估、答案生成提示词和自动基准生成算法下沉到 `knowledge/eval`，`EvaluationService` 保留任务、文件和持久化编排职责。
- 扩展管理界面交互逻辑重构：MCP / Subagents / Skills 从“左侧边栏 + 右侧详情面板”调整为“卡片式网格布局 + 路由跳转二级页面”，工具标签页改为卡片网格布局 + 弹窗详情。
- 统一卡片样式：`ExtensionCard` 新增 `tags` prop 并复用于知识库列表页，知识库列表改用 `ExtensionCard` + `ExtensionCardGrid` 替代原有自定义卡片。
- 调整应用主导航：`AppLayout` 升级为默认展开的侧边栏，保留折叠态图标导航，并统一导航项、任务中心、GitHub、用户信息的图标与文字对齐。
- 合并智能体对话导航：移除 `AgentChatComponent` 内部聊天侧边栏，将新建对话入口和对话历史移动到 `AppLayout` 主侧边栏，并通过共享线程 store 统一管理。
- 统一前端 Markdown 预览渲染：新增共享 `MarkdownPreview` 组件与 `markdown_preview` 渲染工具，替换 Agent 消息、文件预览、知识库 chunk、任务工具结果、聊天导出等场景中的旧预览实现。

### 修复

- 修复聊天中普通用户 `@` 提及出不来技能和 MCP 列表的问题：放宽技能列表与 MCP 服务器列表读取接口至已登录用户，并对普通用户请求的 MCP 列表进行敏感连接参数脱敏。
- 修复知识库文档入库状态回退：当已解析文件缺失 `markdown_file` 解析产物时，索引流程会将文件状态恢复为未解析，便于重新解析。
- 修复附件上传后未立即刷新 mention 候选的问题。
- 加固 JWT 鉴权安全：移除历史默认密钥回退，初始化脚本支持生成并持久化 `JWT_SECRET_KEY` 与 `YUXI_INSTANCE_ID`，签发和验证令牌时校验 `iss/aud`，并拒绝已删除或登录锁定用户继续使用旧令牌访问系统。
- 修复模型配置路由请求模型未接收 `embedding_base_url` / `rerank_base_url` 导致前端已填写仍被后端校验拦截的问题。
- 修复知识库文档处理任务状态不一致问题：文件解析失败时任务中心正确显示"失败"而非"已完成"。

## v0.6.1 (2026-04-24)

### 新增

- 合并知识库导航入口：左侧导航仅保留"知识库"，文档知识库与图知识库在页面 header 中通过同一组轻量切换入口切换
- 抽象页面轻量切换 header：知识库与扩展管理页直接共用 `ViewSwitchHeader`，收敛文档知识库、知识图谱、Tools、MCP、Subagents、Skills 等入口的信息层级
- 调整任务中心交互：入口移动到 GitHub 按钮下方，并将右侧抽屉展示改为居中弹窗
- 将 `yuxi` 从 uv workspace 成员调整为 `backend/package` 下可独立构建的本地 Python 包，backend 通过 path dependency 以已安装包形式发现依赖
- 新增 Skills 远程安装能力：Skills 管理页支持填写 `owner/repo` 或 GitHub URL，后端通过隔离的临时 `HOME` 调用 `npx skills add` 下载指定 skill
- 调整部门删除语义：删除部门时将其用户迁移到默认部门，用户数无需预先清零
- 扩展 viewer 工作区文件操作：`/home/gem/user-data/workspace` 支持从文件系统面板新建文件夹和上传文件
- 为历史线程补充前端本地配置变更提示：当已有历史消息的对话中切换 Agent、切换配置或编辑配置项时，插入非持久化的信息提示
- 调整 Worker run 模式下的消息首屏反馈：前端发送消息时先乐观渲染用户消息，再将前端生成的 `request_id` 透传给 `/api/chat/runs` 与服务端 `init` 对账
- 调整聊天首页的智能体切换入口：当智能体数量 `>= 4` 或内容区宽度小于 `380px` 时自动收敛为"当前智能体 + 下拉按钮"形式
- 调整智能体对话中的工具调用展示：连续工具调用默认折叠为"调用了 N 个工具"的轻量摘要
- 调整输入框配置入口与侧边栏头尾交互：输入区配置按钮改为轻量 dropdown 触发器

### 修复

- 修复沙盒 `workspace` 隔离粒度：宿主机目录从共享 `saves/threads/shared/workspace` 收敛为用户级 `saves/threads/shared/<user_id>/workspace`
- 收紧文件系统安全边界：viewer/chat 下载与删除路径统一基于解析后的真实路径做允许目录校验，阻止通过软链接逃逸工作区/线程目录
- 修复 OIDC 原始用户名绑定中的占位用户解析：解析目标用户 ID 时改为从右侧拆分，避免 `sub` 中包含冒号时把已绑定账号误判成冲突账号
- 修复 DOCX 解析中的图片回插顺序：Docling 导出的多个 `<!-- image -->` 占位符现在按文档图片顺序替换
- 修复前端依赖安全告警：通过 `pnpm.overrides` 将传递依赖 `flatted` 锁定到 `3.4.2`、`lodash-es` 锁定到 `4.18.1`
- 修复对话摘要中间件的工具结果卸载链路：摘要触发时改为将大体积 `ToolMessage` 写入当前 agent 可见的 sandbox outputs 路径
- 修复 agents 页对话侧边栏在 `keep-alive` 路由切换后的误关闭问题
- 调整 Milvus 混合检索实现：集合 schema 增加 BM25 稀疏向量字段、BM25 函数和中文 analyzer 配置
- 重构 MCP 运行时配置加载模型：移除 `MCP_SERVERS` 作为运行正确性前提的设计，改为每次直接从数据库读取最新 MCP 配置
- 为知识库检索工具补充 `metadata.filepath` 注入：在 `query_kb` 统一出口基于会话可见知识库构建 `file_id -> /home/gem/kbs/...` 映射并回填 Milvus 检索结果
- 移除知识库沙盒文件系统映射：Agent 不再通过 `/home/gem/kbs` 遍历知识库文件，继续通过 `query_kb` 和 `open_kb_document` 检索与打开文档。

## v0.6.0 (2026-04-01)

### 新增

- 重构后端代码 src -> backend/package/yuxi
- 重构文档解析，统一文档解析体验，并新增 Parser 类
- 新增 LITE 模式启动，启动时不加载知识库、知识图谱相关模块，可以使用 make up-lite 快捷启动
- 新增沙盒环境，详见后续文档更新，统一沙盒虚拟路径前缀默认值为 `/home/gem/user-data`
- 新增基于沙盒的文件系统，前端工作台可以查看文件系统，支持预览（文本、图片、PDF、HTML）、下载文件
- 新增 `present_artifacts` 内置工具：Agent 可将 `/home/gem/user-data/outputs/` 下的结果文件显式写入 LangGraph state 的 `artifacts` 字段，前端支持在输入框顶部以默认折叠的堆叠卡片展示本轮交付物文件，并保持可下载、可预览能力
- 交付物卡片新增“保存到工作区”能力：支持将单个交付物复制到共享目录 `workspace/saved_artifacts/`，并复用现有文件树/预览/mention 体系立即可见
- 新增基于沙盒的知识库只读映射，按“用户可访问知识库 ∩ 当前 Agent 已启用知识库”暴露原始文件与解析后的 Markdown
- 重构附件系统，直接集成在了沙盒文件系统中，附件上传后直接落盘到沙盒挂载目录
- 优化前端流式消息体验：新增通用 `useStreamSmoother` 调度层，统一平滑 Agent runs SSE、普通聊天流与审批恢复流中的 `loading` chunk
- 优化项目文档说明，并添加贡献指南
- 重构前端 Agent 路由结构，体验更加顺畅，切换更加自然（类 chatgpt 体验）
- 新增 API Key 认证功能，支持外部系统通过 API Key 调用系统服务
- 新增 subagents 的支持，支持在 web 中添加 subagents，以及两个内置的子智能体
- 新增内置Skills reporter，并移除内置 Agent reporter，数据库报表将由 Skills 完成
- 新增内置 Skills `deep-reporter`，用于指导生成科研报告、行业调研和其他深度分析类长报告
- 重构内置 Skills/MCP/Subagents 安装/添加/移除机制：内置 skill 支持按需安装、基于 `version + content_hash` 的更新提示与覆盖确认，不再使用服务器级开关切换
- 新增知识库 PDF、图片的预览功能
- 重构后端测试目录结构：按 `unit / integration / e2e` 分层迁移现有测试，拆分全局 `conftest.py`，统一测试入口为 `uv run --group test pytest`，并新增独立测试规范文档 `docs/develop-guides/testing-guidelines.md`
- 新增工具元数据 `config_guide` 字段：后端工具列表接口现在可返回“给人看的配置说明”，前端工具详情页会展示该说明，用于提示工具使用前需要配置的环境变量或入口；首批为 MySQL 工具和 `Qwen-Image` 补充了配置指引
- 补充 Langfuse 集成方案文档：明确采用“云端优先、先 tracing 后 feedback”的接入路径，并约定 Yuxi 的 `user/thread` 到 Langfuse `user_id/session_id` 的映射关系
- 新增面向用户的 Langfuse 集成文档：在“高级配置”分组中说明 Langfuse 的定位、能力、配置方式与查看路径，并与当前 `LANGFUSE_BASE_URL` 配置保持一致

<!-- 添加到这里 -->

### 修复

- 调整聊天首页的智能体切换入口：在无历史对话时，智能体数量 `<= 3` 且 `chat-main` 宽度不小于 `380px` 时继续使用横向 segmented；当智能体数量 `>= 4` 或内容区宽度小于 `380px` 时自动收敛为“当前智能体 + 下拉按钮”形式，避免多智能体或窄屏场景下入口被截断
- 发布前一致性修复：统一 0.6.0 版本号（backend/package/web）、更新 dev/prod 镜像标签语义（`0.6.0.dev` / `0.6.0`），并为 `/api/system/health` 补充 `version` 字段，提升部署可观测性与发版追溯能力
- 收敛“状态工作台”自动弹出规则：前端不再因为共享 `workspace` 或文件系统天然存在内容而默认展开，改为仅在 `/home/gem/user-data/uploads` 或 `/home/gem/user-data/outputs` 下检测到实际文件时自动弹出；手动打开、关闭、刷新和伸缩交互保持不变
- 调整智能体 todo 展示语义：待办状态直接根据运行态 `agent_state.todos` 渲染，`capabilities` 不再控制该入口；同时将 todo 入口从 Agent Panel 移到输入框内的轻量浮层，并让右侧“状态工作台”收敛为文件系统视图，输入框按钮文案同步由“状态”调整为“文件”
- 优化 Agent 输入框 mention 行为：在保留附件 mention 的同时，将共享 `workspace` 文件纳入候选范围；并将 `@` 空查询时的候选列表改为空，仅在继续输入后再执行筛选，避免工作区文件过多时直接铺满下拉面板
- 为前端工作台文件树补齐文件删除能力：`/api/viewer/filesystem/file` 新增删除接口，`AgentPanel` 文件节点新增删除按钮与确认交互，删除后会同步刷新树与预览状态
- 扩展 Agent Panel 状态工作台删除能力：继续复用 `DELETE /api/viewer/filesystem/file`，在保持接口不变的前提下支持删除文件夹；空目录与非空目录现在都会递归删除，`workspace` 下目录也可直接清理，前端目录节点同步新增删除入口与对应确认文案
- 调整前端工作台文件预览交互：恢复默认侧边/弹窗预览，并新增显式“全屏预览”入口；全屏模式下由预览内容直接覆盖整页，仅保留右上角悬浮关闭按钮；同时修复 HTML 文件首次在弹窗中预览偶现白屏的问题，改为在内容更新后强制重建 `iframe`
- 统一 Agent Panel 文件预览与消息区交付物预览组件：两处改为复用同一套 `AgentFilePreview` 预览实现，并为交付物预览补齐与工作台一致的“全屏预览”入口
- 修复交付物卡片展开后的长列表展示：当单轮交付物文件超过面板可见高度时，卡片内容区改为显示纵向滚动条，避免超过约 10 项后底部文件与操作按钮被裁切
- 兼容旧版已安装的内置 `reporter` 技能记录：`update_builtin_skill` 现在会识别由 `system` 或 `builtin-system` 管理的历史记录，避免更新时误报“技能 `reporter` 不是内置 skill”
- 调整沙盒 user-data 目录隔离策略：`workspace` 改为共享目录 `saves/threads/shared/workspace`，`uploads/outputs` 继续保持 thread 级隔离；同时更新 thread artifact 权限校验、viewer 文件系统列举逻辑，以及对应的 router/E2E 测试
- 重构聊天接口请求模型：流式与非流式聊天统一使用 `query + agent_config_id` 请求体，并移除路径中的 `agent_id`；同时修复非流式接口实际误走流式执行链路的问题，改为调用 `invoke_messages` 一次性执行，并补充对应测试
- 修复对话线程与 Agent 配置错位的问题：发送消息时将当前 `agent_config_id` 绑定到 thread 的 `extra_metadata`，线程列表接口返回该绑定值，前端切换历史 thread 时会自动恢复对应配置
- 为沙盒与 viewer 文件系统补齐知识库只读映射：新增 `/home/gem/kbs` 命名空间，按“用户可访问知识库 ∩ 当前 Agent 已启用知识库”暴露原始文件与解析后的 Markdown，并补充对应后端与 viewer 路由测试
- 优化 viewer 文件系统目录树加载：根目录与 `/home/gem/user-data` 改为直接读取本地线程挂载目录，不再为只读树视图触发 sandbox 冷启动，并补充对应后端测试
- 修复 `/home/gem/user-data` 根目录文件不可见的问题：根目录现在会同时展示 thread 目录下的真实文件和 `workspace` 入口，不再只保留固定命名空间目录
- 修复前端工具图标与渲染匹配不准确的问题：工具管理列表与工具调用结果统一改为基于工具 `id` 的精确映射，避免模糊匹配导致的误渲染，未命中的工具不再显示默认扳手图标
- 修复 GitHub Pages 文档部署工作流失败：移除 `actions/setup-node@v4` 对不存在 `docs/package-lock.json` 的缓存依赖，并将 `docs` 目录安装命令从 `npm ci` 调整为 `npm install`，避免因未提交锁文件导致 CI 在依赖缓存和安装阶段直接失败
- 修正沙盒 provisioner backend 命名与配置说明：统一对外使用 `docker` / `kubernetes`，保留 `local` 作为兼容别名；同步清理 compose 中未生效的 provisioner 环境变量、补齐 K8s 相关变量注释，并更新沙盒架构文档中的默认模式与 backend 描述
- 修复智能体配置列表接口在“无配置自动创建默认配置”路径下的参数缺失：补齐 `get_or_create_default` 的 `agent_id` 入参，避免 `/api/chat/agent/{agent_id}/configs` 返回 500
- 修复 LightRAG 同库写入并发导致的入库失败：为 `index_file` / `update_content` 增加按知识库维度的串行锁，并补齐 `documents` 接口 `auto_index` 阶段对最新解析状态的回写与回归测试，避免长时间入库任务进行中再次选择同库文件时直接并发写入报错

<!-- 添加到这里 -->

---

## v0.5

### 新增

- 优化 OCR 体验并新增对 Deepseek OCR 的支持
- 优化 RAG 检索，支持根据文件 pattern 来检索（Agentic Mode）
- 重构智能体对于“工具变更/模型变更”的处理逻辑，无需导入更复杂的中间件
- 重构知识库的 Agentic 配置逻辑，与 Tools 解耦
- 将工具与知识库解耦，在 context 中就完成解耦，虽然最终都是在 Agent 中的 get_tools 中获取
- 优化chunk逻辑，移除 QA 分割，集成到普通分块中，并优化可视化逻辑
- 重构知识库处理逻辑，分为 上传—解析—入库 三个阶段
- 重构 MCP 相关配置，使用数据库来控制 [#469](https://github.com/xerrors/Yuxi/pull/469)
- 使用 docling 解析 office 文件（docx/xlsx/pptx）
- 优化后端的依赖，减少镜像体积 [#428](https://github.com/xerrors/Yuxi/issues/428)
- 优化 liaghtrag 的知识库调用结果，提供 content/graph/both 多个选项
- 优化数据库查询工具，可通过设计环境变量添加描述，让模型更好的调用
- 优化任务组件，改用 postgresql 存储，并新增删除任务的接口
- 支持更多类型的文档源的导入功能（支持后端配置的白名单的 URL 导入）

### 修复

- 修复文件上传弹窗中 OCR 下拉选项展开时不会自动检查服务状态的问题
- 修复知识图谱上传的向量配置错误，并新增模型选择以及 batch size 选择
- 修复部分场景下获取工具列表报错 [#470](https://github.com/xerrors/Yuxi/pull/470)
- 修改方法备注信息 [#478](https://github.com/xerrors/Yuxi/pull/478)
- 修复多次 human-in-the-loop 的渲染解析问题 [#453](https://github.com/xerrors/Yuxi/issues/453) [#475](https://github.com/xerrors/Yuxi/pull/475)
- 修复沙盒后端接入回归：补齐 composite backend 的 `sandbox_backend` 参数、限制 `/api/sandbox/prepare` 仅允许访问当前用户线程、确保 `release()` 之后的 `destroy()` 会真正停止热池容器，并恢复 docker-compose 的完整模式默认值
- 重构沙盒为 deer-flow 风格的 AIO provider：切换为 thread-local sandbox、统一 `/home/gem/user-data/{workspace,uploads,outputs}` 固定路径、移除公开 `/api/sandbox/*` 生命周期接口，并补充 lite 模式下的 provider 生命周期、filesystem API 与 sandbox 复用/隔离 E2E 验证
- 调整聊天附件存储链路：线程附件改为直接落盘到 `saves/threads/<thread_id>/user-data/uploads`，解析成功后额外生成 `uploads/attachments/*.md`，不再依赖 MinIO 或显式上传到 sandbox
- 修复知识库文件列表包体异常膨胀：上传阶段不再把批次级 `content_hashes` 写入每个文件的 `processing_params`，并从数据库详情列表接口中移除该字段，改为按需读取单文件详情

## v0.4

### 新增

- 新增对于上传附件的智能体中间件，详见[智能体配置文档](https://xerrors.github.io/Yuxi/agents/agents-config)
- 新增多模态模型支持（当前仅支持图片），详见[智能体配置文档](https://xerrors.github.io/Yuxi/agents/agents-config)
- 新建 DeepAgents 智能体（深度分析智能体），支持 todo，files 等渲染，支持文件的下载。
- 新增基于知识库文件生成思维导图功能（[#335](https://github.com/xerrors/Yuxi/pull/335#issuecomment-3530976425)）
- 新增基于知识库文件生成示例问题功能（[#335](https://github.com/xerrors/Yuxi/pull/335#issuecomment-3530976425)）
- 新增知识库支持文件夹/压缩包上传的功能（[#335](https://github.com/xerrors/Yuxi/pull/335#issuecomment-3530976425)）
- 新增自定义模型支持、新增 dashscope rerank/embeddings 模型的支持
- 新增文档解析的图片支持，已支持 MinerU Officical、Docs、Markdown Zip格式
- 新增暗色模式支持并调整整体 UI（[#343](https://github.com/xerrors/Yuxi/pull/343)）
- 新增知识库评估功能，支持导入评估基准或者自动构建评估基准（目前仅支持Milvus类型知识库）详见[知识库评估文档](https://xerrors.github.io/Yuxi/intro/evaluation)
- 新增同名文件处理逻辑：遇到同名文件则在上传区域提示，是否删除旧文件
- 新增生产环境部署脚本，固定 python 依赖版本，提升部署稳定性
- 优化图谱可视化方式，统一图谱数据结构，统一使用基于 G6 的可视化方式，同时支持上传带属性的图谱文件，详见[知识库文档](https://xerrors.github.io/Yuxi/intro/knowledge-base)
- 优化 DBManager / ConversationManager，支持异步操作
- 优化 知识库详情页面，更加简洁清晰，增强文件下载功能

### 修复

- 修复 GitHub Actions 的 Ruff CI 在仓库根目录执行 `uv sync` 导致找不到 `backend/pyproject.toml` 的问题，同时统一检查路径为 `backend/package`
- 修复重排序模型实际未生效的问题
- 修复消息中断后消息消失的问题，并改善异常效果
- 修复当前版本如果调用结果为空的时候，工具调用状态会一直处于调用状态，尽管调用是成功的
- 修复检索配置实际未生效的问题
- 修复 sandbox 文件系统 `ls` 在异常输出下触发 `KeyError: 'path'` 的问题，并将工具调用异常降级为错误消息，避免直接中断聊天 stream
- 修复智能体状态面板中文件树仍依赖 `agent_state.files` 的问题，改为通过真实 `/api/filesystem/*` 接口按层懒加载后端可见文件系统，并让输入框下方状态按钮常态化打开工作区视图
- 为工作台新增 viewer-oriented filesystem service 与 `/api/viewer/filesystem/*` 接口，解耦 agent backend 语义，支持真实目录浏览、原始文件读取与下载
- 重写沙盒技术文档，明确 thread-local sandbox、viewer-oriented filesystem service、`/mnt` 命名空间、skills 可见性与当前实现边界，替换过时的 `/api/sandbox/*` 与 user-level 设计描述
- 收紧沙盒遗留代码：修复未注册 `sandbox_router` 中残留的 user/thread 参数错位，改进宿主机挂载路径映射逻辑，并为 remote sandbox provisioner 增加基础 URL 校验与销毁失败日志
- 修复 builtin skill 内容哈希计算对单文件使用 `read_bytes()` 的无上限内存读取问题，改为分块计算并补充回归测试

### 破坏性更新

- 移除 Chroma 的支持，当前版本标记为移除
- 移除模型配置预设的 TogetherAI

## v0.3

### Added

- 添加测试脚本，覆盖最常见的功能（已覆盖API）
- 新建 tasker 模块，用来管理所有的后台任务，UI 上使用侧边栏管理。Tasker 中获取历史任务的时候，仅获取 top100 个 task。
- 优化对文档信息的检索展示（检索结果页、详情页）
- 优化全局配置的管理模型，优化配置管理
- 支持 MinerU 2.5 的解析方法 <Badge type="info" text="0.3.5" />
- 修改现有的智能体Demo，并尽量将默认助手的特性兼容到 LangGraph 的 [`create_agent`](https://docs.langchain.com/oss/python/langchain/agents) 中
- 基于 create_agent 创建 SQL Viewer 智能体 <Badge type="info" text="0.3.5" />
- 优化 MCP 逻辑，支持 common + special 创建方式 <Badge type="info" text="0.3.5" />
- LightRAG 知识库应该可以支持修改 LLM

### Fixed

- 修复本地知识库的 metadata 和 向量数据库中不一致的情况。
- v1 版本的 LangGraph 的工具渲染有问题
- upload 接口会阻塞主进程
- LightRAG 知识库查看不了解析后的文本，偶然出现，未复现
- 智能体的加载状态有问题：（1）智能体加载没有动画；（2）切换对话和加载中，使用同一个loading状态。
- 前端工具调用渲染出现问题
- 当前 ReAct 智能体有消息顺序错乱的 bug，且不会默认调用工具
- 修复文件管理：（1）文件选择的时候会跨数据库；（2）文件校验会算上失败的文件；
