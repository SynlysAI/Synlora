# Plane 科研空间常驻入口（/workspace 与所有对话）

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/plane_research_space_service.py

## 问题

既有「科研空间」树是线程级入口：后端从会话 metadata 读取 `plane_mcp` 与 60/90 分钟短期 MCP
凭证，因此只有 Plane 创建并绑定 MCP 的会话才能看树。普通对话和 `/workspace` 没有可用凭证，
用户无法把科研空间当作常驻入口查看或引用；`/workspace` 本身只是个人文件管理器。

## 决策

### 实现方案

- Plane 新增只读服务端点
  `GET /api/research/workspaces/<uuid:workspace_id>/synlora/workspace-tree/`，用
  `Authorization: Bearer <SYNLORA_SERVICE_TOKEN>` 与 `X-Plane-User-ID` 鉴权；Plane
  每次请求重新执行 `workspace_access_denial`（成员、席位角色、科研组织关系）并按目标用户
  计算可见树，响应仍是 `research-workspace-tree.v1`。共享 token 只存在于两个服务端。
- Synlora 新增 `plane_research_space_service`：从 `PlaneAccountLink` 解析当前用户的
  `plane_user_id` / `workspace_id`，调用 Plane 服务端点；结果按用户、工作区、scope、
  `tree_version`、depth 缓存在 Redis（TTL 300 秒），`409` 时按最新版本重取并标记 `stale`。
  新端点 `GET /api/v1/plane/research-space` 不依赖 `thread_id`。
- `/api/system/config` 暴露只读 `plane_workspace_tree_enabled`，前端据此决定是否显示入口。
- 前端 `/workspace` 默认进入「科研空间」：复用 `PlaneTreeComponent` 展示范围、版本、同步
  时间与过期提示；选中节点在右侧显示详情，数据资产可「复制引用」或「去对话引用」（跳
  `/agent?prefill=...` 并预填 mention）。原个人文件管理保留为「个人文件」子入口。
- 对话右侧栏的树 scope 改为「对话目录 / 科研空间」，移除「个人空间」文件树；科研空间对
  所有对话常驻，未绑定 Plane 的用户看到空态引导。

## 替代方案

- Synlora 登录时为每个用户签发并加密保存 Plane API Token：需要新增密钥存储、迁移和老用户
  重新登录补绑，且长期凭证泄露面更大；未采用。
- 只保留线程级入口：无法满足 `/workspace` 与普通对话常驻；未采用。
- 支持多工作区切换：当前账户绑定只有一个工作区，v1 取最近一条绑定；需要时再加切换器。

## 后果

- 共享 service token 同时用于 Plane↔Synlora 双向调用，任一服务泄露会影响双向；token 必须
  只放在服务端环境变量、常量时间比较、不写日志。
- 未绑定 Plane 的用户无法使用科研空间；页面显示引导而不是自动建绑。
- 线程级 `/api/v1/plane/workspace-tree` 端点保留，兼容既有 Plane 会话与测试。
- 旧 ADR
  [`2026-12-12-plane-data-heat-tree-mirror.md`](./2026-12-12-plane-data-heat-tree-mirror.md)
  中「独立科研空间页面超出本阶段范围」的结论由本记录取代。

## 验证

- Plane：`pytest plane/tests/unit/research/test_synlora_workspace_tree.py` 4 passed；
  `ruff check` 通过；既有 workspace-tree 测试 3 passed。
- Synlora 后端：`pytest test/unit/services/test_plane_research_space_service.py` 5 passed；
  `pytest test/integration/api/test_plane_research_space_api.py` 2 passed；`ruff check` 通过。
- 前端：`pnpm run test:unit` 418 passed；`pnpm run lint:check` 通过；`pnpm run build` 通过。
- 真实环境联调：待部署 Plane 11.72.0 与 Synlora 0.14.0 后，在 cpu72 验证绑定用户 200、
  未绑定 404、开关关闭 404，以及 `/workspace` 与对话侧栏的树、详情、复制和预填链路。
