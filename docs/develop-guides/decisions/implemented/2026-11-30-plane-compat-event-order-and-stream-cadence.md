# Plane 兼容事件投影保序与增量转发节奏

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/plane_session_compat_service.py

## 问题

Plane 兼容层把内部 run 事件投影为 v1 会话事件时，`tool/result` 可能排在对应的 `tool/call` 之前。每轮投影先读消息表里的工具结果，再消费 run 事件流里的调用信标；SSE 轮询与后台投影循环并发执行，工具执行耗时又与 250ms 的轮询间隔相当。Plane 按事件顺序计算工具耗时，2026-11-30 回读 `plane_session_events`，有调用事件的 279 条结果里 140 条排在调用之前，Plane 侧耗时显示为 0ms。

工具结果还被过早投影。工具一开始执行，消息表就落一条 `running`、内容为空的工具行，兼容层不按执行状态过滤，轮询到它就投影出一条空结果的 `tool/result`；同一条消息执行完成后因幂等键已用而不再投影。同日回读，MCP 类工具的 378 条结果里 135 条内容为空。工具结果同时被固定投影为 `ok: true`，Plane MCP 工具的失败只存在于结果内容的 `{"ok": false, ...}` 信封里。

v1 事件流每 250ms 才转发一次增量，且每轮都伴随 PostgreSQL 查询；worker 又把增量攒到 100ms 才写入 run 事件流。与老平台逐 token 推送相比，Plane 侧文字成段出现。记录背景见 [Plane 兼容面提案](../proposed/2026-11-19-plane-compat-layer.md)。

## 决策

### 实现方案

| 模块 | 职责 |
|---|---|
| `services/plane_session_compat_service.py` | 每轮先消费 run 事件流再投影工具结果；只投影已结束的工具消息，结果负载统一由 `_tool_result_payload` 生成并标记失败 |
| `repositories/plane_session_compat_repository.py` | `projected_tool_call_ids` 读取某 v1 run 已投影的调用 id |
| `server/routers/plane_compat_router.py` | v1 事件流两级轮询：PostgreSQL 按 `SSE_LIVE_POLL_SECONDS`，Redis 增量按 `SSE_LIVE_FAST_POLL_SECONDS` 起步并空闲退避 |
| `services/run_worker.py` | 增量攒批间隔 `LOADING_FLUSH_INTERVAL_MS` 为 40ms |

`project_pending_events` 先消费 run 事件流再投影工具结果。`tool/call` 信标在工具执行前就已写入事件流，同一轮里新出现的调用因此先于结果落库。

`_project_live_tool_results` 按消息 id 顺序推进水位，遇到还不能投影的行即停止且不推进水位，留到下一轮。不能投影有两种情况：工具尚未结束（`Message.execution_status` 不在 `TOOL_RESULT_STATUSES`，行内容为空），或它的调用尚未投影。后者保证结果排在自己的调用之后，并发投影的两个调用方也不会打乱顺序。

`_project_tool_results` 不受调用门控限制，把该 run 已结束的工具结果全量幂等投影，调用信标缺失的结果在那里补齐。三种终态都会调用它：审批等待前已执行的结果、完成时在最终回复之后补齐的结果，以及失败或取消时排在 `turn/aborted` 之前的结果。

`_tool_result_payload` 在 `Message.execution_status == "failed"`，或内容是 Plane MCP 工具的失败信封时投影 `ok: false` 并带 `error`，其余保持 `ok: true`。

v1 事件流里 durable 事件与 run 解析仍按 `SSE_LIVE_POLL_SECONDS`（250ms，无 run 时 1 秒）查询 PostgreSQL；`llm/delta`、`reasoning/delta` 只读 Redis 事件流，从 `SSE_LIVE_FAST_POLL_SECONDS`（50ms）起轮询，读到增量保持最快节奏，空闲时翻倍退避到 `SSE_LIVE_POLL_SECONDS`。会话没有 run 时不读事件流。

## 替代方案

