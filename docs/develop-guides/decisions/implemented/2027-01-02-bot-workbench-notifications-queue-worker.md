# Bot 工作台的通知选择、待启动队列与 Worker 技术详情

状态：implemented  
类型：feature  
Owner：backend/package/yuxi/services/bot_notification_service.py

产品要求：[通用协作 Agent Bot PRD](../../../product/bot-collaboration-agent-prd.md)
交互规范：[通用协作 Agent Bot UX](../../../product/bot-collaboration-agent-ux.md)
工程实施：[通用协作 Agent Bot 实施计划](../../bot-collaboration-agent-delivery.md)

## 问题

M5-A 与 M5-B 已统一工作台入口、设置投影、目录表单和产物入口，但通知与执行排障仍依赖原始值：

- 通知设置只允许用逗号输入角色标识，没有 Plane 当前成员与角色目录；实例契约虽然允许具体成员，Synlora 的实例通知解析仍拒绝 `users`。成员退出或失去资格后，启用者看不到当前解析结果和跳过原因。
- 容量不足的运行启动停留在 `bot_outbox_calls(kind=start_run)`，事项状态为 `PLANNED`。运行列表只读取已有 `AgentRun` 的事项，技术详情也没有待启动原因、重试次数或下次尝试时间。
- Run 详情只展示业务事件和少量标识；真正的 Worker 执行历史在 `agent_run_attempts`，包含 attempt 序号、owner、heartbeat、lease、outcome 和稳定错误分类，当前没有只读投影。

本决策只覆盖 M5-C。领域结果语义和现有专用分支迁移属于 M6；通知渠道、新 Schema、Plane 仓库改动和冻结契约改动均不在范围内。

## 决策

### 实现方案

- **通知目录与当前解析。** `GET /api/bots/{instance_id}/notification-settings` 返回管理者可见的 Plane 通知选择器目录、当前收件人与资格跳过原因；`POST /api/bots/{instance_id}/notification-settings/resolve` 只读预览待保存选择。路由只解析参数并调用 `bot_notification_service`；服务先执行 Synlora 实例管理资格，再通过 `bot_collaboration_client` 严格消费 Plane `plane-bot-notification-directory.v1` 的成员、角色、选择器和解析协议。响应只保留成员标识与展示名、选择器、当前收件人、稳定状态和原因，不返回 service token、Cookie、Prompt、头像或宿主路径。Plane 的解析接口不解析 `include_owner`，因此投影不声称启用者已具备资格；该偏好仍在保存配置中，投递时由 Plane 复核。
- **具体成员与冻结契约兼容。** `bot-instance.v1` 已允许实例通知使用 `users` 与 `user_ids`，声明默认值仍只允许启用者、可问范围和角色。`bot_manifest.py` 把声明默认值与实例覆盖值分开解析：声明词表保持不变，实例解析按现有实例契约接受 `users`、规范化 UUID 并拒绝重复成员；不修改 `bot-instance.v1`、`synlora-bot-manifest.v2` 或 Plane 仓库。有效配置按模式原子合并并校验：声明默认角色与实例 `users` 覆盖不混用，切换模式时丢弃不适用的旧选择字段，避免本地保存成功而 Plane 绑定持续拒绝。
- **事项级跳过原因。** `GET /api/bots/items/{item_id}/notification-settings` 仅实例启用者或实时管理员可读，以当前事项为上下文调用 Plane 解析保存的收件人/升级选择，返回当前命中成员与每个被跳过成员的稳定原因。服务先按 `for_manage=True` 加载实例，工作区启用者与实时管理员即使不在 `ask_scope` 内也可读；角色没有事项上下文时保留 `needs_context`，不猜测收件人。事项正文和冻结 `bot-item.v1` 不变。
- **待启动队列。** `BotRepository.list_queued_start_items` 以有上限的查询连接 `PLANNED` 且尚无 Run 的事项与 `runstart:{item_id}` 外呼记录；`bot_execution_projection_service` 投影等待原因、尝试次数、下次尝试时间和稳定错误码，通过 `GET /api/bots/{instance_id}/execution-queue` 返回。仅已知容量码显示“等待执行容量”，未知错误使用通用重试原因；响应不包含排队载荷、意图、Prompt 或内部错误正文；队列上限为 100。没有持久外呼记录时不会按 `PLANNED` 字符串虚构队列项。
- **Worker 与 Run 技术详情。** `GET /api/bots/items/{item_id}/execution-detail` 返回该事项的待启动队列、Run 时间与稳定失败分类，以及 `AgentRunRepository.list_recent_run_attempts` 从数据库有界读取的最近 100 条不可变 attempt。attempt 只投影序号、Worker 稳定身份前缀、开始/心跳/lease 到期/结束时间、outcome 与稳定错误分类；不返回 `error_message`、模型输入输出、token usage、manifest、Prompt 或事件原文。接口最多返回最近 100 条 attempt，并显式标记更早记录被截断。
- **前端呈现。** 设置页「通知与升级」用可搜索的成员与角色标签选择器替换逗号输入，消费服务端目录与解析结果，展示当前收件人和跳过原因；保存前重新解析已修改选择，发现成员失去资格或必选列表为空时保留原选择并阻止保存，要求移除后重试，不自动替换。事项展开和运行技术详情复用 `BotExecutionDetails`，展示等待执行、下次重试、Worker attempt、lease 与稳定错误分类；运行抽屉增加待启动队列入口。启用者与管理员均可加载事项通知投影。前端不在主界面显示内部原因码，不按状态字符串或当前时间推导结论，也不展示未经 Plane 解析的启用者资格承诺。
- **边界与兼容。** 不新增表、列或配置项，不修改冻结契约、Plane 仓库或领域结果语义。既有五个入口、七组设置、旧深链、`?panel=runs`、`?panel=items&item=…`、`?tab=…`、M4-D 记忆维护和当前运行结果判断保持原路径。版本继续使用 `0.43.0.dev1`。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 把通知目录、跳过原因、队列或 attempt 字段加入 `bot-instance.v1`、`bot-item.v1` 或 `bot-run.v1` | 这些是冻结跨仓契约；解释性投影不属于业务对象事实 |
| 由前端维护成员列表或按当前时间猜测成员是否仍有资格 | Plane 拥有工作区成员、角色关系与投递资格，前端副本会漂移并制造替代收件人 |
| 成员失去资格时自动改投同角色的其他成员 | 产品要求跳过该选择器并保留原因，不能扩大收件范围 |
| 为自动化跳过原因或队列进度新增数据库列 | 当前持久 Owner 已分别拥有外呼记录、事项事件和 attempt 历史，读取它们即可投影 |
| 展示 `AgentRunAttempt.error_message` 或 outbox 原始载荷以方便排障 | 这些字段可能含 Prompt、模型输出或宿主路径；技术详情只需要稳定分类与时间事实 |
| 把待启动事项伪装成已有 `run_id` 加入运行列表 | Run 尚未创建，伪造 ID 会破坏 Run/Item 身份和事件归属 |

