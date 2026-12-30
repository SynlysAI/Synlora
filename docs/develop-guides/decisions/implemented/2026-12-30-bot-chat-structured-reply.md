# 常驻 Bot 对话的结构化回复与阅读体验

状态：implemented
类型：feature
Owner：web/src/components/bots/BotChatPanel.vue
日期：2026-12-30

## 问题

常驻 Bot 的回复只能是一段纯文本：`plane-agent-result.v1` 把 `findings`、`report`、`data` 限定为三选一，巡检类 Bot 只能把结论写进最多 2000 字符的 `summary`，Synlora Bot 页与 Plane Dock 又都按纯文本渲染，`item.result` 里的信封与 `evidence_refs` 从未被读取。用户看到的是一整段没有分段、表格和依据的段落。

读取方比写入方更严格：Plane 的 `parse_result_envelope` 要求结果恰好命中声明分支，`bot_items` 校验失败只记 warning 并丢弃 `result_summary` 与结果通知。因此正文通道先放宽读取方，再由写入方发布。

## 决策

### 实现方案

契约（Plane 拥有 schema，Synlora 存快照）：

- `plane-agent-result.v1` 的分支约束从 `oneOf` 改为 `anyOf`，并用 `not` 保持 `data` 与其它分支互斥；顶层属性集、`additionalProperties: false`、`report` 仅 `{markdown}`、`summary` 上限不变。
- 常驻 Bot 事项流读取方接受 `findings`+`report`，但在校验前丢弃正文，`parse_result_envelope` 保持严格；事项流仍只写 `result_summary` 与 `landed_refs`，正文不进入 Plane 的镜像、通知与定时计划结果。
- 只接受声明分支的读取方会整条拒绝带正文的信封并按非法输出降级，所以定时计划任务的结果不带正文。

写入方（Synlora）：

- 课题巡检、实验记录巡检与 GFZ 巡检三个预置的人设默认不写正文，只有派发运行规则放开可选 `report.markdown`；无值守运行规则只禁止 `findings` 附带的正文，声明为 `report` 的分支仍按契约写。
- 投影终态时按事项来源剥离非人工派发运行的 `findings` 正文，提示词本身不作为约束。
- 三个预置把全部已发布人设逐字登记在 `superseded_system_prompts`，仍使用其中之一的预置在下次 `ensure_preset` 时升级；后台改过的人设保持不动。`plane-alert-judge` 不变。

读取与渲染：

- Synlora Bot 页与 Plane Dock 把回复拆成结论行、markdown 正文、发现卡片、依据与可展开的对话内过程；正文优先取 `report.markdown`，没有正文时把 `summary` 当 markdown 渲染，发现卡片只在已完成轮次给出。
- 正文渲染不产生外链导航，也不自动加载跨源图片：跨源链接与图片降级为文本，依据 chips 只展示类型与短标识且不可点击；正文超过 20000 字符截断并提示。

## 替代方案

- 只改渲染、不动契约：正文仍受 2000 字符上限约束，表格与长报告会被截断，模型也无法把正文与结论分开。
- 新增协议版本 v2：语义最干净，但两端需要双写过渡，改动面与兼容成本明显更大。
- 让巡检类 Bot 改用 `result_kind=report`：会改变 Plane 自动化对结果种类的判定，影响现有通知与核验链路。
- 给读取方加开关接受 `findings`+`report`：大正文会让事项流整条结果被静默丢弃，改为校验前丢弃正文。

## 后果

- 人工派发运行可以给出分段、表格与列表的正文；无值守与定时运行保持只写 `summary`。
- 事项流不再因为正文体积丢结果；正文只在浏览器内渲染，Plane 镜像、通知与定时计划结果都不含正文。
- 正文不进入模型多轮历史，长回复的追问仍只能依赖摘要。
- `bot-item-event.v1` 文档写明事件负载至多 32 KiB 且当前没有强制，正文变长会放大这一既有偏差。
- 预置人设升级只在启动时发生；登记之外的版本或后台改过的人设不会被覆盖。

## 验证

- Synlora：`python3 scripts/verify_engineering_contracts.py` 与 `python3 -m unittest scripts.test_verify_engineering_contracts` 通过；`docker compose exec -T api python -m pytest test/unit -m "not slow"` 3300 passed / 59 skipped；`test/integration/api/test_bot_chat_api.py` 3 passed；`test/integration/services/test_bot_ledger.py -k optional_body` 1 passed。负向案例：移除剥离逻辑后 `test_strip_optional_body_only_drops_report_next_to_findings` 与集成用例都失败在 report 仍留在信封里。
- Plane：`plane/tests/unit/research/test_bot_items_envelope.py` 与 `plane/tests/contract/app/test_agent_task_schema_contracts.py` 27 passed；`pnpm vitest run tests/components/assistant/{answer-markdown,bot-ux,resident-bots,ai-assistant-panel}.test.*` 131 passed / 12 skipped；`pnpm check:types` 与 `pnpm check:lint` 退出码 0。负向案例：去掉丢弃正文与轮次限制后对应用例失败。
- 真实页面（92，2026-12-30）：GFZ 巡检实例派发两次，第二次要求正文后事项完成，信封含 1043 字符正文（含表格）与 1 条发现；Synlora Bot 页与 Plane Dock 都渲染出 2 个表格、4 个标题与发现卡片，依据 chips 内没有链接。浅色、深色与 375px 截图保留在本地，未入库。
- 预置升级：92 上实验记录巡检与 GFZ 巡检已升级，课题巡检因后台改过人设保持不动；93 只读核对发现其课题巡检仍是更早的已发布版本，已登记进 `superseded_system_prompts`，下次部署会升级，本次未部署 93。
- 未验证：92 的 Synlora `web-prod` 静态站点重建因 npm 镜像超时失败，Synlora 页面验证在开发 web 完成；折叠与遮罩的真实高度只由页面观察覆盖；Plane `pnpm build` 未在本机跑（92 部署已构建）；Synlora 集成测试除上述用例外未全量跑；Plane 事项流层的数据库用例在本机缺测试库。
