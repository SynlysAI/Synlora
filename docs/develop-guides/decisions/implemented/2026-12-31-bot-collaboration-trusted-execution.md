# Bot 协作可信执行与目录消费

状态：implemented  
类型：architecture  
Owner：backend/package/yuxi/services/bot_run_contract_service.py

## 问题

Plane 已拥有协作能力目录、领域事实和不可变提案，但 Synlora 仍需要把目录、运行授权、用户确认、执行尝试和持久恢复连接成一条可审计链路。若把原始 MCP 工具直接交给模型，或以单一“审批模式”同时控制普通工具、强制规则和资源授权，目录版本、确认上下文、容量冲突和重试都会失去稳定边界。M3 需要在不复制 Plane 业务事实的前提下，保证执行前失败关闭、提案接受后直接命令执行、并发和恢复只产生一次业务结果。

## 决策

### 实现方案

- **目录与适配器。** `bot_collaboration_client.py` 独占 Plane 路由和服务凭证，严格读取目录、范围、授权、提案查询与执行响应。`bot_capability_runtime.py` 按精确能力版本协商协议、Provider 适配器和强制规则；`RunContractRevision` 准备和 worker 准备都重新校验目录协议、适配器版本、规则安装和期限，任何缺失都失败关闭。能力工具只接受目录声明的输入 Schema，不暴露原始 Plane MCP 写工具。
- **追加式运行契约。** `bot_run_contract_revisions` 保存不可变运行修订及摘要；修订记录任务简报、范围、目标、交付、有效能力、授权引用、策略/目录修订、已安装规则和期限。变更追加新修订并保留旧行，最新修订变化会使旧提案失效；共享 `bot-collaboration.v1` 的 `RunContractRevision` 字段保持原样，规则和适配器描述作为 Synlora 自有的附着字段保存，避免破坏 M0 协议。
- **提案与确认。** `bot_collaboration_proposals` 只保存 Plane 提案引用、差异展示投影、目标/交付、输入摘要、规则版本和确认绑定，不保存可提交正文。接受请求核对提案版本、摘要、规则、执行者和当前契约修订，再把唯一执行尝试写入 `bot_execution_attempts` 并登记 `bot_outbox_calls`；worker 调用 Plane 的 `proposals/{id}/execute/`，重复接受、重复投递和恢复都返回原结果，不重新调用模型。工具中断与提案接受分别由不同入口拥有。
- **强制规则与普通确认分离。** `plane.report.submit.confirmation.v1` 和 `plane.chain_task.cancel.confirmation.v1` 由执行层注册；目录要求规则缺失时能力不能进入工具面，提案接受入口在 `always_trust` 下仍要求显式确认全部规则。新建实例普通可选工具默认完全允许，已有实例原值保留；周报角色不再锁定普通工具确认方式。
- **持久队列、租约与取消。** 瞬时容量冲突（如 `bot_collaboration_delivery_busy`、`bot_collaboration_unavailable`）保持在执行尝试中按退避重试；权限拒绝、目标/参数/策略变化、提案过期和能力撤销直接收敛为终态。执行尝试记录稳定操作指纹、幂等编号、lease 和尝试次数；worker 以 call → proposal → attempt 的固定锁序领取，恢复时只有租约过期的尝试可被重新执行。取消会删除持久调用并把未提交提案/尝试标记为取消，worker 在再次领取时仍复查事项与状态，取消不会复活。
- **通用界面与查询。** 新增实例提案查询、提案读取/接受/拒绝、运行契约查询与恢复端点；`BotProposalCard.vue` 使用通用差异、状态、规则确认和结果骨架，不按 Bot 名称或领域分支。普通事项和主对话只读取服务端提案状态，不把内部 JSON 或凭据写入展示投影。
- **Schema 演进。** business Schema 升到 27，只创建 `bot_run_contract_revisions`、`bot_collaboration_proposals` 和 `bot_execution_attempts`，不重写既有实例、事项、运行或确认数据。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 直接把 Plane MCP 工具暴露给模型，再由 Prompt 或审批模式限制 | 能力版本、规则安装、凭证和资源授权会泄漏到模型与通用记录，缺少能力时仍可能调用 |
| 把普通确认、强制确认和资源授权合成一个实例开关 | 完全允许会掩盖必须确认的动作，旧实例迁移还可能被静默放权 |
| 接受提案后再次启动模型执行 | 接受时已确认的变化可能被模型重新解释；无法保证只提交一次或上下文绑定 |
| 在内存或 Redis 中保存待执行提案 | worker 重启、重复投递和取消竞态会丢失业务结果或复活动作 |
| 原地更新运行契约或复制提案正文 | 旧确认无法审计，且通用层会形成第二份可提交事实 |

## 后果

普通旧 Bot 运行和 Plane 旧接口保持原行为；只有携带协作上下文的运行创建并读取运行契约。业务对象、提案正文和幂等提交仍归 Plane，Synlora 负责目录消费、运行授权上下文、确认绑定、执行调度与结果投影。完整 Thread/Turn 自动化、通用工作台和旧领域切换仍由后续里程碑完成；真实模型与 92/93 部署不在本记录的通过范围内。

## 验证

- 后端完整单测：`backend/.venv/bin/python -m pytest backend/test/unit -m 'not slow' -q`，`3473 passed, 1 skipped`；M3 定向单测 19 项通过。
- M3 真实 PostgreSQL/HTTP 集成：`test_bot_collaboration_m3.py` 29 项通过，覆盖目录/授权失败关闭与能力越界、适配器/规则缺失、契约追加与修订重提、提案幂等与并发创建/失效、强制规则、并发接受、容量与临时交付故障重试、权限终止、实例解绑、执行响应篡改、租约恢复、取消不复活和凭据边界。
- 迁移：business v27 从 v26 幂等创建协作表；全新空库运行迁移器到达 business 27、knowledge 2，三张新表存在；本地非 root 环境在既有 runtime identity 步骤因权限限制停止。
- 前端：`botProposal.test.js`、`botPresentation.test.js` 定向 19 项通过；`pnpm run lint:check` 与 `pnpm run build` 通过；Web 全量 658 项通过。
- 真实 Runner 端到端（2027-01-01）：在全新隔离 Plane 业务库运行当前迁移链至 `0367_bot_collaboration_file_delivery_ref`，由 Synlora M3 服务与持久 worker 函数经真实 Plane HTTP 服务、真实 `plane-rws-runner` 和本地 bare Git 远端执行一次 `plane.project_file.write@1` 提案。链路覆盖目录消费、范围/目标/交付解析、契约持久化、提案创建与接受、worker 执行、Runner 租约与原子写入、回读、提交、非强制 push、blob 复核和产物登记；提案与执行尝试均为 `COMMITTED`，提交为 `8f4e0c363f4c6eb6fa04d56751d269d3be5036d9`，文件 SHA-256 为 `536561e35e6d1d95470bf72d810cb20644541356e16ed532bad22b0c59af1beb`。首次 worker 处理 `processed=1`、`succeeded=1`，第二次 `processed=0`，重放返回相同 `operation_id`；远端分支相对 `main` 仅新增一个提交，`main` 不变，Runner 工作副本、裸仓和 Plane 产物引用一致，契约、提案与结果不含服务 Token 或宿主路径。隔离数据库、临时 API 容器、Runner 副本和测试远端均已清理。
- 未验证：真实 Forgejo 远端、独立启动的 Synlora API/worker 进程、真实模型调用、浏览器完整交互矩阵、92/93 部署。
