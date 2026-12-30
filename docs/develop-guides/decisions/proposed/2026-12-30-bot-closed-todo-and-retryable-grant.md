# 已关闭 Bot 事项退出统一待办与授权并发超限可重试

状态：proposed
类型：bug-fix
Owner：backend/package/yuxi/services/bot_service.py

本记录仍为 proposed：Synlora 半边已实现并验证，Plane 半边（`research_todos.py`、`workspace-todos.tsx` 与协议 §6.1）尚未提交、也未执行，跨仓库验收尚未收敛。

## 问题

- 生产只读核对显示统一待办里长期停留「已关闭 · 待我处理」的 Bot 事项。收件箱候选包含 `closed_reason="failed"`，而 Bot 事项的 `handling_status` 只会是 `BLOCKED` 或 `IN_PROGRESS`，永不为 `DONE`；首页固定 `PENDING` 只排除 `DONE`，前端也只在 `DONE` 时不追加「待我处理」。收件箱没有已读或移除状态，失败事项因此永久停留。
- 这些失败事项的来源是「接受建议 → 起跑时 Plane `authorize-run` 返回 409 `grant_in_flight`（实例并发授权上限 5）→ `_start_run_for_item` 把事项永久关闭为 `failed`」。关闭后同 `request_id` 重放只返回已关闭事项，换新 `request_id` 直接 422，两条路都无法重试。
- `plane_bot_client.authorize_run` 把所有 409 压成 `bot_run_busy`（429），与本地并发上限共用同一码，调用方无法区分「事项未创建」与「事项已被永久关闭」。
- 记忆整理事项跑完即以 `completed` 关闭，待审修订挂在这条已关闭事项上（`item.closed` 不清 `memory_review_revision`）；一刀切排除已关闭事项会把记忆待审一起踢出待办。

## 提案

本记录跨两个仓库：Synlora 侧由 `bot_service.py` 与 `plane_bot_client.py` 拥有授权失败的收敛与错误码，Plane 侧由 `research_todos.py` 与 `workspace-todos.tsx` 拥有统一待办的收录范围与行标签。

### 实现方案

- **待办收录范围（Plane `apps/api/plane/research/services/research_todos.py`）**：`collect_bot_item_todos` 的候选改为「`needs_you=True` 或 `memory_review_revision>0`，并排除 `status="CLOSED"` 且 `memory_review_revision<=0`」。已关闭的 failed、completed、cancelled、dismissed、expired 与 superseded 一律不再进统一待办（首页挂件、工作中心、统一收件箱列表与未读数、科研待办接口、全局搜索）；`needs_you` 与记忆整理待审仍进待办，「已关闭」视图行为不变。随之删除只服务失败事项的 `next_action="OPEN"` 分支，保留 `trace_ref.failed` 字段避免契约变形。
- **行标签（Plane `apps/web/core/components/home/workspace-todos.tsx`）**：`source === "BOT_ITEM"` 且 `business_status === "CLOSED"` 的行不再追加「待我处理」；记忆待审行保留行内「记忆整理待审（修订 N）」与深链。
- **可重试授权失败（Synlora `plane_bot_client.py`、`bot_errors.py`、`bot_service.py`）**：409 按响应体 `code` 分派，`grant_in_flight` 映射为新稳定码 `bot_grant_in_flight`（HTTP 409），`bot_request_conflict` 沿用已有码，未知 409 仍按 `bot_run_busy` 处理（不再表示 Plane 并发授权超限）。`_start_run_for_item` 的授权段对 `bot_grant_in_flight` 执行 `db.rollback()` 后直接抛错：不写 `item.closed`、不设 `start_error_code`、不 commit，事项与幂等源键事件一并撤销（接受建议回到 `SUGGESTED`，派发、重跑与无值守不留事项）。其余授权失败保持现状收敛 `CLOSED(failed)`；起跑失败仍按 `start_failed` 收敛。
- **重试语义**：回滚后没有已提交结果，同 `request_id` 重放会重新授权，新 `request_id` 走既有 `SUGGESTED` 门禁；grant 幂等键 `botgrant:{item.id}` 在 409 时未落库，Plane 侧重试不会撞 `bot_request_conflict`。
- **契约与文档**：Plane `docs/contracts/agent-integration/bot-protocol.v1.md` §6.1 改为「只有待你处理与记忆整理待审进入统一待办；运行失败只发通知、不进统一待办，失败仍在 Bot 面板可见」，错误码表新增 `bot_grant_in_flight`；Synlora 机制、迁移与产品文档同步区分可重试与终态授权失败。`bot-item.v1` 不新增字段。

## 替代方案

