# 工作区 Bot 配置统一到 Synlora

状态：implemented
类型：architecture
Owner：backend/package/yuxi/services/bot_workspace_service.py

## 问题

工作区 Bot 的模板、实例设置、自动化、记忆与工作区访问分散在 Plane 和 Synlora 两套界面。Plane 同时承担业务页和配置页，形成第二套管理入口；工作区上架、暂停、恢复和下架又分别修改 Synlora 实例与 Plane 绑定，跨服务中断时可能出现“绑定已撤销但实例仍可运行”或重复创建实例。

## 决策

Synlora 成为 Bot 配置的唯一界面：Bot 侧栏、模板库和实例设置负责定义、运行配置、自动化、记忆与工作区访问。Plane 只保留事项、决策、运行状态、取消当前任务和白名单跳转。

Plane 继续作为工作区成员、管理员资格、绑定、授权与审计的权威来源。Synlora 浏览器请求先由 Synlora 从账号关联解析 Plane 身份，再使用服务凭据调用 Plane 的管理视图与命令端点；每次写操作都由 Plane 重算实时管理员资格。

工作区绑定新增 `REVOKING` 状态。上架分两阶段：Synlora 创建不可运行实例，Plane 建立 `PENDING` 绑定，Synlora 激活实例后 Plane 再转 `ACTIVE`。下架分三阶段：Plane 先转 `REVOKING` 阻断新运行，Synlora 暂停实例，Plane 再转 `REVOKED`。所有命令携带稳定 `request_id` 与 `expected_revision`，Plane 以命令账本保证幂等，Synlora 以 `bot_workspace_operations` 记录同一操作编号的跨服务阶段。

工作区邮件、Webhook 与 Bot 投递开关归入 Plane 工作区通知设置，个人接收偏好归入账户通知设置；Synlora 只保留收件人、升级与提醒频率。Synlora 原生 Bot 更新接口拒绝直接修改 `plane_workspace`、`ask_scope`、`ask_user_ids`、工作区可见性与工作区实例状态。

### 实现方案

Plane 新增 `bot_bindings` 服务，提供可管理工作区、管理视图、有效成员和命令执行；`ResearchBotBindingCommand` 记录 `(workspace, request_id, action)` 的幂等结果，审计元数据携带同一操作编号。Plane 服务端点为 `/api/research/synlora/bots/workspaces/`、`.../management/` 与 `.../commands/`，由现有服务令牌和 `X-Plane-User-ID` 鉴权。

Synlora 新增 `bot_workspace_service`，负责两阶段上架、三阶段下架、改范围、暂停、恢复和操作追踪；`plane_bot_client` 增加管理视图与命令调用；`bot_workspace_operations` 记录请求哈希、阶段、Plane 版本、请求意图和结果。Bot 设置新增工作区面板，模板库增加「上架到工作区」，Bot 总览增加「可管理」视图。

同一工作区的另一名实时管理员可以沿用原编号完成未完成操作；每次重放都先回到 Plane 重新校验管理员。失去管理员身份的绑定所有者只能读取自己的单条绑定，Plane 对该响应固定移除成员名单和可执行动作。请求摘要只绑定动作业务意图，界面恢复时同时带回原编号、原期望版本和未应用的范围请求。

## 替代方案

- 保留 Plane 的 Bot 管理页并让 Synlora 只负责运行：会继续维护两套配置入口和两套权限语义，不符合统一入口目标。
- 让 Synlora 直接写 Plane 绑定表或接受浏览器提交的 Plane 用户身份：绕过 Plane 的实时成员与管理员校验，权限边界不成立。
- 用单阶段上架/下架：跨服务中断会暴露未完成绑定或让已撤销实例继续运行。
- 只依赖 Synlora 实例状态判断可用性：无法覆盖 Plane 绑定被撤销、工作区能力关闭或管理员失去身份的情况。

## 后果

Plane 的 Bot 业务页不再提供设置、自动化和记忆表单；旧 `management?tab=research&section=bots` 地址经门户鉴权转到 Synlora 工作区管理视图。缺少账号关联时返回 Plane 内说明和智能体配置入口。

工作区 Bot 不能在 Synlora 改回个人或团队实例；需要其他可见性时保留原实例并新建独立实例。已下架实例保留历史，重新上架复用原实例。

新增持久状态：Plane 绑定 `REVOKING`、Plane 命令账本、Synlora 操作账本。两者都保留操作编号，便于对账未完成操作。

失去管理员身份的 Bot 所有者仍可查看自己的工作区绑定和「当前不是实时工作区管理员」状态，但不会得到完整成员名单或任何写操作。

## 验证

- Plane 真实 PostgreSQL 定向回归 105 项通过：覆盖命令幂等、实时管理员校验、跨管理员接续、只读所有者、失效成员拒绝、`REVOKING` 阻断、MCP 工作区命令恢复、旧 bind 拒绝、通知渠道与工作区通知策略。
- Synlora 真实 PostgreSQL 与相关单测 128 项通过：覆盖两阶段上架、三阶段下架、响应丢失后复用原编号、跨管理员接续、范围请求意图恢复、只读视图与路由边界。
- Plane 前端：`check:types`、Bot/总览/管理页/通知设置/助手面板 144 项定向组件测试通过，另有 12 项已迁移旧功能测试跳过。
- Synlora 前端：`lint:check` 与 `build` 通过；完整单测 511/512，通过项包含新增的工作区管理回归；唯一失败是范围外既有 `model_context_catalog_sync.test.js` 在容器内读取缺失的宿主路径 `/backend/...`。
- Edge 浏览器夹具：模板库进入工作区上架、无管理员只读状态、响应丢失后继续暂停和继续保存提问范围均通过，确认复用原编号与原期望版本，控制台错误 0。
- rebase 到最新 `develop` 后复跑：Plane 定向后端 148 项通过，`makemigrations db --check --dry-run` 无变更，`0351`/`0352` 在 `0350` 之上实际迁移成功；Plane Web 类型检查与 144 项定向组件测试通过；Synlora 单元 42 项通过（1 跳过）、真实 PostgreSQL 集成 112 项通过，另 1 项既有主对话投影 `MissingGreenlet` 失败与本改动无关。
- 未验证：真实 92 双服务联调、实际进程终止注入、Firefox / Safari、真实触屏与读屏设备。
