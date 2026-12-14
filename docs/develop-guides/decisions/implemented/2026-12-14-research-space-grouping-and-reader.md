# 科研空间信息架构与文档阅读区重构

状态：implemented
类型：feature
Owner：web/src/utils/planeTree.js

## 问题

科研空间树在真实使用中暴露出五类问题：

1. 「我的 / 我指导的 / 全组」的口径不可见。`mine` 不只包含自己创建的课题，还包含作为项目成员参与或被
   指派任务的课题；用户看到别人创建的课题出现在「我的」时无法理解。`group` 对管理员是全组，对其他人
   标签为「共享」但仍是可见全集。界面没有任何解释。
2. 「显示未开始阶段」不可逆。按钮显示条件依赖树里的「未开始的阶段」包装节点；点开后包装节点消失、
   计数归零，按钮随之消失。灰色包装行本身也增加噪音。
3. 树没有小组/板块层级。Plane 的 `research-workspace-tree.v1` 只下发 WORKSPACE → 课题，约 1400 个节点
   平铺后难以扫读；单工作区下 WORKSPACE 根节点是多余的一层。
4. 空课题与未开始空阶段和有内容的节点外观一致；数据行每个文件重复「仅存储 / AI 可读」，信噪比低。
5. 右侧详情栏固定 300px、预览体固定 320px 高，PDF 不可读；预览上限 20MB；内容端点 404 时前端只显示
   原始错误，不会刷新树重试。

## 决策

### 实现方案

分工：Plane 拥有树载荷与范围计算；`web/src/utils/planeTree.js` 拥有展示编组、计数与行元信息；
`PlaneTreeComponent.vue` 拥有范围说明、空内容开关与搜索；`ResearchSpacePanel.vue` 拥有可拖拽文档区；
`plane_data_reference_service.py` 拥有预览上限与 404 映射。

**Plane 载荷。** 在 `CHAIN.data` 追加可选 `group = {id, name, business_category}`，取课题
`ResearchProjectProfile.org_unit`，业务板块继承最近一个有值的祖先；在 `viewer.scopes[]` 追加可选
`count`（该范围可见课题数，含空课题）。树资产查询补 `study__workspace` 与 `study__deleted_at`
过滤，避免树里出现内容端点必然 404 的已删除研究资产。预览读取上限从 20MB 提到 50MB。契约只追加可选
字段，不改 `parent_id` 与既有字段。

**树展示。** 单工作区且根下全是课题、且 Plane 下发小组数据时，隐藏 WORKSPACE 根，编成
「板块 → 小组 → 课题」虚拟节点（不可选中、可折叠、行尾显示课题数）；板块固定顺序为基础研究、产业化、
导师组、未分组；小组按名称，课题按负责人+标题且空课题排后。无小组数据时回落现有平铺，旧版 Plane 不丢
节点。默认展开板块与小组。

**范围说明。** tab 显示「标签 + 计数」；tab 下常驻当前范围的一句话定义，ⓘ 点开可对比三个范围。
文案固定为：我的「我负责、参与或被指派任务的课题」；我指导的「我名下学生的课题」；全组「我可见的全部
课题（含基础研究与产业化）」；共享「我可见的全部课题（含共享给我的）」。课题行始终显示负责人 + 文件数
（空课题显示「负责人 · 空课题」）。

**空内容与就绪度。** 未开始且没有材料的阶段默认完全隐藏，空课题默认隐藏；两个开关从原始节点计数，
不随树过滤变化，因此可逆。搜索时临时包含已隐藏内容。树因隐藏内容而空时显示「已隐藏 N 个未开始阶段 /
M 个空课题」与「显示全部」。数据行 L0/L1 只显示状态点，L2 及以上显示文字，悬停与详情看完整。

