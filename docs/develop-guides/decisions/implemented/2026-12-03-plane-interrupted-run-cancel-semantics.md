# Plane v1 取消统一收敛 interrupted run 为 cancelled

状态：implemented
类型：feature
Owner：backend/package/yuxi/repositories/agent_run_repository.py

## 问题

- `interrupted` 属于 `TERMINAL_RUN_STATUSES`，`request_cancel_agent_run` 对它是 no-op；兼容层 `cancel_run`
  对提问中断返回 409，对审批中断创建"拒绝"resume run 让图继续执行。没有任何路径能把 interrupted run
  收敛为 `cancelled`。
- Plane 科研自动化会话不配提问能力、审批模式固定 `always_allow`；一旦 run 因任何原因进入 `interrupted`，
  Plane 记 `DEGRADED` 并取消远端，需要可对账的 `cancelled` 终态，否则会收到矛盾事件或无法取消。
- 同一线程可有不同请求及其恢复 Run；线程最新 Run 不一定属于客户端传入的 v1 ID。

## 决策

### 实现方案

- 兼容层以 v1 ID 对应的原始 `AgentRun.request_id` 定位聊天 Run，再沿同一用户、会话和智能体的
  `created_by_run_id` 关系查找恢复 Run。取消、应答、状态读取和事件投影都不信任旧的映射指针，也不猜测线程最新 Run。
- 取消与恢复创建共享 PostgreSQL Run 行锁；恢复与子智能体启动都先锁父 Run 再锁会话，取消不持有会话锁。
  锁内读取最新状态：取消先提交时不能创建恢复 Run；恢复先提交时取消沿恢复链查找已经创建的 Run。
- 会话事件补投影覆盖所有未写入 durable 终态的轮次，而不只看最新轮次；每轮沿自己的恢复链消费 Run 事件，继续使用源键去重。
- `AgentRunRepository.cancel_interrupted_run(run_id, uid)` 在 owning transaction 内锁定 run，仅当
  `status == "interrupted"` 时转换为 `cancelled`（`error_type="cancelled"`、`error_message="对话已取消"`、
  `finished_at/updated_at`），收口输入消息投递状态、待处理工具审计与开放 attempt；不改
  `runtime_cleanup_pending`，交由既有 runtime cleanup reconcile 兜底。返回 run、是否转换、需发停止信号的
  descendants。
- `PlaneSessionCompatService.cancel_run` 对 `interrupted` 不再区分 `error_type`：转换后 commit，发布
  descendants 取消信号，尽力向 run 事件流发布 `end{status: cancelled, chunk: {status: interrupted,
  message: 对话已取消}}`（与 worker 用户取消信标同形，失败只记 warning）。投影沿 `_project_end(cancelled)`
  产出 `turn/aborted{reason: cancelled}`，run 列表显示 `aborted`。竞争下未转换返回 `{"ok": false}` 且不发事件。
- 审批中断的"拒绝并继续"resume 路径随之删除；`answer_run` 的允许/拒绝/结构化回答不变。
- 同一变更为 v1 run 增加结构化日志：`plane.run.submitted` / `plane.run.finished` 带 `run_id`、
  `external_run_id`、`origin`（按 `automation:` 前缀识别）、`agent`、`model`、`status`、`duration_ms`；
  `_project_end` 对三种终态各只投影与记录一次。
- 超级管理员会话审计按 `plane_compat_runs.external_run_id` 前缀与 `extra_metadata.source` 投影
  `origin`（`automation` / `plane` / `synlora`）并支持筛选；前端加"来源"下拉与列。v1 响应形状不变。
- 原生 `/api/agent/runs/{id}/cancel` 对 interrupted 的 no-op 行为本记录不改（Web 端无该入口）。

## 替代方案

- 仅提问中断转 `cancelled`、审批中断保留"拒绝并继续"：两种中断语义不一致；Plane 取消后仍会收到模型
  继续执行产生的 `completed`。
- 通过 resume 让图自然结束：resume 必然产生新 run 并走向 `completed`，无法表达"取消"。
- 使用线程最新 Run 或历史映射指针：无法证明最新 Run 属于原请求，旧投影也可能已写入无关 Run 的指针。
- 把 `interrupted` 从 `TERMINAL_RUN_STATUSES` 移出并复用 `request_cancel_agent_run`：该集合同时决定
  runtime 释放、lease 收敛与终态投影，改动面远大于本问题。

