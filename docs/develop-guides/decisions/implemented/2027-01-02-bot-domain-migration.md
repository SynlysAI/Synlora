# Bot 现有领域迁移：报告与科研任务的统一提案路径

状态：implemented
类型：architecture
Owner：backend/package/yuxi/agents/buildin/chatbot/graph.py

产品要求：[通用协作 Agent Bot PRD](../../../product/bot-collaboration-agent-prd.md)
交互规范：[通用协作 Agent Bot UX](../../../product/bot-collaboration-agent-ux.md)
工程实施：[通用协作 Agent Bot 实施计划](../../bot-collaboration-agent-delivery.md)

## 问题

M5 已提供统一工作台、目录表单、通用提案卡和结果适配器，但 Synlora 仍保留两类领域专用路径：

- 周报实例通过专用派发表单收集动作，普通对话组件按服务端投影挂载该表单；周报运行还按模板角色强制校验专用结果信封。报告保存草稿和正式提交虽已进入 Plane 协作目录，新增界面仍无法把它们当作普通目录能力使用。
- 旧 `LOOK_AROUND` 运行在运行详情中按固定种类显示“巡检无效”或“无变化”，重跑判断也直接识别固定种类。历史发现、新事件发现与旧四处看看没有使用同一展示语义。

Plane 17.5.0 的通用协作目录只包含报告保存草稿/提交和科研任务创建/完成/取消等能力；周报上下文读取、周期映射、作废和预警专用动作尚未进入该目录。因此本轮迁移目录已覆盖的部分，不扩展 Plane，不修改冻结契约，也不做 Schema 迁移。

## 决策

把报告保存草稿/提交和科研任务创建/完成/取消统一接入现有能力目录、运行契约与提案卡。Synlora 公共界面不再挂载周报专用创建表单，也不按模板角色决定运行结果是否有效；周报读取、周期映射/作废与预警专用动作保留当前兼容路径。

### 实现方案

- **职责分工。** `backend/package/yuxi/agents/buildin/chatbot/graph.py` 与周报预置拥有工具面和旧路径兼容；`bot_collaboration_service.py` 拥有提案动作边界；`bot_run_service.py` 与 Web 结果工具拥有通用终态展示。
- **统一派发入口。** 删除工作台投影的 `chat.dispatch_form`、前端 `WeeklyReportDispatchFields` 及对应适配器；所有实例都通过同一份任务简报目录表单选择范围、目标、交付和写入能力。报告能力和科研任务能力只来自 Plane 能力目录，目标、版本、强制规则、风险和可撤销性保持原值。
- **报告能力提案。** 当工具面提供 `plane.report.save_draft@1` 或 `plane.report.submit@1` 的能力工具时，周报 Bot 只创建对应不可变提案，用户在通用提案卡接受后由执行层调用 Plane 命令。草稿是默认意图；服务层只在任务存在 `item.created` 且 `params.action=submit` 时允许创建正式提交提案。计划仍保留旧周报 MCP 路径，用于旧 Plane 兼容以及尚未进入通用目录的上下文读取、周期映射和作废；协作运行存在报告能力时只移除旧 prepare/execute 写工具，仍保留上下文、变更工具与 `ask_user_question`，没有报告能力时保留完整旧路径。
- **科研任务能力提案。** `plane.chain_task.create@1`、`complete@1`、`cancel@1` 继续复用目录输入 Schema、目标与交付解析、强制确认规则和执行尝试；不增加任务专用前端或结果分支。创建/完成在用户接受提案后执行，取消仍必须确认强制规则且禁止无人值守自动执行。
- **通用结果与运行语义。** 删除周报模板角色专用的结果信封校验；普通文本、发现信封和提案引用都按通用运行终态投影。运行详情只使用结果适配器展示正文、已提交产物与未确认路径，不再按 `look_around` 生成“巡检无效”或“无变化”专用文案。发现身份由结果种类或 `findings` 内容决定，不再由旧事项来源兜底。
- **重跑边界。** 运行页只对失败或取消的运行提供重跑，记忆维护仍不可重跑；已完成的发现和历史四处看看不再因固定种类获得重跑入口。事项页继续只允许失败或过期的已关闭事项重跑。
- **旧任务与范围。** 不重写旧任务、旧范围、来源、运行结果或历史文件引用；M1 已迁移为只读发现的历史建议保持原记录。没有新能力目录项时，旧周报读取/变更与预警专用运行继续使用现有路径。
- **版本与交付。** 版本升到 `0.44.0.dev1`，同步 `backend/pyproject.toml`、`backend/package/pyproject.toml`、`backend/uv.lock`、`web/package.json`、`docker-compose.yml`、`docker-compose.prod.yml` 与变更记录；交付计划整体继续保持 `proposed`，不宣告 M6 退出。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 同时扩展 Plane 目录并迁移周报读取、周期变更和预警动作 | 需要修改 Plane 仓库并发布新的目录或协议版本；本轮授权范围只包含 Synlora 且不改冻结契约 |
| 保留周报专用派发表单和角色结果校验 | 公共组件和运行层继续识别模板身份，新增领域仍要修改公共骨架 |
| 把所有目录能力默认为已选 | 草稿意图可能获得正式提交能力，用户未选择的目标和写入边界也会被隐式带入运行 |
| 删除旧周报 MCP 路径 | 会破坏旧 Plane 以及尚未迁移的周期映射、作废和上下文读取能力 |
| 为旧四处看看补写数据库迁移 | 现有记录已能通过结果种类和证据表达发现，改写历史来源会丢失原语义且需要 Schema 迁移 |

