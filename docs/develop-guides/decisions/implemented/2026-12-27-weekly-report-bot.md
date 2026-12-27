# 专用周报 Bot 接入既有周报 MCP

状态：implemented  
类型：feature  
Owner：backend/package/yuxi/agents/presets/plane_automation/weekly_report.py
日期：2026-12-27

## 问题

课题巡检只会判断周期报告是否逾期，不会生成周报。个人周报已经由 Plane 的独立授权、不可变提案、正式快照和审计拥有；常驻 Bot 需要复用这条链路，不能另建正文存储或让模型直接调用报告内部写接口。

## 决策

1. 新增代码拥有的 `plane-weekly-report` 预置与 `research.weekly_report` 保留角色，只发布 `dispatch`，不提供无值守自动化。
2. `action` 参数固定为 `read`、`save_draft`、`submit`，默认 `save_draft`；只有人工派发显式选择 `submit` 才能正式提交。
3. Plane 在 `authorize-run` 内按动作签发一小时内有效的独立 `ReportAgentGrant`，随可选 `weekly_report` 响应块返回；通用 `plane_mcp` 与周报授权互不扩权。
4. Synlora 只把周报令牌写入带 TTL 的 Redis，不写入 `AgentRun.origin_metadata`、事项、事件或日志。运行终态沿用既有 `settle`，同时撤销通用连接与周报 grant。
5. Bot 只装配 `get_weekly_report_context`、`prepare_weekly_report_operation`、`get_weekly_report_operation` 与按动作可用的 `execute_weekly_report_operation`。`execute` 继续走工具审批。
6. 正文必须来自用户工作说明或本次授权可见的材料；不足时提问，不编造。最终事项输出 `plane-agent-result.v1` 的 `report.markdown`，正式报告仍以 Plane 报告记录与快照为准。
7. Bot 运行 grant 不进入个人周报连接列表，也不占用户手动连接的十个名额；记录保留以支撑操作外键与审计，结算撤销并清空密文。

### 实现方案

Synlora 预置只声明人工入口与两个扁平参数，Plane 在 `bot_authorization.authorize_run` 识别保留角色并签发短期 `ReportAgentGrant`。授权响应把周报令牌单独放在 `weekly_report`，Synlora 分离持久化元数据与 Redis 凭据，worker 只构造固定四个 MCP 工具，并把执行名登记到 `HumanInTheLoopMiddleware`。`settle_run` 按 `allowed_mcp_ids` 找到同一运行的周报 grant，撤销并清空密文。

## 替代方案

- 让通用 Plane MCP 直接写周报：需要把独立周报授权并入统一连接，扩大现有权限边界，不采用。
- 给 Bot 配置用户手动创建的长期周报连接：需要额外选择、轮换和跨用户隔离机制，且权限期限超过单次运行，不采用。
- 新建周报正文表或由模型调用内部 workflow：形成第二套事实 Owner，破坏 revision、快照与恢复语义，不采用。

## 后果

兼容新增可选响应块，旧 Plane 与旧 Synlora 不受影响；新预置需要两端同时升级。无数据库 schema 迁移。周报 grant 仍使用既有保守事务屏障，单次运行可能等待相关表锁；该代价换取 revision 与正式快照一致性。

## 验证

- `test_weekly_report_bot.py` 覆盖预置、人工派发装配与令牌隔离；`test_plane_mcp_client.py` 覆盖专用请求头、工具白名单与缺令牌失败关闭。
- 全量 unit `3196 passed / 59 skipped`，覆盖预置发现、旧 Bot 无值守装配与协议 Schema；审批测试确认执行工具被真实 HITL 拦截、准备工具不被拦截，实例设置为 `always_trust` 时仍强制默认审批。真实 PostgreSQL 结果信封回归覆盖无效报告失败收敛与有效报告完成。
- Plane 真实 PostgreSQL 契约覆盖默认草稿、显式正式提交、只读、无值守拒绝、重放、连接列表隔离、结算撤销与正式快照；两端 Schema 快照一致。
- 93 已按授权备份并部署 `0.26.0.dev1`，配合 Plane `15.4.1` 完成真实链路：个人实例 `75b36632-fb76-4a5c-9cd1-8f21f415288d` 默认生成 `DRAFT`，显式提交后生成 `SUBMITTED/v1`；两次运行各经过一次真实工具审批，`readback=verified`，同键重放不重复，grant 与 MCP 连接全部撤销并清空周报密文。真实链路 `34/34`、浏览器 `103/103`、控制台错误 `0`。完整备份、部署与查询证据由 Plane 的 `docs/verification/weekly-report-bot-93-20261227/README.md` 记录拥有；M4 一周观察窗口仍未结束。
