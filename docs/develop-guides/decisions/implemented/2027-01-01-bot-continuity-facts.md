# Bot 持续协作事实层（M4 第一阶段）

状态：implemented  
类型：architecture  
Owner：backend/package/yuxi/services/bot_continuity_service.py

## 问题

M3 已有可信执行、提案引用和执行尝试，但 Run 仍主要挂在每条事项上：`bot_items` 同时保存任务状态与 `run_status` 投影，Run 没有显式关联持久 Thread、用户 Turn、触发来源和业务任务；问题等待与工具确认都落在事项决策字段，后台结果也无法在不伪造用户输入的前提下进入同一协作历史。若直接复用 `AgentRun.conversation_thread_id` 承载持续对话，同一 Thread 的等待 Run 会命中 `uq_agent_runs_one_active_per_thread`，或者迫使删除通用 Chat 的 FIFO 与单活跃约束。

## 决策

### 实现方案

- **canonical 事实与 Owner。** business Schema v28 新增 `bot_threads`、`bot_turns`、`bot_task_briefs`、`bot_run_links`、`bot_findings`、`bot_decisions` 与 `bot_activities`。`BotItem` 继续作为业务任务事实，只新增可空的 `bot_thread_id`；不建立第二张任务表。Thread 归实例与用户所有；Turn 只由真实用户输入创建；任务简报归 Turn，使用 M0 `TaskBrief` 规范字段与摘要；Run 通过 `bot_run_links` 关联 Thread、可选 Turn、触发来源、稳定引用和可选业务任务。旧 `BotItem.thread_id` 继续保存执行会话标识。
- **Run 与并发隔离。** 每个 Bot Run 继续使用独立的 Conversation 执行线程和 `runtime_scope_id`，保持 `uq_agent_runs_one_active_per_thread` 与通用 Chat FIFO 不变；canonical Thread 不冒充执行线程。等待冲突由 Run Owner 表达：`interrupted` 已由 AgentRun 终结，容量统计只计非终态 AgentRun，因此同一 Thread 的等待 Run 不占实例并发额度，也不阻断新的 Turn/Run。历史上下文从 Thread 的 Turn 及其 Run 的权威输出消息组装，不从相邻 Run 猜测。
- **交互单 Owner。** 工具确认继续归 AgentRun interrupt，修订、期限、幂等键和最小确认载荷只写入该 Run 的 `bot_interaction_*` 字段。问题、目标、交付、审阅人与提案接受/拒绝归 `bot_decisions`；决定保存修订、期限、创建/提交幂等键与终态。`bot_collaboration_proposals.status` 继续作为 M3 执行状态投影，接受/拒绝真相由 `bot_decisions` 在同事务写入；旧提案没有决定行时保留 M3 兼容路径。`InteractionRef` 复用 M0 的 `AGENT_RUN`／`BOT_ITEM_DECISION` 两种 owner 值，不修改 `bot-collaboration.v1`。提案正文与差异仍归领域服务，决定只保存提案 ID 和版本引用。
- **回答恢复边界。** 问题回答在调用方事务内创建恢复 Run、收敛决定、写入 Run 关联、事项答案和 `item.answered`，提交成功后才投递 worker；投影只允许仍等待且未过期的 Owner 可操作，不把已关闭 Run 的工具确认或已过期的问题显示成可提交。
- **入口失败关闭。** 工具确认、问题和提案接受入口在创建 outbox call 或执行尝试前校验决定状态、预期修订、期限与关联 AgentRun。关联等待 Run 已关闭（取消、失败或问题等待不再是 `interrupted`）或决定过期时，决定收敛为 `CANCELLED`／`EXPIRED` 并返回稳定不可执行错误；提案接受映射回既有 `bot_collaboration_proposal_*` 错误码。并发提交由决定行锁与唯一 `resolution_request_id` 串行化，只产生一个结果。
- **发现与活动。** `bot_findings` 只保存主体、证据、标题、说明、分类与置信度，不包含命令字段；数据库触发器要求证据非空并拒绝修改不可变字段。`bot_activities` 只保存活动类型、Owner 引用和关联 ID，不保存可提交正文、结果快照或内部 JSON；重复事件按 `(instance_id, dedup_key)` 只追加一次。后台 Run 用 `turn_id=NULL` 的活动进入 Thread。
- **兼容投影。** `bot_items.run_status` 标记为 deprecated，只在新 Run 事实被观察时从 AgentRun 派生，并在旧响应缺失 AgentRun 时保留历史值；列表过滤、容量与可执行判断都读取 AgentRun。`bot-item.v1` 与 `bot-run.v1` 响应形状不变，`serialize_run` 存在 Run 时优先返回其真实状态。
- **迁移边界。** `upgrade_bot_continuity_schema` 从 business v27 幂等升级到 v28，也接受全新空库的迁移入口。迁移只建表、列、约束、索引和触发器，不把历史事项补成假 Turn，不猜测历史目标、交付、决定或 Run 关系；旧 `bot_items.bot_thread_id`、`bot_run_links` 与 `bot_decisions` 保持为空。旧提案没有 Run 关联时继续走 M3 兼容路径。

