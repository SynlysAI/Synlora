# 智能体市场与能力摘要

> 本文的市场列表、审核与安装部分已退场并被[工作区市场最小闭环](./2026-12-29-market-minimal-loop.md)取代；能力摘要与目录展示仍以当前代码和文档为准。

状态：implemented
类型：feature
Owner：backend/package/yuxi/repositories/agent_repository.py

后续：

- 2026-12-26 由[常驻 Bot M5](2026-12-26-resident-bots-m5.md)取代市场接口；原始数据保留一个发布周期。

## 问题

Synlora 的智能体只对自己「看得见配置」的人有意义。列表卡片只有名称、slug 和一句描述，一个主智能体关联了哪些子智能体、能调用哪些工具，要打开编辑弹窗逐个分组才知道；Plane 的 Agent Dock 选择器更只有名字。自建智能体没有发布路径：共享范围虽然支持全局、部门和指定用户，但没有分类、搜索、安装和用量，普通成员也改不了共享范围，做好的智能体只能自己用。清单（`manifest`）在后端已随智能体返回并进入 Plane 目录，前端却没有编辑入口，自建智能体实际上发不了定时入口。

这四件事的根源相同：能力数据从未被发布，智能体缺少一个面向「使用」而不只是「配置」的产品层。

## 决策

在现有 Agent 模型上加两样东西：一个派生的 `capability_summary` 字段，一组放在 `config_json.market` 里的市场状态和六个接口。前端在「智能体」页加「市场」页签，编辑弹窗加「能力清单」分组。Plane 的 Dock 选择器透传摘要并改为双栏。不加表、不加列，不改权限模型，不改 Plane↔Synlora 的调度与授权契约。

### 实现方案

**能力摘要（Synlora 后端）**

`AgentRepository.serialize()` 新增 `data["capability_summary"]`，由 `agent_capability_service.build_capability_summary(db, agent, user=user)` 从已保存的 `config_json.context` 解析，缺省选择按智能体后端 Context 的默认值展开：`tools` 按 `"all"` 展开 `get_tool_metadata(category="buildin")`，输出 `{slug, name, tags}`；`skills` 输出 `{slug, name}`；`subagents` 批量 `list_by_slugs` 后输出 `{slug, name, description, icon}`；`knowledges` 只输出数量。另给一个 `base_tools` 列表表达 `ChatbotAgent` 恒有的只读基础工具（`ls/read_file/glob/grep`），`tool_approval_mode=always_trust` 时追加写工具，子智能体不追加；`readonly` 在主智能体没有配置任何本地工具与技能时为真——这类智能体运行时只拿到 Plane 注入的只读工具（课题巡检等预置）。摘要只是描述，不授权；只对 `user_can_access_agent` 为真的请求者返回，随 `GET /api/agent` 和 `GET /api/agent/{slug}` 一起下发，Plane 系统委托身份读目录时同样返回。

**市场状态与接口（Synlora 后端）**

状态存 `config_json.market`：`status`（`private / pending / published / rejected`）、`category`、`submitted_at`、`reviewed_by`、`reviewed_at`、`rejection_reason`。不放 `share_config`，因为 `normalize_permission_config` 会重建 dict 丢掉未知键。`published` 必须与 `share_config.read_scope.access_level=global` 同时成立才算上架，任一不满足时目录按 `pending` 或 `private` 处理。

| 方法 | 路径 | 权限 | 行为 |
|---|---|---|---|
| `GET` | `/api/agent/market` | 任何登录用户 | 返回 `published && global` 的主智能体，带摘要、`category`、`install_count`；支持 `?category=` `?q=` |
| `GET` | `/api/agent/market/pending` | `admin` / `superadmin` | 待审列表 |
| `POST` | `/api/agent/{slug}/market/submit` | `user_can_manage_agent`，非内置非子智能体 | `private`/`rejected` → `pending`；已 `pending`/`published` 返回 409；记 `log_operation("agent.market.submit")` |
| `POST` | `/api/agent/{slug}/market/approve` | `admin` / `superadmin` | `pending` → `published`，同时把 `read_scope` 设为 `global`；记 `log_operation("agent.market.approve")` |
| `POST` | `/api/agent/{slug}/market/reject` | `admin` / `superadmin` | `pending` → `rejected`，body 带 `reason`（≤500 字）；不改 `share_config`；记 `log_operation` |
| `POST` | `/api/agent/{slug}/install` | 任何登录用户，目标必须 `published` | 复制为新 Agent：`created_by=当前 uid`、`share_config` 私有、`config_json` 深拷贝但剥掉 `market` 键和 `manifest.schedule` 与 `manifest.task`（副本不继承定时入口；只剥 `schedule` 会被清单校验按「有 task 无 schedule」拒绝），记 `installed_from` 指向来源，资源引用按安装者可见范围经 `prepare_agent_config_write` 重新校验；记 `log_operation("agent.market.install", details=源 slug)` |

