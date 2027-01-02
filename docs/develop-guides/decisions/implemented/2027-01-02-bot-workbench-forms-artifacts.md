# Bot 工作台的目录表单、产物入口与结果适配

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_task_brief_service.py

产品要求：[通用协作 Agent Bot PRD](../../../product/bot-collaboration-agent-prd.md)
交互规范：[通用协作 Agent Bot UX](../../../product/bot-collaboration-agent-ux.md)
工程实施：[通用协作 Agent Bot 实施计划](../../bot-collaboration-agent-delivery.md)

## 问题

M5-A 已让五个主入口和七组设置由服务端投影驱动，但任务输入仍主要依赖一段自然语言：

- 用户不能在对话或自动化编辑器中查看 Plane 解析后的范围、目标、交付位置和写入边界，自动化参数表单也不能展示精确能力、必需输入和不可用原因。
- 对话、事项、运行和提案各自从结果对象中读取正文、路径与内部结构；已提交产物缺少统一打开、下载和复制引用入口，未确认的 `outputs/...` 路径容易与真实产物混淆。
- `bot-instance.v1`、`bot-collaboration.v1` 和 `bot-automation.v1` 都已冻结，表单解释、时间窗和产物入口不能直接加入这些跨仓对象，也不能做 Schema 迁移。

本记录只覆盖 M5-B：范围、目标、交付、时间窗/运行参数和写入策略的目录表单，产物入口，以及内部 JSON 只由结果适配器处理。通知成员与角色、队列与跳过原因、Worker/Run 详情属于 M5-C；领域动作与结果语义迁移属于 M6。

## 决策

### 实现方案

- **只读目录与预览入口。** `GET /api/bots/{instance_id}/task-brief-form` 返回五节目录表单，`POST /api/bots/{instance_id}/task-brief-form/resolve` 只读预览当前草稿。路由只解析参数并调用 `yuxi.services.bot_service`；`bot_task_brief_service` 读取已严格解析的 Plane 能力目录、范围/目标/交付解析接口和实例清单参数，持久化读取由 `BotRepository` 完成。
- **权限与失败关闭。** `surface=dispatch` 走可问资格校验，`surface=automation` 走实例管理资格校验；不可见实例和越权管理沿用 `bot_instance_not_found` 与 `bot_forbidden`。范围、目标或交付解析失败、版本变化、能力不可安装和参数错误都以稳定原因返回，不自动扩大范围、改目标或换目录。响应只返回白名单内的引用、显示名、状态、数量、截断、规范位置和安全原因，不返回原始 `input_schema`、凭据、提示词、记忆正文或宿主机路径。
- **五节表单。** 投影固定返回范围、目标、交付、时间窗与运行参数、写入策略五节，字段、候选和能力展示名来自 Plane 目录或服务端词表。范围选择显示命中数量、关系和截断；目标只列出当前账号有权选择的候选；交付只提供能力声明且已由 Plane 解析的位置；不可用能力和字段保留 `available=false` 与 `reason_code`。
- **时间窗与参数边界。** 共享 `TaskBrief` 不包含时间窗字段，因此本轮不修改冻结契约、不新增表或列。时间窗与运行参数复用清单已有的 `automation_defaults.params_schema`，通过既有 `params` 写入运行事项和自动化；没有声明时返回 `time_window_not_declared`。预览与保存/派发沿用同一类型、枚举、字符串长度和数值边界语义，预览返回收缩后的规范参数。已有自动化只修改参数或说明时保留其 Thread 产物引用；项目文件引用只在目标和交付均未变化时沿用，目标变化后必须重新解析，不允许用新选择静默覆盖。
- **前端表单复用。** `BotTaskBriefFields` 由对话和自动化编辑器共用，负责范围、目标、交付、时间窗/参数和写入策略的输入与解析结果展示；浏览器只消费服务端字段。提交前重新调用只读预览，再通过原派发与自动化保存入口提交 `collaboration`、`task_brief_selection` 和 `params`；自动化保存按表单选择重新解析并生成规范引用，不信任客户端自报的 Plane 交付引用，预览不替代运行前重新解析和授权。
- **结果适配器与产物卡。** `botResultAdapter.js` 集中解析 `plane-agent-result.v1`、正文、未确认路径和已提交产物。对话、事项、运行和提案组件不直接解析内部结果 JSON，统一渲染 `BotArtifactCard`。产物卡展示标题、所属项目/对话产物空间、规范位置、访问范围、版本与更新时间，只有安全 `http(s)`/站内地址才提供打开或下载；失效产物保留记录但移除动作，未确认的 `outputs/...` 与结构化相对项目路径仍只作为警告。
- **兼容与交付。** M5-A 的五个入口、七组设置、周报派发表单、M4-D 记忆整理和旧深链保持原路径；M6 之前不删除领域专用派发与结果分支，也不迁移 `bot_run_result_view`、`isInvalidBotLookAround`、`canRerunBotRun` 等运行结果语义。后续 M6-A 已迁移当前目录覆盖的报告与科研任务动作，并移除旧四处看看的结果展示与重跑分支，见 [报告与科研任务统一提案决策](./2027-01-02-bot-domain-migration.md)。版本保持 `0.43.0.dev1`，不改 Plane 仓库、冻结契约或数据库 Schema。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 把表单字段加入 `bot-instance.v1` 或 `bot-collaboration.v1` | 两个契约已冻结且 `additionalProperties=false`；表单解释不属于跨仓实例或运行事实 |
| 新增时间窗列或运行契约字段 | 当前没有独立领域 consumer，且需要迁移；复用清单参数 Owner 和既有 `params` 通路即可 |
| 前端按 Bot 角色、能力 ID 或原始 Schema 生成专用表单 | 会把领域词汇、权限解释和内部输入结构复制到公共组件 |
| 把相对路径或未确认 `outputs/...` 直接作为打开链接 | 相对路径没有文件 Owner 的提交与访问证明，会把模型计划路径伪装成产物 |
| 在公共层按报告或科研任务字段写专用卡片 | 与公共骨架不识别领域的目标冲突；领域名称由目录和结果 Owner 提供 |
| 本轮同时移除周报、巡检和预警专用分支 | 属于 M6；本轮先提供通用表单与结果呈现并保留兼容路径 |