## 后果

- 启用者可在设置和事项上下文查看当前收件人及失效成员的跳过原因；其他管理者可看到同一投影，非管理者不能读取目录或跳过记录。
- 待启动队列和 Worker 技术详情直接读取外呼与 attempt 事实，不创建第二套队列或执行状态；repository 侧与响应侧都由 100 条队列/attempt 上限约束，超限 attempt 保留最新记录。
- Plane 通知目录没有分页协议，Synlora 将超过 1000 名成员的目录按结构化不可用处理，不静默截断；投递时仍由 Plane 重新复核资格，页面解析不是冻结名单。
- 自动化调度跳过原因没有独立持久字段，本次不新增 Schema，也不在读取时按当前容量猜测历史原因；通知跳过原因与待启动队列分别由 Plane 解析和持久外呼事实拥有。
- Worker owner 只展示稳定身份前缀，隐藏每次 attempt 的随机 token；原始错误正文不进入浏览器。`include_owner` 只作为保存偏好，不在解析投影中承诺当前可投递资格。

## 验证

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
|---|---|---|---|---|---|
| 通知设置提供成员、角色与启用者选择，失效成员显示稳定跳过原因且不改投 | 逗号手填角色；失效成员消失后偷偷换人 | Plane 通知目录/解析、`bot_notification_service` | `test_bot_collaboration_notification_client.py` 3 项、`test_bot_notification_service.py` 5 项；真实 PostgreSQL/HTTP `test_bot_notifications_execution_api.py` 3 项；`botNotificationSaveGuard.test.js` 真实组件保存阻断测试；浏览器通知设置搜索、标签移除与跳过原因走查 | 把失效成员替换成同角色其他人、隐藏 skipped、目录重复/1001 个唯一成员越界、或用错误协议版本时测试变红；绕过保存前解析会调用更新接口并使组件测试失败 | Passed |
| 实例通知接受具体成员且有效配置可直接被 Plane 绑定 | 为支持 `users` 修改共享契约、声明默认值被扩大，或默认 roles 与 users 覆盖混合 | `bot_manifest.py`、`bot_service.py`、`bot-instance.v1` | `test_bot_notification_config.py` 9 项覆盖声明默认值与实例覆盖分离、UUID 规范化、重复/非法组合、模式切换原子合并及最终有效配置；`test_bot_contract_schemas.py` 9 项通过、1 项因未配置 Plane 目录跳过；`bot-instance.v1` 与本地 Plane 17.5.0 快照 JSON 相等；`git diff --exit-code -- backend/test/data/bot-contracts` 通过 | 声明默认值接受 `users`、实例拒绝 `users`、有效配置同时含 roles/user_ids 或修改快照时用例失败 | Passed |
| 事项级通知投影只向启用者/管理员显示当前命中与跳过原因 | 工作区启用者或不在 ask_scope 的实时管理员被误拒；非管理者读取选择器；角色无上下文时猜测收件人 | `bot_notification_service`、Plane 解析 | 真实 HTTP 事项通知接口覆盖团队实例所有者/非管理者，以及工作区启用者、实时管理员和非管理者，后者 403；`test_bot_notification_service.py` 角色 `needs_context` 用例；浏览器事项展开显示跳过原因 | 把权限前移到 ask_scope 可见性、去掉管理资格检查、把 `needs_context` 解析为任意成员或泄露成员资料时失败 | Passed |
| 待启动队列来自持久外呼事实并包含稳定等待原因与重试事实 | 从状态字符串推断等待原因；未知异常伪装成容量等待；队列隐藏或泄露意图/Prompt | `BotRepository`、`bot_execution_projection_service` | 真实 PostgreSQL/HTTP 创建 `PLANNED` 事项与 `start_run` 外呼后回读队列，删除外呼后队列消失；服务单测验证载荷/意图、宿主路径不进入响应，未知错误返回通用重试原因；`test_bot_execution_projection_service.py` 5 项覆盖原因映射、脱敏与上限 | 删除外呼记录仍显示等待、未知错误显示容量原因、把失败显示成业务审批、或响应含 `payload`/`intent` 时失败 | Passed |
| Run 技术详情展示不可变 Worker attempt 且不泄露内部正文 | 只显示最终状态；返回最旧 100 条而隐藏最新失败；数据库无界读取；读取 `error_message`、模型输入或 token usage | `AgentRunRepository`、`bot_execution_projection_service` | 真实 PostgreSQL/HTTP 写入 101 条 attempt 后只返回 2–101 条、标记截断并回读最新 Worker/heartbeat/lease/outcome；`test_bot_execution_projection_service.py` 5 项验证 repository 限量参数与脱敏 | 去掉 attempt 查询、按可变 Run 状态重建历史、截断成最旧 1–100、或返回原始错误正文时失败 | Passed |
| 权限、上限与失败关闭正确 | 越权管理返回 200；无界读取尝试或队列；Plane 不可达伪装成功 | Synlora 可见性、repository 上限、Plane 协议 | 不可见实例 404、越权管理 403、队列 500 限额归一为 100、目录 1001 个唯一成员被拒绝、repository 最近 attempt 限量；客户端协议版本/字段/选择器/跳过成员负向测试 | 去掉管理校验、提高上限或接受未知协议字段时测试变红 | Passed |
| 既有工作台、深链、记忆维护与运行结果语义不回归 | 新抽屉破坏深链；队列改造改变 rerun 或记忆维护 | 既有工作台、M4-D、`botRuns.js` | `botNavigation`、`botItemsDeepLink`、`botOverview`、`botRuns`、`botWorkbench` 定向回归通过；`test_bot_ledger.py -k "memory_maintenance or memory_toggle or successive_notification_deltas"` 12 项通过；真实浏览器覆盖 `?panel=runs` 与 `?panel=items&item=item-queued` | 旧深链落错入口、记忆无候选创建运行、`canRerunBotRun` 结果改变时失败 | Passed |
| 窄屏、键盘、浅深色与构建满足 Web 规范 | 成员选择只能鼠标操作；窄屏横向溢出；仅颜色表达跳过状态 | Web 组件与样式 | `pnpm run lint:check`、`pnpm run test:unit`（714 项中 713 通过，唯一失败为既有 `/backend` 路径缺失的 `model_context_catalog_sync.test.js`）、`pnpm run build`；Chromium 1280/390、浅色/深色 123 项检查，含键盘移除/添加成员与角色、运行抽屉、事项队列和失效成员保存阻断 | 去掉可访问标签、把跳过原因只放颜色或隐藏入口时浏览器检查失败 | Passed |

