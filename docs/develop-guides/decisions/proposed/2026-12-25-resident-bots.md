# 常驻 Bot：主会话加常驻 Bot，账本在 Synlora

状态：proposed
类型：architecture
Owner：backend/package/yuxi/agents/manifest.py

## 问题

Plane 与 Synlora 之间的智能体调用已经按清单契约松耦合，但使用方式仍是「切换智能体来对话」：Plane Agent Dock 一个智能体一条会话，Synlora 对话绑定智能体后不能换。使用者要的是常驻处理任务的助手，不是会话切换。

智能体没有自己的常驻业务：定时只存在于 Plane Dock 浮层并按创建者私有，没有事项账本，没有「待你处理」；Synlora 侧只有用户级定时任务与用户级 Memory，Bot 没有自己的记忆。

运行链路撑不住「先报告、再问」：Plane 的事件投影看不到子智能体运行，子智能体被禁用提问与交付工具，Bot 需要的一等运行（可提问、可审批、可独立续跑）不存在。

配置与市场是模板化的：配置表单由 Context 字段自动生成，市场是四态审核加安装复制，共享范围与「谁能问」不是同一件事。

两端管理能力不对等：启用、事项、自动化只能在 Plane 侧管理，Synlora 用户要看要管只能绕到 Plane；没有绑定 Plane 的 Synlora 用户完全没有常驻 Bot。

参考对象是 Orca 的 Bots：主会话是当前上下文的对话，Bot 常驻侧栏并有自己的 Home（待你处理、进行中、计划、已关闭与自动化），可被定时、事件与会话启动，配置是名字、头像、一句话职责、在哪运行、谁能问、权限模式与记忆。

## 提案

1. **Bot 就是智能体。** `agents` 记录加 `bot` 声明即 Bot；产品概念统一为 Bot，内部标识符与表名不改，对外文案、契约字段与新接口统一叫 Bot。
2. **一个主会话。** 主会话固定主助手，是当前工作区与上下文的对话；不再按智能体分槽或切换，`@` 是点名派发。
3. **一份账本在 Synlora，两端都能管。** 启用实例、事项、自动化、记忆与运行归 Synlora，与运行时同处；Synlora Web 原生管理全部，Plane Dock 通过 Plane BFF 以当前成员身份调用 Synlora。
4. **Plane 保留接入与授权。** 工作区绑定与谁能问的授权执行、grant 与 MCP ACL、业务事件投递、收件箱投影、结果落地与审计留在 Plane；Plane 数据边界仍是最终边界。
5. **Bot 运行是一等运行。** 主会话用 `bot_start`、`bot_await`、`bot_status`、`bot_cancel` 派发；Bot 运行有独立会话、Workdir 与 runtime scope，可提问、可审批、可从事项卡独立续跑；一次运行对应一条事项。
6. **身份与授权。** 会话驱动运行用提问者身份，自动化、事件与自发任务用启用者身份；凡需要 Plane 数据的运行，起跑前都向 Plane 取一份以该身份签发的 grant，取不到就不跑。
7. **启用三形态，实例隔离。** 个人、团队、工作区三种可见性；同一 Bot 的多个实例各自拥有记忆、事项、自动化与谁能问。
8. **触发器 v1。** 定时（扩到工作日与多星期）、主会话与直接派发、Plane 业务事件（科研链事件、工作项状态、试剂预警）；无值守自动化需要平台管理员批准，「四处看看」与夜间记忆整理默认关闭。
9. **市场退场。** 取消四态审核与安装复制，改为模板库加启用引用；谁能问收敛为个人、团队、工作区三档；只保留无人值守批准这一道安全门。
10. **记忆。** 实例级 Markdown 笔记与修订历史，可审阅、可撤销；夜间整理与「四处看看」是两条无值守链路；记忆只对 owner 与管理员可读写。
11. **旧能力处置。** 输入区的智能体下拉与「对话已绑定智能体」逻辑移除；Plane 的旧定时计划跨系统导入为 Bot 自动化；自建定时任务留给没有实例的智能体。
12. **兼容与顺序。** Synlora 先发并兼容旧 Plane：v1 清单、`surface=schedule` 会话与 `/api/agent` 目录继续可用一个发布周期；现有系统自动化不受影响。