## 后果

- 新实例和现有实例都通过同一份任务简报选择报告与科研任务能力；工具调用只创建提案，用户确认后由领域命令提交，不再依赖周报专用表单或模板角色结果分支。
- 周报保存草稿和正式提交在选择对应能力后走统一提案卡；旧 Plane 请求、周报读取、周期映射/作废和预警专用路径继续可用，直到后续 Plane 目录切片完成。
- 运行详情统一展示摘要、产物与未确认路径，完成的发现不再出现重跑入口。旧任务、范围、来源和历史文件引用保持原样。

## 验证

### 验收标准与证据矩阵

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
| --- | --- | --- | --- | --- | --- |
| 报告与科研任务能力由同一目录工具生成提案 | 新增报告或任务动作仍需公共分支 | `bot_collaboration_tools`、`bot_capability_runtime` | `test_bot_collaboration_runtime.py` 参数化覆盖 5 项报告/任务能力；本地 Plane 17.5.0 `catalog_payload()` 只读读取到 `catalog_revision=9a022c...` 与对应目标、规则、风险、可逆性 | 删除对应适配器或强制规则后能力不能安装；伪造能力 ID 不能创建提案 | Passed |
| 周报不再使用专用派发表单 | 公共对话组件仍按模板角色挂载特殊表单 | `bot_workbench_service`、`BotChatPanel.vue` | `test_bot_workbench_projection.py` 断言 `chat` 不再返回，`botWorkbench.test.js` 守卫三个旧文件已删除；Microsoft Edge 在 1280/390、浅/深色下验证 dispatch-only 周报实例的 action、周期参数与通用任务简报 | 重新加入 `dispatch_form`、`weeklyReportDispatch*` 或角色判断时守卫失败 | Passed |
| 草稿意图不能直接变成正式提交 | 缺失动作或事件时仍可由模型创建提交提案 | 周报预置 Prompt、协作提案服务、强制确认规则 | `test_weekly_report_bot.py` 校验统一能力 Prompt；`test_report_submit_requires_explicit_submit_action` 在真实 PostgreSQL 中覆盖草稿动作、缺失动作、缺失创建事件均拒绝且不调用 Plane，并在显式 `action=submit` 时成功；`test_draft_selection_does_not_install_submit_capability` 覆盖窄化能力声明 | 恢复 `action is None` 放行后缺失动作用例会成功创建提案；`always_trust` 不能跳过提交确认 | Passed |
| 运行结果不再按模板角色或旧四处看看分支 | 周报普通文本被误判失败，旧四处看看仍显示领域专用结论 | `bot_run_service.project_bot_run`、`botRuns.js` | `test_bot_ledger.py::test_weekly_report_generic_proposal_completion_ignores_template_role` 通过；`botRuns.test.js` 与浏览器周报流程无领域专用结果文案 | 恢复角色结果校验或旧文案分支时对应测试失败 | Passed |
| 报告提交与任务取消保持强制确认与失败关闭 | 高后果动作被无人值守自动执行或缺少规则仍安装 | `bot_capability_runtime`、Plane 目录 | 既有 `test_bot_collaboration_runtime.py` 强制规则测试与真实 Plane 目录读取；新参数化工具测试覆盖 create/complete/cancel | 删除提交或取消规则后能力协商失败；任务目标或版本变化后旧提案不能提交 | Passed |
| 旧范围、来源和历史发现不变 | 迁移改写旧任务范围或把历史路径变成成品 | 现有 `BotItem`、M1 迁移 | M4-D/M5 回归无 Schema 或数据迁移；`botPresentation`/`botChat` 测试不再依赖旧来源 | 对旧记录做来源或范围改写时回归失败 | Passed |
| 周报读取、周期变更与预警兼容路径继续可用 | 协作契约压掉旧 MCP 工具，或旧路径失去强制审批 | 周报 MCP 客户端、周报预置、图装配 | `test_plane_mcp_client.py` 与 `test_weekly_report_bot.py` 全部通过；`test_bot_collaboration_runtime.py` 参数化证明报告能力存在时只移除旧写工具，无报告能力时保留完整旧路径，并保留提问与强制审批 | 只装配 context 或整批保留旧写工具时对应参数化用例失败 | Passed |
| 冻结契约、Schema 与依赖边界不回归 | 为迁移修改跨仓契约或新增持久化 | `bot-instance.v1`、`bot-collaboration.v1`、business Schema | `test_bot_contract_schemas.py` 9 项通过、1 项按未配置 Plane 目录跳过；`bot-instance.v1` 与 Plane 17.5.0 快照 JSON 相等；工程契约脚本与 `git diff --check` | 契约多出字段或格式约束不满足时测试失败 | Passed |