**文档阅读区。** `/workspace` 右栏改为可拖拽分栏（默认 50%，30%–80%，最小 360px，宽度持久化）；
文档头收纳类型/状态徽标、标题、紧凑元信息与操作（复制引用、去对话、放大、在 Plane 打开），下方
`PlaneNodePreview` 填满剩余高度。未选中节点时隐藏右栏。预览弹窗宽度 94vw、最大 1400px。

**预览失败。** Synlora 侧上限提到 50MB；413 优先透传 Plane 的实际 message。`usePlaneNodePreview` 在
`plane_data_node_not_found` 时刷新树并重试一次，仍失败提示「已删除或无权限」。后端记录 404 的
node/workspace 日志（不含内容）。

## 替代方案

- **Plane 直接下发 ORG_UNIT/STUDENT 分组根节点**：会改动已冻结契约里的 `parent_id`，Agent 侧工具也要跟着
  变；改为在课题节点追加可选 `group`，编组留在前端。
- **只做顶部小组筛选、课题平铺**：看不到全局结构，也无法解决「我的」里别人课题的解释；改为树内分组 +
  范围说明。
- **保留 20MB，只改错误文案**：用户仍无法在线阅读常见 PDF；改为 50MB 并明确引导。
- **做 Range 流式预览**：体验最好，但需要 Plane 内容端点、Synlora 代理与 pdf.js 三处改动；本轮先提高上限，
  流式作为后续选项。
- **只放大现有弹窗**：PDF 在主界面仍不可读；改为可拖拽文档区。

## 后果

- 50MB 上限带来约 50MB 响应体，渲染 / `BytesIO` 可能翻倍；并发场景需关注内存。
- 通用预览渲染上限（`MAX_BINARY_PREVIEW_SIZE_BYTES`）从 30MB 提到 50MB，影响知识库、工作区、产物与
  Viewer 文件预览；Plane 侧读取上限同步为 50MB。
- 分组依赖生产 `OrgUnit.business_category` 已配置；缺失时落「未分组」，需管理员在 Plane 组织设置补齐。
  已软删除的 OrgUnit 不再作为分组返回。
- 旧版 Plane 不返回 `group` / `count` 时前端回落平铺、无计数；其余体验仍可用。
- 404 自动刷新只对 `plane_data_node_not_found` 生效，且每个节点只重试一次；刷新把节点替换为同
  id/version 的新对象不会重置重试标记。
- 空课题与未开始阶段从原始内容判定：空课题默认隐藏，打开「显示未开始阶段」会显示其中未开始空阶段
  并保留「空课题」标记。

## 验证

- Plane：`pytest plane/tests/unit/research/test_synlora_workspace_tree.py
  plane/tests/unit/research/test_synlora_data_nodes.py` 34 passed；覆盖 group 字段与继承、软删 OrgUnit
  返回 null、viewer count = 树内课题数、已删除研究资产不进树、50MB 上限与 413 文案。
- Synlora 后端：`pytest test/unit -m "not slow"` 2878 passed / 58 skipped；预览单测覆盖 50MB 常量、
  Plane message 透传与 413 映射。
- Synlora 前端：`pnpm run lint:check`、`pnpm run test:unit`（451 passed）、`pnpm run build` 通过；新增
  分组/排序/回落、未知板块归一化、空课题与未开始开关、搜索小组名保留子项、404 一次重试与 node ref
  替换不重置、负责人始终显示、就绪度 L0/L1 vs L2+、范围提示单测。
- `node --test test/unit/researchSpace.test.js` 覆盖阅读区首次打开占 50%，以及已有宽度偏好的恢复与限制。
- 测试环境浏览器验收：范围 tab 计数与 ⓘ 弹层；基础研究/产业化 → 小组 → 课题；「我的」
  显示负责人；未开始/空课题开关可逆且计数稳定；PDF 50% 文档区、拖拽到 80%、放大弹窗
  94vw；404 首次拦截后刷新树重试并成功渲染 13 页 PDF；浅/深色检查。
- 未在生产环境验证。