`install_count` 从 `operation_logs` 按 `operation='agent.market.install'` 和 `details`（源 slug）聚合；当前用户是否已安装按副本的 `config_json.installed_from` 反查（源 slug → 副本 slug，市场卡片据此标「已安装」并把「去对话」指向副本）。市场列表每次加载各查一次。路由保持薄，用例进 `services/agent_market_service.py`，摘要派生进 `services/agent_capability_service.py`，市场状态的读写收口在 `AgentRepository`（`market_state / market_is_published / _save_market`）。

`config_json` 顶层只放行 `context / manifest / market / installed_from` 四个键，其余一律拒绝（422）；`installed_from` 只能由安装路径经 `repo.create(installed_from=...)` 写入，普通保存不能改。普通用户通过 `PUT /api/agent/{slug}` 直接写 `config_json.market.status` 会被 `_save_market` 拒绝（422），只能改 `category`；`market: null` 不再删除状态而是原样保留（否则能绕过审核撤回申请）；已上架的智能体 owner 把共享范围收回为私有也会被拒（否则市场条目凭空消失而全局可见残留）。审核接口用 `_main_agent` 按 slug 直接取记录，不按审核人的可见范围过滤——待审的智能体在通过前仍是申请者私有的，按可见性过滤会让审核人永远看不到它。

**前端（Synlora web）**

`AgentManageView` 的页签加「市场」，普通成员默认落到市场。新组件 `AgentMarketPanel`（列表 + 详情抽屉 + 待审）、`AgentCardCapabilitySummary`（能力摘要行 + 子智能体链，市场与「我的」共用）、`AgentManifestForm`（能力清单表单）。`AgentEditModal` 的分组加第五项「能力清单」，仅 `manifest_editable`（自建主智能体、有管理权、无代码清单）时显示——预置（含没有清单的预置）的分组不出现；表单覆盖 `surfaces` 开关、定时默认值、参数表单（一层标量）和入口提示（Plane 的 8 个 `page_kind`），保存时组装成 `config_json.manifest` 走现有 `PUT`。

**Plane Agent Dock**

`agent_dock_agents.py` 的 `DIRECTORY_FIELDS` 加 `capability_summary`；`TAgentDockDirectoryAgent` 加对应类型。`AgentPicker` 改为左列表 + 右详情，右栏是引导式的三段：身份（头像、名称、来源、可定时）→ 一句话（命中 `entry_hints` 时用提示，否则用描述）→ 一行可展开的能力计数（工具 N · 技能 N · 子智能体 N，点开才列工具名、子智能体和 `slug`；只读预置不可展开）+ 一个主按钮（开始 / 继续对话，「设定时」是旁边的图标次按钮）。浮层自己用 `ResizeObserver` 测宽：≥480px 分两栏，<480px 退化为单列并在每行加一行计数；读取中、目录不可用、旧版三态不渲染右栏。右栏跟随键盘高亮项，不跟随鼠标悬停；点「展开」不拿焦点；切换高亮项时展开态收起。`findMention`、`orderAgentRows`、`filterAgentRows` 的逻辑不动。

**原型**

原型先行并按走查结果精简：Synlora 的 `agent-market.html`（[说明](../../../product/agent-market-prototype.md)）与 Plane 的 `agent-dock-market.html`（Plane 仓库 `docs/product/agent-dock-market-prototype.md`）。Dock 原型第一版右栏一次摊开能力 chips、子智能体、slug 和两个等宽按钮，走查时觉得繁杂，改为上面的引导式三段后再实现。

## 替代方案

