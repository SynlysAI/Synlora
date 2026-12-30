# 常驻 Bot M1：契约与底座落地

状态：implemented
类型：architecture
Owner：backend/package/yuxi/services/bot_service.py

## 问题

M0 确认了契约、架构与两端 UX，M1 要把 Bot 声明、账本、一等运行、派发工具、调度、事件接收、记忆与两端接口落成可验证的代码。落地时有一批 M0 契约没有写死、必须现在决定的取舍：v1 派生遇到 v1 无法表达的周期怎么办、可见性缓存放哪里、对 Plane 的失败调用如何收敛、决策负载丢失时事项如何收尾、幂等键怎么取。

## 决策

1. **v1 派生不做降级。** 工作日与多星期每周周期在 v1 无法表达：派生结果不发布定时入口（连同 `task` 一起省略），旧 Plane 只看到对话入口。给旧 Plane 一个错误周期比不给入口更糟。
2. **目录发布与 v1 派生共用一条无人值守约束。** 声明自动化却不满足无人值守约束时整条不发布（沿用 v1 既有保守规则）；自建未批准时只发布对话入口，目录里的 `bot` 仍带 `automation_state` 说明原因。
3. **可见性短缓存用进程内 TTL。** 目录解析与 `authorize-ask` 的 30 秒缓存放在进程内（`bot_cache`），不依赖 Redis：缓存只影响可见性延迟，授权仍由 Plane 每次重算；worker 装配与单元测试因此不依赖外部服务。
4. **对 Plane 的失败调用统一进重试队列。** `bind`、`settle` 与订阅同步写 `bot_outbox_calls`，由调度层按 60 秒重试；`bind` 最多 10 次后把实例标为 `INVALID(binding_revoked)`，`settle` 与订阅同步耗尽后只记录并停止重试。
5. **事项收敛有两条路径。** worker 的中断与终态钩子是权威路径（决策负载在手）；按运行事实的幂等投影是兜底。决策负载在钩子丢失且事件流过期时按 `bot_decision_unavailable` 关闭事项，不留悬挂中断。
6. **幂等键用稳定哈希。** 运行、授权、恢复与导入的幂等键都取稳定哈希并控制在 64 字符内（`botrun:`、`botgrant:`、`botresume-`、`import-*`、`botauto-`、`bottrig-`、`botnow-`），不撞 `request_id` 列宽，重放返回同一结果。
7. **设置类写操作自带幂等。** 实例与自动化的 PATCH 记录 `last_request_id` 与载荷摘要：重放返回同一结果，复用键改载荷返回 `bot_request_conflict`，版本不匹配返回 `bot_revision_conflict`。
8. **「四处看看」在 M1 就落地为建议事项。** 运行完成后事项转 `SUGGESTED`，接受后以 owner 身份起一次派发类运行；M4 只补配额、降噪与周期扩展。
9. **记忆修订追加只记。** 写入与撤销都产生新修订，撤销到指定修订等于以旧正文写新修订；owner 编辑的 `memory.updated` 事件挂在实例最近一条事项上，实例还没有事项时只留修订历史。
10. **草稿存 Redis，不落库。** `POST /api/bots/drafts` 生成 30 分钟 TTL 的草稿；应用草稿仍走既有建智能体与启用实例接口。
11. **事件触发签名密钥可单独配置。** `PLANE_BOT_TRIGGER_SECRET` 缺省复用 `PLANE_SERVICE_TOKEN`，两端同源。
12. **Bot 运行在入队前物化独立 Workdir。** 每次运行为一条事项创建独立会话与隐式 Project，目录必须在入队前存在，否则 worker 的作用域校验会以 `invalid_runtime_scope` 失败。
13. **运行创建失败一律收敛。** 模型、配置或会话创建失败时，事项立即关闭为 `CLOSED(failed)`，已取得的 grant 进结算队列；不留 `PLANNED` 悬挂，也不让 grant 挂到过期。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| v1 派生把工作日降级成每日 | 旧 Plane 会拿到一个错误周期，并据此建出错误的定时计划 |
| 可见性缓存放 Redis | 缓存只影响可见性延迟；多一个外部依赖会让 worker 装配与单元测试变脆 |
| 决策负载丢失时保留待你处理 | 没有可回答的决策，事项会一直悬挂 |
| 幂等键直接拼业务标识 | 拼上 UUID 与请求键后超出 `request_id` 列宽，真实写入会失败 |
| 设置类写操作不做幂等 | 网络重试会撞上版本冲突，用户看到失败却已经生效 |
| 四处看看留到 M4 | 事项状态机与建议流转在 M1 一起落地，M2 试点不用再改状态机 |
| 运行创建失败时保留事项 | 没有运行的计划事项会一直悬挂，用户既看不到原因也无法关闭 |