| 方案 | 不采用的原因 |
|---|---|
| 保留失败事项进待办，只去掉「待我处理」标签 | 失败事项仍永久占用待办与未读数，用户没有移除入口 |
| 一律排除所有已关闭事项（含记忆待审） | 记忆待审事项跑完即关闭，会失去确认或退回的待办入口 |
| 授权 409 时保留 `PLANNED` 并允许从 `PLANNED` 重试 | 需要新增状态标记并改幂等命中逻辑，改动面与状态机更大 |
| 提高 Plane 并发授权上限 | 掩盖瞬时冲突，事项仍会被永久关闭为 failed |
| 复用 `bot_run_busy` 表示可重试 | 该码已表示本地并发上限（事项未创建），语义重载会让调用方误判 |

## 验收标准

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
|---|---|---|---|---|---|
| 已关闭且无待审修订的 Bot 事项不进统一待办 | 收件箱候选仍含 `closed_reason="failed"` | Plane `research_todos.py` | Plane 契约测试 `test_resident_bots.py` 与收件箱 HTTP 用例（Plane 侧改动未提交、未执行） | `CLOSED+failed`、`CLOSED+completed`、`CLOSED+needs_you=True` 仍出现 | Not run |
| 记忆整理待审与待你处理仍在待办 | 过滤误删 `memory_review_revision>0` | Plane `research_todos.py` | 同上（Plane 侧改动未提交、未执行） | `CLOSED+memory_review_revision>0` 被排除 | Not run |
| 已关闭行不再显示「待我处理」 | 前端仍按 `handling_status !== "DONE"` 追加 | Plane `workspace-todos.tsx` | 前端 lint 与组件测试（Plane 侧改动未提交、未执行） | `BOT_ITEM` 已关闭行仍带标签 | Not run |
| 授权并发超限不关闭事项且可重试 | 授权段仍 `_close(failed)` | Synlora `bot_service.py` | `pytest test/integration/services/test_bot_ledger.py`（一次性容器 + 临时 PostgreSQL；106 passed / 1 既有失败）与 `pytest test/unit/services/test_bot_service_pure.py`（30 passed）；删除 `db.rollback()` 变异后 9 条失败、2 条通过 | 事项仍 `CLOSED(failed)`、缺 `item.closed` 事件或换 `request_id` 仍 422 | Passed |
| 不可重试授权失败仍收敛 failed | 回滚误伤 403 等终态错误 | Synlora `bot_service.py` | 同上；终态用例在原实现与变异下都通过 | 403 `plane_authorize_denied` 后事项未关闭 | Passed |
| 409 按响应体 code 分派 | 仍把所有 409 压成 `bot_run_busy` | Synlora `plane_bot_client.py` | `pytest test/unit/services/test_bot_service_pure.py::test_plane_authorize_run_maps_409_by_plane_code`（30 passed） | `grant_in_flight` 仍映射为 `bot_run_busy` | Passed |

Plane 侧三行仍为 Not run：Plane 改动未提交、未执行；Synlora 侧三行已按上表命令执行并通过。

回滚变异（删除 `bot_service.py` 授权段的 `await db.rollback()`）实测 9 failed / 2 passed。能恢复该缺陷的 8 条 guard 是 `test_accept_keeps_suggestion_when_grant_in_flight_and_retries`、`test_dispatch_leaves_no_item_when_grant_in_flight`、`test_trigger_continues_after_retryable_grant_conflict`、`test_retryable_grant_rollback_survives_caller_commit`、`test_due_automation_leaves_no_item_when_grant_in_flight`、`test_accept_replay_same_request_id_reauthorizes_after_grant_in_flight`、`test_rerun_leaves_no_item_when_grant_in_flight` 与 unit `test_start_run_rolls_back_on_retryable_authorize_failure`；`test_trigger_skips_vanished_automations_without_aborting_batch` 附带失败（没有回滚时对象不过期，`UPDATE` 匹配 0 行抛 `StaleDataError`）；两条终态用例在原实现与变异下都通过。

## 风险

- 失败事项在 Plane 通知中心本来就不可渲染（`research_bot_item` 不在可渲染集合），改完后失败只在 Bot 面板与邮件或 Webhook 可见；让 Bot 通知可渲染另立一项。
- 记忆待审行去掉「待我处理」后是否仍可发现，取决于行内文案与深链，需要真实页面确认。
- 回滚会撤销本次调用方已写的状态与幂等源键事件；若某个调用方在授权前已提交副作用，回滚不再覆盖它，需要测试证明四个入口都没有提前提交。
- 可见性收窄（非收件人看不到他人事项）在另一份未提交改动中，本记录不覆盖；合并时 `research_todos.py` 与协议 §6.1 会同时冲突。