- **独立的发布平台（`agent_templates` 表 + 版本号 + 审核状态机 + 外部 Git 拉取）**：功能完整，但要新建表、迁移和审核工作流，周期明显变长。当前阶段先验证「有没有人用」，复用 `share_config` 的 global 即上架足够。
- **引用安装（记 `agent_installs`，不复制）**：所有用户共用同一份配置，创建者改了大家都变；用户无法按自己的需求微调，也和「安装后能改」的直觉冲突。
- **不安装，global 智能体自动出现在所有人的列表**：最简单，但「我的」里没有它，用户不知道自己装了什么，也拿不到 `install_count`。
- **待审标记放 `share_config`**：`normalize_permission_config` 会丢掉未知键，存了也会在下次保存时消失。
- **只做 G6 力导向图**：视觉冲击强，但信息密度低，回答不了「这个智能体能调用哪 5 个工具」这种具体问题。
- **`install_count` 存在 `config_json.market.install_count` 上累加**：查询轻，但并发安装时要靠行锁；`operation_logs` 已经是审计事实，先复用。

## 后果

- 普通成员第一次有了发布路径：申请 → 管理员审核 → 全局上架 → 任何人安装。安装是复制，副本可自由改，不跟随原版更新。
- 不加表不加列：市场状态在 `config_json.market`，安装计数在 `operation_logs`，已安装标记在副本的 `config_json.installed_from`。代价是这三处都不是一等字段，查询要按 JSON 键过滤；数据量大时 `install_count` 的聚合可能变慢（超过 10 万行时退化为 `config_json.market.install_count` 累加）。
- `capability_summary` 只描述「按保存配置、对请求者可见」的能力，不保证与运行时装配一致（运行时还会合并 Skill 依赖和 Plane 注入工具）；文档写明了这一点。
- 上架审核没有通知：管理员靠市场页顶部常驻的待审横幅发现。第一版不做站内信。
- Plane 的 Dock 选择器默认分两栏：左栏名称与状态，右栏一句话、能力计数与主按钮；只在目录不可用或旧版没有清单时退回单栏。`findMention`、`orderAgentRows`、`filterAgentRows` 的逻辑没有动，前一版原型确认的切换规则全部保留。

### R3：入口极简化（2026-12-22）

R2 走查后评审发现三处「信息层级没到位」：Dock 右栏只在放大态出现（400px 固定态触发不了 480px 阈值，核心能力默认不可见）；市场卡片每个计数前都有图标、底部安装量在起步阶段全是 0；清单表单对无权限的用户也渲染一个永远不能开的定时开关。R3 只做前端减法，接口与数据不变。

- Plane 侧 Dock（实现在 Plane 仓库 `agent-picker.tsx`）：去掉测宽逻辑，默认双栏（左 44% / 右 56%）；左栏每行三行改两行——名称与状态同行，第二行只放短的入口提示（没有就标来源，默认入口不占行），描述留给右栏；右栏一句话去掉强调底色，计数行改纯文字，只读渲染为文字而非禁用按钮；顶栏副标题删除，底栏只留键盘提示；字号 10 → 11、12 → 13；列表去掉浏览器焦点框。
- 本仓库市场卡片：计数纯文字、子智能体行去「可派发」字样、安装量收进抽屉、0 计数的分类不渲染；抽屉能力改一段文字。
- 「我的」徽标：`共享：只读全局`，避免和能力的「只读」撞词。
- 清单表单：无定时权限不渲染开关；参数与入口提示默认收起，标题带计数。

取舍：左栏 44% ≈ 150px 放不下描述，所以描述不再在左栏出现；用户先靠名称 + 短提示选，右栏给完整描述。接受这个取舍是因为 Dock 的主要动作是「选一个开始对话」，不是「逐个阅读」。

## 验证

