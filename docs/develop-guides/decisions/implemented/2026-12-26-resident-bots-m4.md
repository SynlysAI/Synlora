# 常驻 Bot M4：自动化与记忆

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_service.py

## 问题

M3 已有周期、事件、四处看看和夜间记忆整理的最小链路，但开关不会生成默认自动化，协议约定的一天多时点周期无法表达，事件过滤在前端不可编辑且数值类型不一致；并发只限制单个实例，没有单用户全局上限；四处看看会反复产出相同建议；记忆整理缺少待审闭环；通知没有区分无发现、失败和记忆待审，也没有真正使用升级等待时间。

## 决策

### 实现方案

- **周期与默认项**：`agents/bot_manifest.py` 与 `services/bot_service.py` 校验 `every/at/times/weekdays/timezone`，`next_run_at` 按实例时区跨日/跨周末计算；开启四处看看或夜间整理时 `_ensure_toggle_automations` 在实例账本补一条默认自动化，已有同类项不覆盖。契约快照和 v1 派生同步更新，v1 无法表达时省略 `schedule` 与 `task`。
- **事件与配额**：`services/bot_service.py` 在自动化写入、订阅合并和触发匹配三处使用同一过滤规则；`services/bot_scheduler.py` 用事务级 advisory lock 串行化同用户、同实例和同 `dedup_key`，起跑前检查实例并发、无值守并发、单用户 5 并发和每日配额，跳过不排队；`bot_repository.py` 负责事项、运行计数和 24 小时去重查询。
- **四处看看与记忆**：`complete_item` 把空发现直接关闭、重复建议在 24 小时内关闭为 `superseded`；`bot_memory_service.py` 写修订与 `author_kind`，`apply_upkeep_output` 产生待审修订并写 `memory.updated`，`acknowledge_memory_review` 写 `memory.reviewed` 并定位原事项；`graph.py` 对 `memory_upkeep` 使用空工具面且不取 Plane grant。
- **接口与状态**：`server/routers/bot_router.py` 与 `bot_compat_router.py` 暴露 `/memory/review`；`/api/bot-triggers` 校验签名、去重键长度与负载大小。记忆待审由 `BotMemoryRevision.author_kind` 与 `memory.reviewed` 事件共同决定；失败边界包括未批准、失效实例、成员资格/授权失败、并发或配额超限，均不创建运行并记录稳定状态。

1. **周期增加 `times`。** 非 `hourly` 周期可提交 1–24 个明确 `HH:MM`，去重后最早就等于 `at`；`next_run_at` 在该时区逐日寻找下一时点并跳过周末或未选择星期。v1 无法表达多时点、工作日或多星期时不发布 `schedule/task`。
2. **开关直接生成可用默认项。** 开启「四处看看」或「夜间记忆整理」且没有同类自动化时，分别生成工作日 `08:00/12:00/16:00/20:00` 与每日 `03:00`；已有同类自动化保留用户配置，不重复创建。夜间整理要求实例记忆已开启，并继续要求无值守批准。
3. **配额使用事务锁。** 实例并发、每日无值守和单用户 5 并发在起跑前检查；PostgreSQL 事务级 advisory lock 串行化同用户、同实例和同事件去重键，防止并发请求同时通过检查。限额跳过不排队。
4. **事件过滤两侧同构。** `chain_ids/project_ids` 必须是 UUID，`statuses/severity` 按字符串归一比较；Plane 在订阅入口校验，Synlora 在自动化写入与匹配两侧校验，前端为每个已选事件提供过滤输入。Plane 投递行锁重读再次检查状态、到期时间和次数。
5. **四处看看去噪。** 没有 `findings` 时直接按完成关闭，不进入建议；24 小时内同一建议指纹只保留最早一条为 `SUGGESTED`，重复项关闭为 `superseded`，重复项不发 `item.result` 事件，避免通知。
6. **夜间整理可审阅。** `memory.updated` 带 `author_kind`，整理产生的新修订进入待审；新增 `memory.reviewed` 事件与 `/memory/review`，确认审阅后清除待审，人工写入或撤销也自动清除。整理不装配工具、不取 Plane grant，并只在实例空闲时起跑；空闲检查失败时 10 分钟后重试。
7. **通知按收件人降噪。** 待处理、有发现结果、失败与记忆待审按收件人应用每日上限和冷却；无发现不通知；失败由 `item.closed(failed)` 通知一次；记忆待审只通知所有者，收件箱只对 owner 与管理员可见；升级按 `escalation.after_hours` 扫描一次并单独去重。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 把四处看看的 4 个时点拆成 4 条自动化 | 列表噪声大，格式修改要四处同步，也无法表达“同一计划的一天多时点” |
| 把 `daily_cap` 当作实例级总额度 | 一次多收件人通知会吞掉整天额度，也无法公平限制每个收件人 |
| 只在应用层查“是否已存在”做事件去重 | 并发 worker 会同时通过；生产故障时会出现重复运行 |
| 只需 owner 打开记忆页就视作已审阅 | GET 不应产生写副作用，且无法区分查看与确认 |

## 后果

- 契约在 v1 文档内追加可选字段、事件与端点；严格按旧 schema 校验的消费端需同步更新，两端仓库快照已同步；本版本无数据库迁移。
- 事件与并发检查使用 PostgreSQL advisory lock，部署目标仍限定为 PostgreSQL。
- Plane 通知配置中的 `after_hours` 现在由事项消费任务执行；升级通知与普通冷却分离，关闭升级时不发。
- 92 的一周观察仍需按真实时间窗口记录，本次交付只固化实现、首轮验收和检查口径，不提前宣称观察通过。
- 后续变更：可重试的授权并发超限不再写 `item.closed(failed)`，因此不会触发失败通知，见 `../proposed/2026-12-30-bot-closed-todo-and-retryable-grant.md`。

## 验证

- Synlora：后端全量 unit `3172 passed / 59 skipped`；隔离 PostgreSQL 运行 `test_bot_ledger.py` `41 passed`，覆盖多时点/跨周末/时区、默认自动化、四处看看去重、记忆审阅、事件并发去重与配额、无 grant，以及 8 路并发派发下只允许 5 个起跑；记忆整理空工具面由 `test_bot_unattended_assembly.py` 单测覆盖。
- Plane：M4 核心契约/单元 `67 passed`，覆盖订阅过滤、成员资格丢失拒绝、收件箱只对 owner/管理员展示记忆待审、确认后收敛、按收件人通知限额/冷却、失败通知一次与超时升级、跨实例公平轮转和 BFF 记忆审阅转发。
- Web：两端多时点与事件过滤表单、记忆待审确认组件测试（Plane），Synlora 自动化草稿单测；类型检查、lint、构建与两端浏览器矩阵见 Plane 仓库验收记录。