### 兼容与协议窗口

本阶段不新增跨服务字段，Plane 不需要同步修改。`synlora-bot-collaboration.v1` 的线程、Turn、任务简报、发现与交互模型保持冻结；Thread 投影是 Synlora 本地读取接口。后续若 Plane 需要消费持续 Thread 或活动增量，必须通过版本化契约扩展，并保留 v1 解析与现有两个发布周期加 30 天无调用窗口。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 删除 `uq_agent_runs_one_active_per_thread` 或让同 Thread 共享执行会话 | 会削弱通用 Chat 的单活跃与 FIFO 语义，并让等待 Run 与后继 Run 的 checkpoint、租约和输出归属混淆 |
| 新建 `bot_tasks` 并保留旧事项并行写入 | 同一业务任务出现两个可写 Owner，旧页面与自动化可能继续写另一份事实 |
| 把问题与提案等待继续放在 `bot_items.decision` | 事项投影成为可提交状态，过期、并发与事件重放无法由单一 Owner 判定 |
| 把工具确认迁入业务决定表 | 与 LangGraph interrupt 和 Run 恢复绑定重复，worker 恢复必须同时维护两个状态源 |
| 用 Redis 或事件流保存等待与活动 | 重启、重复投递和租约恢复会丢失或复活性状，无法提供数据库级唯一约束 |
| 在迁移中为每条历史事项创建 Thread/Turn | 会为后台事项伪造用户 Turn，也会猜测旧任务没有记录的目标与交付 |

## 后果

- 新 Bot 派发在默认主 Thread 上追加 Turn；同一用户可显式指定 Thread 继续追加 Turn。自动化与后台结果复用自动化 Thread 或任务 Thread，但只追加无 Turn 的 Run 和活动。
- `bot_items` 仍服务旧协议与现有事项页；其 `run_status` 与 `decision` 只作为派生兼容投影，不能作为新入口的可执行依据。`bot_decisions`、AgentRun interrupt、Run 关联和执行尝试共同形成可重建投影，供 M5 工作台消费。
- Turn、任务简报、发现和活动在 PostgreSQL 中保持不可变约束；删除 AgentRun 时只允许外键将引用列置空，不能借此修改业务字段。
- 本阶段不实现自动化事件快照、增量检查点、无人值守批准 UI、四处看看／夜间记忆策略迁移、M5 通用工作台或 Plane 侧新接口。

## 验证

- business v27→v28 与全新空库：`test_schema_migration_version.py` 24 项通过，覆盖幂等升级、触发器、旧事项 `run_status` 保留及 `bot_thread_id` 保持为空、重复执行不重复建表；既有 v15→当前迁移链通过。
- 真实 PostgreSQL 持续协作事实：`test_bot_continuity_facts.py` 16 项通过，覆盖同 Thread 多 Turn/Run、等待不占容量且通用单活跃索引仍生效、并发决定只成功一次、Run 关闭/决定过期时提案入口不创建 attempt 或 outbox、关闭排队事项不误取消同 Thread 其他决定、失效交互投影不可操作、同幂等键异载荷/期限/修订冲突与跨实例提交幂等键、Thread 投影重新检查实例可见性、发现/活动只能由外键解绑且证据元素必须为非空字符串、通用载荷拒绝绝对宿主路径、v1 状态投影及 Thread 历史组装。
- 恢复事务：回答决策时把恢复 Run、决定终态、Run 关联、事项答案与 `item.answered` 放入同一提交，提交成功后才投递 ARQ；投递前检查真实 PostgreSQL 中的事项、关联和决定状态。
- 旧 Bot／执行回归：代码审查与迁移后 `test_bot_ledger.py` 123 项、`test_bot_collaboration_m3.py` 29 项通过；`test_bot_chat_api.py` 增加真实 HTTP Thread 私有、幂等和投影用例。
- 后端完整单测：`test/unit -m "not slow"` 为 `3419 passed, 59 skipped`；相关文件 `ruff check` 通过；HTTP 主对话兼容与新增 Thread 用例 5 项通过。
- 未验证：真实模型调用、Plane 跨仓消费新 Thread 投影、92/93 部署、浏览器工作台交互及完整 M4 自动化检查点；这些属于后续里程碑，不写成通过。