## 后果

- 对话与自动化编辑共用同一份服务端表单投影，范围、目标、交付、参数与写入策略的适用性、展示名和原因不再散落在前端领域分支中。
- 时间窗和运行参数仍由 Bot 清单拥有并走既有 `params` 持久化；后续若共享契约正式加入时间窗，应由新的跨仓决策替换当前投影，而不是继续扩展前端解释。
- 产物入口只展示领域结果中明确提交且安全可达的版本；没有访问地址时只能复制稳定引用，不能伪造打开链接。
- 预览读取 Plane 目录与解析接口，Plane 不可达时保留结构化原因；普通自然语言派发和已有的 URL 深链不因表单投影不可用而改变。

## 验证

| 验收主张 | 直接证据 | 负向案例 / 结果 | 当前结果 |
| --- | --- | --- | --- |
| 五节表单、适用性与原因来自服务端目录 | `test_bot_task_brief_service.py` 16 项；`test_bot_task_brief_form_api.py` 7 项真实 PostgreSQL/HTTP；真实本地 Plane 17.5.0 `catalog_payload()` 读取到 `catalog_revision=9a022c395386cdc8e4aa644a7d68195c6ef9ed2c1e227dbcc25d56ef2916e7f7`、6 项能力，并通过 Synlora 表单投影校验 | 删除目录读取、原始 Schema 过滤或不可用原因断言会变红；未配置清单参数返回 `time_window_not_declared`；目录、范围和目标中的宿主路径不会进入响应 | Passed |
| 报告与科研任务两个领域由同一骨架呈现 | 浏览器夹具在对话流程选择报告能力并提交报告参数，在自动化流程选择科研任务能力并保存；真实 Plane 能力描述中的目标和交付类型均来自目录 | 本次新增的表单、产物卡与结果适配器不按报告或科研任务身份分支；替换非内置角色不会改变表单输出 | Passed |
| 范围、目标、交付预览不写入、不自动改选 | API/服务测试核对响应引用与调用参数；真实 HTTP 测试在预览后回读 `bot_items`、`bot_threads`、`bot_automations` 均为 0；目标版本变化返回 `bot_collaboration_target_changed`，目标变化后旧项目文件引用不能沿用 | 旧目标或旧交付版本变化时 `can_submit=false`，不会静默换成新版本；伪造交付引用和宿主机路径失败关闭 | Passed |
| 时间窗复用清单参数且冻结契约不变 | `test_bot_task_brief_service.py` 的参数投影与校验；浏览器报告/任务表单读取 `lookback_days` 并通过 `params` 提交；`test_bot_contract_schemas.py -k test_instance_serialization` 通过 | 去掉 `params_schema` 返回稳定原因；修改 `bot-collaboration.v1`、`bot-instance.v1` 或 `bot-automation.v1` 会使契约测试失败 | Passed |
| 已有自动化保留 Thread 产物绑定 | 服务单测验证只改参数时不重新请求 Plane 交付解析；真实 PostgreSQL 验证非 Plane 的 Thread 自动化创建、专属 Thread 绑定、无 Plane contract 和任务意图保留；人工派发的 Thread 引用绑定当前 Turn，两种契约路径都拒绝声明无人值守；自动化写入口拒绝未解析的 Plane 交付 | 把已有 Thread 交付当作非法新交付会失败；非 Plane Thread 自动化丢失意图或进入 Plane 契约会失败；伪造项目文件引用不能持久化 | Passed |
| 结果 JSON 只由适配器处理，产物入口安全 | 相关前端定向 68 项通过；前端全量单测 708 项中 707 项通过；浏览器验证已提交文件复制引用、领域对象安全打开链接、提案和回答的未确认路径警告 | 注入 `javascript:`、`file:` URI、UNC 路径、脚本地址、`~/` 路径、宿主机路径或失效产物时，打开/下载动作移除；未确认 `outputs/legacy.md` 和相对项目路径只告警、不生成产物卡 | Passed |
| 五个入口、七组设置、深链与键盘不回归 | 浏览器 1280/390、浅深色下键盘切换主入口与七组设置；`?panel=runs` 打开运行技术详情，`?panel=items&item=…` 定位任务，`?tab=active` 保留总览页签；无横向溢出，控制台无错误 | 移除旧路径映射或隐藏入口会使对应浏览器检查失败；`botItemsDeepLink` 与工作台单测保持通过 | Passed |
| 前端构建与工程契约 | `pnpm run lint:check`、`pnpm run build` 通过；后端完整单测 `3462 passed, 59 skipped`；表单 HTTP `7 passed`；工程契约脚本与单测通过；`git diff --check` 通过 | 任一新增路由脱离服务层、未登记文档链接或格式错误都会失败 | Passed |

补充执行记录：

- 后端工作台表单单测 `16 passed`；真实 PostgreSQL/HTTP `7 passed`；自动化写入口、Thread 自动化、四处看看安全约束、人工无人值守拒绝与当前 Thread 绑定相关真实集成回归 `15 passed`；合同序列化 `1 passed`；M4-D 记忆维护 `11 passed`。
- 前端全量 `test:unit` 为 `708` 项中 `707` 项通过；唯一失败是既有的 `model_context_catalog_sync.test.js`，容器内缺少 `/backend` 路径，与本次改动无关。
- 真实页面在 `web/test/browser/bot-brief-form.fixture.js` 上验证 1280/390、浅色/深色、五个主入口与七组设置的键盘路径、无横向溢出、报告/科研任务两种表单、Thread 默认交付、产物打开/复制、未确认路径和 `?panel=runs`、`?panel=items&item=…`、`?tab=active` 旧深链；控制台无本次错误。截图保存在本机被忽略的 `docs/vibe/m5b-screenshots/`。
- 真实 Plane 写入/事件流、真实模型运行和 92/93 部署未验证；M5-C 由后续决策记录承接，M6 尚未开始。
