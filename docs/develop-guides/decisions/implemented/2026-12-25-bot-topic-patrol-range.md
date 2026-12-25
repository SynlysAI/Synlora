# 常驻 Bot M2：课题巡检范围与业务面落地

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_service.py

## 问题

M1 的常驻 Bot 任务信封只有 `source`、`schedule`、`event` 等来源字段，没有 Plane 按授权范围预计算的 `changed_chains`。课题巡检在没有显式范围时会枚举工作区、翻页读取事件，单次运行可能撞到 `max_steps` 或长时间空转；事件目标的链也可能只解析成 grant 目标，模型拿不到可直接使用的链引用。

M2 同时要把两端最小业务面接起来：Plane Dock 的常驻 Bot 条、事项与运行过程，Synlora 的侧栏 Bot 区、Bot 首页与运行过程；主会话 `@Bot` 和 Bot 首页直接派发要复用同一派发服务，决策回答、失败恢复和过期重跑沿用事项状态机。真实模型验收还暴露了中断投影与审批恢复的边界问题。

## 决策

1. **范围由 Plane 预计算，Synlora 只消费授权结果。** Plane 在 `authorize-run` 接收清单校验后的 `params`，按运行身份、回看窗口、可见性和目标链计算 `changed_chains`（限制 20 条），把窗口、目标链和来源写入 grant 的 `task_context`。同一 `request_id` 重放返回已保存的快照。Synlora 合并进任务信封 `context`，本地 `source`、`schedule`、`event` 字段优先；Plane 数据仍只是数据，不改变工具范围或输出格式。
2. **默认参数按实例声明快照补齐并夹取。** 派发、重跑和无值守运行都按 `manifest_snapshot.automation_defaults.params_schema` 补默认值、拒绝未知键并夹取数值边界。92 上 M1 创建的实例保留原快照，因此不会静默获得后来新增的 `grace_hours`；声明回填由 M5 负责。
3. **两端界面只做 M2 最小竖切。** Plane Dock 提供 Bot 缩略图条、分组事项、问题/审批卡、运行过程与重跑；Synlora 提供侧栏 Bot 区、Bot 首页直接派发、事项分组与运行过程。两端主会话的 `@Bot` 都只产生派发并插入事项，不切换当前智能体或会话。
4. **事项服务补齐直派、事件与重跑语义。** 原生 Bot 列表通过账号绑定和自有实例补入工作区 Bot，显式工作区过滤只返回对应绑定；事项事件落库并支持 `tail`，终态进度投影失败不阻断关闭；重跑恢复原 `params` 与 `target`，创建新事项并保留原事项终态；重跑只对 `can_manage` 的启用者或管理员开放。
5. **中断投影给 worker 留出事件落盘窗口。** worker 先提交 `interrupted` 再写事件流，轮询投影可能落在两步之间；投影在 60 秒内等待决策事件，超时仍以 `bot_decision_unavailable` 收敛，避免误关可恢复事项。
6. **每个新决策独立回答。** 进入新的 `NEEDS_YOU` 时清空上一轮 `answer`，避免同一事项连续审批时第二次回答返回 409。
7. **并行敏感动作合并成一次审批。** 审批卡汇总本轮全部挂起动作的预览并记录可选 `action_request_count`；恢复时按数量展开同一个 approve/reject。旧单动作决策缺少该字段时按 1 处理，`bot-item.v1` Schema 与协议同步为可选的向后兼容字段。
8. **结果信封保持角色可选。** 通用 Bot 完成但没有 `plane-agent-result.v1` 时仍收敛为 `completed`，保留摘要且 `result=None`，Plane 不落地结构化结果或通知；课题巡检的人设要求严格输出结构化信封，避免为纯 Synlora Bot 强制一种业务协议。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 由 Synlora 自行计算范围 | 可见性、项目与研究链 ACL 由 Plane 拥有，重复实现会产生授权漂移 |
| 继续让模型枚举工作区 | 已在 M1 92 验收中导致 14 分钟超时和无范围空结果 |
| 新增独立的范围查询端点 | `authorize-run` 已经知道运行身份、Bot 角色和目标，多一次往返没有额外价值 |
| 把范围写进 grant 目标 | 范围是任务上下文，不应扩大或改变 grant 的授权边界 |
| 中断投影立即失败或永久等待 | 立即失败会撞上 worker 两步提交的竞态；永久等待会留下悬挂事项 |
| 并行动作拆成多次审批 | 恢复协议要求一次提供全部挂起动作的 decision，拆卡无法修复数量不匹配 |
| 强制所有 Bot 输出结果信封 | 纯 Synlora Bot 的普通对话没有统一结构化信封，强制会破坏通用性 |

## 后果

- Plane 新增迁移 `0335_bot_task_context`，`research_context_grants.task_context` 保存范围快照；`authorize-run` 的计算有链数、窗口和可见性边界。
- Synlora M2 不再新增账本表，沿用 M1 的七张 Bot 账本与分支内已完成的 notification 配置 schema（business 17）；对外新增可选 `action_request_count`，不破坏旧客户端。
- 主会话 `@Bot` 不切换智能体；派发提醒只给事项深链，完整结果留在 Bot 事项页。运行过程读取已落库事项事件，不依赖会过期的 Redis 缓存。
- 92 既有实例保留 M1 声明快照与显式自动化参数，默认参数验收按实例实际 schema 核对；新实例会获得 M2 清单中的 `grace_hours` 默认值。
- 真实模型验收发现并修复了投影竞态、连续决策回答和并行动作恢复；Plane 侧只增量补充契约字段，不改变运行协议。
- 93 生产未触碰；完整响应式矩阵、手机 Dock 入口与旧能力下线已由 M3 交付。

## 验证

- 真实 PostgreSQL 集成：`test/integration/services/test_bot_ledger.py` 13 项通过，覆盖范围快照、幂等重放、延迟中断、连续决策、并行动作恢复、过期、重跑和事件；跨仓 Schema 对齐测试通过。
- 后端全量 unit、Web lint/build、Node unit 与工程契约检查通过；Plane 侧真实 PostgreSQL 契约、Web 类型检查/构建与合并 `develop` 后的 3,039 项组件测试通过。Plane 默认 5 秒超时下已有 `research-report-comments.test.tsx` 偶发首测超时，隔离运行与干净基线通过，不是本次回归。
- 92 真实模型验收：运行 `20261225-203111`，40 项判定全部通过；S1 派发（含 6 次默认审批）、S2 每日无值守（只调用 Plane 只读工具）、S3 失败重跑、S4 提问回答续跑分别用 207、216、182、11 秒完成。记录见 Plane 仓库 `docs/verification/resident-bots-m2-92-20261225/README.md`。
- 浏览器走查：Synlora 主会话 `@Bot`、Bot 首页直接派发、Plane 主会话 `@Bot`、两端问题卡回答与运行过程均通过；失败事项两端均显示“重新发起”，实际重跑链路由 S3 验证。临时会话与令牌已清理。
