# GFZ 巡检的任务契约、确定性查询与 golden set

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/presets/plane_admin/gfz_patrol.py
日期：2026-12-30

## 问题

93 生产实测的 GFZ 项目巡检派发暴露了四处偏差：

1. 任务契约冲突：`dispatch` 用实例的第一个角色 `administrative.gfz_patrol` 作任务键，再把用户意图以 `用户意图：…` 纯文本拼在信封后面。派发出去的查询（“某人最近审批了啥”）与巡检规则混在一起，模型一半巡检一半回答。
2. 派发参数不继承：`dispatch` 未带 `params` 时直接按 `params_schema` 默认值校验，回落到模板默认的 `project_query="GFZ"`、`max_tasks_per_project=30`；实例自动化里配置的「GFZ项目经费支出」不会进入派发。
3. findings 口径漂移：`plane-agent-result.v1` 要求 `confidence` 为 0–1 的数字，人设没有写口径；92 的真实派发里模型两次输出 `"confidence": "high"`，Plane 事项流按 schema 校验失败后丢弃结果（`research_bot_item_mirrors.result_summary` 为空）。证据写成对象引用、字段超长时同样整封被丢弃。
4. 评测缺失：prompt 改版没有可复算的指标，身份归因、覆盖声明与证据质量只能靠人工翻运行记录。

## 决策

### 实现方案

- **任务键**：`plane-gfz-patrol` 的声明角色增加 `administrative.query`（保留角色，自建 Bot 不能占用）。`bot_service._task_key(instance, kind=...)` 在 `kind == "dispatch"` 且实例声明该角色时返回 `administrative.query`；定时、事件、四处看看仍用主角色 `administrative.gfz_patrol`。`rerun_item` 按原事项来源的 run kind 取键（DISPATCH 重跑走查询，SCHEDULE/LOOK_AROUND 重跑走主角色）；`accept_suggestion` 沿用主角色，与 LOOK_AROUND 事项重跑保持一致。存量实例的 `manifest_snapshot` 在升级定义修订前仍是旧角色，派发任务键保持 `administrative.gfz_patrol`（见后果）。
- **意图结构化**：`dispatch` 把 intent 写进任务信封 `context.intent`，`render_run_prompt` 把尾段改为独立段落 `用户意图（本次运行）：\n{intent}`；dispatch 类重跑与 `accept_suggestion` 的 `context` 也回显 `intent`。
- **派发参数继承**：`bot_service._dispatch_params` 在显式参数不是对象时按 `bot_automation_invalid` 拒绝；schema 存在且显式参数未覆盖全部键时读取实例自动化：启用的 `SCHEDULE` 优先，其次任一 `SCHEDULE`，再其次任一启用的自动化；只继承 schema 里登记过的键，显式键优先，缺省仍回落 schema 默认值。派发重放只比较调用方显式给出的键，自动化参数事后变化不会让同一 `request_id` 变冲突；`accept_suggestion` 也经同一路径补齐参数。
- **人设重写**：`SYSTEM_PROMPT` 覆盖只读巡检与只读查询两条职责：归因前先经 `plane_list_workspace_members` 取 `display_name → member_id` 并按 `actor_id` 过滤；巡检以 `plane_patrol_scan` 的服务端确定性命中为准（不再用 priority 推断停滞或无人负责）；查询用 `plane_search_comments`；列表与检索跟 `page.next_cursor` 翻页，在 `coverage.truncated`、`returned` 小于 `rule_counts` 合计或超过 `max_tasks_per_project` 时写「已读 X / 共 Y 个任务（截断）」（X 取 `returned`，Y 取 `coverage.total`）；时间按 Asia/Shanghai 展示并保留原始 ISO；`confidence` 写明 0–1 数字；超出只读范围的意图在 summary 写「不支持/无权限」。v2、v3 两版已发布人设逐字登记在 `superseded_system_prompts`，下次 `ensure_preset` 时升级。
- **findings 代码层校验**：`bot_run_service.normalize_findings_envelope` 在投影终态前把 findings 信封归一到 `plane-agent-result.v1` 的可读入形状：文字置信度 `high/medium/low` 映射为 0.9/0.6/0.3，数字字符串与越界数字归一，缺失或不可解析按 0.5；对象证据引用降为 `<object_type>:<id>`；去重、截断、丢弃未知字段；丢弃无标题或无证据的 finding。原始 findings 非空却全部无效、混入 `data`、`findings` 非数组、`task`/`run_id` 不合 schema、`run_id` 不等于 `bot:{item.id}`、`task` 不属于实例声明角色，或 findings 类运行没有输出结果信封（纯文本、缺 schema，`MEMORY_UPKEEP` 除外）时返回 None，事项按 `bot_result_invalid` 失败并结算。
- **golden set**：`backend/test/data/bot-golden/gfz-patrol` 保存四个场景（成员查询、色谱柱逾期、身份陷阱、截断扫描）的 cases 与参考信封；`yuxi.services.bot_gfz_golden.evaluate_gfz_envelope` 计算 precision、recall、identity_accuracy、coverage、task_match；`backend/scripts/eval_gfz_golden.py` 可对真实运行导出的信封目录复算指标并在低于阈值时返回非零。