## 后果

- `end` 信标发布失败时事件流不收敛：后台投影循环只消费 run 事件流，不从 PostgreSQL 补终态事件；
  Plane 以 run 列表（PostgreSQL，显示 `aborted`）为终态事实。只有 runtime cleanup 仍 pending 的 run
  会由 worker 的 cleanup reconcile 补发 `end`。
- 审批中断的交互式会话取消后不再自动拒绝工具并继续，而是直接终止；Plane 审批流把取消视为终止，不受影响。
- 提问中断被取消时 `ask_user_question` 工具行保持 `interrupted`，不投影 `tool/result`；Plane 的提问卡片
  在运行终态收起。
- Synlora 原生续跑仍属于原 v1 请求。独立的新请求不受旧 v1 ID 的应答或取消影响。

## 验证

- 单测（`test_plane_session_compat_service.py`）：提问与审批中断都调用 `cancel_interrupted_run`、提交一次、
  发布后代停止信号与 `end/cancelled` 信标、不创建 resume run、映射不变；竞争未转换 → `{"ok": false}`
  且不提交不发事件；`run_origin` 与终态日志字段；终态投影因新增 run 读取调整了 FakeDb 结果顺序。
  `test_plane_projection_loop.py` 断言 `plane.automation.metrics` 的字段与计数。
- 负向证据：未改动的 HEAD 代码上 3 个取消用例因仓库没有 `cancel_interrupted_run` 失败；改动前
  `test_cancel_on_question_interrupt_rejected` 断言的 409 即旧行为。
- 集成（真实 HTTP + PostgreSQL + Redis 事件流，`test_plane_compat_events_api.py`）：提问与审批两种中断
  种子 run → `POST /v1/runs/{id}/cancel` 200 → PG `status=cancelled`、`error_type=cancelled`、
  `finished_at` 非空、无 resume run、映射 `current_run_id` 不变 → durable 事件以
  `turn/aborted{reason: cancelled}` 收尾 → run 列表 `aborted` → 再次取消 `{"ok": false}`。
- E2E（真实 worker，`test_plane_interrupted_run_cancel_converges_to_cancelled`）：临时智能体经 replay 调用
  `ask_user_question`，run 进入 `interrupted` 并投影带 `tool_call_id` 的 `ask/user`；v1 cancel 后收到
  `turn/aborted`，PG `cancelled`，无 resume run。
- `test_plane_cancel_uses_request_lineage_not_latest_thread_run` 注入历史错误指针和同线程较新请求，回读
  PostgreSQL、Redis 和会话事件，验证只有原请求的原生恢复 Run 被取消，且回放只出现一次对应的 `turn/aborted`。
  恢复旧查询会误取消较新请求；只投影最新轮次会漏掉较早的 `turn/aborted`。
- `test_plane_answer_cannot_create_resume_after_concurrent_cancel` 在真实 PostgreSQL 里控制并发时序：
  取消先提交，应答返回 409，不写入恢复 Run，也不投递。缺失共享锁或锁内刷新会使测试失败。
- `test_plane_cancel_reads_interrupted_state_after_locking_run` 让 worker 在取消取得 Run 行锁前写入中断；
  worker 事务持有父 Run 锁时能取得会话锁，取消须落库为 `cancelled` 并投影 `turn/aborted`。
  `system-tests.yml` 执行这些集成测试及 Plane 回放 E2E。
- Dashboard 来源（`test_dashboard_router.py`，真实 API）：含 `automation:` 映射的会话投影 `automation`
  且优先于 `plane`；`metadata.source=plane` 的会话投影 `plane`；三种 `origin` 筛选各自只返回对应会话；
  删除映射后回落 `synlora`。13 项通过。前端 `lint:check`、`test:unit`（400 项）、`build` 通过，并在真实
  页面验证"科研自动化"筛选与"来源"列。
- 运维演练（2026-12-03，本地 Compose）：worker 停机期间 `/api/system/ready` 为 503，此时提交的自动化 run
  保持 `pending`（无 worker、未开始），`plane.automation.metrics` 记录 `pending=1`；worker 恢复后
  `ready` 回到 200，该 run 执行完成并投影 `turn/end`，无人工修复。
- 未验证：Plane 侧 RULE 预警在 yuxi 停机期间不受影响（Plane 范围）；真实模型下的取消时序。
