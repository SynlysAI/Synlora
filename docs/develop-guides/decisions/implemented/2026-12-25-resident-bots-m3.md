# 常驻 Bot M3：常驻呈现、创建与旧能力下线

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/bot_service.py

## 问题

M2 只交付了课题巡检的最小竖切：Bot 首页只有事项，创建要靠模板接口手工拼实例，头像只有 8 个，Synlora 仍有旧的智能体下拉与市场四态；Plane Dock 仍能按智能体切换并创建定时计划，旧会话没有归档语义，手机宽度没有 Dock 入口。

## 决策

1. **主会话固定主助手。** Synlora `AgentView` 不再提供智能体下拉；Plane Dock 移除标题栏选择器与定时入口。两端 `@` 都只插入常驻 Bot 派发标记。
2. **旧会话只读归档。** Synlora 把内置主助手线程与 M3 后新建的自建智能体线程视为可写；M3 前创建的非主助手线程没有服务端活跃标记，按 `agent_id` 与持久化元数据标记 `read_only` / `archived`，保留既有程序化 run API。Plane 会话按 `assistant_id` 或 `assembly.surface=schedule` 标记 `access.read_only` / `access.archived`。旧会话历史可回放，消息、回答、取消与审批模式写入返回 409。
3. **旧计划下线但保留数据。** Plane `agent-dock/agents/` 与 `agent-dock/schedules/` 返回 410；旧计划不再由 beat 调度，数据留给 M5 迁移。新会话拒绝 `assistant_id` 与 `surface=schedule`。
4. **对话式创建先草稿后落库。** 主助手调用 `bot_draft` 生成草稿（支持模板基座、试跑结果与名称冲突提示），草稿存 Redis 30 分钟；用户在草稿卡确认后才创建自建 Agent 与实例。
5. **实例设置归 Synlora，工作区接入归 Plane。** Synlora 管理可见性、团队、显示名与头像、审批、记忆、配额、通知和自建定义；Plane 管理工作区绑定、谁能问、上架与下架。下架先暂停实例再撤销绑定并停新运行，历史保留；再次启用复用原实例并应用本次谁能问、记忆与通知设置后补一次 bind。Plane 委托令牌携带同工作区管理员声明，供 Synlora 放行非 owner 的工作区管理员管理实例；`notification` 增量按节合并，避免连续保存丢失先前覆盖。
6. **模板库替换市场。** Synlora `/bot-templates` 提供模板卡片、详情抽屉与个人/团队启用；市场页签改为跳转模板库，移除申请上架与市场徽标。Plane 工作区设置提供模板库、个人启用、管理员上架与下架。
7. **头像集扩到 24 个。** 每类 4 个内置头像，两端共用 key 与渲染规则；上传支持 PNG/SVG/JPG（≤1 MB），PNG/JPG 在浏览器正方形裁切，SVG 只允许静态基本图形。
8. **移动端入口补齐。** Plane 所有宽度都挂载 Dock；窄屏在右下角提供悬浮入口（智能体已配置时出现），打开后为全宽浮层。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 保留每智能体切换与 Dock 定时入口 | 用户会继续面对一个智能体一条会话和两套自动化入口，无法形成常驻 Bot 的统一事项模型 |
| 继续保留市场申请与复制安装 | 模板只描述基座；复制后的定义会与来源漂移，M5 的回填和退场也无法收敛 |
| 创建时直接落库 Agent 与实例 | 试跑失败、名称冲突或未批准都会留下半成品，草稿卡让用户在确认前可以修改和放弃 |
| 把头像相对 URL 直接交给 Plane 浏览器 | Synlora 与 Plane 不同源，相对路径会落到 Plane 自身域名；代理还会把 Host 改写成容器地址，必须按浏览器 Origin 或显式公开地址归一 |
| 以删除方式下线旧计划和旧会话 | M2 已有真实事项与运行，删除会丢历史；M3 先停调度与写入并保留只读回放，M5 再做迁移和收尾 |

## 后果

- Synlora 新增头像服务、草稿应用、定义读写、记忆修订读取、团队候选与模板端点；Plane 新增 Bot BFF 管理面并补齐自动化、记忆、运行与事项操作。
- `bot-instance.v1` 增加可选 `bot` 与 `automation_state`；旧会话的只读字段属于兼容扩展，不破坏旧客户端。
- 旧市场后端与定时任务数据暂留；M5 负责声明回填、计划迁移、市场状态退场与会话归档收尾。
- 93 生产未触碰；M4 继续自动化周期、事件触发、配额与降噪。

## 验证

- Synlora：Bot 相关 unit、真实 PostgreSQL 账本、Web lint/build 与 Node unit 通过；草稿应用、可见性重绑定与撤销、记忆修订读取均有回归。
- Plane：目标契约测试覆盖 BFF、旧端点 410、旧会话只读与新会话拒绝智能体选择；Web 类型检查、lint 与助手/Bot 组件测试通过。
- 本机与 92 走查矩阵见 Plane 仓库 `docs/verification/resident-bots-m3-20261225/` 与 `docs/verification/resident-bots-m3-92-20261225/`。
