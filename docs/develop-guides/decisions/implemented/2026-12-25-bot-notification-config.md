# Bot 实例的通用通知与升级配置

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/bot_manifest.py

## 问题

Plane 退役科研链预警后，导师/主 PI 两级路由、超时升级、通知限额与站内通知需要一个新的落点。现有 Bot 声明只有 `automation_defaults`（周期与参数），没有通知配置；`bot-instance.v1` 也没有可按实例覆盖的通知字段。把这套配置留在 Plane 的策略页与「全部去 Synlora Bot 页配置」的方向冲突；只写进 Bot 声明又无法按工作区实例调整。

## 决策

### `bot-instance.v1` 增加可选 `notification`

四节配置：

- `recipients`：`mode` 取 `owner`、`ask_scope`、`roles`；`roles` 只在 `roles` 模式下填写，可带 `include_owner`。
- `escalation`：`enabled`、`after_hours`、`mode`（`owner` 或 `roles`）、`roles`。
- `channels`：`inbox`、`email`、`webhook`；v1 只实现站内收件箱，邮件与 Webhook 字段保留但不投递。
- `limits`：`daily_cap`、`cooldown_hours`。

`synlora-bot-manifest.v2` 增加可选 `notification_defaults`，由代码拥有的预置提供默认值；实例保存 `notification_config` 覆盖值，序列化时逐节合并。`PATCH /api/bots/{instance_id}` 校验并更新覆盖值；`PUT /bind` 请求带合并后的配置，供 Plane 消费 Bot 事项时解析收件人与升级。

### 三个科研预警预置

- `plane-alert-judge`：事件自动化订阅 `research_chain.stage_submitted`、`material_uploaded`、`task_updated`；人设同时覆盖规则硬命中与语义不匹配；保留角色 `research_alert.action_match`。
- `plane-topic-patrol`：定时巡检逾期行动项、周期报告与阶段材料；`params_schema` 增加 `grace_hours`。
- 新增 `plane-experiment-watch`：五条实验规则（运行超时、结果缺失、数据未关联、失败原因、预约记录），使用新工具档 `research.experiment_read`。

三个预置共用 `RESEARCH_ALERT_NOTIFICATION_DEFAULTS`：导师/主 PI 收件、24 小时升级主 PI、站内通知、每日 5 条、冷却 24 小时。

## 替代方案

- 把通知配置留在 Plane 策略页：与「全部去 Synlora Bot 页配置」冲突，Plane 也不该拥有 Bot 实例的收件人策略。
- 只写进 Bot 声明、不允许实例覆盖：不同工作区的导师/PI 与限额不同，声明无法表达。
- 复用 `ask_scope` 当收件人：`ask_scope` 表达「谁能问」，不表达「谁收通知」，也没有升级时限。

## 后果

- 通用 Bot 框架可以承载科研预警的通知治理；其他 Bot 也可以声明自己的通知默认值。
- Plane 需要消费 `notification` 并实现导师/PI 路由、升级与限额；旧 Plane 忽略新字段，不受影响。
- `email` 与 `webhook` 在 v1 只是预留字段，不能对外承诺投递。

## 验证

- `test/unit/agents/test_bot_notification_config.py`：部分覆盖只保留显式字段、非法组合被拒绝、声明默认值与实例覆盖逐节合并、实例序列化与绑定请求带 `notification`。
- `test/unit/agents/test_builtin_discovery.py`：三个预置的角色、工具档、事件与通知默认值。
- 全量 `test/unit -m "not slow"`：3110 通过；唯一失败是既有的沙箱 `skill-projections` 权限用例。
- 集成：`test_schema_migration_version.py` 19 通过、1 个既有失败（v14→v15 迁移断言仍写当前版本号，基线同样失败）；`test_plane_compat_sessions_api.py` 3 通过。
