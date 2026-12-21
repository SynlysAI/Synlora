# 智能体市场与能力摘要

状态：proposed
类型：feature
Owner：backend/package/yuxi/repositories/agent_repository.py

## 问题

Synlora 的智能体只对自己「看得见配置」的人有意义。列表卡片只有名称、slug 和一句描述，一个主智能体关联了哪些子智能体、能调用哪些工具，要打开编辑弹窗逐个分组才知道；Plane 的 Agent Dock 选择器更只有名字。自建智能体没有发布路径：共享范围虽然支持全局、部门和指定用户，但没有分类、搜索、安装和用量，普通成员也改不了共享范围，做好的智能体只能自己用。清单（`manifest`）在后端已随智能体返回并进入 Plane 目录，前端却没有编辑入口，自建智能体实际上发不了定时入口。

这四件事的根源相同：能力数据从未被发布，智能体缺少一个面向「使用」而不只是「配置」的产品层。

## 提案

在现有 Agent 模型上加两样东西：一个派生的 `capability_summary` 字段，一组放在 `config_json.market` 里的市场状态和六个接口。前端在「智能体」页加「市场」页签，编辑弹窗加「能力清单」分组。Plane 的 Dock 选择器透传摘要并改为双栏。不加表、不加列，不改权限模型，不改 Plane↔Synlora 的调度与授权契约。

### 实现方案

**能力摘要（Synlora 后端）**

`AgentRepository.serialize()` 新增 `data["capability_summary"]`，由 `build_capability_summary(agent, db, user)` 从已保存的 `config_json.context` 解析：`tools` 按 `"all"` 展开 `get_tool_metadata(category="buildin")`，输出 `{slug, name, tags}`；`skills` 输出 `{slug, name}`；`subagents` 批量 `list_by_slugs` 后输出 `{slug, name, description, icon}`；`knowledges` 只输出数量。另给一个 `base_tools` 列表表达 `ChatbotAgent` 恒有的只读基础工具（`ls/read_file/glob/grep`），`tool_approval_mode=always_trust` 或 Plane 绑定时追加写工具，子智能体不追加。摘要只是描述，不授权；只对 `user_can_access_agent` 为真的请求者返回，随 `GET /api/agent` 和 `GET /api/agent/{slug}` 一起下发，Plane 系统委托身份读目录时同样返回。

**市场状态与接口（Synlora 后端）**

状态存 `config_json.market`：`status`（`private / pending / published / rejected`）、`category`、`submitted_at`、`reviewed_by`、`reviewed_at`、`rejection_reason`。不放 `share_config`，因为 `normalize_permission_config` 会重建 dict 丢掉未知键。`published` 必须与 `share_config.read_scope.access_level=global` 同时成立才算上架，任一不满足时目录按 `pending` 或 `private` 处理。

| 方法 | 路径 | 权限 | 行为 |
|---|---|---|---|
| `GET` | `/api/agent/market` | 任何登录用户 | 返回 `published && global` 的主智能体，带摘要、`category`、`install_count`；支持 `?category=` `?q=` |
| `GET` | `/api/agent/market/pending` | `admin` / `superadmin` | 待审列表 |
| `POST` | `/api/agent/{slug}/market/submit` | `user_can_manage_agent`，非内置非子智能体 | `private`/`rejected` → `pending`；已 `pending`/`published` 返回 409；记 `log_operation("agent.market.submit")` |
| `POST` | `/api/agent/{slug}/market/approve` | `admin` / `superadmin` | `pending` → `published`，同时把 `read_scope` 设为 `global`；记 `log_operation("agent.market.approve")` |
| `POST` | `/api/agent/{slug}/market/reject` | `admin` / `superadmin` | `pending` → `rejected`，body 带 `reason`（≤500 字）；不改 `share_config`；记 `log_operation` |
| `POST` | `/api/agent/{slug}/install` | 任何登录用户，目标必须 `published` | 复制为新 Agent：`created_by=当前 uid`、`share_config` 私有、`config_json` 深拷贝但剥掉 `market` 键和 `manifest.schedule`；记 `log_operation("agent.market.install", details=源 slug)` |

