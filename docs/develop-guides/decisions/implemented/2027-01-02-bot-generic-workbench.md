# Bot 通用工作台统一骨架与设置投影

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_service.py

产品要求：[通用协作 Agent Bot PRD](../../../product/bot-collaboration-agent-prd.md)
交互规范：[通用协作 Agent Bot UX](../../../product/bot-collaboration-agent-ux.md)
工程实施：[通用协作 Agent Bot 实施计划](../../bot-collaboration-agent-delivery.md)

## 问题

M4 已有 Thread、Run、事项、自动化、记忆与领域能力目录，但常驻 Bot 工作台仍按领域身份和实例状态拼接：

- 前端通过角色前缀和工具档位判断是否需要 Plane，通过模板角色判断是否显示专用派发表单，通过 `automation_state` 隐藏自动化入口，并在公共组件中维护角色与工具档位展示名。
- 主入口把「运行」和事项、自动化、记忆放在同一层；运行列表与任务内过程入口重复，用户不能先看到对话、任务和可配置能力。
- 设置按八个领域分组，记忆维护藏在「自动化与记忆」中，能力区展示内部工具档位；服务端没有统一的入口、模块、字段适用性与稳定原因投影。
- `GET /api/bots` 与 `GET /api/bots/{instance_id}` 必须直接返回冻结的 `bot-instance.v1`，不能把工作台解释或适用性加入该契约。

本切片只覆盖 M5-A「统一骨架与设置投影」。范围、目标、交付、时间窗和写入策略目录表单、产物入口由 [目录表单与产物入口决策](./2027-01-02-bot-workbench-forms-artifacts.md) 单独承接；通知成员/角色选择、队列/跳过原因和 Worker/Run 技术详情属于 M5-C；领域动作和结果语义迁移属于 M6。「记忆与资料」只展示记忆内容与整理设置，不建立资料区。

## 决策

### 实现方案

- **只读投影入口。** 新增 `GET /api/bots/workbench-projection`，接受 `instance_id`（单实例，可带 `manage`）或逗号分隔的 `instance_ids`（批量，最多 100 个），返回 `{ "projections": [...] }`。路由只解析参数并调用 `yuxi.services.bot_service`。单实例沿用 `get_instance(..., for_manage=manage)`，不可见返回 `bot_instance_not_found`，管理越权返回 `bot_forbidden`；批量通过 `BotRepository.list_instances_by_ids` 读取候选，再按现有可见性流程过滤，不泄露不存在或不可见标识。
- **投影分层。** `yuxi.services.bot_workbench_service` 负责无数据库副作用的纯投影；`bot_service` 负责可见性、单实例目录读取和批量上限；`BotRepository` 继续拥有持久化查询。投影不写入数据库，不修改 `bot-instance.v1`、`bot-collaboration.v1`、`bot-trigger.v1`、`bot-automation.v1` 或 Plane 仓库。
- **入口、模块和原因。** 投影返回固定顺序的五个主入口与七组设置声明，前端只渲染 `available=true` 的入口和模块。仅人工派发实例的自动化入口与自动化子域为 `available=false`、`reason_code=automation_not_declared`，运行限额仍保留；非管理员只返回「可见与可用」及工作区绑定（如已绑定），其余模块返回 `workspace_management_only` 或 `management_required` 原因且不下发其他设置字段。设置模块为基本资料、可见与可用、能力与默认目标、自动化与限额、通知与升级、高级运行、实例管理。
- **身份与目录。** `backend/package/yuxi/agents/bot_manifest.py` 在角色和工具档位词表旁拥有服务端展示名；未知角色和工具档位保持原标识。前端删除 `ROLE_LABELS`、`TOOL_TIER_LABELS`、`PLANE_ROLE_PREFIXES` 与 `botUsesPlane`，列表、侧栏、详情页和自动化面板改为读取投影字段。周报专用派发表单随后由 [报告与科研任务统一提案决策](./2027-01-02-bot-domain-migration.md) 移除。自动化编辑器的事件键与标签由 Plane 词表拥有，本轮保持不动。
- **能力与默认目标。** 单实例投影在实例已接入 Plane 工作区且调用者可管理时读取当前目录；非管理员不能通过设置投影触发目录读取。响应按 `plane-bot-capability-catalog.v1` 严格解析并投影 `title`、`description`、`action_key`、`target_kinds`、`delivery_kinds`、`required_confirmation_rules`、`risk`、`reversible`、`unattended_policy`、`lifecycle`；不返回输入 Schema、凭据、prompt 或宿主路径。不可安装的目录项保留并带 `capability_unavailable`、`protocol_unsupported`、`adapter_missing` 或 `rule_missing` 原因。普通工具确认与必须确认的操作分开说明，不可用能力不进入必须确认列表。没有目标要求的能力不显示目标配置。默认目标与交付偏好当前没有语义 Owner 和持久化字段，投影返回 `default_target_not_persisted`，不新增表或列。
- **五个入口与运行技术详情。** `BotWorkbenchNav` 由服务端入口声明驱动，五个主入口在窄屏保留文字并通过原生链接支持键盘切换。对话保留过程面板；任务保留事项内运行过程展开；运行列表与单运行详情改为从对话和任务打开的第三层技术详情。`?panel=runs` 打开运行技术详情，`?panel=items&item=…` 打开任务并展开对应过程，`?tab=…` 由总览恢复上下文；旧设置分区 `access`、`workspace`、`limits` 继续映射到新模块。
- **记忆与资料。** 记忆正文、实例记忆和夜间整理设置位于同一入口；`memory_upkeep_enabled` 仍是夜间整理的唯一开关，且直接调用既有实例更新接口。设置页不再提供该开关。未启用记忆、自动化未批准或未声明时，投影给出稳定不可用原因；无候选时不创建运行或空修订的 M4-D 语义不变。
- **版本与交付。** 版本升到 `0.43.0.dev1`，同步 `backend/pyproject.toml`、`backend/package/pyproject.toml`、`backend/uv.lock`、`web/package.json`、`docker-compose.yml` 与 `docker-compose.prod.yml`；交付计划整体继续保持 `proposed`，不宣告 M5 退出。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 把导航、适用性和能力标签加入 `bot-instance.v1` | 契约是 Synlora 与 Plane 的冻结边界，`additionalProperties=false`；工作台解释不属于跨仓实例事实 |
| 前端继续读取角色、工具档位和 `automation_state` 推导 | 会把领域身份和状态解释复制到多个公共组件，新增领域仍要修改前端 |
| 列表逐实例读取 Plane 能力目录 | 列表与侧栏会产生多次外部读取，Plane 暂时不可达时阻断基础导航；批量只读身份与适用性，目录未加载带稳定原因 |
| 为默认目标、交付偏好新增字段或 Schema 迁移 | 当前没有语义 Owner、目录表单和真实 consumer，M5-A 不制造持久化表面 |
| 为周报、巡检分别保留公共入口条件 | 与公共骨架不识别领域的目标冲突；派发声明和能力标题由服务端提供 |
| 把运行记录继续保留为第六个主入口 | 与 UX 第一层信息架构冲突；运行属于对话和任务内的技术详情 |
| 新建独立资料区或空资料接口 | 本轮没有资料 Owner 和内容来源，空入口会虚构能力 |

