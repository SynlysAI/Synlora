# 常驻 Bot 候选实例按范围快照读取，兼容面拒绝旧名单载荷

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/repositories/bot_repository.py
日期：2026-12-30

## 问题

- `BotRepository.list_candidate_instances` 的团队条件只覆盖 `team_user_uids` 与 `team_department_ids`。范围治理落地后团队实例的范围事实是 `team_member_uids` 快照，`bot_service.in_synlora_scope` 按快照判定，候选查询与它不一致，违反 `docs/mechanisms/resident-bots.md`「读取与派发只用本地快照」。账号映射仍有效时，实例经「已关联工作区」这条实时路径补进候选集，缺口被掩盖；映射失效后快照成员在列表里看不到实例，派发却仍被放行，读取与派发给出两套事实。
- 服务层 `bot_scope_service.parse_scope` 只在团队可见性下拒绝部门与成员名单载荷。`/api/v1/bots` 的创建与更新在非团队可见性下会静默丢弃旧名单并返回成功，调用方会误以为范围已经生效，没有稳定错误码可判断。Plane 侧 BFF 在客户端提供 `team` 时原样转发。

## 决策

### 实现方案

- **候选查询**（`backend/package/yuxi/repositories/bot_repository.py`）：团队条件追加 `team_member_uids @> [uid]`，与 `team_user_uids`、`team_department_ids` 取或。候选集只负责不漏，最终可见性仍由 `bot_service.in_synlora_scope` 与 `can_manage_instance` 判定。
- **兼容面边界**（`backend/server/routers/bot_compat_router.py`）：新增 `_reject_legacy_team_roster`，在 `POST /api/v1/bots` 与 `PATCH /api/v1/bots/{instance_id}` 上拒绝非空 `team` 名单，统一返回 `bot_scope_invalid`（422）。空名单仍按「不改范围」放行，保留既有兼容承诺；`team` 不是对象时与服务层一致按不携带范围处理。
- **语义 Owner 分工**：候选范围归 `list_candidate_instances`，最终可见性归 `in_synlora_scope`，兼容面载荷边界归 `bot_compat_router`。原生 `/api/bots` 面不改，仍由 `parse_scope` 在团队可见性下拒绝旧名单。

## 替代方案

- **只保留实时工作区路径**：读取随账号映射变化，快照成员会凭空失去实例，与「读取只用本地快照」冲突。
- **在 `_candidate_instances` 用 Python 过滤快照**：候选集退化成拉全表再过滤，团队实例增长后成本不可控。
- **在 `parse_scope` 里对非团队可见性也拒绝旧名单**：`test_parse_scope_normalizes_and_ignores_non_team_visibility` 锁定了 `parse_scope` 的非团队行为，直接改动会同时改变原生 `/api/bots` 契约，需要独立决策。
- **在兼容面保留静默丢弃**：调用方无法区分「范围已生效」与「载荷被忽略」。

## 后果

- 候选集比原先宽，最终可见性不变：快照外成员与待审批实例的非 owner 仍由 `in_synlora_scope` 拒绝；存量部门与成员名单实例的可见性不变。
- 仍带非空 `team` 名单的兼容调用方会从 200/201 变成 422 `bot_scope_invalid`。当前 Synlora 前端只发 `scope`，Plane 前端只有类型声明、没有实际赋值，Plane BFF 仅在客户端提供时转发。
- `team_member_uids` 与既有 `team_user_uids` 一样没有 GIN 索引，条件走顺序扫描；本次不引入索引迁移。
- owner 不在 `team_member_uids` 中的团队实例（待审批实例，以及平台权限持有者为他人小组创建的已生效实例）在账号映射失效后仍看不到自己的实例：候选查询只补了快照成员，没有补 owner，尚未收敛。
- 原生 `/api/bots` 面在非团队可见性下仍会静默丢弃旧名单。

## 验证

- 后端单测（一次性 `develop-api:0.32.0.dev1` 容器，挂载本工作树 `backend/` 与 `docker/`）：`test/unit -m "not slow"` 3303 项通过、59 项跳过；`test_builtin_skill_tool_dependencies_resolve` 在未改动的基线上同样失败（`ars-academic-paper` 依赖未注册工具 `web_search`），与本次改动无关。
- 定向单测 `test/unit/routers/test_bot_router_boundaries.py`：20 项通过，覆盖兼容面创建与更新拒绝非空旧名单且不会进入服务层、空名单仍放行。
- 真实 HTTP + 真实 PostgreSQL 集成 `test/integration/api/test_bot_candidate_scope_api.py`（独立临时 PostgreSQL 16，隔离 schema）：3 项通过，覆盖快照成员在账号映射失效后仍能列出实例、快照外成员看不到实例、兼容面创建与更新拒绝旧名单，以及空旧名单仍放行并保留已生效范围。
- 负向核对：撤掉 `team_member_uids` 条件后快照成员列表为空，断言失败；撤掉兼容面守卫后 `POST /api/v1/bots` 带非空 `team` 返回 201，断言失败。
- `ruff check` 与 `ruff format --check`（4 个改动文件）通过；仓库根 `python3 scripts/verify_engineering_contracts.py` 与 `python3 -m unittest scripts.test_verify_engineering_contracts` 通过。
- 未验证：92/93 环境、多工作区账号、真实 Plane BFF 联调；候选查询未在真实数据量下评估索引效果。