补充执行记录：

- 后端完整单测：`3480 passed, 59 skipped`（退出码 `0`）；新增通知/执行定向单测 `30 passed`；真实 PostgreSQL/HTTP 通知与执行投影 `3 passed`；工作台投影与任务简报表单回归 `13 passed`；M4-D 记忆维护与通知合并回归 `12 passed`。
- 前端全量单测：`714` 项中 `713` 项通过（退出码 `1`）；唯一失败是既有的 `model_context_catalog_sync.test.js`，原因是容器内缺少 `/backend` 路径。`botNotificationSaveGuard.test.js` 真实挂载设置组件，验证失效成员选择在保存时触发服务端解析、阻止 `updateInstance`；`pnpm run lint:check` 与 `pnpm run build` 均退出码 `0`。
- 真实 Chromium headless 走查：1280/390 宽度、浅色/深色，共 123 项检查；包含 120 项布局/键盘/通知/队列/Worker/深链检查，以及保留失效成员修改通知设置时保存被阻止、显示“不会改投其他人”且未调用 `updateInstance` 的 3 项负控；控制台无错误。截图保存在本机被忽略的 `docs/vibe/m5c-screenshots/`。
- `PLANE_CONTRACTS_DIR` 下全量 vendored 快照比对仍会遇到既有非 `bot-instance.v1` 快照漂移；本次没有修改任何契约快照，`bot-instance.v1` 与 Plane 17.5.0 当前快照 JSON 相等。
- 真实 Plane 通知目录/解析 HTTP 投递、真实模型运行、独立 Worker 进程与 92/93 部署未验证；Plane 协议字段以只读源码核对及严格客户端契约测试校准。