## 后果

- 用户先看到对话、任务、自动化、记忆与资料、设置五个主入口；运行列表和技术事件不再占用主入口。
- 列表、侧栏、设置页和公共组件对入口、模块、能力展示和阻塞原因使用同一份服务端投影。领域能力标题来自 Plane 目录，公共组件只按数据渲染。
- 批量投影不触发外部目录读取；单实例设置读取目录失败时保留结构化 `catalog_unavailable` 原因，其余设置仍可查看。非管理员只得到「可见与可用」字段和其余模块的不可用原因。
- 周报派发表单继续可用，但挂载条件由投影响应决定；未知角色不会回退成内置领域标签。自动化编辑器事件词表保持现状。
- 默认目标与交付偏好仍不在 Bot 实例上持久化；任务和自动化只在各自运行上下文选择范围、目标与交付，没有为默认偏好新增持久化表面。

## 验证

| 验收主张 | 直接证据 | 负向案例 / 结果 | 当前结果 |
| --- | --- | --- | --- |
| 五个主入口与七组设置由投影给出，窄屏保留文字且键盘可达 | `BotWorkbenchNav`、`botWorkbench` 单测；本地浏览器夹具在 1280/1024/600/390 宽度、浅深色下走查，键盘 Enter 可切换到任务、设置和设置分区 | 移除入口过滤会显示仅人工派发的自动化入口；移除 `available` 过滤测试变红；窄屏真实 DOM 无“更多”且无横向溢出 | Passed |
| 旧深链兼容 | `botNavigation` 单测；浏览器直接打开 `?panel=runs` 与技术详情抽屉、`?panel=items&item=…` 任务过程展开、总览 `?tab=active` | 去掉映射后旧 `items`/`runs` 不能到达对应任务和详情；浏览器右键路径均到达正确位置 | Passed |
| 公共组件去身份条件 | `botWorkbench` 对公共组件源码的负向检索；`botPresentation`/`botRuns` 回归；浏览器中以非内置/空角色的能力标签路径检查 | 清理角色前缀、工具档位和内置角色判断后，未知角色只显示原标识；自动化编辑器只保留 Plane 事件键词表 | Passed |
| 仅人工派发实例无自动化入口且原因稳定 | `test_bot_workbench_projection.py`、真实 HTTP 投影测试与浏览器 1024 走查 | 恢复 `automation_state !== 'none'` 判断会错误显示自动化入口；浏览器验证主入口无自动化、设置只显示 `automation_not_declared` 与限额 | Passed |
| 能力目录、目标和强制规则来自 Plane，空目标不显示配置 | 单元/HTTP 投影测试；从本地 Plane 17.5.0 `catalog_payload` 读取并传入 Synlora 解析与组装，得到 `catalog_revision=9a022c395386cdc8e4aa644a7d68195c6ef9ed2c1e227dbcc25d56ef2916e7f7`、6 项能力，报告与科研任务字段匹配；浏览器 1280/390 走查 | 删除目录读取或过滤不可用项会丢失目录字段/原因；`target_kinds=[]` 的能力卡不显示目标要求；不可用项保留 `capability_unavailable` | Passed |
| 默认目标明确不适用 | 投影单测与浏览器能力页 | 伪造可保存字段会使用例失败；页面显示 `default_target_not_persisted` 且无编辑入口 | Passed |
| 投影可见性、批量上限、管理权限与字段收窄 | `test_bot_workbench_projection_api.py` 6 项真实 HTTP/PostgreSQL 测试：不可见单实例 404、管理越权 403、批量混入不可见 ID 被过滤、101 个 ID 被拒绝、工作区非管理员只返回可见与可用字段、模板档位展示名与目录不可达原因；团队非管理员由投影单测和组件负控覆盖 | 去掉可见性过滤会出现不可见实例；降低管理读取为可见读取会返回 200 而非 `bot_forbidden` | Passed |
| 投影不泄露凭据、提示词、记忆正文或宿主路径 | 真实 HTTP 响应探针：实例快照、通知和目录放入敏感探针后均不出现在响应；能力投影不输出 `input_schema` | 探针字符串断言失败即发现回归 | Passed |
| 记忆整理入口唯一且 M4-D 不回归 | 前端源码/组件测试；`BotMemoryPanel` 唯一开关；`test_bot_ledger.py -k "memory_maintenance or memory_toggle"` 11 项真实 PostgreSQL 通过 | 设置页恢复 `memory_upkeep_enabled` 权重会触发源码 guard；无候选时不得创建运行或空修订 | Passed |
| 冻结契约与既有行为不回归 | `test_bot_contract_schemas.py -k test_instance_serialization_matches_contract` 通过；`bot-instance.v1` 与 Plane 17.5.0 快照逐字节 JSON 相等；后端完整单测 `3444 passed, 59 skipped` | 修改 `bot-instance.v1` 会增加额外属性并使契约校验失败 | Passed（Plane 快照全量比对的既有失败另见风险） |
| 版本与文档同步 | `rg` 核对版本位置；`scripts/verify_engineering_contracts.py` 通过；`python3 -m unittest scripts.test_verify_engineering_contracts` 64 项通过；交付进度和 changelog 已更新 | 任一版本位置不一致或文档链接检查失败 | Passed |

