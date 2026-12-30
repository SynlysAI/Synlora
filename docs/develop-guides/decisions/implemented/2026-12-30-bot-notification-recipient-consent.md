# 常驻 Bot 通知与待办按实例同意投递

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_service.py

## 问题

- 统一待办与决策总览在 `ask_scope == MEMBERS` 时回落为工作区全员可见，非收件人也能看到他人 Bot 事项；某位不在任何 `recipient_ids` 中的成员实测能看到他人实例的事项。
- 通知投递没有按实例的接收同意：只要用户在可见范围内就会收到站内、邮件与 webhook 三种渠道的消息。
- 可见范围治理已经把团队实例收敛到科研小组，但 Plane 侧仍按工作区成员回落，两者不一致。

## 决策

### 实现方案

- **待办与决策总览**：Plane `research_todos.py` 与 `agent_dock_bots.py` 去掉 `MEMBERS` 回落，只对 `recipient_ids` 快照、绑定 owner 与实时工作区管理员可见。
- **按实例同意**：Plane 新增 `research_bot_notification_consents`（`(workspace, instance_id, user)` 唯一，默认未同意）与幂等迁移 `0356`；owner 启用、激活与恢复时自动补同意记录，缺失记录一律按未同意处理。同意只能由 Plane 用户本人经 `GET|PUT /api/research/workspaces/<slug>/agent/bots/<instance_id>/notification-consent/` 读写，Synlora 不代写。
- **三渠道统一过滤**：站内、逻辑通知、邮件入队与 webhook 入队都收敛到 `bot_items._notify` 唯一 fanout 入口按同意过滤；`mirror.recipient_ids` 仍记录权限范围受众，可见性不随同意变化；邮件与 webhook 出站前再重算一次。
- **Synlora 侧**：`effective_bind_payload` 把团队实例的绑定载荷收敛为 `ask_scope=users` 并带名单：待审批实例只带启用者本人，生效范围带快照成员，让 Plane 的可见与通知受众都不再回落到工作区全员。名单解析不出时以 `bot_scope_unverified` 拒绝绑定并进重试，不回落成 `ask_scope=members`；存量部门与成员名单实例沿用自身声明。范围审批通过与显式刷新后重新绑定。
- **前端**：Bot 业务页头新增「接收这个 Bot 的通知」开关，读取与写入都只针对本人；未绑定实例不显示，读取失败时禁用开关并给出重试，不把未知状态显示成已同意，写入以服务端返回为准。

## 替代方案

- **继续用 `ask_scope=MEMBERS` 表达团队范围**：范围治理已经按小组收敛，回落会让越权可见重新出现。
- **只在邮件渠道过滤**：站内待办仍然越权可见，问题只解决一半。
- **默认全员同意再由用户退订**：通知噪音与越权同时放大，且无法追溯同意时间。
- **Synlora 代写同意**：同意是用户本人的接收意愿，跨系统代写会让审计失去主体。

## 后果

- 去掉回落后，原收件人若既非 owner 也非管理员，升级通知覆盖 `recipient_ids` 快照后会失去该事项可见性；这是既有「最近一次通知」语义，未改。
- 团队实例的绑定名单来自范围快照，快照里出现已停用工作区席位的 Plane 用户时，Plane 侧会拒绝绑定并进入重试；显式刷新范围后恢复。
- 同意记录是新的持久状态；回滚只保留表与记录，不删除数据，停用投递沿用既有工作区渠道策略与 `PLANE_BOTS_ENABLED`。
- 开关只在 Bot 业务页头可见；不通过该页面进入 Bot 的成员仍需直接调用同意端点。

## 验证

- Plane 契约测试（独立库）：`docker exec -e DATABASE_URL=postgresql://plane:plane@plane-db:5432/plane_bot_consent2 plane-api-1 sh -c 'cd /code && python -m pytest <files> -q -p no:cacheprovider'` → 95 passed, 1 skipped；迁移用例 `--migrations` → 7 passed。
- 负向用例有效性：临时还原三处 guard 后 4 个新用例失败（4 failed / 2 passed / 1 skipped），恢复后 6 passed。
- Plane 单元全量 `plane/tests/unit/research`：1084 passed, 12 failed, 1 skipped；12 个失败在不导入本次改动模块的文件里，未做改动前基线对比，只能判为与本次无关。
- 前端开关：`cd apps/web && pnpm vitest run --config vitest.config.ts tests/components/assistant/`：10 files / 175 passed, 12 skipped；新用例 4 passed。负向有效性：临时改成乐观更新与「读取失败也当成已加载」后分别有 3 个与 1 个用例失败，恢复后 4 passed。`pnpm exec tsc --noEmit`、`oxlint` 与 `oxfmt --check` 对改动文件均通过。
- 未验证：92 与 93 的迁移与部署未执行；开关未在真实页面验证（本机 Web 由预构建产物提供服务，验证需要重建产物并影响其他在途改动），也未覆盖深色与手机宽度。
