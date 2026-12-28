# 常驻 Bot 同事式协作 Phase 3

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_memory_service.py
日期：2026-12-28

## 问题

Phase 1–2 已补齐单 Bot 工作约定与跨 Bot 总览，但模板治理、记忆审阅、自动化边界和证据展示仍有缺口：夜间整理产出会直接覆盖当前生效记忆，确认前就进入运行注入；待审详情对比当前版本而非上一版或生效版本；暂停或撤销批准后，自动化修改接口仍可能重新启用；模板库缺少版本与治理边界说明；事项证据只存在于技术详情的 JSON 中。

Phase 3 需要把「有记忆、有边界、可追溯」落实到服务端语义与两端界面，同时避免新增迁移、外部依赖或平行入口。

## 决策

### 实现方案

1. **待审记忆成为真实草稿。** 夜间整理只追加 `author_kind=upkeep` 的 `bot_memory_revisions`，不更新 `bot_memories.content` 与生效修订号；`load_memory_for_run`、`build_upkeep_prompt` 与页面当前正文在确认前继续使用旧版本。`_append_revision` 以 `bot_memories` 行锁和最大修订号追加，允许人工写入在存在待审建议时安全产生新修订并取代旧待审。
2. **审阅接口显式应用或退回。** `GET /memory` 保留当前生效 `content`/`revision`，返回 `pending_review_revision` 与带 `pending` 标记的修订列表；单版详情返回 `pending`、`previous_revision`、`previous_content`，待审对比当前生效版，历史对比上一版。`POST /memory/review` 新增可选布尔 `accepted`（默认 `true`）：应用把最新待审修订写入生效正文，退回保持正文不变；两种结果都追加 `memory.reviewed` 并收敛 Plane 收件箱。仅最新待审整理可决策，已退回、已被取代或已有人工写入返回 `bot_revision_conflict`。升级前已经写入生效正文但尚无审阅事件的整理修订继续标记待审，详情以当前生效正文为基线，界面显示「已生效 · 待确认」并只允许确认收敛；退回同样返回 `bot_revision_conflict`。Plane BFF 透传 `accepted` 并拒绝非布尔值。
3. **记忆界面默认展开可行动差异。** 两端在记忆页顶部展示「整理建议 vN（尚未生效）」与当前生效版本的 diff，提供「应用这次整理」「保留当前正文」；有未保存草稿时禁用决策并提示先保存或还原；历史修订按上一版对比；返回/列表标记「待审」「当前生效」。
4. **自动化重新启用回到服务端边界。** `update_automation` 在修改后仍为启用时重新校验目录 `automation_state=approved`、实例 `ACTIVE` 与四处看看/夜间整理开关，阻止暂停实例、撤销批准或关闭对应开关后的重新启用与编辑；暂停与关闭始终允许。两端自动化页展示只读运行、四处看看只产出建议、夜间整理待审、结果进入站内收件箱的边界；按实例状态、批准、Plane 绑定与对应开关显示阻塞原因，禁用立即运行与编辑但保留暂停。
5. **证据可读、原始信息仍可追溯。** 两端从 `evidence_refs` 解析常见对象类型与短标识，在展开执行过程时展示去重后的「依据 · N」列表；事项元信息显示已附依据数，仅有依据无运行的事项也可展开；完整引用、运行 ID、结构化结果与脱敏事件仍在技术详情。展示不创建外链，避免将模型输出当作可信导航地址。
6. **模板治理信息显性化。** 两端模板卡与详情展示来源、语义化版本和「模板规则」：启用只创建独立实例、不改写模板定义；无人值守按目录批准状态说明；能力按当前授权收窄；记忆整理需人工确认。Plane 工作区设置补本地模板搜索，两端启用确认写明不会自动运行；详情继续不展示提示词与工具参数全文。

### 边界

- 不新增数据库迁移；待审语义复用现有 `bot_memories` 与 `bot_memory_revisions`，以生效修订号与已审阅事件共同判定待审状态。
- 不改变 Plane 授权、审批、周报提交、通知和收件箱权限；应用/退回仍需要 owner 或管理员。
- 不新增轮询、远程字体、外链证据、装饰性动效或模板市场指标。
- 两端只扩展既有 Bot 页面与模板库，不改变主对话、工作区和侧栏信息架构。

## 替代方案

- 在 `bot_memories` 增加 `pending_content` 列：需要迁移，且会把待审正文与追加修订历史分成两套事实，不采用。
- 退回时把当前正文再写成一条同文人工修订：会产生无意义版本并扰动修订号，不采用 `accepted=false` 显式退回。
- 夜间整理直接写入当前记忆、只做事后确认：与界面「确认前不覆盖」及人工确认目标冲突，不采用。
- 在 `GET /memory` 返回全部修订正文：列表响应过大且把详情职责混入摘要接口，不采用。
- 仅在前端用 `revision > memory.revision` 推断待审：历史修订与旧版本数据会误判，不采用；待审由服务端结合最新修订与审阅事件给出。
- 给证据引用自动生成链接：模型输出可能漂移为非可信 URL，当前只展示可读类型与短标识，完整引用留在技术详情。

## 后果

- 夜间整理不再立即改变 Bot 行为，确认前需要人工在记忆页应用或退回；旧数据中已生效的整理修订以「已生效 · 待确认」呈现并可通过一次确认收敛，不能退回。
- `bot_memory_revisions` 中可能出现大于当前生效修订号的待审或被退回记录；读取生效正文时必须使用 `bot_memories.revision`，不能假设最大修订号已生效。
- 自动化暂停/关闭可在任何实例状态下完成，但任何仍启用的自动化修改都依赖目录批准与 `ACTIVE` 实例。
- 证据列表不提供外链导航；需要追溯原始引用时打开事项技术详情。
- 模板治理信息由目录声明和 `automation_state` 派生，不新增模板审核状态或安装量。

## 验证

- 真实 PostgreSQL：`backend/test/integration/services/test_bot_ledger.py -k 'memory or automation'` 16 项通过，覆盖待审不覆盖生效正文、应用/退回、草稿取代、过期应用冲突、旧数据已生效修订确认收敛、关闭开关后不可重启用与自动化启用边界；`backend/test/integration/api/test_bot_chat_api.py` 2 项通过，覆盖 HTTP 记忆待审/应用/退回；`backend/test/integration/api/test_bot_overview_api.py` 2 项通过。完整组合 65 项中 64 项通过，唯一失败为范围外既有主对话投影用例的 `MissingGreenlet`，本任务未修改该链路。
- 前端：Synlora `pnpm run test:unit` 509 项通过；`pnpm run lint:check` 与 `pnpm run build` 通过。Plane 六个相关组件文件 152 项通过；`pnpm --filter web check:types`、`pnpm run build`、定向 `oxlint --deny-warnings` 与 `oxfmt --check` 通过。
- 浏览器夹具：Synlora 46 项断言与 Plane Dock 22 项断言通过，覆盖 375/400/1440、浅深色、待审 diff、应用/退回、草稿保护、自动化阻塞、模板版本与规则、可读依据与原始技术详情；控制台错误 0。
- 未验证：真实后端整页权限联动、真实 Plane 工作区联调、92 部署后表现、Firefox/Safari、真实触屏与读屏设备；93 生产未部署。
