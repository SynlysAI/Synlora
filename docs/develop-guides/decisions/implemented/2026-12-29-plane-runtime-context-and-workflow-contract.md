# Plane 交互式周报、页面帮助与评估工作流契约

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/plane_session_compat_service.py

相关行为由 `services/plane_context_service.py`、`agents/buildin/chatbot/graph.py` 与 Plane 仓库的 `research/services/agent_page_context.py`、`weekly_report_policy.py`、`stage_evaluation_agent.py`、`mcp/reading.py` 共同拥有。

后续：阶段评估的第三轮紧凑输出/材料并发已升级到 `stage-evaluation.v3` 与 `stage-evaluation-output.v3`，v2 记录继续只读兼容；新观测与并发边界见 [阶段评估模型墙钟与 Plane 材料读取观测](./2026-12-29-stage-evaluation-observability-and-bounded-tools.md)。

## 问题

- 93 生产分析显示，用户常在周报看板询问改期、撤回、提交和可见性，但周报 MCP 令牌此前只随常驻 Bot 运行签发，普通交互会话无法使用个人周报连接。
- 普通会话的页面上下文只有摘要与资源列表：没有 Plane 拥有的版本化帮助事实，也没有周报看板/详情的可见报告快照，模型只能凭页面名称猜测权限与流程。
- 阶段 3 固定评估逐份调用 `plane_read_resource` 读取材料（约 15 次/次评估），输出重复抄写固定判据标题；会话/运行契约中也没有可审计的 workflow、输入版本与输出契约版本。

## 决策

### 实现方案

- Plane 将页面上下文升级为 `agent-page-context.v2`，附带 `plane-page-help.v1` 能力/规则说明与周报看板/详情快照；报告列表继续经 `visible_reports_queryset` 按服务端可见性矩阵裁剪，不可见报告不进入摘要或焦点。Synlora 只将 `help` 渲染为数据，不硬编码产品规则。
- 周报看板/详情页面上的 Agent Dock 交互运行复用当前用户最近的有效个人周报连接：Plane 生成不含令牌的 `weekly_report` 运行块，令牌只经 `X-Plane-Weekly-Report-Token` 请求头进入 Synlora 并写入既有 Redis 键，不进入 `origin_metadata`。运行块地址必须等于签名上下文 `issuer` 与当前工作区周报 MCP 地址；`submit_agent_request` 在请求持久化提交后、`enqueue_agent_run` 前调用 `before_enqueue` 回调写入令牌，被拒绝或未派发的请求不覆盖线程令牌。Synlora 在普通会话叠加周报工具；`execute_weekly_report_operation` 始终进入人工审批；Bot 运行继续使用既有封闭工具面。`/research/reports/summary` 单独建模为 `research_reports_summary`，不自动挂载交互式周报工具面，帮助中说明看板读取权限。
- 固定评估运行携带版本化 `workflow` 契约：`workflow_key=stage_evaluation`、`workflow_version=stage-evaluation.v2`、`input_version`（材料指纹）与 `output_contract_version=stage-evaluation-output.v2`；Plane 写入会话 assembly 与事件，Synlora 写入运行元数据并渲染到提示词。
- `plane_read_resource` 新增 `resource_ids` 批量分支（≤10 项、总字符预算、未完整条目返回 `next_call`）；评估提示词优先一次批量读取同阶段材料，再单项续读。
- 评估输出允许省略 `criteria[].title`；Plane 始终按 `code` 写入 `CRITERIA_TITLES`（忽略模型提供的标题）；保持最多一次格式修复与 `evaluation_invalid_output` / `evaluation_empty_output` 等稳定错误码。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 让普通会话直接读取用户的长期连接明文或新建一个通用周报连接 | 会扩大凭证暴露面；复用用户已有连接的授权动作，令牌按运行传入并只进 Redis 更可控。 |
| 在 Synlora 提示词里硬编码周报状态与权限规则 | 产品规则由 Plane 拥有；页面帮助无法随 Plane 版本同步，容易给出过期建议。 |
| 评估时把全部材料正文预先塞进提示词 | 输入长度不可控且破坏输入指纹边界；批量读取保留按需续读和证据缺口记录。 |
| 为批量读取新增独立 MCP 工具 | 会扩张冻结工具目录与连接域；在既有 `plane_read_resource` 上增加严格分支即可复用 ACL 与审计。 |

## 后果

- 只有在周报看板/详情路由且用户拥有有效个人周报连接时，普通会话才获得周报工具面；运行元数据不包含令牌，连接撤销后后续调用由 Plane 实时拒绝。
- 页面帮助以 `plane-page-help.v1` 独立版本化；Plane 可单独迭代帮助内容而不改变页面快照结构。
- 评估运行、修复运行与事件都带同一 workflow/input 版本；旧评估记录与既有输出（含 `title`）保持兼容。
- 批量读取只返回总字符预算内的正文（响应体不超过 24000 字符契约）；`complete=false` 的条目必须按 `next_call` 单项续读，不能把截断内容当作全文。

## 验证

- Plane：`test_agent_dock_context.py` 验证周报看板/详情只展示可见报告、帮助版本化、汇总页单独建模与页面作用域；`test_weekly_report_agent.py` 验证个人连接复用并排除撤销/过期/Bot 关联授权；`test_agent_runtime_v1.py` 验证周报令牌仅进请求头。
- Plane：`test_stage_evaluation_material_reads.py` 验证批量读取、`next_call`、10 项 × `max_chars=16000` 不超 24000 输出上限及非法形状拒绝，并验证评估提示词使用新读取契约；`test_research_chain_stage_approvals.py` 验证 compact criteria 补齐/覆盖固定标题、workflow 契约与修复运行 `input_version`。
- Plane：`test_unified_mcp_catalog.py` 验证更新后的冻结 `plane_read_resource` 契约；`test_weekly_report_bot.py` 与 `test_agent_dock_context.py` 全量通过。
- Synlora：`test_plane_mcp_client.py`、`test_plane_session_compat_service.py`、`test_weekly_report_bot.py`、`test_plane_compat_router.py` 共 124 项通过；`test_agent_request_queue_service.py` 验证 `before_enqueue` 在提交后、投递前执行且被拒绝/排队请求不触发；覆盖页面帮助/工作流渲染、周报 URL 与签发方绑定、令牌格式与写入时机、schedule/系统自动化拒绝、普通会话工具叠加与审批、未授权形状拒绝。
- `ruff check` 在两端改动文件通过；Plane 合同测试与冻结 schema 同步。
