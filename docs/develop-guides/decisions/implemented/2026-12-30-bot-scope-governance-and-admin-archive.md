# 常驻 Bot 可见范围治理、审批与主 PI 代归档

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_scope_service.py

## 问题

- 任何 Synlora 用户都能创建覆盖全员的团队 Bot。93 上实测存在一条 team 实例，可见范围覆盖全部 315 个活跃用户，创建者是普通成员。
- 主 PI 与 admin 无法代 owner 归档越权实例。2026-12-28 的决策把平台管理员排除在个人与团队实例管理权之外，缺少受控的代归档入口。
- 上线前置条件不足：账号关联覆盖率低，主 PI 的 Synlora 账号没有 Plane 关联，授权链路无法判定主 PI 身份。

## 决策

### 实现方案

- **范围模型**：`bot_instances` 增加 `team_org_unit_ids`、`team_all_workspace`、`team_member_uids`、`scope_revision`、`scope_refreshed_at` 与 `scope_pending`；`_scope_key` 纳入小组与全员标记，避免不同小组的实例互相撞唯一约束。business schema 升到 v25，并新增 `bot_scope_approval_requests`。新字段只进数据库与治理端点，不进入 `bot-instance.v1` 契约。
- **Plane 只读端点**：`GET /api/research/workspaces/<uuid>/synlora/bot-scopes/` 每次重算 membership，返回调用者组织身份、可管理小组及成员、主 PI 与管理员判定。Synlora 侧由 `plane_bot_client.fetch_bot_scopes` 读取：小组不存在、参数非法或超出一次查询上限映射成 `bot_scope_invalid`，权限类拒绝映射成 `bot_forbidden`，不把权限失败推断成「小组无管理权」。
- **判定与快照**：创建、变更与审批时实时解析 Plane 成员写入快照；读取与派发使用本地快照。快照超过 7 天视为过期，派发前按 owner 身份实时复核，复核失败以 `bot_scope_unverified` 拒绝派发，不静默放行。全员范围的快照是「该 Plane 工作区已关联的 Synlora 账号」，不是全部 Synlora 账号。成员反查按工作区过滤，同一 Plane 账号关联多个 Synlora 账号时显式失败。
- **创建与变更**：团队实例必须提供 `scope`（科研小组列表或全员，二者互斥），旧的部门与成员名单载荷以 `bot_scope_invalid` 拒绝；可见范围只能引用 `unit_type=TEAM` 的小组。普通成员只能直接生效 Plane 判定为可管理的小组（即担任 `OWNER`、`PI` 或 `UNIT_ADMIN` 的小组，Synlora 侧不重复校验 `org_role`，以 Plane 的 `manageable_units` 为准），只能申请自己所在或可管理的小组；超出部分与全员可见先以 team 落库并标记 `scope_pending`，可见性收敛为 owner，同时写一条待裁决申请。变更时携带空 `team` 名单按「不改范围」处理，兼容仍在提交旧字段的调用方。
- **作用域键**：待审批实例使用独立的 `scope_key`，不占用生效键，因此不会阻塞该范围上可以直接生效的创建；批准时改回生效键并检查冲突，冲突则显式拒绝。同一实例只保留一份待裁决申请，由部分唯一索引保证，范围变更时旧申请置为 `SUPERSEDED`。
- **审批**：`POST /api/bots/{id}/scope-approval/decide` 按 `approval_id` 裁决，裁决人必须是主 PI、Plane 研究管理员或 Synlora superadmin，权限判定先于申请查询；批准时重新解析成员快照并写审计，解析结果仍是待审批时拒绝批准。`GET /api/bots/scope-approvals` 不带 `workspace_id` 时按账号已关联的 Plane 工作区逐个判定平台权限，只返回有权限工作区的申请；没有关联工作区显式失败，任何工作区都没有平台权限按越权拒绝。
- **代归档**：`POST /api/bots/{id}/admin-archive` 只接受个人与团队实例，必填原因并回显 `owner_uid`，归档与审计在同一事务提交；已归档实例上的新请求显式失败，同键重放保持幂等；不提供代为重新启用。owner 从 `GET /api/bots/{id}/governance` 读到归档人与原因。
- **候选与刷新**：`GET /api/bots/scope-options` 返回可管理小组与全员资格（只含成员数，不含成员名单）；`POST /api/bots/{id}/scope/refresh` 显式刷新快照。
- **前端**：创建对话框、设置面板与草稿卡改为从 `/api/bots/scope-options` 选小组并提交 `scope`；设置面板同时显示当前范围、待审批状态、代归档原因与「刷新范围」入口。Bot 列表页新增「范围审批」入口与面板：只有真实读到待裁决列表才显示入口与条数，面板内批准、驳回并可填备注，成功后按服务端列表刷新。

## 替代方案