- 后端单测 `test/unit/agents/test_agent_capability_summary.py` 4 条：`"all"` 展开、固定选择保序并对未知工具回落 slug 名、只读派生、基础工具随审批模式与子智能体规则变化。
- 接口层集成（隔离 PostgreSQL，真实 HTTP）`test/integration/api/test_agent_market_api.py` 6 条：目录带摘要与市场状态且缺省选择按默认值展开；普通用户伪造 `status=published` 被拒而改分类允许；申请 → 他人 404（不可见即不存在）/ 预置 422 / 重复 409 → 管理员通过（状态 `published` + 共享范围 `global`）→ 拒绝必填原因 → 市场只列已上架且全局、分类筛选与搜索、每步写 `OperationLog`；安装复制体 `created_by` 为安装者、私有、无 `market`、`installed_from` 指向来源、清单剥掉 `schedule` 与 `task`（源带经批准的定时清单）、计数按源 slug 聚合、已安装标记对安装者为真对未装者为假、副本不进市场；伪造 `installed_from` 与未知顶层键 422、`market: null` 后状态仍为 `pending` 且管理员仍可审核、已上架后 owner 收回共享范围 422 而普通改名不受影响；摘要的子智能体按请求者可见范围过滤（admin 私有的子智能体不出现在 member 的摘要里）。
- 既有清单集成 `test_plane_agent_manifest_api.py` 29 条不受影响（合计 39 条通过）；后端全量单测 `test/unit -m "not slow"` 3061 passed / 58 skipped。
- `scripts/verify_engineering_contracts.py` 通过（80 decisions）。
- 前端单测 `test/unit/agentMarket.test.js` 6 条：分类回落、能力计数（含只读）、`manifestToForm` ↔ `buildManifestFromForm` 往返（含定时参数与提示、`required` 标记）、关闭定时入口不输出 `task / schedule`、非 superadmin 看不到定时入口、空提示被丢弃、`manifestEquals` 忽略键顺序。`lint:check` 通过；`build` 通过；`test:unit` 466 条通过，1 条既有环境失败（`model_context_catalog_sync.test.js` 读容器内路径，与本次改动无关）。
- 本机真实页面（开发栈 `:5173` + `:5050`，用 JWT 签了 admin / member / superadmin 三个验收账号）：市场列表两张卡片带能力摘要与子智能体链；详情抽屉四段；安装后卡片变「去对话」且刷新后保持；「我的」卡片带「已上架 / 审核中」徽标；管理员看到待审横幅与待审列表；成员的编辑弹窗「能力清单」分组里定时开关标「仅平台管理员」，superadmin 打开后出现定时默认值 / 参数表单 / 入口提示三块且能加参数；三个预置（深度研究、课题巡检、通用任务）的编辑弹窗都没有「能力清单」分组。截图：`/tmp/r1-walk/syn-*.png`（不入库）。
- Plane 侧：后端契约 `test_agent_dock_agents.py` 19 条通过（目录透传 `capability_summary`）；前端 assistant 目录 9 个文件 201 条通过（含新增「选择器右栏」3 条）；`oxlint` 0 告警；重建 `@plane/types` / `@plane/constants` 后 `tsc --noEmit` 0 错误；`build` 通过；仓库自带浏览器夹具 `scenario=market` 下放大态双栏、固定态单列、深色各截图走查通过。
- 独立 Review 发现并修掉的缺陷：`install()` 只剥 `schedule` 没剥 `task` 导致带定时清单的上架智能体装不上（422）；`installed_from` 与任意顶层键可经 `PUT` 伪造；`PUT market: null` 能绕过审核撤回申请，上架后 owner 能把共享范围收回；`readonly` 用 4 个硬编码工具名派生，在真实只读预置上恒为假；参数表单空名行落库 `param_N`；`manifestChanged` 用 `JSON.stringify` 对键序敏感。走查中修掉的缺陷：编辑弹窗缺 `position: fixed`；「我的」数据每次重建导致申请上架的状态丢失；Dock 错误态仍占右栏宽度；`install()` 未经 `prepare_agent_config_write` 导致资源引用「未经过权限校验」；审核接口按可见性过滤导致管理员看不到待审的私有智能体；`SubAgentContext` 没有 `subagents` 字段；预置（没有代码清单的）被判为清单可编辑；i18n 键写成了带命名空间前缀的数组。
- 未验证：Plane 真实 Dock 在本机 `:3300` 登录态下的走查（本机实例的 Synlora 指向另一端口，且另一会话正在改同一面板的标题栏）；触屏和其他浏览器；`install_count` 在大数据量下的性能。
- R3 验证：Synlora 前端 `lint:check` 通过、`test:unit` 467 passed、`build` 通过；本机 `:5173` 真实页面走查——市场分类只剩有智能体的三项、卡片无安装量、抽屉能力一行文字、「我的」徽标「共享：只读全局」、superadmin 的清单表单开关后出现「默认周期」与折叠的「参数」「入口提示」且参数可展开添加、member 的清单表单只有「对话入口」一个开关。Plane 前端 assistant 目录 9 个文件 204 条通过、`oxlint` 0 错误、`tsc` 在 assistant 目录 0 错误（仓库里既有的 `materials/*` 报错属另一会话的预算模块）；夹具 `scenario=market` 下 400px 默认态、展开态、放大态、深色各截图走查通过，焦点在展开后仍留在列表、Esc 可关。截图：`/tmp/r3-walk/`（不入库）。
