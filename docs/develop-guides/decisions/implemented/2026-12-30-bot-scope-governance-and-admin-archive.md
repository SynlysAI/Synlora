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
- **Plane 只读端点**：`GET /api/research/workspaces/<uuid>/synlora/bot-scopes/` 每次重算 membership，返回调用者组织身份、可管理小组及成员、主 PI 与管理员判定。契约升到 `research-bot-scopes.v2`：新增顶层 `is_research_member`，错误体统一为 `error_code` + `details`。Synlora 侧由 `plane_bot_client.fetch_bot_scopes` 读取：小组不存在、参数非法或超出一次查询上限映射成 `bot_scope_invalid`，权限类拒绝映射成 `bot_forbidden`，不把权限失败推断成「小组无管理权」；版本不符或缺少 `authority`／`is_research_member` 时按 `plane_unavailable` 显式失败，不把不完整响应当成「非行政人员」。
- **判定与快照**：创建、变更与审批时实时解析 Plane 成员写入快照；读取与派发使用本地快照。快照超过 7 天视为过期，派发前按 owner 身份实时复核，复核失败以 `bot_scope_unverified` 拒绝派发，不静默放行。已批准的「全员可见」范围由 owner 自行复核与刷新：刷新只重算该 Plane 工作区已关联的 Synlora 账号，不再要求平台权限；小组范围仍需调用者能管理该小组或具备平台权限，否则由具备平台权限的账号经「实例治理」刷新。小组范围的成员反查按工作区过滤，同一 Plane 账号关联多个 Synlora 账号时显式失败；全员范围直接取该工作区已关联的全部 Synlora 账号。
- **创建与变更**：团队实例必须提供 `scope`（科研小组列表或全员，二者互斥），旧的部门与成员名单载荷以 `bot_scope_invalid` 拒绝；可见范围只能引用 `unit_type=TEAM` 的小组，非科研节点在申请阶段就拒绝，不落成待审批申请。普通成员只能直接生效 Plane 判定为可管理的小组（即担任 `OWNER`、`PI` 或 `UNIT_ADMIN` 的小组，Synlora 侧不重复校验 `org_role`，以 Plane 的 `manageable_units` 为准），只能申请自己所在或可管理的小组；超出部分与全员可见先以 team 落库并标记 `scope_pending`，可见性收敛为 owner，同时写一条待裁决申请。变更时携带空 `team` 名单按「不改范围」处理，兼容仍在提交旧字段的调用方。同一待审批范围再次创建命中既有实例时，若该实例已没有目标范围一致的待裁决申请（此前被驳回或取代），补建一条新申请。
- **作用域键**：待审批实例使用独立的 `scope_key`，不占用生效键，因此不会阻塞该范围上可以直接生效的创建；批准时改回生效键并检查冲突，冲突则显式拒绝。冲突检查包含已归档实例：`uq_bot_instances_scope` 是 `(bot_slug, scope_key, plane_workspace_key)` 的完整唯一约束，归档行仍占用作用域键，排除归档行会把唯一约束冲突变成 500；错误里回显 `conflict_archived` 并给出「先让 owner 重新启用原实例或改用其它范围」的下一步。同一实例只保留一份待裁决申请，由部分唯一索引保证，范围变更时旧申请置为 `SUPERSEDED`。
- **审批**：`POST /api/bots/{id}/scope-approval/decide` 按 `approval_id` 裁决，裁决人必须是主 PI、Plane 研究管理员或 Synlora superadmin，权限判定先于申请查询；批准时重新解析成员快照并写审计，解析结果仍是待审批时拒绝批准。`GET /api/bots/scope-approvals` 不带 `workspace_id` 时按账号已关联的 Plane 工作区逐个判定平台权限，只返回有权限工作区的申请；没有关联工作区显式失败，任何工作区都没有平台权限按越权拒绝。
- **代归档**：`POST /api/bots/{id}/admin-archive` 只接受个人与团队实例，必填原因（上限 500 字）并回显 `owner_uid`，归档与审计在同一事务提交，并把该实例的待裁决申请置为已取代；响应只回传治理事实，不返回实例内容。已归档实例上的新请求显式失败，同键重放保持幂等，同键换原因显式冲突；不提供代为重新启用，只有启用者本人可以重新启用原实例。`GET /api/bots/{id}/governance` 只在代归档审计不早于当前 `archived_at` 时回显归档人与原因，owner 重新启用后又自行移除不会显示更早的代归档记录。已归档实例不能再刷新范围。
- **候选与刷新**：`GET /api/bots/scope-options` 返回可管理小组、全员资格与 `is_administrative`（只含成员数，不含成员名单；只所属、读不到成员名单的小组 `member_count` 为 `null`）；`POST /api/bots/{id}/scope/refresh` 显式刷新快照。
- **行政人员判定**：行政人员定义为「不在任何科研组织的人」，判定事实由 Plane 的 `is_research_member` 给出，只看真实 `OrgUnitMember` 关系，不看管理员标签（没有组织关系的主 PI 同样是行政人员，但平台权限独立判定）。非管理员的行政人员请求小组范围以 `bot_scope_invalid` 拒绝并回显 `administrative`，只能申请全员可见并走审批；主 PI 与管理员按平台权限不受限制，可直接生效任意小组范围。为此 `bot-scopes` 端点的准入从「必须有科研组织关系」放宽为「工作区成员即可读」，非管理员的行政人员只能读到自己的空组织身份，`memberships` 与 `manageable_units` 为空，带 `org_unit_ids` 请求仍然 403，不泄漏任何组织数据。
- **前端**：创建对话框、设置面板与草稿卡改为从 `/api/bots/scope-options` 选小组并提交 `scope`，并显示行政人员提示；候选项读取失败保留错误与重试，不显示成空态。Bot 列表页新增「范围审批」与「实例治理」入口，两者共用同一次权限判定：审批面板按服务端列表批准、驳回并可填备注；治理面板按显式实例 ID 读取治理事实（不含实例内容与记忆），提供「刷新范围」与「代为归档」，审批列表每一行可直接跳转。平台管理员不能从列表或设置页打开他人的个人、团队实例，治理面板是平台管理员代归档与代为刷新他人实例的唯一入口；治理变更后同时刷新实例列表与待审批条数。

