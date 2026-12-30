# 常驻 Bot 对话的结构化回复与阅读体验

状态：proposed
类型：feature
Owner：web/src/components/bots/BotChatPanel.vue

## 问题

常驻 Bot 的回复只能是一段纯文本：`plane-agent-result.v1` 把 `findings`、`report`、`data` 限定为三选一，巡检类 Bot 只能把结论写进最多 2000 字符的 `summary`，Synlora Bot 页与 Plane Dock 又都按纯文本渲染，`item.result` 里的信封与 `evidence_refs` 从未被读取。用户看到的是一整段没有分段、表格和依据的段落，阅读体验明显差于主对话。

读取方比写入方更严格：Plane 的 `parse_result_envelope` 要求结果恰好命中声明分支，`bot_items` 校验失败只记 warning 并丢弃 `result_summary` 与结果通知。因此任何正文通道都必须先放宽读取方，再由写入方发布。

## 提案

### 实现方案

契约与读取方（Plane 拥有 schema，Synlora 存快照）：

- `plane-agent-result.v1` 的分支约束从 `oneOf` 改为 `anyOf`，并用 `not` 保持 `data` 与其它分支互斥；顶层属性集、`additionalProperties: false`、`report` 仅 `{markdown}`、`summary` 上限全部不变。
- `parse_result_envelope` 增加 `allow_report_with_findings` 开关，默认关闭；只有常驻 Bot 事项流打开，定时计划读取方保持严格，避免正文进入 `plan.last_result`。
- 事项流仍只写 `result_summary` 与 `landed_refs`，Plane 镜像与通知不保存正文；Synlora 事项结果仍保存整封信封。

Synlora Bot 页：

- `web/src/utils/botChat.js` 把回复拆成纯文本、结论行、可渲染正文、发现卡片与依据兜底；正文优先取 `report.markdown`，没有正文时把摘要按 markdown 渲染。
- 正文用既有 `MarkdownPreview` 渲染，新增 `policy="bot"`：非同源图片与链接降级为文本，可执行预览一律省略；`web/src/utils/botMarkdown.js` 负责截断与围栏清理。
- 对话内过程复用既有事项事件端点与 `BotTimeline`，进行中轮次默认展开并增量刷新。

Plane Dock：

- `AnswerMarkdown` 提取为共享组件并支持 `policy="bot"`；`bot-ux.ts` 新增 `botReplyForItem`，`bot-conversation.tsx` 渲染结论、正文、发现卡片、依据与可展开过程。

写入方：课题巡检、实验记录巡检与 GFZ 巡检三个预置的人设默认不写正文，只有派发运行规则放开可选 `report.markdown` 并给出正文写作要求，`summary` 保持一两句话；无值守运行规则只禁止 `findings` 附带的正文，声明为 `report` 的分支仍按契约写。Bot 事项侧同时有真实约束：投影终态时按事项来源剥离非人工派发运行的 `findings` 正文。上一版人设（当前字面量）逐字登记在 `superseded_system_prompts`，已落库且未被后台改过的预置在下次 `ensure_preset` 时升级；更早的历史版本未登记。`plane-alert-judge` 保持不变：它的结果仍会经过 Plane 的严格读取方。

## 替代方案

- 只改渲染、不动契约：正文仍受 2000 字符上限约束，表格与长报告会被截断，模型也无法把正文与结论分开。
- 新增协议版本 v2：语义最干净，但两端需要双写过渡，改动面与兼容成本明显更大。
- 让巡检类 Bot 改用 `result_kind=report`：会改变 Plane 自动化对结果种类的判定，影响现有通知与核验链路。

## 验收标准

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
| --- | --- | --- | --- | --- | --- |
| findings 结果可携带可选 report 正文 | 读取方拒绝新组合，事项结果被丢弃 | Plane 的 plane-agent-result.v1.json 与 parse_result_envelope | Plane pytest plane/tests/unit/research/test_agent_task_result_envelope.py 与 plane/tests/contract/app/test_agent_task_schema_contracts.py，Synlora pytest test/unit/services/test_bot_contract_schemas.py | 未知字段、data 共存与默认严格参数仍被拒绝 | Passed |
| 对话正文按 markdown 渲染且不产生外链或自动加载 | 模型输出被当作可信导航地址 | web/src/utils/botMarkdown.js 与 web/src/components/common/MarkdownPreview.vue | node --test test/unit/botMarkdown.test.js | 跨源图片与链接降级为文本，data 与 javascript 协议被拒绝 | Passed |
| 发现卡片与依据不暴露模型内部信号 | 置信度等内部字段进入用户界面 | web/src/utils/botChat.js | node --test test/unit/botChat.test.js | 断言发现不含 confidence，未知分类不显示标签 | Passed |
| 对话内过程只读本人可见的事项事件 | 越权读取他人事项过程 | backend/package/yuxi/services/bot_service.py | 待重跑 test/integration/api/test_bot_chat_api.py 与事项事件隔离用例 | 另一成员读取同一实例返回 404 | Not run |
| 提示词产出可读正文 | 模型仍把长段落写进 summary | backend/package/yuxi/agents/presets/plane_automation/topic_patrol.py | pytest test/unit/agents/test_builtin_discovery.py 与 test/unit/agents/test_chatbot_prompt.py | 无值守与定时提示词不出现正文许可，alert_judge 人设保持不变 | Passed |
| 非人工派发运行不携带 findings 正文 | 严格读取方判非法，丢掉 result_summary 与结果通知 | backend/package/yuxi/services/bot_run_service.py | pytest test/integration/services/test_bot_ledger.py -k optional_body 与 test/unit/services/test_bot_service_pure.py | 去掉剥离逻辑后两个用例都失败在 report 仍留在信封里 | Passed |
| 真实页面阅读体验 | 折叠或排版在真实布局下失效 | web/src/components/bots/BotChatPanel.vue 与 Plane 的 bot-conversation.tsx | 待阶段三在 92 留真实页面截图 | 跨源图片与链接降级在真实页面仍生效 | Not run |

## 风险

- 正文上限 20 万字符，而 `bot-item-event.v1` 文档写明事件负载至多 32 KiB 且当前没有强制；正文变长会放大既有偏差。
- 同一预置既被常驻 Bot 使用，也被 Plane 定时计划使用；Bot 事项侧由写入侧剥离保证正文只出现在人工派发运行里，提示词规则本身不作为约束。
- Plane 定时计划不经过 Bot 事项，没有写入侧剥离：只有人设默认不写正文这一层提示词约束，模型仍写出正文时会被严格读取方整条拒绝并记为降级。
- 预置只登记了上一版人设，更早的历史版本不会自动升级；这类环境仍按旧人设只写 `summary`。
- 两端版本不一致时，旧的 Plane 读取方会把带正文的信封判为非法，只丢 `result_summary` 与结果通知，Synlora 侧事实不受影响。
- 折叠与遮罩依赖真实布局，容器内单测无法覆盖；未在真实浏览器验证前不能声称阅读体验已达标。
- 正文不进入模型多轮历史，长回复的追问仍只能依赖摘要。
