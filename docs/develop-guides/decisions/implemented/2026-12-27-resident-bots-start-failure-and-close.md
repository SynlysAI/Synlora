# 常驻 Bot 起跑失败与重复关闭语义

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/bot_service.py

## 问题

运行创建失败时，`_start_run_for_item` 先把事项关闭为 `failed` 并提交，再把异常抛成 422；调用方只看到错误，不知道事项已经存在，重试同 `request_id` 又返回这条已关闭事项，形成“失败却留事项”的错觉。模型错误 `HTTPException(detail={"code": "chat_model_not_found", ...})` 还会被 `str(detail)` 拍扁成 `bot_invalid_request`，稳定错误码丢失。关闭事项对 `CLOSED` 直接返回，第二次关闭携带的 `close_note` 被静默丢弃。

## 决策

1. **起跑失败返回事项。** 运行创建失败时事项仍按 `failed` 收敛并提交，但 `dispatch`、`accept`、`rerun` 与自动化 `run-now` 返回 `201` 与该事项，不再只抛 422。事项与响应带 `start_failed: true` 与稳定 `error_code`；同 `request_id` 重放返回同一事项。
2. **保留上游错误码。** `BotError` 支持显式 `status_code`；`HTTPException` 的 dict `detail` 带 `code` 时原样使用其 code、message 与状态。未知内部异常映射为 `bot_run_start_failed`，只把类型写入服务端日志，不把异常正文写进用户可见摘要。
3. **重复关闭显式冲突。** 新的关闭请求对已关闭事项返回 `409 bot_item_already_closed`，首次 `close_note` 不被覆盖；`item.closed` 事件携带关闭动作的 `request_id`，同 `request_id` 重放仍返回原事项，保持协议幂等。
4. **契约与迁移。** `bot-item.v1` 增加可选 `start_failed`、`error_code`；business schema v19 → v20，为 `bot_items` 增加 `start_error_code`，迁移幂等且可在 v15 基线上执行。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 起跑失败继续抛 422，由调用方忽略事项 | 事项已经提交，调用方拿不到 ID，重试与审计都会误判 |
| 把失败信息塞进 `result` | `result` 是 `plane-agent-result.v1` 信封，语义不符且契约要求 `envelope` |
| 重复关闭一律返回原事项 | 新的关闭说明被静默丢弃，用户以为保存成功 |
| 关闭接口完全不做 `request_id` 重放 | 与协议“关闭按 `request_id` 幂等”的既有承诺冲突 |

## 后果

- 起跑失败从错误响应变为 `201` + 失败事项；调用方应读取 `start_failed`，不能再只按 HTTP 状态判断是否已起跑。
- 自动化调度的 `last_status` 现在记录更精确的上游错误码（如 `chat_model_not_found`），便于观测与排障。
- business schema 升到 v20；旧版本回滚需先恢复 v19 备份，`start_error_code` 列可保留。
- `item.closed` 事件多一个可选 `request_id`，Plane 忽略未知负载字段，不影响既有投影。
- M4 一周观察窗口仍在进行，本版本不宣称观察通过。
- 后续变更：授权阶段的 Plane 实例并发授权超限（`bot_grant_in_flight`）改为可重试，不再按本记录的失败收敛，见 `../proposed/2026-12-30-bot-closed-todo-and-retryable-grant.md`。

## 验证

- Synlora unit：`test_storage_migration.py`、`test_bot_contract_schemas.py`、`test_bot_service_pure.py` 与全量 `test/unit` 通过。
- Synlora 真实 PostgreSQL：`test_bot_ledger.py` 覆盖起跑失败返回事项、错误码透传、同键重放、重复关闭与自动化 `run-now`；`test_schema_migration_version.py` 覆盖 v15 → v20 与重复执行。
- 契约：Synlora 快照与 Plane `docs/contracts/agent-integration/schemas/bot-item.v1.json` 同步新增可选字段。
- 92：business `19 → 20` 停机迁移成功；真实 HTTP 派发返回 `201 + CLOSED/failed` 事项与 `chat_model_not_found`，同键重放幂等；重复关闭 `200/200/409`，既有实例 `15052384-c788-4fe4-9a47-10d732cdaeb6` 保持 `ACTIVE`。
- 93：备份后停机迁移 business `19 → 20`，`0.25.0.dev1` 就绪；只读核对 289 用户、1 个 `INVALID` 实例、0 事项、697 运行，未创建演练数据。