## 替代方案

- **用物理删除治理越权实例**：事项、运行、记忆与审计都依赖实例，删除不可恢复；只作为一次性运维动作，并要求备份与 92 演练。
- **读取时实时判定可见性**：把列表与派发挂到 Plane HTTP，Plane 抖动会放大为全站 Bot 不可用。
- **复用 Plane 周报审批流**：`ResourceType` 只有 `PERIODIC_REPORT`，扩展需要跨仓库迁移与新资源类型。
- **给平台管理员全量管理权**：越过个人实例只对 owner 可见的边界；改为显式实例 ID、必填原因与强制审计的代归档。
- **继续用 Synlora 部门表达小组**：只有两个扁平部门，粒度等同全员或半数。
- **让行政人员继续读不到范围端点**：他们无法提交全员可见申请，只能由主 PI 或管理员代为创建；代建缺少申请人、理由与审计主体，且把「谁能申请」变成口头约定。改为放宽端点准入并显式回显 `is_research_member`，把判定与后果都落在代码里。
- **批准时排除已归档实例**：唯一约束是完整约束，排除后批准会撞 `(bot_slug, scope_key, plane_workspace_key)` 唯一冲突并变成 500；保留冲突检查并给出可操作的下一步。

## 后果

- 团队实例必须绑定 Plane 工作区，没有绑定的账号只能创建个人实例；创建页需要显式提示。
- 账号关联覆盖率为 27.3%，小组 Bot 的实际可见人数少于 Plane 小组人数；未关联用户无法判定组织身份，快照按已关联账号解析。
- 行政人员判定已作为硬规则生效：组织数据缺失（没有 `OrgUnitMember`）的账号一律按行政人员处理，非管理员的行政人员不能启用任何小组范围，只能申请全员可见；主 PI 与管理员按平台权限不受该限制。已关联用户中有 5 人属于该类，需要主 PI 复核组织关系，否则他们会失去小组范围的创建能力。
- `bot-scopes` 端点准入放宽后，非科研工作区成员可以读到自己的组织身份（判定字段与空的小组列表），带小组参数的请求仍按管理权拒绝。
- 快照过期与组织变动会不一致，依赖显式刷新与派发前复核；长期不刷新会在派发时拒绝并要求刷新。
- 存量部门与成员名单实例仍按旧语义可见，但不能再创建或扩大；治理它们只能靠代归档。
- 审批通过的小组范围，若 owner 不是该小组的管理者，就无法自行读出成员名单：系统不会为此放宽 Plane 的成员名单读取，过期后由具备平台权限的账号在「实例治理」里刷新；超期未刷新时派发按 `bot_scope_unverified` 拒绝。
- `POST /api/bots/{id}/scope/refresh` 对已批准的「全员可见」不要求平台权限；小组范围仍需调用者能管理该小组或具备平台权限。
- 快照过期复核在派发路径上发起 Plane HTTP 并写实例，Plane 抖动会拒绝派发而不是降级放行。
- 同一实例的待审批申请按请求者之外的人也能提交，但只保留最新一份；被取代的申请不会再生效。
- 审批列表在不传工作区时按账号关联的工作区逐个请求 Plane 组织身份，多工作区账号的列表读取会放大为多次上游调用。
- 团队实例的绑定名单解析不出 Plane 身份时以 `bot_scope_unverified` 拒绝绑定并进重试，实例在成员关联修复或显式刷新前不会接入 Plane；不回落成工作区全员。
- 通知与待办侧的越权可见已在 Plane 侧修复，见 `implemented/2026-12-30-bot-notification-recipient-consent.md`；两处都未部署到 92 与 93。

