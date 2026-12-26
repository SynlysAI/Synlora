# 常驻 Bot M5 收尾：完成标准、关闭说明与统一观测

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_service.py

## 问题

M5 已完成声明回填、旧计划迁移、市场退场和基础观测，但事项只有结论没有可核对的完成标准，关闭原因只有稳定码没有人工说明；Plane 与 Synlora 的观测指标分开，运维无法在一个入口同时看到授权、投递、grant、决策时长、模型用量和 `PENDING_BINDING`。93 生产仍停在 business v15，直接升级路径没有按真实基线验证。

## 决策

1. **事项增加 `done_means` 与 `close_note`。** 两者都是 `bot-item.v1` 的可选字段，最多 2000 字。`done_means` 在创建时写入并进入 `item.created` 事件；`close_note` 在关闭时写入并进入 `item.closed` 事件。Plane 镜像保存同名字段，两端界面展示；旧消费端可忽略。
2. **观测统一只读视图。** Synlora 继续通过 `/api/v1/bots/observability` 提供全局指标；Plane 的 `bot_observability_report` 与工作区观测接口默认附带该段，不可用时返回稳定 `synlora_unavailable`，不阻断 Plane 本地指标。Plane 投递增加 `oldest_pending_age_ms`；模型用量窗口按 `finished_at` 与运行失败率对齐。
3. **迁移报告逐项可核对。** Plane 的 `apply`/`rollback` 响应增加 `items`，列出 `plan_id → instance_id/automation_id`、状态、原因码、`restored` 与尝试次数；人工清单排除已删除计划。
4. **旧调度硬禁用。** `agent_dock_schedules` 的创建、启动、到期与对账入口在服务层直接返回 `retired` 或抛出 `legacy_agent_schedule_retired`，不再依赖入口 410 或 Celery 桩来阻止运行。
5. **合成基线验证升级。** Plane 从 `0325`（14.7.1 等价 schema）升级到 `0338`；Synlora 从 business v15 升级到 v19。验证使用本机临时库与隔离 schema，不复制 93 数据。
6. **补齐填写表单。** Bot 首页派发表单新增「完成标准（可选）」；事项的「忽略/取消」改为内联填写「关闭说明（可选）」。空值不发送字段，已有 API 与契约不变。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 把 `done_means` 放进 Bot 声明而不是事项 | 同一 Bot 的不同任务完成标准不同，声明无法表达逐项验收 |
| 在 Plane 重新实现 Synlora 指标 | 两套口径会漂移，Plane 也不是事项与模型用量的事实源 |
| 继续只靠入口 410 阻止旧计划 | 服务层仍可被误调用，旧调度代码会继续演化 |
| 用 93 只读 dump 做升级演练 | 需要复制生产数据，当前选择合成基线；真实数据演练留到发布前授权 |

## 后果

- 事项创建与关闭多两个字段，旧消费者可忽略；严格按旧 schema 校验的消费者需同步升级。
- Plane 观测请求会多一次 Synlora 服务调用；失败只降级 `synlora` 段，不影响本地指标与告警状态。
- business schema 升到 v19；v15 → v19 的真实 PostgreSQL 测试成为升级门槛。
- 92 与 93 已按授权部署：92 用 `bots/m5-followup-92`（与合并后的 `main` 同树）从 business `18` 升到 `19`；93 用 `main` 从 `0.21.0.dev6` 停机迁移到 `0.24.0.dev2`，business `15 → 19`。93 存量非主助手会话按 M3 设计进入只读归档。
- M4 一周观察窗口仍未结束，不能宣称观察通过。
- 93 Synlora 构建依赖 `ghcr.io`；代理不可用时需从 `ghcr.nju.edu.cn` 拉取 `astral-sh/uv` 并重打标签，仓库 Dockerfile 不改。

## 验证

- Synlora unit：`test_bot_service_pure.py`、`test_bot_contract_schemas.py`、`test_bot_backfill.py` 通过；跨仓契约 schema 快照一致。
- Synlora 真实 PostgreSQL：`test_schema_migration_version.py` 覆盖 v15 → v19 与 v17 → v18 幂等；`test_bot_ledger.py` 覆盖 `done_means`/`close_note` 持久化与事件投影。
- Plane：迁移报告、统一观测、旧调度硬禁用、SD 主会话、`done_means`/`close_note` 投影与 BFF 透传测试通过；`0338` 迁移双向保留历史。
- 本机合成基线：Plane `0325 → 0338`、Synlora v15 → v19 通过；未复制 93 数据。
- CI：Ruff `UP037`/格式/import 顺序与队列并发集成夹具（补 `agent_chat_active`）修复后全绿；Plane PR #144、Synlora PR #28 合并到 `main`。
- 92：business `18 → 19`，就绪检查通过，既有实例 `15052384-c788-4fe4-9a47-10d732cdaeb6` 保持 `ACTIVE`。
- 93：备份与校验完成后停机迁移，business `15 → 19`、knowledge `2`，就绪 `ready/degraded=false`，会话 370 条保留；首次构建失败时数据库未迁移，回滚旧版本后重试成功。
- 表单：Web `477 passed`、lint 与 build 通过；本机 Playwright 验证两端表单渲染、关闭请求 `200` 与 `close_note` 持久化；PR #30 合并后三端已更新。