- 只调整单轮内的读写顺序，不设调用门控：SSE 轮询与后台投影循环并发，仍可能交错提交出"结果先于调用"。
- 查询工具结果时直接过滤终态行、保持最大消息 id 水位：执行时间长的工具会被水位越过，它的结果直到 run 终态才出现。
- 失败与取消的 run 不补投影工具结果：调用信标缺失时结果被门控扣住后没有任何出口，Plane 侧看不到失败前已完成的工具。
- Redis Pub/Sub 或阻塞 `XREAD` 唤醒：每个 SSE 连接在等待期间占住一条连接池连接，且与本仓库取消和事件一律轮询的既定做法不一致；原生 Run SSE 本身也是自适应轮询。
- 直接调小 `SSE_LIVE_POLL_SECONDS`：每轮增量都伴随多次 PostgreSQL 查询，并发连接一多数据库负载成倍增加。
- 只让 Plane 来源的 run 使用更快的攒批：worker 需要按来源分叉写入路径，代价高于一个全局常量。
- 让 Plane MCP 工具失败直接作为 ToolMessage 失败态抛给模型：会改变智能体的纠错行为，超出本记录范围。

## 后果

工具调用事件稳定先于其结果，Plane 侧耗时恢复为真实值，结果是工具的最终输出，失败的工具在 Plane 显示为失败。执行时间超过一个投影周期的工具，其结果在工具结束后才出现，排在它后面的结果一并等待。调用信标缺失的结果在 run 终态补齐；run 结束时仍未结束的工具不产生结果事件，Plane 只看到它的调用：取消或中断的 run 里这类审计被收敛为 `interrupted`，完成的 run 里被收敛为 `abandoned`。

模型输出期间所有 run 的 `messages` 事件条数最多增至约 2.5 倍，Redis 占用相应增加；原生 Run SSE 仍按 100ms 轮询，观感不变。轨迹摘要等按事件条数截断的读取窗口相应变短。Plane 侧文字更新节奏约为每 40–50ms 一次。

## 验证

- 新增单测 8 项通过：同轮保序、调用未投影时扣住结果、运行中的工具行等待、终态失败标记、失败与取消的 run 在收尾前补齐结果（`test_plane_session_compat_service.py`）；增量快轮询与 PostgreSQL 轮询次数、无 run 时不读事件流（`test_plane_compat_stream.py`）；增量按到达逐批写出（`test_run_worker_stream_cadence.py`）。既有单测按新的查询顺序更新。
- 负向案例：修复前运行时保序、扣住结果、运行中行与节奏测试失败；分别恢复"失败一律成功""调用未投影也投影结果""运行中的行也投影""失败与取消不补结果""关闭增量快轮询""攒批 100ms"后，各有对应测试失败。
- 集成：`test_plane_compat_events_api.py` 在隔离 Schema 的真实 PostgreSQL、真实 Redis 与 ASGI 应用上通过 2 项。回放一项覆盖：调用与结果同时就绪时先调用后结果，调用未投影或仍在执行的结果不投影，就绪后补上最终内容，两种失败被标记。事件流一项覆盖：PostgreSQL 轮询间隔调到 30 秒时增量仍在轮询间隙内转发。既有 `test_plane_compat_sessions_api.py` 2 项通过。
- `pytest test/unit -m "not slow"`：2639 项通过、58 项跳过，1 项失败为既有的 `test_builtin_skill_tool_dependencies_resolve`（deep-research 依赖未注册的 `web_search`），与本记录无关。
- 本次改动的文件通过 Ruff 检查与格式检查；`plane_compat_router.py` 的未使用 `logger` import 为既有问题，未处理。
- 独立 Review 提出的问题已处理：失败与取消的 run 不补结果、运行中的工具行被当成结果、路由单测的 PostgreSQL 轮询断言数错了对象、门控里的多余防御判断。
- 未验证：经真实 worker 与模型执行的 E2E（本部署未配置 E2E 账号），以及 Plane 面板里的实际观感。