跨端契约由 Plane 仓库拥有：[Bot 声明与目录 v2](https://github.com/SynlysAI/plane/blob/main/docs/contracts/agent-integration/bot-manifest.v2.md)、[Bot 协议 v1](https://github.com/SynlysAI/plane/blob/main/docs/contracts/agent-integration/bot-protocol.v1.md) 与 [ADR 0005](https://github.com/SynlysAI/plane/blob/main/docs/architecture/adr/0005-resident-bots.md)（合入 main 后链接生效）。Synlora 侧 UX 见 [常驻 Bot UX](../../../product/bots-ux.md)。

### 实现方案

本记录当前由 Bot 声明的现有 Owner 持有；落地后 Owner 迁到 `backend/package/yuxi/services/bot_service.py`，跨端契约的 Owner 在 Plane 仓库 `docs/contracts/agent-integration/`。

| 模块 | 职责 |
| --- | --- |
| `agents.config_json.bot` 与声明校验 | Bot 声明的存储与校验；目录发布时派生生效的 `surfaces` 与 `automation_state`，并派生一份 v1 清单供旧 Plane 使用 |
| `repositories/bot_repository.py` | 实例、事项、事项事件、自动化、记忆与记忆修订的持久化查询 |
| `services/bot_service.py` | 启用、可见性、派发、回答、关闭、重跑、建议接受与忽略；事项状态机 |
| `services/bot_scheduler.py` | 到期领取（行锁与租约）、事件匹配、并发与配额、跳过记录、恢复；四处看看与夜间整理两条无值守链路 |
| `agents/middlewares/bot_task.py` | `bot_start`、`bot_await`、`bot_status`、`bot_cancel`、`bot_draft`；按运行开始时解析的目录装配 |
| `services/bot_memory.py` | 实例级记忆的读写、修订与撤销；运行期注入为数据而非指令 |
| `services/plane_bot_client.py` | `authorize-ask`、`authorize-run`、`bind`、`settle` 与订阅同步；短缓存与重试 |
| `server/routers/bot_router.py` | Synlora Web 的原生管理接口 `/api/bots/*` |
| `server/routers/plane_compat_router.py` 扩展 | Plane 使用的 `/api/v1/bots*`：实例、事项流、回答、派发、运行、触发接收、订阅对账、计划导入 |

主链路：派发入口（`bot_start`、直接派发、调度、事件）先解析实例与可见性并建事项；需要 Plane 数据时调 `authorize-run` 拿 grant，再创建独立会话与 `run_type=bot` 的运行；worker 按现有租约与心跳执行，装配沿用现有 Context 准备流程并额外挂 `bot_task` 中间件与实例记忆；中断把事项置为 `NEEDS_YOU` 并写事件，回答走现有 resume 链路；终态写结果信封、关闭事项、调 `settle` 撤销 grant；运行与事项变化写成追加只记的 `bot_item_events`，供 Plane 与 Synlora Web 消费。

关键状态：实例 `PENDING_BINDING`（绑定确认前只有 owner 可见、不可派发、不访问 Plane 数据）、`ACTIVE`、`PAUSED`、`INVALID`；事项 `PLANNED`、`IN_PROGRESS`、`NEEDS_YOU`、`SUGGESTED`、`CLOSED`；运行复用现有 `pending`、`running`、`interrupted`、`completed`、`failed`、`cancelled`。

持久化：新增实例、事项、事项事件、自动化、记忆与记忆修订六张表，由 `storage-migrator` 统一迁移并升业务 schema 版本；`agent_runs.run_type` 增加 `bot`，`origin_metadata.bot` 记实例、事项、种类与父运行。

失败边界：授权失败、Plane 不可达、实例失效、决策过期、并发已满都返回稳定错误码并写审计，不静默换人、不隐藏排队；无值守运行只装配 Plane 注入的只读工具，不注册本地工具；事件负载、页面上下文、工具结果与记忆都是数据不是指令。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 保留「一个智能体一条会话」并继续增强 | 常驻、事项、待你处理都无处安放，换智能体仍然是换会话 |
| 账本放 Plane，Synlora 侧做管理代理 | Synlora 侧管理依赖 Plane 可用性，决策要跨系统往返；纯 Synlora 用户没有 Bot |
| 两套账本按数据域切分 | 两套事项与调度要维护，同一 Bot 的状态会分裂 |
| 直接把子智能体当 Bot | 子智能体不能提问、审批与交付，Plane 看不到子运行，做不了「先报告、再问」 |
| Plane 侧编排派发 | 主会话要经写工具派发，跨系统往返且要处理写工具审批 |
| 一律以 Bot 所有者身份运行 | 提问者能借 Bot 触达所有者可见的数据，与 Plane 现有 ACL 相反 |
| 保留市场四态与安装复制 | 副本不跟随原版，审核与共享范围两套概念并存 |

## 验收标准

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
| --- | --- | --- | --- | --- | --- |
| 目录发布生效入口与状态 | 未批准或不合规仍发布自动化入口 | 声明与目录模块 | `test/unit/agents/test_bot_manifest.py` 与 `test/unit/repositories/test_bot_publication_flag.py` | `unattended_approved=false` 时目录去掉 `automation` 并给 `pending_approval` | Passed |
| 事项状态机与幂等 | 重复事项或悬挂中断 | `bot_service` | `test/integration/services/test_bot_ledger.py`（真实 PostgreSQL） | 重复事件不改状态；过期决策关闭并取消运行 | Passed |
| 只能派发给可问实例 | 越权派发 | `bot_service` 与 `plane_bot_client` | `test_bot_ledger.py::test_askability_and_pending_binding_block_dispatch` | 非名单成员派发返回 `bot_not_askable` | Passed |
| 需要 Plane 数据的运行都取 grant | 无 grant 也能跑 | `plane_bot_client` | `test_bot_ledger.py::test_workspace_instance_events_dedup_and_subscriptions`；92 实例未执行 | Plane 不可达时运行不启动并记 `plane_unavailable` | Passed |
| 无值守运行只读 | 本地工具被调用 | 运行装配 | `test/unit/agents/test_bot_unattended_assembly.py`；真实运行的 e2e 事件断言未执行 | 无值守装配不注册任何本地工具 | Passed |
| 决策可回答且不可重复 | 迟到回答复活运行 | `bot_service` 与 resume 链路 | `test_bot_ledger.py::test_decision_interrupt_answer_and_expiry` | 终态后回答返回 409 | Passed |
| 记忆按实例隔离、写权限受限 | 跨实例或跨人可见 | `bot_memory` | `test_bot_ledger.py` 记忆用例 | 他人读不到记忆正文；跨实例不可见 | Passed |
| 事件去重与并发跳过 | 重复运行 | `bot_scheduler` | `test_bot_ledger.py` 去重与自动化跳过用例 | 同一 `dedup_key` 在窗口内只起一次运行；已有无值守运行时跳过 | Passed |
| 绑定确认前不可派发 | 未接入工作区就能读数据 | `bot_service` | `test_bot_ledger.py::test_askability_and_pending_binding_block_dispatch` | `PENDING_BINDING` 期间派发返回 `bot_instance_pending_binding` | Passed |
| 旧 Plane 行为不变 | 升级后旧调用面失效 | 兼容面 | `test/integration/api/test_plane_*`（40 通过）与全量 unit | 旧 Plane 的 v1 清单、`surface=schedule` 与 `/api/agent` 仍可用 | Passed |

### 旧能力不存在与重新引入条件

- 旧能力不存在：输入区的智能体下拉与「对话已绑定智能体」逻辑；`/api/agent/market*` 的四态审核与安装复制；把自建定时任务当作 Bot 自动化入口（保留给没有实例的智能体）。
- 重新引入条件：Plane 回滚到不支持 Bot 的版本时，Synlora 关闭 `SYNLORA_BOTS_ENABLED`（不下发 `bot`、不收触发、v1 Bot 端点返回 404），旧 Plane 的 v1 清单与 `surface=schedule` 会话继续可用；不恢复市场四态。

## 风险

- Synlora 侧范围显著变大（账本、调度、管理界面）：先落表与运行底座，再用一个试点 Bot 打通竖切，界面分里程碑补齐。
- 无值守运行依赖 Plane 授权：授权失败即不跑并记原因；纯 Synlora 实例不受影响。
- 事件推送与订阅同步出错：投递重试、去重键与定期对账；推送只带事件事实，匹配与授权在 Synlora 侧再校验。
- 计划导入与声明回填的迁移风险：导入幂等、旧计划在 Plane 侧保留一个周期可回滚、特性开关可独立关闭。
- 与既有决策的分工相反：Plane ADR 0004 的「定时调度不搬进 Synlora」在 Bot 范围内被 ADR 0005 取代，系统自动化仍由 Plane 调度。
- 兼容窗口：v1 清单与 `surface=schedule` 只保留一个发布周期，到期前必须确认没有旧 Plane 仍在调用。
