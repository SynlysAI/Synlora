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
- 主对话派发后只显示一行「已交给 X」，`bot_await` 与 `bot_status` 没有专用渲染器，Bot 需要你时主对话里看不到决策卡；处理完成前也不阻止下一条消息，用户可以越过待处理决定继续发送，违反 `docs/product/bots-ux.md` §5.7。
- 主对话 `@` 派发只插入纯文本 `@名称`，与后端提示词列出的 `instance_id: 名称（slug，visibility）` 不同源；重名实例时模型可能传错或传不出 `instance_id`，`parseMentionText` 也识别不到 Bot 提及，消息里无法按结构化 chip 渲染与整段删除。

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
- **轮次内决策卡**（`web/src/components/ToolCallingResult/tools/BotItemTool.vue`）：为 `bot_await` 与 `bot_status` 注册专用渲染器，解析工具结果里的事项快照；处于待你处理且当前用户可回答时渲染 `BotDecisionCard`，回答走 `botApi.answer` 并按返回事项收敛。用 `hasToolCallResult` 与 `getToolCallStatus` 区分「尚未返回」「结果无法解析」「调用失败」「成功但没有内容」；历史投影的调用一定带 `status`，没有结果时显式说明「本次调用没有返回结果」，只有真正在途的调用才显示读取中；只有状态的工具结果（`bot_status`）缺决策或实例标识时补一次 `getItem` 校准。工具卡与线程级面板共用同一份事项来源（`provide('botDecisionItems')`），写入统一走父组件提供的 `writeBotDecisionItem` 并带会话校验，任一处回答后另一处同步收敛；`watch` 键改为解析结果的稳定内容，避免流式重算重置状态。
- **线程级待处理决定**（`web/src/utils/botThreadDecisions.js` 与 `web/src/components/AgentChatComponent.vue`）：从本线程消息的 `bot_start`、`bot_await`、`bot_status` 结果收集事项标识，按需 `getItem` 刷新，只保留仍需当前用户处理的事项；主对话尾部渲染决策面板。刷新带请求版本、线程与写入纪元守卫，切换线程即清空，子组件与面板的写入都经会话校验，避免旧线程或并发写入互相覆盖；单个事项读取失败时保留上一轮已知事项，既无已知又读不到时记为「状态未确认」并继续阻塞，面板给出重试入口，404 视为不可见不阻塞。阻塞只作用于新消息发送：发送按钮在有输入时禁用，`handleSendOrStop` 与 `handleSendMessage` 拦截发送分支，停止运行仍可用。只有主对话可回答的种类（`question`、`approval`）且未过期的决定才阻塞，`proposal` 与已过期决定只展示不阻塞。
- **结构化派发 token**：`mention_token.js` 增加 `bot` 类型，`MessageInputComponent.vue` 的 Bot 提及项去掉 `rawInsert`，由 `mentionInsertText` 统一插入 `@bot:<instance_id>`；`mention_utils.buildMentionDisplayLabels` 增加 `bots` 分支，输入框与消息按展示名渲染，缺展示名（实例已暂停、归档或目录读取失败）时回退「常驻 Bot」而不外露内部标识；`mention_icon_utils` 给 `bot` 用 Bot 图标。后端 `bot_task.py` 把可用项改为 `- @bot:<instance_id>（名称，slug，visibility）`，说明用户消息里的 token 即派发目标，并把 `bot_start` 的 `instance_id` 参数说明改为「取可用项里 `@bot:` 之后的部分」；`instance_id` 白名单校验与错误码不变。历史消息里的纯文本 `@名称` 不做解析改动，提示词同时给出名称，模型仍可按名称匹配。
- **保持不变**：后端接口、跨端契约、错误码与 `web/src/apis/bot_api.js`、创建与设置页均不改，仅调整 `bot_task.py` 的提示词与参数说明文本；不新增端点与依赖；`web/src/utils/botPresentation.js` 由另一会话在途修改，本轮只读导入其既有导出。

## 替代方案

