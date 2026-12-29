# 统一应用界面字体

状态：implemented
类型：simplification
Owner：web/src/assets/css/main.css
日期：2026-12-29

## 问题

Bot 协作改版为完整页面标题和空态另设了 `--font-editorial` 衬线字体栈，而其余 Synlora 界面与 Plane Agent Dock 使用无衬线字体。同一产品出现两套字体风格，既不符合现有全局字体规范，也让页面标题和 Dock 文案看起来来自不同界面体系。

## 决策

### 实现方案

1. **只保留全局无衬线字体。** Synlora 的页面标题、空态和 Dock 标题直接继承 `web/src/assets/css/main.css` 中 `body` 的字体栈，不另设字体；Plane 的页面与 Dock 继续使用现有 `--font-body` 和同值的 `--font-heading`。
2. **删除独立字体表面。** 移除 Synlora 的 `--font-editorial` 令牌及 Bot 页面、面板中的局部覆盖；移除 Plane 未使用的同名令牌，并同步当前产品规范与原型。
3. **保留信息层级与代码字体。** 字号、字重、行高、字距和布局不变；代码、命令、路径和技术标识继续使用既有 monospace。用户主动设置的富文本字体不属于应用界面字体，不纳入覆盖。
4. **不建立第二套字体规范。** `docs/develop-guides/design.md` 是 Synlora 字体规则的当前 Owner；Plane 的 `docs/product/research-workspace-ux-guide.md` 与 `docs/product/bots-parall-ux.md` 指向现有设计令牌。旧 Bot 协作记录（[Phase 1](2026-12-28-bot-collaboration-phase1.md)、[Phase 2](2026-12-28-bot-collaboration-phase2.md)）只交叉引用本决定，不改写当时其余决策。

## 替代方案

- 保留完整页面和空态的衬线字体：仍会形成两套视觉语言，且需要在每个页面持续判断哪些标题属于例外，不采用。
- 新建统一字体令牌或下载 Web 字体：现有全局字体栈已覆盖需求，新增令牌或字体资源只会增加维护与加载成本，不采用。
- 对所有元素强制设置同一 `font-family`：会覆盖代码、第三方编辑器和用户内容，不采用。

## 后果

- 两端应用界面只通过字号、字重、行高、间距和留白区分标题层级，不再用字体家族区分页面。
- 移除的是内部视觉令牌和局部样式，不改变 API、数据、权限或组件行为。
- 后续新增页面默认继承各应用已有的全局无衬线字体；确需其他字体时只能用于代码或用户明确控制的文档内容。

## 验证

- 静态检查：Synlora 与 Plane 的应用源码、当前生效的界面规范和构建产物中均不存在 `--font-editorial`、Georgia 或宋体字体声明；`git diff --check` 通过。
- Synlora：`docker compose exec web pnpm run lint:check` 通过，`pnpm run build` 通过；完整单测 518 项中 517 项通过，唯一失败为仓库既有的 `model_context_catalog_sync.test.js` 路径失败，与本改动无关。
- Plane：`pnpm --filter web build` 通过；字体规范文档通过 `oxfmt --check`，原型文件在改动前就不符合全文件格式要求，本次只删除字体声明，不引入整文件重排。
- 浏览器实测：Synlora Bot 总览、空态、模板库与事项页，Plane Agent Dock 总览及单 Bot 页面在桌面/窄屏、浅色/深色下，全部可见标题的 `getComputedStyle(...).fontFamily` 均与同页 `body` 一致，控制台错误为 0。
- 旧能力不存在：应用界面不再提供 `--font-editorial` 或衬线标题结果。重新引入条件：只有产品明确升级为跨页面字体系统、提供字体资源与加载策略，并完成两端视觉与可访问性评审后才允许；不得以单页视觉调整重新加入。