`install_count` 从 `operation_logs` 按 `operation='agent.market.install'` 和 `details`（源 slug）聚合，市场列表每次加载查一次。路由保持薄，用例进新 `services/agent_market_service.py`，持久化查询进 `AgentRepository`。

**前端（Synlora web）**

`AgentManageView` 的页签加「市场」，普通成员默认落到市场。新组件 `AgentMarketPanel`（列表 + 详情抽屉 + 待审）、`AgentCardCapabilitySummary`（能力摘要行 + 子智能体链，市场与「我的」共用）、`AgentManifestForm`（能力清单表单）。`AgentEditModal` 的分组加第五项「能力清单」，仅 `manifest_editable` 时显示；表单覆盖 `surfaces` 开关、定时默认值、参数表单（一层标量）和入口提示（Plane 的 8 个 `page_kind`），保存时组装成 `config_json.manifest` 走现有 `PUT`。

**Plane Agent Dock**

`agent_dock_agents.py` 的 `DIRECTORY_FIELDS` 加 `capability_summary`；`TAgentDockDirectoryAgent` 加对应类型。`AgentPicker` 改为左列表 + 右详情：面板宽度 ≥480px 时渲染右栏（来源、可定时、本页入口提示、能力 chips、子智能体、开始对话 / 设定时），<480px 时退化为单列并在每行加一行能力摘要；读取中、目录不可用、旧版三态不渲染右栏。`findMention`、`orderAgentRows`、`filterAgentRows` 的逻辑不动。

**原型**

- Synlora：[`docs/product/prototypes/agent-market.html`](../../../product/prototypes/agent-market.html)，说明见[原型说明](../../../product/agent-market-prototype.md)。
- Plane：`docs/product/prototypes/agent-dock-market.html`，说明见 `docs/product/agent-dock-market-prototype.md`。

## 替代方案

- **独立的发布平台（`agent_templates` 表 + 版本号 + 审核状态机 + 外部 Git 拉取）**：功能完整，但要新建表、迁移和审核工作流，周期明显变长。当前阶段先验证「有没有人用」，复用 `share_config` 的 global 即上架足够。
- **引用安装（记 `agent_installs`，不复制）**：所有用户共用同一份配置，创建者改了大家都变；用户无法按自己的需求微调，也和「安装后能改」的直觉冲突。
- **不安装，global 智能体自动出现在所有人的列表**：最简单，但「我的」里没有它，用户不知道自己装了什么，也拿不到 `install_count`。
- **待审标记放 `share_config`**：`normalize_permission_config` 会丢掉未知键，存了也会在下次保存时消失。
- **只做 G6 力导向图**：视觉冲击强，但信息密度低，回答不了「这个智能体能调用哪 5 个工具」这种具体问题。
- **`install_count` 存在 `config_json.market.install_count` 上累加**：查询轻，但并发安装时要靠行锁；`operation_logs` 已经是审计事实，先复用。

