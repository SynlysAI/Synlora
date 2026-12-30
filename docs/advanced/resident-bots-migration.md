# 常驻 Bot M5 迁移与观测

本页用于 Synlora `0.25.0.dev2` 的声明回填、旧计划导入、市场退场和观测操作。执行前先备份 PostgreSQL、`.env`、Compose 与 Git 状态，并用 `pg_restore --list` 验证 dump 可读。

## 声明回填

```bash
python -m yuxi.services.bot_backfill --dry-run --report /tmp/bot-backfill-dry-run.json
python -m yuxi.services.bot_backfill --apply --report /tmp/bot-backfill-apply.json
python -m yuxi.services.bot_backfill --apply --report /tmp/bot-backfill-replay.json
```

命令默认只读。`--apply` 只补缺失的 `bot` 字段，不覆盖已有声明；`purpose` 取描述或名称，描述为空或超长截断时写 `purpose_pending`。预置主智能体补为带版本的模板，`installed_from` 副本保持独立并保留来源。重复执行时 `updated` 应为 0。

## 市场退场

`config_json.market` 不再影响目录、Agent 保存、模板库和授权，历史原值保留一个发布周期。旧 `/api/agent/market*`、提交/审核/拒绝和安装接口固定返回 `410 agent_market_retired` 与 `Deprecation: true`。模板库只列显式模板，安装副本继续在普通 Bot 管理里编辑。恢复旧市场需要回滚到上一发布安装包，不通过环境变量或临时补丁重新启用。

## 旧计划导入与回滚

Plane 调用 `POST /api/v1/bots/import-plans`。每个计划带稳定 `plan_id`、`legacy-plan-<plan_id>` 幂等键和 `source_digest`；Synlora 按 Plane 账户绑定解析唯一活跃用户，用单项保存点创建个人实例、`SCHEDULE` 自动化与映射。导入只登记绑定 outbox，不启动运行、不取 Plane grant。

- 创建者未绑定/歧义/停用、Bot 缺失/未批准、作用域冲突、幂等键冲突和参数不合法返回逐项 `needs_attention`/`conflict` 与稳定 `reason_code`，不留下半成品。
- 重复请求返回原结果；使用新请求键重试同一计划会复用既有实例与自动化。部分成功后只重试失败项。
- 回滚调用 `POST /api/v1/bots/import-plans/rollback`，只把实例置为 `PAUSED`、自动化停用并标 `ROLLED_BACK`，不删除源计划、映射、自动化、事项或运行。再次导入复用原记录恢复。
- 回滚同步 `PAUSED` 绑定失败进入既有 outbox 重试；即使重试耗尽也保持暂停态，不把原实例改成 `INVALID`，因此恢复 apply 始终复用同一实例。

## 起跑失败与重复关闭

运行创建失败时，派发、接受建议、重跑与自动化 `run-now` 返回已关闭的失败事项，并在响应与事项读取上带 `start_failed: true` 与稳定 `error_code`；同一调用者对同一动作和载荷重放 `request_id` 时返回同一事项，不重新起跑或追加运行事件，跨调用方或换载荷返回 `409 bot_request_conflict`。模型错误保留上游 code（如 `chat_model_not_found`），未知内部错误使用 `bot_run_start_failed`。对已关闭事项发起新的关闭请求返回 `409 bot_item_already_closed`，首次 `close_note` 不被覆盖；同一 `request_id` 的重放仍返回原事项。接受建议与重跑同样受实例和用户并发上限约束。

授权阶段的 Plane 实例并发授权超限不走这条收敛：返回 `409 bot_grant_in_flight`，回滚本次未提交的事项、状态与幂等源键，事项保持可重试（接受建议回到 `SUGGESTED`，派发、重跑与无值守不留事项），同 `request_id` 重放或换新 `request_id` 都会重新授权；其余授权失败仍按 `failed` 收敛并提交。

## 观测与告警

平台管理员可读取 `GET /api/bots/observability`，服务端可用 GET `/api/v1/bots/observability`。报告包含事项状态、运行失败率、决策响应时长、`PENDING_BINDING`、人工派发抽检和按实例、来源及是否无值守分类的模型用量。

`POST /api/bots/observability/dispatch-samples` 只记录事项 ID、`accurate`/`inaccurate` 标签与稳定原因码。日志和抽检不写消息正文、页面上下文、记忆正文或凭据。

- `SYNLORA_BOT_OBSERVATION_WINDOW_HOURS`：聚合窗口，默认 24。
- `SYNLORA_BOT_PENDING_BINDING_ALERT_SECONDS`：长期 `PENDING_BINDING` 阈值，默认 3600。

后台循环在同一阈值下持续越界时写一次 `bot.alert.triggered`，恢复时写一次 `bot.alert.recovered`。M4 一周观察尚未结束，本页不提供观察通过结论。

## 部署与停机迁移

- 测试环境：停 `api/worker/sandbox-provisioner` 后执行 `docker compose up -d api worker sandbox-provisioner`，由 `storage-migrator` 完成 schema 升级，再更新 web；`.env` 的 `YUXI_VERSION` 与发布版本保持一致。
- 生产环境：先停业务服务并做同一时点备份，再执行 `bash scripts/migrate-storage.sh --env-file .env.prod -f docker-compose.prod.yml`；成功后 `docker compose --env-file .env.prod -f docker-compose.prod.yml up -d --build`，并重启 web 刷新 nginx 对 api 的解析。
- 构建因 `ghcr.io` 代理重置失败时，数据库尚未迁移：先检出上一发布恢复服务，再从 `ghcr.nju.edu.cn` 拉取 Dockerfile 对应版本的 `astral-sh/uv` 并 `docker tag` 为 `ghcr.io/astral-sh/uv:<版本>`，重建后重跑迁移；不要修改 Dockerfile 或跳过迁移。

## 数据库与回滚

business schema 从 v17 升到 v20：v18 新增计划导入请求/映射、人工抽检与告警状态表，v19 为 `bot_items` 补 `done_means` 与 `close_note`，v20 补 `start_error_code`。迁移重复执行幂等；旧表、旧计划和历史不删除。数据库回滚按发布前备份恢复，再回到上一发布安装包；不能用删除映射或关闭告警来替代回滚。

Plane 的 `bot_observability_report` 与工作区观测接口默认读取 `/api/v1/bots/observability`，和 Plane 本地授权、投递、grant 指标组成统一只读视图；`--no-synlora` 只看 Plane 本地段。

## 验证

```bash
python -m pytest test/unit/agents/test_bot_backfill.py -q
python -m pytest test/integration/services/test_bot_m5_migration.py -q
python -m pytest test/integration/services/test_schema_migration_version.py -q
python -m pytest test/integration/api/test_agent_market_api.py -q
```

真实 PostgreSQL 测试需要独立的 `POSTGRES_URL` 数据库；92 演练、93 停机迁移与保留数量见 Plane 仓库 M5 收尾验证记录。