## 替代方案

- 只改 prompt 不改任务键：模型仍会在巡检规则与查询请求之间摇摆，93 实测已经出现。
- 让 Plane 的 `plane_dispatch_bot` 显式传 `task`：需要改两端协议与工具入参，调度、重跑、建议三条路径还要各自传值；用声明角色改动面更小。
- 用 schema 默认值代替继承：实例自动化里配置的项目筛选永远不会被派发沿用。
- 对文字置信度直接判无效：92 两次派发都会变成失败，用户看不到任何结果；先归一并修正 prompt，再由 prompt 收敛到数字。
- 不做代码层校验：Plane 读取方严格而 Synlora 写入方宽松，口径漂移会被静默丢弃，运维看不到失败。

## 后果

- 派发到 GFZ 巡检的任务键是 `administrative.query`；Plane 事项流用信封里的 `task` 自校验，不受影响；依赖固定 `administrative.gfz_patrol` 的下游（评测、看板）需要按任务键区分。存量 GFZ 实例在升级定义修订前 `manifest_snapshot` 仍是只有 `administrative.gfz_patrol` 的旧快照，任务键保持不变；升级定义（`plane_set_bot_definition_revision` 或 Bot 设置页）后才切换到 `administrative.query`。
- 派发参数随实例自动化参数变化；同一 `request_id` 的重放只比较调用方显式给出的键，自动化参数变了仍返回原事项；换显式参数才报 `bot_request_conflict`。
- 置信度归一为兼容旧人设的兜底：`high/medium/low` 固定映射到 0.9/0.6/0.3，缺失按 0.5；Plane 契约不变。
- 所有 findings 类 Bot（课题巡检、实验记录巡检、预警判定）同样走规范化：缺证据的 finding 被丢弃，全部无效或没有结果信封时按 `bot_result_invalid` 失败；此前这类信封会被 Plane 静默丢弃，现在失败在 Synlora 可见。
- golden set 是离线契约回归，不调用真实模型；真实 92/93 运行结果用同一模块离线计分。

## 验证

- Synlora 单元测试：`docker compose exec -T api uv run --no-sync --group test pytest test/unit -m "not slow"` → 3357 passed / 59 skipped；新增 `test/unit/services/test_bot_gfz_golden.py`（9 例）与 `test/unit/services/test_bot_run_findings_envelope.py`（23 例）。
- 负向案例：`test_member_query_rejects_text_based_identity_attribution`（把李璇写的“林知远反馈”归到林知远名下 → precision 2/3、identity_accuracy 2/3）；`test_identity_trap_requires_verified_actor_and_unverified_label`（身份陷阱与未核验作者编名字 → identity_accuracy 3/5）；`test_truncated_scan_requires_coverage_statement`（截断不写覆盖 → coverage 0）；`test_malformed_envelope_scores_zero`（缺 schema 的畸形信封全零）；`test_all_invalid_findings_fail_closed`、`test_structurally_invalid_envelopes_return_none` 与 `test_expected_run_id_and_allowed_tasks_bind_to_item`（缺证据、`run_id` 不属于当前事项、`task` 不属于实例角色 → `None`）；集成用例 `test_findings_envelope_is_normalized_or_fails_closed` 对纯文本、缺 schema、错 `run_id`、错 `task` 都断言 `bot_result_invalid` 与 `settle` 出队；`test_dispatch_rejects_non_object_params` 与 HTTP 用例 `test_dispatch_http_rejects_non_object_params` 覆盖非对象参数 422。
- 集成测试：`test/integration/services/test_bot_ledger.py`、`test/integration/api/test_bot_chat_api.py`、`test/integration/api/test_bot_overview_api.py` → 120 passed（含新增的派发任务键/参数继承、重跑与接受建议、接受建议参数失效回滚、重放跨自动化变更、findings 归一与失败路径）。
- 92 真实数据：从 `bot_items.result->envelope` 取出 3 封真实信封，其中 2 封文字置信度（`high` / `medium`）按 `plane-agent-result.v1` 校验有 1–2 处错误，经 `normalize_findings_envelope` 归一后 0 错误（0.9 / 0.6 / 0.9），原本合法的 1 封保持 0 错误。
- 工程信任与文档：`python3 scripts/verify_engineering_contracts.py`、`python3 -m unittest scripts.test_verify_engineering_contracts`（64 例）、`cd docs && pnpm run build` 通过；`ruff check` 全部改动文件通过，`ruff format --check` 对新增与已格式化改动文件通过（`bot_service.py` 保留基线格式，避免无关格式化改动）；`python scripts/eval_gfz_golden.py` 四个 golden 场景 mean 各项 1.0。
- 未验证：92 与 93 未部署（92 的 Synlora 仍在 business schema v24，本轮不做迁移；93 的存量 GFZ 实例未升级定义修订）；新 prompt 未在真实模型上重跑，golden set 目前是离线契约回归。