## 验收标准

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
|---|---|---|---|---|---|
| `capability_summary` 按保存的配置解析：`tools="all"` 展开全量、`[]` 为空、`subagents` 带描述、子智能体不含写工具 | 摘要与实际运行装配不一致 | `agent_repository.py` | unit: `test_build_capability_summary_*` | 把 `subagents` 解析改为不过滤 slug → 断言失败 | Not run |
| `config_json.market` 不是清单的一部分，`parse_agent_manifest` 对含 `market` 的清单仍拒绝 | 市场状态污染清单校验 | `manifest.py` | unit: 在 manifest 里塞 `market` → `AgentManifestError`（`extra="forbid"`） | 去掉 `extra="forbid"` → 用例变绿 | Not run |
| `submit`：本人私有智能体 → 200 + `pending`；他人 → 403；内置 → 422；重复 → 409 | 越权提交他人智能体 | `agent_router.py` + `agent_market_service.py` | integration（隔离 PG）：`test_agent_market_api.py::test_submit_*` | 去掉 `user_can_manage_agent` → 403 用例变 200 | Not run |
| `approve`：admin → `published` 且 `read_scope=global`；非 admin → 403；对 `private` → 409 | 普通用户自行上架 | 同上 | `test_approve_*` | 去掉 role 检查 → 403 用例变 200 | Not run |
| `install`：复制体 `created_by` 为当前用户、`share_config` 私有、无 `market` 键、无 `manifest.schedule`；对 `pending` → 404 | 复制品未经审核进入定时目录 | 同上 | `test_install_*` | 不剥 `manifest.schedule` → 断言失败 | Not run |
| `GET /market` 只返回 `published && global`；`install_count` 按 `operation_logs` 聚合 | 待审或私有智能体泄漏到市场 | 同上 | `test_market_listing_*` | 放开过滤 → `pending` 出现在结果里 | Not run |
| 每个市场接口都写一条 `OperationLog`，与业务同一事务 | 审计缺失 | `agent_market_service.py` | integration: 操作后 `operation_logs` 行数 +1 | 不调 `log_operation` → 行数不变 | Not run |
| `buildManifestFromForm` / `manifestToForm` 往返一致；`categoryLabel` 正确 | 表单与清单字段错位 | `web/src/utils/agentMarket.js` | `pnpm run test:unit`（新增 `agentMarket.test.js`） | 改字段名 → 往返用例失败 | Not run |
| Synlora web 通过 lint、unit、build | — | `web/` | `docker compose exec web pnpm run lint:check && pnpm run test:unit && pnpm run build` | — | Not run |
| Plane `chat_directory` 透传 `capability_summary`；旧版无该字段时取到 `None` 不报错 | 旧版 Synlora 升级后 Dock 崩 | `agent_dock_agents.py` | `test_agent_dock_agents.py::test_directory_lists_chat_agents_with_display_fields_only` 补字段 | — | Not run |
| `AgentPicker` 宽度 ≥480 渲染右栏且内容来自 `activeId`；<480 不渲染；`null` 时只显示名称描述 | 右栏显示错误智能体的能力 | `agent-picker.tsx` | `ai-assistant-panel-agents.test.tsx` 补 3 条 | — | Not run |
| Plane web 通过 lint、unit、a11y、build | — | `apps/web` | 按测试规范执行 | — | Not run |
| 真实页面：Synlora 市场页（浅/深、1440/768）、编辑弹窗能力清单；Plane Dock 双栏（宽 / 窄 / 错误态） | 原型与实现不一致 | — | Playwright 截图入 `docs/verification/` | — | Not run |
| 两份原型在 Chromium 下走查无页面错误、深浅两色、窄屏无横向溢出 | 原型本身有缺陷 | — | 2026-12-21 Playwright 走查：Synlora 24 条、Plane 20 条全过 | — | Passed |

## 风险

- **Plane 仓库有另一会话的未提交改动**（`agent-schedule.tsx`、`ai-assistant-panel.tsx`、`use-assistant-chat.ts` 及测试）。本提案的 Plane 侧实施前必须重查 `git status`，确认基线后再动手，不擅自 rebase 或 stash。
- **`capability_summary` 的 `tools` 计数与运行时装配可能漂移**：摘要从保存的配置解析，运行时还会合并 Skill 依赖工具和 Plane 注入工具。摘要只承诺「按保存配置」，文档要写明；`base_tools` 单独列出，不和配置工具混算。
- **`install_count` 走 `operation_logs` 聚合**：数据量大时市场页首屏变慢。先观察，超过 10 万行时退化为 `config_json.market.install_count` 累加（替代方案已列）。
- **复制体不跟随原版更新**：用户装了之后，原作者改了提示词，副本不会变。这是「复制到我名下」语义的既定代价，详情抽屉的底部说明写明了。
- **上架审核没有通知**：管理员只能靠市场页顶部的待审横幅发现。第一版不做站内信，待审数量超过 0 时横幅常驻。
- **普通成员的「智能体」页签目前只有管理员有意义**：市场页签对所有登录用户开放后，普通成员进入 `/agent-manage` 默认落到市场，避免看到空列表。
