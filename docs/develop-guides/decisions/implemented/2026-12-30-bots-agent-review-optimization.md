# 常驻 Bot 与智能体审查后的界面与交互收敛

状态：implemented
类型：bug-fix
Owner：web/src/utils/botItemState.js
日期：2026-12-30

## 问题

- 主对话 `bot_start` 派发回执只按工具 `status` 判定成败。运行创建失败时后端返回 `status: "ok"` 加 `start_failed` 与稳定 `error_code`，界面仍显示「已交给 X，事项已创建」，用户以为任务已派出，违反根 `AGENTS.md`「任务与决策」第 10 条（创建失败按 `failed` 收敛并带 `start_failed` 与稳定 `error_code`）。
- 工具结果无法解析时回执永久停在「正在派发…」，没有失败出口。
- 决策卡的过期判定用 `Date.now()` 计算却没有响应式依赖，页面停留期间到期不会翻转；提交守卫若读缓存时钟，到期与定时器之间仍会放行，只能等后端返回 `bot_decision_expired`。
- 决策卡的本地草稿与跳过状态只按 `item_id` 重置。同一事项换一轮决策（同一问题再次提问、续期或新运行）时上一轮答案残留，`answersReady` 可能直接为真，造成静默的错误提交。
- 事项面板按固定五组状态过滤，后端新增状态时事项在界面上凭空消失；未知状态若原样展示还会外露内部枚举。
- 运行页签直接渲染原始事件类型（`run.started`、`item.needs_you`）、`error.code · error.message` 与 `run_id` 前 8 位，与事项页的中文时间线对同一事件流给出两种语言，违反 `docs/develop-guides/design.md` §0「内部 ID、枚举只在复制、对接或排障时按需展示」。
- Bot 展示名与可见性文案在多个组件和 `web/src/utils/botOverview.js` 里各写一份；列表页自写排序与侧栏不同，同一批实例在两处顺序不一致。
- 生产路由与 `web/src` 都没有引用 `web/src/views/BotTemplatesView.vue`（928 行），只有 2 个浏览器夹具与 1 个单元测试引用它；路由 `/bot-templates`（名 `BotTemplates`）实际渲染「已移除的 Bot」，名实不符并持续误导后续维护。

## 决策

### 实现方案

- **语义 Owner 分工**：事项分组与决策状态判定归 `web/src/utils/botItemState.js`；派发回执判定归 `web/src/utils/botStartReceipt.js`；工具结果取值口径归 `web/src/components/ToolCallingResult/toolRegistry.js`；展示名归 `web/src/utils/bot_mentions.js`，可见性与排序归 `web/src/utils/botPresentation.js`；归档入口归 `web/src/router/index.js` 与 `web/src/layouts/AppLayout.vue`。
- **回执判定**（`web/src/utils/botStartReceipt.js`）：把 `bot_start` 工具返回映射成事项形状（`item_status`、`start_failed`、`error_code`），复用 `botPresentation.botDispatchReceipt` 生成回执；用 `hasResult` 区分「尚未返回」与「结果无法解析」，后者收敛为显式失败；工具显式失败与缺事项同样收敛为失败。`BotStartTool.vue` 按判定渲染三态：失败用 `role="alert"`，回执与派发中放在常驻 `aria-live="polite"` 容器内，查看事项链接只在实例与事项标识都存在时出现。
- **决策状态**（`web/src/utils/botItemState.js`）：`isDecisionExpired`、`decisionExpiryDelay` 与 `decisionFingerprint` 拥有过期与轮次判定。`BotDecisionCard.vue` 用按 `expires_at` 精确安排的定时器驱动渲染用的 `now`，到期后自动翻转为「决策已过期」并隐藏表单；提交守卫用实时时钟判定，不依赖定时器是否已触发；`watch` 键改为决策指纹（事项、种类、运行、创建与过期时间、问题标识），换轮即清空草稿与跳过状态。
- **事项分组**（`web/src/utils/botItemState.js`）：`groupBotItems` 在固定分组之外把未知状态归入「其他」，排在「已关闭」之前；`botItemStatusDisplay` 对未知状态返回「待确认状态」，不外露内部枚举（`start_failed` 仍优先显示「运行未能启动」）。`BotItemsPanel.vue` 与 `BotOverview.vue` 改用这两个函数。
- **工具结果取值**（`web/src/components/ToolCallingResult/toolRegistry.js`）：导出 `hasToolCallResult`，与 `parseToolCallResult` 共用同一取值口径，避免「是否有内容」与「能否解析」漂移。
- **运行详情**（`web/src/utils/botRuns.js`）：`botRunItemView` 把 `bot-run.v1` 映射成时间线所需的最小事项视图（未知运行状态留空，不臆测成某个事项状态），`botRunErrorView` 给出「后端说明 + 稳定错误码」，`botRunFacts` 列出原始运行标识。`BotRunsPanel.vue` 始终渲染 `BotTimeline`：无事件时由它显示空态并保留「技术详情」，事件读取失败时显示错误提示；另加「运行标识」折叠块列出 `run_id`、`thread_id`、真实运行状态与事项 ID。
- **展示语义收敛**：展示名统一用 `botDisplayName`（`web/src/utils/bot_mentions.js`），可见性统一用 `botVisibilityLabel`、排序统一用 `sortBotInstances`（`web/src/utils/botPresentation.js`）。`BotListPanel`、`BotChatPanel`、`BotOverview`、`BotSidebarSection`、`BotSettingsView`、`BotsView`、`BotLifecyclePanel`、`BotAutomationsPanel`、`BotRunsPanel`、`WorkspaceBotManagementList` 与 `web/src/utils/botOverview.js` 删除本地实现，`bot_mentions.js` 的可见性文案改为导入。未收敛处只剩三处：`web/src/components/bots/BotSettingsPanel.vue` 由另一会话在途修改；`web/src/views/BotArchiveView.vue` 的 `nameOf` 回退链含 `manifest_snapshot.purpose`，语义不等价；`web/src/components/bots/BotLifecyclePanel.vue` 的移除确认文案是一次性文案，不进列表。
- **归档入口名实**：路由改为 `/bots/archived`（名 `BotArchived` 与 `BotArchivedComp`），旧路径 `/bot-templates` 重定向到新入口；导航分组只保留 `/agent-manage` 与 `/bots`；删除 `web/src/views/BotTemplatesView.vue`，同步单元测试与浏览器夹具（`bot-lifecycle` 夹具新增 `archive-page` 与 `archive-compat` 场景，渲染真实 `BotArchiveView` 并覆盖旧路径重定向）；`docs/product/bots-ux.md` 第 20 节记录归档入口与当前侧栏、设置模块事实。
- **保持不变**：后端、跨端契约、`web/src/apis/bot_api.js`、创建与设置页均不改，不新增端点与依赖；`web/src/utils/botPresentation.js` 由另一会话在途修改，本轮只读导入其既有导出。