补充执行记录：

- 后端完整单测：`docker compose exec -T api uv run --no-sync python -m pytest test/unit -m "not slow" -q`，`3485 passed, 59 skipped`。
- 真实 PostgreSQL/HTTP：协作 M3、任务简报表单和投影组合 `43 passed`；M6-A/M4-D 定向账本回归 `23 passed`。
- 前端：`pnpm run test:unit` 全量 `710` 项中 `709 passed, 1 failed`，唯一失败为既有的 `model_context_catalog_sync.test.js`（容器内缺少 `/backend` 路径）；`lint:check` 与 `build` 通过。
- 浏览器：Microsoft Edge 在 1280 与 390 宽度、浅色与深色下覆盖真实 dispatch-only 周报清单的处理动作/周期参数、报告草稿/提交与科研任务创建能力选择、键盘打开任务简报；默认夹具另验五个主入口文字可见；无横向溢出，控制台错误 0。截图保存在忽略目录 `docs/vibe/m6a-screenshots/`。
- 本地 Plane 17.5.0 目录只读探针确认 `plane.report.save_draft@1`、`plane.report.submit@1`、`plane.chain_task.create/complete/cancel@1` 的目标、交付、规则、风险和可逆性均来自 Plane 目录，`catalog_revision=9a022c395386cdc8e4aa644a7d68195c6ef9ed2c1e227dbcc25d56ef2916e7f7`。

## 风险

- 通用能力工具依赖用户在任务简报中明确选择目标、交付和写入能力；没有选择时不会猜测目标，也不会隐式开启提交。
- 旧周报 MCP 仍保留在兼容路径中，旧 Plane 与尚未进入目录的读取/周期变更/作废继续使用它；新界面以通用提案路径为准，旧路径不参与能力目录判定。
- 本轮未执行真实模型运行和真实 Plane 写接口，也未验证 92/93；目录探针、确定性工具测试、真实 PostgreSQL 投影与浏览器夹具覆盖拼接边界。
- 周报上下文读取、周期映射、作废和预警专用动作仍需后续 Plane 目录切片才能移除对应专用路径。
