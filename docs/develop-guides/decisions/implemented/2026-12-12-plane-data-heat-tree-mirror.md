# Plane 科研空间树镜像与引用 chip

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/plane_workspace_tree_service.py

## 问题

Plane 的科研数据热区提供可见研究树、数据资产和实验引用的只读 MCP 工具，但 Synlora
侧没有工作区树入口：用户在 Plane 发起的会话里看不到自己可见的课题树，Agent 的回答也不会
把读取到的数据资产展示为可核对的引用 chip。Plane 的写/审计路径尚未提供机器入口，因此
本阶段只交付只读树与展示层引用，不写 Plane 的引用、账本或数据产物。

## 决策

### 实现方案

前端 Owner 为 `web/src/components/AgentPanel.vue`、`PlaneTreeComponent.vue` 和
`web/src/utils/messageProcessor.js`；后端 Owner 为上述 service 与 router。

- `plane_workspace_tree_service` 按线程归属读取会话元数据中的 `plane_mcp`、`plane_meta` 和
  `research_context`，用该线程的短期 `pum_` 凭证调用 `plane_get_workspace_tree`。结果按用户、
  Plane issuer、工作区、scope、`tree_version` 和 depth 缓存在 Redis，TTL 300 秒；版本过期时按
  契约重取最新快照并标记 `stale`。
- `GET /api/v1/plane/workspace-tree` 要求当前用户是线程所有者；scope 默认按 Plane
  `plane_meta.actor` 的 PI/管理员/导师旗标推导，前端可切换 `mine`、`mentoring`、`group`，
  最终可见范围由 Plane 计算。
- AgentPanel 增加第三个树 scope「科研空间」，展示树、版本、同步时间和过期提示；选中资产
  节点后把资产标识以文本 mention 带入当前对话。
- `MessageProcessor` 从 `plane_read_instrument_data` 与 `plane_get_data_asset` 的工具结果
  提取数据引用，`RefsComponent` 渲染引用 chip；本阶段只展示，不调用 Plane 写接口。
- `plane_search_` 加入只读工具前缀，Agent 会话可以装配 `plane_search_data`；写工具仍受
  `PLANE_WRITE_TOOLS_ENABLED` 和审批中间件约束。
- 功能由 `PLANE_WORKSPACE_TREE_ENABLED` 控制，默认关闭；会话元数据记录创建时的开关值，
  后端端点仍做二次校验。

## 替代方案

- 直接让 Synlora 前端调用 Plane 的 `workspace-tree` REST 端点：该端点是会话鉴权，Synlora
  只有 60/90 分钟的线程级 MCP 凭证，没有独立的 Plane 用户会话。
- 先实现完整写路径：`plane_record_data_access`、`plane_record_data_citation`、
  `plane_create_data_product` 等工具尚未进入 Plane 统一 MCP 目录，提前实现只能得到无法联调
  的半成品。
- 独立「科研空间」页面：需要新的 Plane 机器凭证或服务端点，超出本阶段范围。
  已由 [`2026-12-12-plane-research-space-persistent.md`](./2026-12-12-plane-research-space-persistent.md) 取代：Plane 新增只读服务端点，Synlora 以共享 service token + 用户绑定提供常驻入口。

## 后果

- 线程 MCP 凭证有效期短，用户打开树前若长时间未发消息会收到过期提示；需要发送一条消息后
  重试。
- Plane 的 `plane_meta.actor` 角色字段在 11.65.0 才提供；旧版本回落 `mine`，导师/PI 需要
  手动切换 scope。
- 树按 Plane 返回的深度整树渲染，未做懒加载。
- 引用 chip 只覆盖 `plane_read_instrument_data` 与 `plane_get_data_asset`；其他工具结果不产生
  数据引用。

## 验证

- `pytest test/unit/services/test_plane_workspace_tree_service.py test/unit/services/test_plane_mcp_client.py`：
  32 passed；全量 `test/unit -m "not slow"`：2805 passed，1 个既有无关失败。
- `pytest test/integration/api/test_plane_workspace_tree_api.py`（真实 HTTP + PostgreSQL）：1 passed，
  覆盖未登录 401、线程所有者 200、非所有者 404、凭证缺失 409。
- `pnpm exec node --test test/unit/messageProcessorDataCitations.test.js test/unit/planeTree.test.js`：
  3 passed；`pnpm run test:unit`：405 passed。
- `pnpm run lint:check`、`pnpm run build`：通过。
- `python3 scripts/verify_engineering_contracts.py`、`python3 -m unittest scripts.test_verify_engineering_contracts`：
  通过。
- Not run：真实 Plane 联调与浏览器截图；Plane M5 尚未部署到当前环境。
- 既有无关失败：`test_builtin_skill_tool_dependencies_resolve` 报 `deep-research` 依赖未注册的
  `web_search`，与本次改动无关。
