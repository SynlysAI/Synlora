# 常驻 Bot 取消后的授权结算

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/services/bot_run_service.py

## 问题

`close_item_action` 与 `expire_decision` 请求取消后会立即关闭事项。worker 随后执行终态投影时，`project_bot_run` 看到事项已经 `CLOSED` 就直接返回，不再登记 grant 结算；Plane 的 grant 与 MCP 连接因此只能等待 TTL 清理。93 的真实派发取消暴露了该路径：事项已关闭且镜像收敛，但 grant 仍未撤销。

## 决策

### 实现方案

把结算登记收敛到 `cancel_bot_run`：普通运行进入 `cancel_requested` / `cancelled`，或中断运行被直接转为 `cancelled` 后，立即以 `settle:<run_grant_id>` 登记既有幂等 outbox，负载状态为 `cancelled`。取消请求先提交，结算与调用方后续事项关闭分别提交；结算失败不会撤销已经生效的取消请求。没有 Plane grant 的运行不产生 outbox。

该修复小而完整，不改变公开协议、数据库 schema、权限或取消语义，只补齐既有终态结算承诺，因此无需保留待裁决提案。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 让 `project_bot_run` 继续处理已关闭事项 | 会重复执行结果、关闭与事件投影，需要增加更多状态分支 |
| 在每个 HTTP 关闭入口分别登记 | 决策过期、直接取消和后续新增入口容易漏掉，取消语义出现多个 Owner |
| 只依赖 Plane TTL 清理 | 授权会在取消后继续有效，且观测会持续报告未结算 |

## 后果

- 人工取消不再把授权悬挂到 TTL；重复终态仍由同一 outbox ID 幂等收敛。
- 不新增迁移、配置或日志字段；既有事项、关闭说明和事件负载保持不变。
- 已漏记的历史结算不会凭空补建，需要通过标准 `settle` 接口或备份窗口处理。

## 验证

- 负向回归：新增真实 PostgreSQL 用例在修复前因 `settle` outbox 为空失败，修复后通过。
- 普通取消：`test_active_item_cancel_queues_grant_settlement` 核对事项关闭、运行取消和完整结算负载。
- 决策过期：`test_decision_interrupt_answer_and_expiry` 同时核对中断运行取消后登记 `cancelled` 结算。
- 回归：`test_bot_ledger.py` `46 passed`；相关 Bot unit `120 passed / 1 skipped`；全量 unit `3185 passed / 59 skipped`；工程检查、文档构建、ruff 与版本锁检查通过。
- 本机：`./scripts/deploy.sh test --skip-pull` 通过，`/api/system/ready` 返回 `ready/degraded=false`，版本 `0.25.0.dev2`。
