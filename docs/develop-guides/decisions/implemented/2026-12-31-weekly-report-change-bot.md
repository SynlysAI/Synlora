# 周报变更的专用 MCP 与 Bot 接入

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/presets/plane_automation/weekly_report.py

## 问题

周报 Bot 只能读取上下文、保存草稿和正式提交。周报周期误选或需要作废时，个人 MCP 与 Bot 都没有
安全的恢复入口；直接把删除或改期授予通用 MCP、允许模型批准申请，或让自动化无值守执行，都会扩大
权限并绕过 Plane 的审阅与作废流程。

## 决策

周报变更继续由 Plane 的统一治理服务拥有，专用 MCP 只有在凭据显式包含 `change_reports` 时才暴露
预览、申请、查询和撤回工具，不暴露批准接口。Bot 只能人工派发，派发参数明确给出
`change_period`/`void` 的来源周期及目标周期；Plane 在签发一小时周报 grant 前先校验占用与修订，
并把报告、来源、目标、期望修订和固定 `client_request_id` 绑定到该 grant。无提交历史的草稿自动生效，
有提交历史的报告只创建 `PENDING` 申请，进入 Plane 审批中心由独立审阅人处理。

### 实现方案

- Plane `report_governance` 拥有预览、原子映射、作废、审阅和撤回状态机；周报 MCP 与 Bot grant 复用
  同一服务，不复制规则。
- Plane `weekly_report_operations` 暴露预览、申请、查询和撤回；`weekly_report_policy` 将 scope 收窄到
  单个报告计划，Bot 不能换报告、目标周期或客户端申请键，也不能撤回已提交的申请。
- Synlora 预置增加 `change_period`、`void` 参数；`plane_mcp_client` 只装配 Plane 返回的固定工具，
  `tool_approval` 对申请与撤回强制执行人工确认，`bot_run_service` 将审批期限绑定到周报 grant，
  并把精确变更摘要投影到 Dock 审批卡；变更工具的 prompt 与描述明确 items 使用 `source_period_key`、
  `target_period_key` 与 `expected_revision`，避免模型猜错字段。Dock 的主对话只为周报 Bot 显示动作、来源/目标周期与说明字段，
  默认仍是保存草稿，周期纠正和作废必须先通过该表单明确传入参数。
- 存量 `plane-weekly-report` 智能体的旧人设通过 `superseded_system_prompts` 在下次启动时自动升级；
  存量 Bot 实例的 `manifest_snapshot` 仍固定在旧修订，需要升级定义修订后才会包含 `change_period` / `void` 参数，新建实例直接使用新声明。
- 周报正式作废只软删除并保留快照、审阅、回执和业务引用；MCP 与 Bot 不提供硬删除或恢复入口。

## 替代方案

- 把变更工具加入通用 MCP：拒绝，会绕过周报独立 opt-in 与专用令牌范围。
- 允许 Bot 调用批准接口或一次派发自动完成迁移：拒绝，模型不能成为审批人，且自动化不得执行敏感变更。
- 只依赖工具审批卡但不绑定目标：拒绝，批准前报告或目标变化会使用户确认的并非实际变更。
- 为删除正式报告增加硬删除：拒绝，会破坏审计、快照、附件和业务引用。

## 后果

- 现有个人周报连接不会自动获得变更能力；用户必须新建或显式选择 `change_reports`。
- 每次周报 Bot 变更运行只对应一份报告和一个目标，批量互换或组合操作仍通过个人 MCP/网页完成。
- 周报 Bot 的 Dock 主对话会多出周报动作与周期字段；其他 Bot 不显示这些字段，普通周报对话仍默认保存草稿。
- 有提交历史的周报会产生待审申请和审批中心记录，不会在 Bot 运行内立即完成。
- 变更动作仍只支持人工派发，自动化参数和非人工运行会被 Plane 拒绝。

## 验证

- Plane 周报 MCP 与 Bot 契约：`test_weekly_report_agent.py`、`test_weekly_report_bot.py`，覆盖 opt-in、
  目标占用、blocker、固定 scope、单次申请、待审、撤回、无批准工具和无值守拒绝；目标集合 `72 passed`。
- Plane MCP 连接目录与冻结契约：`test_mcp_connection_settings.py`、`test_weekly_report_body.py`，
  覆盖完整目录、旧授权不可用说明和 `SCHEMAS` 快照；`73 passed`。
- Synlora 周报 Bot、Plane MCP 客户端、契约快照、Bot 纯逻辑与兼容层：`127 passed / 1 skipped`。
- Synlora Web 全量 `test:unit`：`648 passed`；周报动作表单在 `bot-workspace` 夹具的真实 Chromium 页面中
  完成切换、填写与发送，派发载荷为固定的 `change_period`、大小写规范后的来源/目标周期、原因代码和说明；
  390px 深色视口无横向溢出，发送成功只调用一次派发并清空周期输入。
- 2026-12-31 已在 92 测试机部署验证（Plane 17.3.0 + Synlora 0.37.0.dev1）：草稿自动生效、互换、撤回重提、独立审阅、作废/恢复、专用 MCP opt-in、Bot change_period/void 与 HITL、Dock 表单和审批中心 UI 均通过真实浏览器/接口验收；存量周报 Bot 实例已升级到定义修订 b25bb0fe；测试中暴露并修复了 preview/request 字段提示不足、结果信封未转义换行与审批中心 i18n 占位符问题。未部署 93，未修改 93 生产数据。
