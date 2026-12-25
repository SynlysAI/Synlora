# 常驻 Bot M2：课题巡检范围由 Plane 预计算

状态：proposed
类型：feature
Owner：backend/package/yuxi/services/bot_service.py

## 问题

M1 的常驻 Bot 任务信封只有 `source`、`schedule`、`event` 等来源字段，没有 Plane 按授权范围预计算的 `changed_chains`。课题巡检在没有显式范围时会枚举工作区、翻页读取事件，单次运行可能撞到 `max_steps` 或长时间空转；事件目标的链也可能只解析成 grant 目标，模型拿不到可直接使用的链引用。

## 提案

### 实现方案

Plane 在 `authorize-run` 接收可选的 `params`，按运行身份、回看参数和 `target` 计算课题巡检范围，并把结果作为 `context` 随 grant 保存。Synlora 只转发清单校验过的参数，取得 grant 后把任务事实合并进运行信封并渲染提示词；本地 `source`、`schedule`、`event` 字段优先。范围字段只是数据，不改变工具、grant 或输出格式。

两端的最小界面都直接消费事项服务和已落库的事项事件：Plane Dock 提供缩略图条、事项与运行过程，Synlora 提供侧栏 Bot 区、Bot 首页与运行过程。主会话 `@Bot` 和 Bot 首页派发复用同一派发服务，不切换智能体或会话；决策回答、失败恢复与过期重跑继续使用已有事项状态机。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 由 Synlora 自行计算范围 | 可见性、项目与研究链 ACL 由 Plane 拥有，重复实现会产生授权漂移 |
| 继续让模型枚举工作区 | 已在 M1 92 验收中导致 14 分钟超时和无范围空结果 |
| 新增独立的范围查询端点 | `authorize-run` 已经知道运行身份、Bot 角色和目标，多一次往返没有额外价值 |
| 把范围写进 grant 目标 | 范围是任务上下文，不应扩大或改变 grant 的授权边界 |

## 验收标准

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
|---|---|---|---|---|---|
| 课题巡检范围由 Plane 预计算并保存快照 | Synlora 自行枚举工作区或重放被新事件改写 | Plane `bot_authorization`、Synlora `bot_service` | 两端 unit、Plane PostgreSQL contract | 越权链不可见、超过 20 条截断、换参会话 409 | Passed |
| 无值守运行只读且任务事实不扩权 | prompt 或 context 改变工具范围 | Synlora 运行装配、Plane grant | grant 快照、MCP allowlist | 本地工具调用为零 | Not run |
| 主会话 `@Bot`、Bot 首页和定时运行都能生成一条事项 | 切智能体、重复事项或定时不起跑 | 两端派发界面、Synlora dispatch/scheduler | 组件测试、真实模型验收 | 空意图不派发、忙碌不排队 | Inspected |
| 决策可回答且不可重复，过期只可重跑 | 迟到回答复活运行 | Synlora 事项状态机 | PostgreSQL integration | 终态回答 409、过期决策无回答入口 | Inspected |
| 运行过程在运行结束后仍可追溯 | 只依赖会过期的 Redis 预览 | Synlora 事项事件、两端业务页 | PostgreSQL integration、组件测试 | 非当前工作区实例被 BFF 拒绝 | Inspected |
| 失败恢复创建新事项且不重复通知 | 旧事项复活或重复收件箱提醒 | 两端事项页、Plane 通知投影 | 92 数据库与收件箱核对 | 失败重跑后原事项保持 CLOSED | Not run |

## 风险

- 范围计算会新增一次有界的链事件查询；必须继续由 Plane ACL 过滤并限制窗口与 20 条上限。
- 幂等重放必须返回 grant 中保存的原快照，不能重新查询后悄悄改变范围。
- 直接把任务事实并入模型输入可能让模型把数据当指令；提示词必须明确其为数据，且不得改变授权。
- M2 界面只负责观察与有限操作，不提前引入 M3 的自动化、记忆和设置管理，避免扩大失败面。
