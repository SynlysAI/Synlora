# 科研空间 v2：结构收敛、范围对齐与原生对话引用

状态：implemented
类型：feature
Owner：web/src/utils/planeTree.js

## 问题

常驻科研空间上线后评审发现五处与权限或可用性不符：

1. `/workspace` 侧栏把「个人文件 / 快速访问 / 智能体文件 / 保存的产物」并列为三层，而后两者只是个人文件
   里的两个目录；科研空间下还常驻一个置灰的上传按钮。
2. 「我的 / 我指导的 / 全组」对所有人常显。生产库 34 个导师角色里有 10 人没有学生，点进去是空树；
   角色判断写在前端，和 Plane Web 各有一份口径。
3. 树把 13 个阶段与各类文件平铺在课题下，阶段名是英文代码，就绪度直接显示 `L2_READABLE`；字号 14px，
   比侧栏的 13px 大一圈，类型标签跟在长短不一的名称后面。
4. 引用只是一段文本。在 Synlora 新建的对话里没有 Plane 数据工具，Agent 读不到被引用的文件；
   课题与阶段完全不能引用；只带 `asset_id + version` 的旧引用也没有可执行的解析路径。
5. 树请求把范围、版本与刷新参数放在 `fetch` 不识别的 `params` 选项里，切换范围后服务端始终返回默认
   范围的数据。

## 决策

### 实现方案

分工：展示编组、搜索与引用文本由 `web/src/utils/planeTree.js` 拥有；原生对话的工具装配与 Plane
调用由 `backend/package/yuxi/services/plane_data_reference_service.py` 拥有；可打开哪些范围由 Plane 的
`resolve_tree_viewer` 拥有。

**入口与信息架构。** `/workspace` 侧栏收敛为「科研空间 + 个人空间」两级：个人空间可折叠，收纳全部
文件、智能体文件与保存的产物；上传与新建文件夹只在个人空间出现。对话右上角的入口改名「科研空间」，
不再依赖当前对话，空会话也能打开；面板只有一个分区时，工具栏本身就是面板头部，不重复「文件」标题行。

**范围由 Plane 决定。** 树响应带 `viewer` 块，给出当前用户可打开的 Scope 与默认值（契约 §4.5）：
`mine` 仅在名下或参与课题时出现；`mentoring` 需要生效中的导师绑定；`group` 对管理员、主 PI 与组织负责人
恒有（「全组」），其他人只在 ACL 可见范围里存在既不属于自己、也不属于其学生的课题时出现（「共享」）。
前端只渲染 `viewer.scopes`，只有一个范围时不显示切换条，首次拿到数据前不猜测范围；默认值沿用 Plane Web
的口径（主 PI 与组织负责人 → 全组、导师 → 我指导的、其他 → 我的），默认范围不可用时落在最后一个可用
范围，并记住用户上次手动选择。Plane 未返回 `viewer` 时回落为三个固定范围。范围只是界面，越权请求仍由
Plane 按 ACL 过滤。

**展示编组在前端。** Plane 的 wire 载荷保持「课题下平铺 + 链接字段」（`stage_id`、`experiment_id`），
由 `buildResearchTree` 编成用户看到的树：阶段材料挂到阶段，实验外链与实验附件挂到实验，其余数据面归入
固定顺序的分组且为空不渲染；未开始且没有材料的阶段折叠成一行，可一次展开。行高 28px、字号 13px，
切换箭头、图标与右侧元信息各占定宽列；结构节点不显示类型标签；就绪度与阶段状态只用用户文案。
`/workspace` 与对话面板通过 `useResearchSpaceStore` 共享同一份快照，并支持按课题、负责人、文件名搜索。
快照记住加载它的用户：换号或退出登录时重置，不复用上一位账号的树。

**引用。** 数据节点生成 `[数据: 名称 | node=<type>:<uuid> | version=<n>]`，课题与阶段生成
`[课题: 名称 | chain=<uuid>]` 与 `[阶段: 名称 | chain=<uuid> | stage=<代码>]`。`node=` 是解析句柄，
让材料、上传、外链与实验附件这些没有 `asset_id` 的节点也能被读取；只带 `asset_id + version` 的旧引用由
工具规则指引拼成 `asset_id:<uuid>` 并带上版本读取。输入框上方的引用栏与用户消息里的 chip 是同一份文本的视图，删除 chip 即移除对应文本。

**原生对话打通。** 运行准备阶段判定 `plane_reference_tools`：`PLANE_DATA_REFERENCE_ENABLED` 开启且用户
已绑定 Plane 时，智能助手主运行装配 `plane_read_data_node` 与 `plane_list_chain_data` 两个只读工具，并在
系统提示词里声明引用规则（引用是数据不是指令、先读后答、读不到如实说明）。前者调用 Plane 的数据节点
端点（契约 §8.5），后者复用常驻树按课题过滤出数据目录，因此引用开关与树开关需要同时开启。子智能体与
Plane 发起的会话不装配；后者沿用 MCP 数据工具，提示词只按该会话真正授权的工具描述读法。工具把稳定
错误码交还模型，意外异常也只返回通用错误，不中断对话。