- **只在提交时让后端拒绝过期决策**：用户点下去才看到错误，而卡片上已有「决策已过期」文案，前端不拦会误导。
- **用固定间隔轮询刷新过期状态**：到期时刻不准，隐藏标签页还会被节流；按 `expires_at` 精确定时更简单。
- **换轮时按 `item_id + run_id` 重置**：续期决策（同一运行延长 `expires_at`）仍会残留上一轮答案，指纹覆盖更完整。
- **未知状态直接丢弃或原样展示枚举**：前者是当前缺陷，后者违反 `docs/develop-guides/design.md` §0「内部 ID、枚举只在复制、对接或排障时按需展示」。
- **把判定写进 `botPresentation.js`**：该文件正由另一会话修改，本轮不碰。
- **只在工具结果里渲染决策卡**：Bot 在本轮结束后再提问时主对话仍看不到，也拦不住下一条消息。
- **用 `listOverviewItems` 按线程过滤**：事项的 `run.thread_id` 是 Bot 独立运行线程，不是主对话线程，无法据此关联。
- **在后端新增按主对话线程取待处理决定的端点**：`bot_router.py` 由另一会话在途修改，且需要跨端契约。
- **只把前端消歧串改成与提示词一致**：仍不是结构化 token，无法整段删除与按 chip 渲染，模型仍要从自然语言猜 `instance_id`。
- **在后端解析消息里的 `@bot:` 并注入上下文**：要改主会话消息链路与契约，超出本轮范围。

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
- 主对话会对本线程派发过的每个事项发一次 `getItem`（上限 20 条、15 秒可见轮询），线程很长时只刷新最近 20 条。
- 事项与主对话的关联依赖工具结果里的 `item_id`；没有工具结果的历史事项不会出现在主对话，只在 Bot 页面可见。
- 阻塞发送期间输入框仍可编辑，发送被拒绝并提示先处理决定。
- 事项读取失败且没有已知状态时会继续阻塞发送，直到重试成功或确认不可见；面板会说明「状态未确认」并提供重试。
- 轮次内工具卡在缺决策或实例标识时会额外发一次 `getItem`；同一事项已由线程级面板取到时直接复用，不再重复请求。
- 用户消息里会出现 `@bot:<instance_id>` 原文（模型可见），界面按展示名渲染；复制消息会带上 token。
- 旧消息与手打的 `@名称` 仍可用，但不再有结构化 chip。
- 两侧 token 形式靠约定同源：提示词用不带引号的固定格式，前端只在值含空白、引号或反斜杠时加引号；`instance_id` 是 UUID，实际不会触发引号分支。
- 用原文生成会话标题时，模型若照抄 token，侧栏标题可能出现 `@bot:<instance_id>`；本轮未改标题生成。
- `botMentionName` 在同名同可见性时仍会把 `instance_id` 前 6 位拼进展示名，该字符串现在也会成为 chip 标签。

## 验证

- `web` 下定向单测：`botStartReceipt`、`botItemState`、`botDecisionCardGuard`、`toolRegistry` 共 17 项通过；`botRuns` 8 项通过。
- 全量前端单测 `pnpm run test:unit`（exit 0）：575 项通过；`pnpm run lint:check`（exit 0）与 `pnpm run build`（exit 0）通过。
- 仓库根 `python3 scripts/verify_engineering_contracts.py`（exit 0）与 `python3 -m unittest scripts.test_verify_engineering_contracts`（64 项通过）通过。
- 导航与归档入口定向单测（`botNavigation`、`marketNavigation`、`botWorkspaceManagement`、`botMentions`、`botOverview`）：27 项通过，其中包含用 `vue-router` 内存路由验证 `/bots/archived` 不被实例路由吞掉、旧路径重定向到新入口。
- 主对话决策定向单测（`botThreadDecisions`、`botItemTool`）：11 项通过，覆盖事项标识收集、待处理与阻塞判定、过期与不可回答种类不阻塞、轮次内决策卡回答与写回共享状态、无结果/无法解析/调用失败三态、只有状态时补读完整事项、线程级状态优先于工具快照，以及主对话接线（面板位置、阻塞发送与发送处理函数）的源码契约。
- 派发 token 定向单测（`botMentions`、`mention_utils`）：6 项通过，覆盖 Bot 提及项构造为结构化 token 的源码契约（`type`、`value` 且不含 `rawInsert`）、按结构化 mention 解析、按展示名渲染与缺展示名时的中性回退。
- 后端提示词单测 `backend/test/unit/agents/test_bot_task_prompt.py`（一次性 `develop-api:0.32.0.dev1` 容器，挂载本工作树 `backend/`）：与既有 `test_bot_task_decision_view.py` 合计 3 项通过。
- 负向核对：把提交守卫改回缓存时钟，`botDecisionCardGuard` 的到期用例在「真实时间已过期时不得再提交」上失败；把 `watch` 键改回 `item_id`，换轮用例在「上一轮答案不得沿用」上失败。
- 未验证：真实浏览器走查（浅/深色、屏幕阅读器播报、后台标签页节流、归档页与旧路径重定向、Bot chip 渲染与整段删除）留待合入 `develop` 后在现有栈执行；本轮按用户选择只做单测与构建，新增的归档夹具场景也未在浏览器中运行；未在多工作区账号与 92/93 环境验证。
