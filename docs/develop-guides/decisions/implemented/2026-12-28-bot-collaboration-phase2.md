# 常驻 Bot 同事式协作 Phase 2

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_service.py
日期：2026-12-28

> 界面字体部分已由 [统一应用界面字体](2026-12-29-unified-interface-font.md) 取代；本记录的其余决定继续有效。

## 问题

Phase 1 已补齐单 Bot 的职责、工作约定、首任务与可读时间线，但用户仍要逐个进入实例才能看到待处理事项；缺少跨 Bot 总览、服务端聚合分页、深链聚焦与返回恢复。若前端逐 Bot 请求事项，会把权限、排序和分页分散到客户端，也无法在聚合失败时保持队伍可见。

## 决策

### 实现方案

1. **只读聚合接口。** 新增 `GET /api/bots/overview/items` 与 `GET /api/v1/bots/overview/items`，只接受 `status=NEEDS_YOU|IN_PROGRESS`、`limit`（默认 20、最大 100）与不透明 `cursor`；响应为 `{ items: bot-item.v1[], next_cursor }`，按 `updated_at DESC, item_id DESC` 稳定分页。聚合范围仅限当前用户可问的 `ACTIVE` 实例；工作区实例在服务层按工作区分批调用 Plane `authorize-ask`，沿用委托用户、工作区绑定与 `ask_scope`。Plane 不可达返回 `plane_unavailable`（503），不返回假空列表；非法游标或状态返回 `bot_invalid_request`（422）。
2. **静态路由优先。** `overview/items` 注册在 `/{instance_id}` 与 `/{instance_id}/items` 之前，避免路由吞并；v1 端点支持可选 `plane_workspace_id`，委托令牌中的工作区声明与请求不一致时返回 403。
3. **Synlora 原生总览。** `/bots` 未选择实例时展示 Bot 总览：编辑字体页头、需要你处理/正在负责页签与计数、跨 Bot 事项分页列表、队伍职责/状态/计数/最近活动/能力；`1024px` 单列事项加两列队伍，窄屏单列。无 Bot 提供模板库与一句话创建，无事项按页签给出查看队伍或首任务入口。15 秒静默刷新实例与已加载分页，失败保留内容并给重试；被权限过滤的空页自动向前补足。
4. **深链与返回恢复。** 事项行进入 `/bots/{instance_id}?panel=items&item={item_id}`；事项面板缺失首屏数据时调用单事项接口补齐、展开并滚动聚焦；点击总览事项前记录页签、滚动位置与触发项，返回后恢复。错误集中在事项分区，队伍面板保持可用。
5. **Plane 侧衔接。** Plane BFF 新增 `/api/research/workspaces/{slug}/agent/bots/overview/items/`，只转发当前工作区 `ACTIVE` 绑定实例并对已有通知收件人快照的 `NEEDS_YOU` 事项校验收件人；Dock 缩略图条提供「Bot 总览」「待处理 N」，总览保持挂载以恢复滚动与焦点，并支持 `?bot=overview&tab=needs|active` 深链。具体实现记录见 Plane 仓库 `docs/product/bots-parall-ux.md`。

### 边界

- 不聚合记忆正文、已关闭历史、建议、计划或已删除数据；不改变授权、审批与周报提交边界。
- 不新增数据库迁移；复用现有 `bot_items` 索引（`instance_id, status, updated_at`）和既有 `bot-item.v1` 序列化。
- 总览只读，不提供回答、关闭或派发操作；用户点击事项后进入所属 Bot 处理。

## 替代方案

- 前端逐 Bot 请求 `/items` 后合并：请求数与权限点随实例增长，分页无法稳定，不采用。
- 把聚合放到 Plane 镜像表：镜像只保存摘要、缺完整决策与排序字段，会让两端事实分叉，不采用。
- 把总览做成新的工作中心或独立市场：与现有工作中心和 Bot 管理入口重复，不采用。
- 聚合失败时显示空态：会把服务故障误报为「没有事项」，不采用。

## 后果

- 新增两个只读端点和一个 BFF 端点；列表查询使用了 `(instance_id, status, updated_at)` 索引，工作区实例会按工作区缓存授权的短延迟生效。
- 工作区实例需要调用 Plane `authorize-ask`；Plane 不可达时总览事项显式失败，用户仍可查看已加载的队伍并重试。
- 总览页与事项深链增加少量客户端状态（`sessionStorage` 返回记忆、组件挂载隐藏保留、请求版本守卫），不改变 PostgreSQL 事实。
- Plane BFF 的决策收件人校验在镜像尚未产生 `recipient_ids` 时回落到 `ask_scope`，随着事件消费逐步收敛。

## 验证

- 真实 PostgreSQL + HTTP：`backend/test/integration/api/test_bot_overview_api.py` 2 项通过（跨实例聚合/排序/游标、状态过滤、暂停与他人实例隔离、工作区 `ask_scope`、委托工作区不匹配、Plane 不可达 503）；连同 `test_bot_chat_api.py`、Bot 路由与纯服务用例共 47 项通过。`ruff check` 与 `ruff format --check` 通过。
- 前端单元：`pnpm run test:unit` 504 项中 503 项通过；唯一失败为范围外的 `test/unit/model_context_catalog_sync.test.js`（容器内相对路径 `/backend/package/...` 不存在）。新增 `botOverview`、`botPresentation`、`botItemsDeepLink` 定向 13 项通过；`pnpm run lint:check` 与 `pnpm run build` 通过。
- 浏览器夹具：`web/test/browser/bot-overview.fixture.*` 以真实 `BotsView`/`BotOverview` + 模拟 `botApi` 执行 Playwright 51 项断言，覆盖 375/1024/1440、深色、页签深链、分页、返回滚动/焦点恢复、15 秒静默刷新、局部降级、无 Bot 与空事项；控制台错误 0。
- 未验证：真实后端整页权限联动、92/93 部署后表现、Firefox/Safari、真实触屏与读屏设备。
