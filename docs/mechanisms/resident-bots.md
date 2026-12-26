# 常驻 Bot

常驻 Bot 把可启用的智能体实例、事项、自动化、记忆与运行放在 Synlora；Plane 保留工作区接入、谁能问、grant、业务事件投递和结果落地。两端契约见 Plane 仓库的 [Bot 声明与目录 v2](https://github.com/SynlysAI/plane/blob/main/docs/contracts/agent-integration/bot-manifest.v2.md) 与 [Bot 协议 v1](https://github.com/SynlysAI/plane/blob/main/docs/contracts/agent-integration/bot-protocol.v1.md)。

## 数据与事实 Owner

- `agents.config_json.bot` 是可发布声明；`bot_instances` 保存一次启用及可见性、配额和开关。
- `bot_items` 一本账，保存完成标准 `done_means` 与关闭说明 `close_note`；`bot_item_events` 是按全局 `seq` 追加的事件流；`bot_automations` 保存定时、事件、四处看看与夜间整理。
- 实例记忆在 `bot_memories` 与 `bot_memory_revisions`，正文只给 owner 与管理员读写。
- `bot_plan_imports` 保存 Plane 旧计划到实例、自动化的稳定映射，`bot_plan_import_requests` 保存导入与回滚请求的幂等结果。
- `bot_dispatch_samples` 只保存事项 ID、人工标签和稳定原因码；`bot_alert_states` 只保存告警状态、聚合值与阈值。
- Plane 的绑定、授权、投递与收件箱仍是 Plane 侧数据，Synlora 不复制完整报告正文或用本地状态替代授权。

## 运行与授权

派发、定时、事件和四处看看先解析可见实例并创建事项；需要 Plane 数据的运行在起跑前调用 `authorize-run`，按提问者或启用者身份取得短时 grant。夜间整理不取 grant，也不装配本地工具或 Plane 工具。

运行复用 AgentRun 的状态、lease 与输出事实，以 `run_type=bot` 隔离会话和 Workdir。终态写结果信封、关闭事项并调用 `settle`；授权失败、Plane 不可达、实例失效或并发额度不足均记录稳定错误码，不创建半成品运行。

## 回填与旧计划迁移

声明回填命令先 dry-run，再以 `--apply` 只补缺失字段。`purpose` 取描述或名称并在缺描述或截断时置 `purpose_pending`，头像取现有可用图标或分类默认值，`surfaces` 与 `capabilities` 从 v1 清单派生；已有声明不改写。预置主智能体成为带版本的模板，`installed_from` 副本保持独立并保留来源。

Plane 导出的每项旧计划带稳定 `plan_id`、`legacy-plan-<plan_id>` 幂等键和 `source_digest`。Synlora 按 Plane 账户绑定解析唯一活跃用户，以单项保存点创建个人实例、`SCHEDULE` 自动化与映射；失败项不留下实例或自动化。导入只登记绑定 outbox，不启动运行，也不请求 Plane grant。

重复请求返回原结果；换请求键重试同一项时复用映射。回滚只暂停实例、停用自动化并标 `ROLLED_BACK`，不删除源计划、映射、自动化或历史；再次导入复用原记录恢复。`config_json.market` 不再是运行依据，旧市场接口固定返回 `410 agent_market_retired`，数据保留到回滚周期结束。

## 观测与告警

`GET /api/bots/observability` 与 v1 服务端点使用同一聚合查询，输出事项状态、运行失败率、决策响应时长、长期 `PENDING_BINDING`、派发人工抽检和按实例/来源/是否无值守分类的模型用量。Plane 的 `bot_observability_report` 与工作区观测接口默认读取该端点，和 Plane 本地授权、投递、grant 指标组成统一只读视图；不可用时只降级 `synlora` 段。人工抽检入口只记录 ID、标签与稳定原因码。

后台投影循环在阈值越界时写 `bot.alert.triggered`，恢复时写 `bot.alert.recovered`，相同状态不重复切换。Plane 观测旧授权失败率、事件投递失败率与 grant 超过 TTL 未结算；阈值由 `SYNLORA_BOT_OBSERVATION_WINDOW_HOURS`、`SYNLORA_BOT_PENDING_BINDING_ALERT_SECONDS` 和 Plane 的 `PLANE_BOT_*` 配置提供。

日志与指标只保留会话、运行、事项、实例或工作区 ID、聚合值和稳定错误码，不写消息正文、页面上下文、记忆内容或凭据。

## 失败与恢复

- 导入的创建者未绑定、绑定歧义或用户停用时返回 `needs_attention`；Bot 缺失、未批准、作用域冲突或参数不合法也保留源计划并等重试或人工处理。
- 对 Plane 的绑定、结算和订阅同步失败进入 `bot_outbox_calls` 重试；不会把未完成调用伪装成成功。
- 调度用事务锁和唯一幂等键保证同一自动化、事项或事件只消费一次；并发与每日无值守额度不足时记录跳过，不排队。
- `SYNLORA_BOTS_ENABLED=false` 停止下发、接收触发和 Bot 端点，但保留账本、映射与数据，供独立回滚。

## 源码定位与验证

- 声明与回填：`backend/package/yuxi/agents/bot_manifest.py`、`backend/package/yuxi/services/bot_backfill.py`。
- 账本、调度与迁移：`backend/package/yuxi/services/bot_service.py`、`bot_scheduler.py`、`bot_plan_import.py`、`backend/package/yuxi/repositories/bot_*.py`。
- 观测与告警：`backend/package/yuxi/services/bot_observability_service.py`、`backend/package/yuxi/services/plane_projection_loop.py`。
- 验证：`backend/test/unit/agents/test_bot_backfill.py`、`backend/test/integration/services/test_bot_m5_migration.py`、`backend/test/integration/services/test_schema_migration_version.py` 与 Plane 仓库 M5 验收记录。
