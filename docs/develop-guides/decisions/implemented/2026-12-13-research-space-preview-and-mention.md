# 科研空间：文件预览、@ 引用与批量引用

状态：implemented
类型：feature
Owner：web/src/components/PlaneTreeComponent.vue

## 问题

Synlora 0.15.0 的科研空间树点击数据文件只显示元数据，没有预览；引用只能逐个插入，输入框没有
`@` 科研空间选择器，也不能一次把课题、阶段和多个文件引用全部带入对话。

## 决策

### 实现方案

**预览走 Plane 原件端点。** Plane 新增
`GET /api/research/workspaces/<workspace_id>/synlora/data-nodes/<node_id>/content/`，复用共享 service
token + `X-Plane-User-ID`，逐次重算工作区门禁、课题可见性、阶段 ACL 与实验记录 ACL。Synlora 后端
新增 `GET /api/v1/plane/data-nodes/<node_id>/preview`，调用该端点后复用 `render_file_preview`：
PDF/图片直接流式返回，文本/Markdown 返回 JSON，docx/pptx/xlsx 经 LibreOffice 转 PDF。单文件上限
20 MB，按扩展名白名单；HTML/SVG 不提供预览（旧版 Office、zip 清单与 TIFF 由
[2026-12-15 记录](2026-12-15-research-space-preview-format-coverage.md)补齐）。每次预览在 Plane 写数据访问台账与
`synlora.data.preview` 审计。

**两个树都可预览。** `/workspace` 的详情面板内嵌 `PlaneNodePreview`，对话右侧栏在文件行提供预览
图标并打开 `PlaneNodePreviewModal`。组件复用 `AgentFilePreview`，支持加载、错误、不支持与重试状态；
工具栏提供下载、放大和复制引用。预览候选为除 `EXTERNAL_ASSET` 外的所有数据节点，最终以接口结果为准。

**@ 引用。** `buildPlaneMentionItems` 把扁平树节点编成课题 → 阶段 → 数据文件的引用项；
`useAgentMentionConfig` 透传 `planeNodes` 与 `planeNodesStatus`；`MessageInputComponent` 的 `@`
弹窗新增「科研空间」分组，按名称/描述/节点 ID 搜索，选中后用 `mentionInsertText` 把引用原文插入
`@` 所在位置。`AgentChatComponent` 在两个开关开启时加载共享树，保证 `@` 弹窗在空会话也有数据。

**批量引用。** `PlaneTreeComponent` 增加「批量引用」模式：每行复选框、底部固定操作栏
「已选 N 项 / 引用选中项 / 取消」，发出 `quote-nodes`。`/workspace` 把多条引用写入共享 store 的
`pendingReferences` 后跳到对话；对话右侧栏直接追加到当前输入框。范围切换或刷新时清空并退出批量模式。

**多引用读取。** 保持文本 token 与现有 `plane_read_data_node` / `plane_list_chain_data` 工具；提示词
新增「一条消息有多个引用时逐个读取，每个 `[数据:]` 引用分别调用一次读取工具」，不预读注入上下文。

## 替代方案

- **只复用 data-nodes 文本接口做“文本预览”**：PDF/Office 无法可视化预览，且正文截断会误导用户；
  改为 Plane 提供原件字节，Synlora 复用既有预览管线。
- **发送前服务端预读所有引用注入上下文**：读取更确定，但占用上下文且要改运行准备流程；改为提示词
  要求逐个读取，保持现有工具边界。
- **用 URL query 传递批量引用**：引用原文含 UUID，多条会超出 URL 长度；改为共享 store 传递。
- **新增独立下载端点**：预览工具栏的下载可直接使用已获取的预览载荷，不扩大读取面。

## 后果

- 读取面从有界正文扩大到原始字节；靠逐次 ACL、20 MB 上限、扩展名白名单与台账控制风险。
- Office 转换依赖 LibreOffice；`.xlsx` 加入转换集合，旧版 Office 由
  [科研空间预览格式补齐](2026-12-15-research-space-preview-format-coverage.md)补齐。
- 不改消息请求模型、消息持久化结构或 Plane 会话 grant；无数据库迁移。
- 依赖 Plane 11.78.0 的内容端点；旧版 Plane 上预览返回明确的升级提示，`@` 引用仍可用。
- `plane_data_reference_enabled` 关闭时隐藏预览、引用和批量入口；树本身仍由 `plane_workspace_tree_enabled` 控制。

## 验证

- 后端：`pytest test/unit/services/test_plane_data_preview_service.py
  test/unit/services/test_plane_data_reference_service.py test/unit/utils/test_filepreview.py
  test/unit/routers/test_plane_workspace_preview_router.py` 通过；覆盖服务凭证、文本/二进制渲染、
  404/413/415/5xx 映射、20 MB 上限、开关/绑定、响应头与路由接线；Office 转换失败映射
  `422 plane_preview_unsupported`，其他渲染异常映射 `503 plane_preview_failed`。
- 后端全量 `pytest test/unit -m "not slow"`：2915 passed，1 个既有无关失败（内置 Skill 依赖
  `web_search` 未注册）；`test_read_workspace_file_content_attempts_xlsx_office_preview` 覆盖 xlsx
  进入 Office 转换后的错误语义。
- 前端：`pnpm run test:unit` 437 passed；`pnpm run lint:check`、`pnpm run build` 通过。新增覆盖
  `buildPlaneMentionItems`、`isPlanePreviewableNode`、`mentionInsertText`、`usePlaneTreeBatch`、
  `usePlaneNodePreview`、`pendingReferences` store 与预览文件名解析；`useAgentMentionConfig` 覆盖
  引用开关关闭时不暴露科研空间项。
- 浏览器验收：`/workspace` 与对话右侧栏的 PDF/图片/文本/docx/xlsx 预览、`@` 引用、批量引用与
  多引用读取待测试环境联调后补充截图；本记录不声称已完成真实页面验证。