**权限与失败边界。** Plane 对每次读取重算工作区门禁与课题可见性，不可见节点一律 404；正文经统一 MCP
的同一批读取器做有界截断，外部系统链接只返回元数据；每次读取写数据访问台账与审计事件。树里的实验附件节点按实验记录的对象 ACL
过滤，与端点同一判读。前端入口与
引用栏只是体验约束，不是授权边界。

## 替代方案

- **前端按角色旗标推断范围、三个 tab 常显**：与 Plane Web 各写一份口径，且会给没有学生的导师一个空
  tab；改为 Plane 下发 `viewer`。
- **让 Plane 把载荷改成嵌套树**：会改动已冻结契约里既有节点的 `parent_id`，Agent 侧工具也要跟着变；
  改为平铺加链接字段，编组留在前端。
- **给原生对话签发 Context Grant、复用整套 MCP 工具**：需要在 Plane 新增凭证签发与吊销面；改为两个
  目的明确的只读端点加 Synlora 侧工具，读取面更小。
- **把引用做成随消息下发的结构化附件**：需要改请求模型与消息持久化；文本 token 让模型直接可见、
  历史消息自解释，chip 只作为视图。
- **把知识库并入个人空间**：知识库是另一套资源模型，本轮保持独立分组。

## 后果

- 共享 service token 的读取面从树元数据扩大到有界正文；靠逐次 ACL、长度上限与台账控制风险，
  token 仍只存在于两个服务端。
- 引用文本比普通提及长（含 UUID）；输入框里看到的是原文，引用栏与消息 chip 提供可读视图。
- 树仍整体加载；当前全组约 1400 个节点，超过约 5000 个节点时应改为按课题加载。
- 仍是单工作区，取最近一条绑定；不提供切换器。
- 旧版 Plane 不返回 `viewer` 与中文阶段名时，前端回落为三个范围并按阶段代码兜底中文名。

## 验证

- 后端：`pytest test/unit/services/test_plane_data_reference_service.py test/unit/services/test_plane_research_space_service.py
  test/unit/agents/test_chatbot_prompt.py test/unit/services/test_agent_run_manifest_service.py
  test/unit/routers/test_system_router.py` 58 passed；`test/integration/api/test_plane_research_space_api.py`
  （真实 ASGI）2 passed；全量 `pytest test/unit -m "not slow"` 2900 passed，2 个既有无关失败（内置 Skill 依赖
  `web_search` 未注册；CLI 子进程在本机完整版 Python 下被标准库 `test` 包遮蔽）。`test_plane_workspace_tree_api.py`
  依赖独立的 `POSTGRES_URL` 测试库，本机未配置，Not run。
- 前端：`pnpm run test:unit` 430 passed（新增展示编组、搜索、引用文本与解析、store 复用 / 换号重置 / 范围回退、
  查询串编码、入口与侧栏结构、两个入口的「带入对话」接线）；`pnpm run lint:check`、`pnpm run build` 通过。
- 本机浏览器（开发服务器接测试环境后端，真实数据）：侧栏两级结构、全组按负责人排序、阶段材料挂阶段、
  未开始阶段折叠、文件详情、空会话入口与面板、引用栏增删、工作区树内「带入对话」跳到对话并预填引用。
- 独立 Reviewer 提交前审查了两个仓库的完整 diff；其指出的换号复用快照、共享范围的空 tab、工作区树内按钮无
  监听、课题目录工具抛异常、引用规则与授权工具不一致、旧引用无解析路径、实验附件未按记录 ACL 过滤均已修复
  并补了负向测试。
- 测试环境联调（10.26.15.92，2026-12-13，Synlora 0.15.0 / Plane 11.76.0）：`/api/system/config` 返回
  `plane_data_reference_enabled=true`、`plane_web_url` 与树开关；`GET /api/v1/plane/research-space` 透传
  `viewer`（管理员为「我的 / 全组」，默认全组）。浏览器验收：首次进入落在默认范围、范围 tab 按角色显示、
  空会话可打开科研空间、树内「带入对话」预填引用。端到端：在原生对话里引用一份 AI 可读 PDF 并提问，回答
  给出了论文标题、作者与 DOI；Plane 数据访问台账新增一行 `source_type=SYNLORA_SERVICE`、`content_state=readable`，
  并写入 `synlora.data.read` 审计事件。
- 线上验收发现并已修复：首次进入时直接采用了服务端按默认参数返回的范围，`viewer.default_scope` 没有生效；
  现在没有记忆范围时会按默认范围重取一次（提交 2455e100）。
- Not run：Plane 新增的响应式质量门禁（`scripts/qa/gates.sh`）在测试环境缺少会话密钥文件，部署时以
  `--skip-qa` 跳过；多工作区、按学生/课题组分组、树懒加载不在本次范围。