## 替代方案

- **只在提交时让后端拒绝过期决策**：用户点下去才看到错误，而卡片上已有「决策已过期」文案，前端不拦会误导。
- **用固定间隔轮询刷新过期状态**：到期时刻不准，隐藏标签页还会被节流；按 `expires_at` 精确定时更简单。
- **换轮时按 `item_id + run_id` 重置**：续期决策（同一运行延长 `expires_at`）仍会残留上一轮答案，指纹覆盖更完整。
- **未知状态直接丢弃或原样展示枚举**：前者是当前缺陷，后者违反 `docs/develop-guides/design.md` §0「内部 ID、枚举只在复制、对接或排障时按需展示」。
- **把判定写进 `botPresentation.js`**：该文件正由另一会话修改，本轮不碰。

## 后果

- 到期定时器在组件卸载时清理；`expires_at` 不可解析时不安排定时器，提交守卫仍按实时时钟放行，与后端一致。
- 「其他」分组不折叠且排在「已关闭」之前；后端补状态语义时需要同步更新 `BOT_ITEM_GROUPS`，否则新状态会一直落在「其他」。
- 工具结果无法解析时不再等待，用户看到显式失败并需要到 Bot 页面确认。
- 决策指纹包含 `expires_at`，因此续期也会清空本地草稿，用户需要重新选择。
- 运行详情不再逐条展示无法映射成用户语言的事件；这类事件仍完整保留在「技术详情」的脱敏事件列表里。
- 失败主文案来自后端 `error.message`，可能是原始异常串；本轮没有做错误码到中文的映射，若要隐藏原文需先把原始 message 留在技术详情。
- 回退到 `runEvents` 时，事件类型（`messages`、`end`、`interrupt` 等）大多无法映射成用户语言，时间线会显示「暂无可读进展。」；原始事件仍在「技术详情」。
- 「技术详情」里的 `status` 是映射后的事项状态，真实运行状态以「运行标识」为准。
- 列表页排序与侧栏一致：待你处理按「有无」而不是「数量」优先，再按最近活动与名称；不再回退 `updated_at`。
- `/bots/archived` 依赖路由对静态段的优先匹配，已用单测固定；`/bots/:instance_id` 不受影响。
- 浏览器夹具的 `templates` 场景随视图删除，改为 `archive-page` 与 `archive-compat` 两个归档场景。
- 「待你处理数量」的判定仍分散在各组件，语义 Owner 应在 `web/src/utils/botPresentation.js`，本轮未收敛（该文件由另一会话在途修改）。
- 工具档位标签仍分散在四处并缺 `administrative.read`，本轮未收敛：`web/src/utils/botPresentation.js` 由另一会话在途修改，本轮只读使用其既有导出。

## 验证

- `web` 下定向单测：`botStartReceipt`、`botItemState`、`botDecisionCardGuard`、`toolRegistry` 共 17 项通过；`botRuns` 8 项通过。
- 全量前端单测 `pnpm run test:unit`（exit 0）：562 项通过；`pnpm run lint:check`（exit 0）与 `pnpm run build`（exit 0）通过。
- 仓库根 `python3 scripts/verify_engineering_contracts.py`（exit 0）与 `python3 -m unittest scripts.test_verify_engineering_contracts`（64 项通过）通过。
- 导航与归档入口定向单测（`botNavigation`、`marketNavigation`、`botWorkspaceManagement`、`botMentions`、`botOverview`）：27 项通过，其中包含用 `vue-router` 内存路由验证 `/bots/archived` 不被实例路由吞掉、旧路径重定向到新入口。
- 负向核对：把提交守卫改回缓存时钟，`botDecisionCardGuard` 的到期用例在「真实时间已过期时不得再提交」上失败；把 `watch` 键改回 `item_id`，换轮用例在「上一轮答案不得沿用」上失败。
- 未验证：真实浏览器走查（浅/深色、屏幕阅读器播报、后台标签页节流、归档页与旧路径重定向）留待合入 `develop` 后在现有栈执行，新增的归档夹具场景本轮未在浏览器中运行；未在多工作区账号与 92/93 环境验证。