补充执行记录：

- 后端工作台投影单元测试 `7 passed`；真实 HTTP/PostgreSQL 投影测试 `6 passed`；M4-D 记忆维护回归 `11 passed`；完整单测 `3444 passed, 59 skipped`。
- 前端 `pnpm run lint:check`、`pnpm run build` 通过；`pnpm run test:unit` 685 项中 684 项通过，唯一失败为已有的 `model_context_catalog_sync.test.js`：容器内缺少 `/backend` 路径，与本次改动无关。
- 浏览器组件夹具覆盖 1280、1024、600、390 宽度，浅色与深色主题、五入口文字与键盘切换、七组设置、能力目录、记忆整理、旧运行/事项深链、工作区只读收窄；控制台无本次新增错误。截图保存于本地 `docs/vibe/m5a-screenshots/`。
- 真实 Plane 17.5.0 目录读取与 Synlora 解析/投影命令退出码为 0；未调用真实 Plane 写接口。

### 未验证与风险

- 未验证真实模型运行、真实 Plane 事件/写入链路、M5-C 通知选择/队列/跳过原因/Worker 技术详情、M6 领域迁移，以及 92/93 部署。
- `test_vendored_schemas_match_plane_repository` 在配置 Plane 目录后仍有既有的非本切片快照漂移（`bot-automation.v1`、`bot-item.v1`、`bot-trigger.v1`、`synlora-bot-manifest.v2`）；`bot-instance.v1` 与本切片无关，且已单独核对与 Plane 17.5.0 一致。不修改冻结契约。
- 批量投影不读取 Plane 目录，使用 `catalog_not_loaded_for_batch` 说明；完整能力目录只在单实例设置投影中读取。若 Plane 目录不可达，设置页保留 `catalog_unavailable` 原因。
- 本地 Plane 17.5.0 目录探针依赖相邻真实检出，不在 CI 自动重跑；CI 通过目录解析、协议字段和不可用项的投影测试覆盖同一消费边界。