## 后果

- Synlora 侧新增七张账本表与业务 schema v16；`agent_runs.run_type` 增加 `bot` 并放宽运行形态约束。
- 旧 Plane 行为不变：v1 清单、`surface=schedule` 会话与 `/api/agent` 目录继续可用；总开关 `SYNLORA_BOTS_ENABLED` 关闭时不下发 `bot`、不收触发、Bot 端点返回 404。
- 目录解析与 `authorize-ask` 的缓存按进程生效，多 worker 之间可能各自缓存 30 秒；这只影响可见性延迟，不影响授权。
- 事件负载、页面上下文、工具结果与记忆一律作为数据注入；无值守运行只装配 Plane 注入的只读工具。
- 92 实例验收已执行（2026-12-25）并通过（派发 → 事项 → 完成 → 结算；提问 → 回答 → 完成；无值守授权 → 运行 → 结算；事件触发；Dock BFF），记录见 Plane 仓库 `docs/verification/resident-bots-m1-92-20261225/README.md`。
- 后续变更：授权阶段的 Plane 并发授权超限改为可重试、不收敛为 `failed`，与本记录「运行创建失败一律收敛」的边界见 `../proposed/2026-12-30-bot-closed-todo-and-retryable-grant.md`。

## 验证

- 单元：`docker compose exec api python -m pytest test/unit -m "not slow"`（3097 通过、58 跳过）；新增 `test/unit/agents/test_bot_manifest.py`、`test/unit/services/test_bot_service_pure.py`、`test/unit/agents/test_bot_unattended_assembly.py`、`test/unit/repositories/test_bot_publication_flag.py`。
- 真实 PostgreSQL 集成：`test/integration/services/test_bot_ledger.py`（9 通过）覆盖实例幂等与作用域、派发与一等运行、终态投影、决策中断与回答、决策过期、自动化到期领取与跳过、记忆权限与隔离、事件去重与订阅、绑定重试耗尽。
- 契约与工程门：`python3 scripts/verify_engineering_contracts.py`、`python3 -m unittest scripts.test_verify_engineering_contracts`（64 通过）、`git diff --check`。
- 本机实例冒烟：目录 `bot` 与 `automation_state`、模板库、启用、暂停、记忆读写、自动化、草稿、v1 列表与订阅对账、触发签名校验。
- 本地端到端：两端真实进程（Synlora 第二个 API 进程加本仓库 Plane dev server）跑通绑定、授权、运行、结果、结算、订阅同步与对账、事件触发、事项流消费与收件箱；过程中发现并修复 Workdir 未物化、运行创建失败悬挂、订阅软删占唯一键、事件目标未解析四个缺陷。测试数据与进程已全部清理。
- 92 实例验收（2026-12-25）：真实模型 `HW-LOCAL:deepseek-v4.1-flash` 下走通派发 → 完成 → 结算（显式两条链范围，35 秒）、提问 → 回答 → 完成（20 秒）、无值守授权（只读 grant）→ 运行 → 结算（621 秒）、事件触发 → 运行（463 秒）、Dock BFF 派发（130 秒）、记忆与草稿、收件箱待办（`OPEN` / `ANSWER` / `REVIEW`）；65 项有效判定 63 项通过。记录见 Plane 仓库 `docs/verification/resident-bots-m1-92-20261225/README.md`。
- 92 验收暴露并修复（Plane 侧）：`BgtasksConfig.ready()` 没有导入 `bot_task`，四个 Bot 定时任务在 worker 未注册（`886e4fc9fd`）；订阅同步只替换出现在请求里的实例，删掉最后一条事件自动化后旧订阅要等 10 分钟对账，改为按工作区权威列表整体替换（`7a51cfbb17`，契约测试覆盖，未在 92 复核）。
- 92 验收留下的 M2 发现：Bot 任务信封没有 Plane 预计算的 `changed_chains`，派发无范围时枚举 14 分钟撞 `max_steps`、无值守 10 分钟空结果；派发类 Bot 要提问必须在 `context.tools` 配置 `ask_user_question`；完成但没有结果信封时事项记 `completed` 且 `result=None`，M2 要定义。
- 未验证：`7a51cfbb17` 在 92 的复核（检出被另一会话切换）、事件风暴与配额在真实负载下的表现、浏览器界面（M2、M3）。