- **用物理删除治理越权实例**：事项、运行、记忆与审计都依赖实例，删除不可恢复；只作为一次性运维动作，并要求备份与 92 演练。
- **读取时实时判定可见性**：把列表与派发挂到 Plane HTTP，Plane 抖动会放大为全站 Bot 不可用。
- **复用 Plane 周报审批流**：`ResourceType` 只有 `PERIODIC_REPORT`，扩展需要跨仓库迁移与新资源类型。
- **给平台管理员全量管理权**：越过个人实例只对 owner 可见的边界；改为显式实例 ID、必填原因与强制审计的代归档。
- **继续用 Synlora 部门表达小组**：只有两个扁平部门，粒度等同全员或半数。

## 后果

- 团队实例必须绑定 Plane 工作区，没有绑定的账号只能创建个人实例；创建页需要显式提示。
- 账号关联覆盖率为 27.3%，小组 Bot 的实际可见人数少于 Plane 小组人数；未关联用户无法判定组织身份，快照按已关联账号解析。
- 按「不属于任何科研小组即行政」判定会把组织数据缺失者一并归入行政，已关联用户中有 5 人属于该类，需要主 PI 复核后才能作为硬规则。
- 快照过期与组织变动会不一致，依赖显式刷新与派发前复核；长期不刷新会在派发时拒绝并要求刷新。
- 存量部门与成员名单实例仍按旧语义可见，但不能再创建或扩大；治理它们只能靠代归档。
- 快照过期复核在派发路径上发起 Plane HTTP 并写实例，Plane 抖动会拒绝派发而不是降级放行。
- 同一实例的待审批申请按请求者之外的人也能提交，但只保留最新一份；被取代的申请不会再生效。
- 审批列表在不传工作区时按账号关联的工作区逐个请求 Plane 组织身份，多工作区账号的列表读取会放大为多次上游调用。
- 团队实例的绑定名单解析不出 Plane 身份时以 `bot_scope_unverified` 拒绝绑定并进重试，实例在成员关联修复或显式刷新前不会接入 Plane；不回落成工作区全员。
- 通知与待办侧的越权可见已在 Plane 侧修复，见 `implemented/2026-12-30-bot-notification-recipient-consent.md`；两处都未部署到 92 与 93。

## 验证

- `docker exec develop-api-1 sh -c 'cd /app && uv run --no-sync --group test pytest test/unit/services/test_bot_scope_service.py -q'`：16 passed。
- `docker exec develop-api-1 sh -c 'cd /app && uv run --no-sync --group test pytest test/integration/api/test_bot_scope_governance_api.py -q'`：10 passed。覆盖旧名单载荷被拒、超范围先申请且批准前仅 owner 可见、非审批人裁决被拒、全员可见需平台权限且只覆盖已关联账号、候选不含成员名单、审批列表按关联工作区判定权限与未关联账号显式失败、代归档必填原因并留审计、待审批与成员解析不出时绑定载荷不回落 `members`、快照过期且 Plane 不可达时派发前复核拒绝、审批人解析不出成员时拒绝批准且不写空快照。负向有效性：临时退回「只认 superadmin」「未关联不再显式失败」「待审批回落 members」「去掉派发前过期复核」「批准时不检查 pending」五种改法后，对应用例分别在断言处失败，恢复后 10 passed。
- `docker exec develop-api-1 sh -c 'cd /app && uv run --no-sync --group test pytest test/integration/services/test_bot_ledger.py -q'`：97 passed。
- `docker exec develop-api-1 sh -c 'cd /app && uv run --no-sync --group test pytest test/unit -m "not slow" -q'`：全量 unit 通过。
- `docker exec develop-api-1 sh -c 'cd /app && uv run --no-sync --group test pytest test/integration/services/test_schema_migration_version.py -q'`：22 passed。v25 迁移前先删除范围列与审批表，证明它们由迁移补齐，并断言部分唯一索引存在。
- 真实页面验证：本机 dev web（5173）+ dev API（5050）+ 本机 Plane（3300）跑通创建与保存。创建「课题巡检」团队实例选中「磷酸」小组落库生效；设置页再勾选「金属化」保存成功，`GET /api/bots/{id}/governance` 显示 2 个小组；「刷新范围」返回成功。截图见 `docs/vibe/scope-create-dialog.png` 与 `docs/vibe/scope-settings-access.png`（本地，不入库）。
- `docker compose exec web pnpm run lint:check` 与 `pnpm run build` 通过；`pnpm run test:unit` 有一例既有失败（`test/unit/model_context_catalog_sync.test.js` 在容器内解析不到仓库根路径，与本次改动无关）。
- 审批面板单测：`docker compose exec web node --test test/unit/botScopeApprovals.test.js`：9 passed。真实页面（5173）：superadmin 入口与空态可见、非审批人 403 且入口隐藏、error 态可重试、行渲染与裁决失败提示均符合预期；截图 `.playwright-cli/scope-approvals-*.png`（本地，不入库）。
- 93 只读核对与账号关联修复：`docs/vibe/bot-scope-mapping-93.md`（本地清单，不入库）；主 PI 绑定后 `repair_synlora_account_links` 两次运行 `submitted=85, conflicts=0, failed=0`，链接 58→86。
- 未验证：92 与 93 的迁移与部署未执行；审批面板的真实成功裁决路径与 loading 态未在真实页面验证（开发库没有待裁决申请，构造真实申请会改共享开发库数据），深色与手机宽度截图未做。
