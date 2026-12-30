# 常驻 Bot 创建后侧栏列表自动刷新

状态：implemented
类型：bug-fix
Owner：web/src/stores/bots.js
日期：2026-12-30

## 问题

创建或启用常驻 Bot 后会跳到 `/bots/{id}`，但侧栏「常驻 Bot」列表不出现新条目，必须整页刷新才可见。侧栏 `web/src/components/BotSidebarSection.vue` 只读 `botsStore.instances`，挂载时调用 `loadInstances()`，在 `hasLoaded` 为真时直接跳过；市场「启用 Bot」与两处「草稿已应用」入口在创建成功后直接 `router.push`，没有任何刷新；`/bots/:id` 只轮询单个实例，不更新列表。同时 `web/src/stores/bots.js` 在 `isLoading` 为真时无条件早退，会静默丢弃随后的 `{ force: true }` 刷新请求，使入口即使显式强制刷新也可能失效。

## 决策

### 实现方案

1. **store 语义**（`web/src/stores/bots.js`）：只有非强制调用在 `isLoading` 或 `hasLoaded` 时早退，`{ force: true }` 必须发出新请求。并发仍由既有 `requestVersion` 仲裁：最新请求决定 `instances`、`error` 与 `isLoading`，被取代的旧响应丢弃，旧请求的失败仍抛给其调用方；非强制去重语义不变。
2. **创建入口**（各自 owning 组件）：市场「启用 Bot」在 `useListing` 返回 `asset_type === 'bot'` 时，先 `await botsStore.loadInstances({ force: true }).catch(() => undefined)` 再跳转；`web/src/components/ToolCallingResult/tools/BotDraftTool.vue` 与 `web/src/components/bots/BotCreateDialog.vue` 命中 `applied_instance_id` 时同样先刷新再跳转。刷新失败只保留旧列表与错误态，不阻塞进入 Bot 详情。
3. **保持不变**：侧栏仍只读 store，不恢复创建或刷新按钮；`BotListPanel.handleCreated`、`BotArchiveView.restore`、`BotOverview` 轮询与手动刷新沿用既有强制刷新；智能体副本不刷新常驻 Bot 列表；后端、API、权限与数据模型不动。

## 替代方案

- 让侧栏监听路由变化自行重新加载：侧栏会与 `/bots/:id` 的单实例轮询重复请求，且仍需入口配合才能覆盖草稿已应用场景，不采用。
- 让强制刷新排队等待在途请求：强制刷新必须读到创建后的最新列表，排队仍可能命中旧响应窗口，并改变既有并发仲裁，不采用。
- 由后端在创建响应里回传最新实例列表：改动 API 契约并让前端双写缓存，超出本次修复范围，不采用。

## 后果

- 创建或启用常驻 Bot 后侧栏立即出现新条目，无需整页刷新。
- 强制刷新与在途加载并发时会多发一次 `/api/bots` 请求；最新请求决定最终列表，旧响应被丢弃。
- 强制刷新失败时侧栏保留旧列表（列表为空时显示重试入口），用户仍能进入新实例详情。
- 入口先刷新再跳转：刷新请求挂起（而非失败）期间，市场按钮保持加载态，不会进入 Bot 详情。
- 跨标签页或他人创建的实例仍不同步；市场「复制并编辑」智能体后刷新 agentStore 仍是相邻缺口。

## 验证

- `web/test/unit/botsStoreRefresh.test.js`：在途加载时 `{ force: true }` 发出第二次请求并以最新响应为准、旧响应晚到不覆盖结果、非强制并发仍只发一次、强制刷新失败保留旧列表。负向案例：恢复 `isLoading` 无条件早退后，第一条在「强制刷新被丢弃」上失败。
- `web/test/unit/marketBotUseRefresh.test.js`：真实挂载 `MarketDetailView.vue`、`BotDraftTool.vue` 与 `BotCreateDialog.vue`，断言刷新先于跳转、store 含新实例、路由为 `/bots/{id}`；智能体副本不刷新；刷新失败仍跳转并保留旧列表。负向案例：移除三处刷新调用后，市场与两处草稿入口分别在「必须强制刷新侧栏列表」上失败。
- 真实页面：本机开发环境（web 5173 / api 5050）用验收账号跑通四类场景——市场启用「个人周报」后侧栏立即出现新条目且未整页刷新；模板新建 Bot 后侧栏出现新条目；把 `/api/bots` 拦成 500 时仍进入 Bot 详情，侧栏保留旧列表（列表为空时显示「Bot 不可用 · 重试」）；`/bots` 总览 15 秒轮询与「已移除的 Bot」恢复正常。截图保留在本地，未入库。
- 门禁：`docker compose exec web pnpm run lint:check`、`pnpm run test:unit`、`pnpm run build`，根目录 `python3 scripts/verify_engineering_contracts.py`、`python3 -m unittest scripts.test_verify_engineering_contracts` 与 `git diff --check`。
- 未验证：`BotDraftTool.vue` 与 `BotCreateDialog.vue` 的 `applied_instance_id` 分支未在真实页面构造前置数据，只由入口级单测覆盖；92 测试机与 93 生产不做变更与验证；后端无改动，未跑后端 unit 与 integration。