## 版本策略

- 0.x 阶段按次版本承载不兼容变更，本次不升 1.0.0。范围载荷与 `research-bot-scopes` 契约的破坏性变化只影响仍提交旧载荷或读取 v1 响应的调用方，前端与 Plane 侧随同一版本同步改造。

## 已评估不修

- `POST /api/bots/{id}/scope-approval/decide` 先按 `instance_id` 查实例再判权限，非特权用户可以用 404 与 403 的差异探测实例是否存在。实例标识是 UUID、不可枚举，且列表接口本就按可见性返回，判定为低风险，不改。
- `operation_logs.details` 是文本列且混有非 JSON 行，原查询 `cast(details AS JSONB)` 依赖 planner 先按 `operation` 过滤；已改为 `operation` + 字面量 `LIKE` 收窄后在 Python 里解析并校验实例标识，不新增列或迁移。

## 验证

- 后端单测：`docker compose exec -T api sh -c 'cd /app && uv run --no-sync --group test pytest test/unit/services/test_bot_scope_service.py -q -p no:cacheprovider --timeout=180 --timeout-method=thread'`：24 passed（退出码 0）。
- 治理 API 集成：`docker compose exec -T api sh -c 'cd /app && uv run --no-sync --group test pytest test/integration/api/test_bot_scope_governance_api.py -q -p no:cacheprovider --timeout=180 --timeout-method=thread'`：27 passed（退出码 0）。覆盖行政人员请求小组范围被拒且回显 `administrative`、行政人员全员可见落成待审批申请、候选回显 `is_administrative` 且只所属小组 `member_count` 为 `null`、仅所属的非科研节点不产生待审批申请、驳回后同范围重新创建产生新申请、同范围已有待裁决申请时重复创建保持幂等、已批准的全员可见范围由 owner 刷新与过期复核、同 `request_id` 命中已裁决范围申请时冲突、范围变更复用历史 `request_id` 冲突、归档实例仍以 409 拒绝批准、归档待审批实例会取代其申请、归档实例不能刷新、审计表混有非 JSON 行与紧凑分隔符行时仍能读到代归档原因、代归档原因超 500 字被拒绝、代归档同键换原因冲突、代归档响应只含治理事实、代归档提交后不再二次鉴权、owner 重新启用后自行移除不显示旧代归档。
- 账本与总览集成：`docker compose exec -T api sh -c 'cd /app && uv run --no-sync --group test pytest test/integration/services/test_bot_ledger.py test/integration/api/test_bot_overview_api.py -q -p no:cacheprovider --timeout=180 --timeout-method=thread'`：与治理 API 合计 137 passed（退出码 0）。
- 全量单测：`docker compose exec -T api sh -c 'cd /app && uv run --no-sync --group test pytest test/unit -m "not slow" -q -p no:cacheprovider --timeout=180 --timeout-method=thread'`：3320 passed, 59 skipped（退出码 0）。
- 前端：`docker compose exec -T web sh -c 'pnpm run lint:check && pnpm run build'` 退出码 0；`node --test` 四个相关文件 57 passed（`botSettingsScope` 18、`botGovernancePanel` 16、`botScopeApprovals` 17、`botAdministrativeScope` 6）；`pnpm run test:unit`：640 passed、1 failed，失败项是既有的 `test/unit/model_context_catalog_sync.test.js`，单独运行同样失败，与本次改动无关。
- 契约与格式：`python3 scripts/verify_engineering_contracts.py` 通过；`python3 -m unittest scripts.test_verify_engineering_contracts`：64 tests OK；`ruff check` 对本次改动的 8 个后端文件：All checks passed；`git diff --check` 退出码 0。
- 负向有效性：临时改坏 guard 后对应用例失败，恢复后全绿。已逐条验证：行政人员判定失效、非科研小组放行成待审批申请、命中既有实例不补建申请、待裁决申请幂等 guard 失效、批准冲突排除归档实例（撞完整唯一约束，SQLAlchemy DBAPI 错误）、审计查询回到 JSONB cast（撞非法 JSON）、范围响应不再校验 `is_research_member`、工作区级 404 误报成实例不存在、`member_count` 把缺失名单算成 0 人；前端治理面板的已归档/工作区可见性、原因必填、二次确认、成功后重读治理事实与行政人员提示同样经过改坏恢复验证。
- 未验证：Plane 侧 v2 端点的真实行为（另一仓库改动，未部署）；行政人员提示与「实例治理」面板的真实页面（需要已关联 Plane 的账号与真实待审批、待归档数据，现有证据来自真实组件代码与 mock API 的挂载测试）；92 与 93 的迁移与部署未执行。
- 范围治理首版落地时执行过、未随当前代码复跑的证据（v25 迁移用例、真实页面创建与保存、93 只读核对）不作为当前结论。
