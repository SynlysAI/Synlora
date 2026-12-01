# Plane 提问结构化应答与默认智能体配置

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/plane_session_compat_service.py

## 问题

- Plane 创建会话时不传助手标识（Plane 的 `create_session` 请求体只有标题、科研上下文、
  MCP 与审批模式），兼容层硬编码回落 `default-chatbot`，部署无法为 Plane 指定专用智能体。
- Plane Agent Dock 原先没有提问卡片。yuxi 的 `ask_user_question` 把 run 置为 `interrupted` 后，
  Plane 把非审批类 `ask/user` 降级成只有 `phase: waiting_user` 的 `run.progress`，问题内容丢失；
  而提问等待期间既不能取消也不能发新消息，会话卡住。Plane 侧的提问卡片（多题、单选/多选、
  自填、逐题跳过）需要兼容层提供两点契约：提问事件带 `tool_call_id`，answer 接口接收
  结构化回答并支持跳过。
- 提问全部跳过时回答为空对象。网页端与 Plane 兼容层都把 `{}` 原样作为 resume 提交，而当前
  安装的 LangGraph 1.2.11 不把空对象当作恢复值：图从断点重新执行后立刻再次抛出同一个中断，
  提问被原样重新发起。2026-12-01 在测试环境复现：同一个提问连续三次以 `{}` 恢复，每次约
  0.2 秒后再次中断，用户看到的是"提交没反应"。

## 决策

### 实现方案

| 模块 | 职责 |
|---|---|
| `services/plane_auth_service.py` | `PlaneConfig.plane_agent_slug`（`PLANE_AGENT_SLUG`） |
| `services/plane_session_compat_service.py` | 新建会话的智能体回落顺序；提问 `ask/user` 负载带 `tool_call_id`；`answer_run` 接收结构化回答 |
| `services/agent_run_service.py` | 空对象 resume 归一为"全部跳过"的说明后再持久化与投递 |
| `server/routers/plane_compat_router.py` | answer 请求体为 `text` 与 `answers` 至少其一，回答条数与长度有界 |

- **智能体回落顺序**：请求体 `assistant_id` → `PLANE_AGENT_SLUG` → `default-chatbot`。
  只影响新建会话。配置的智能体必须对 Plane 用户可见，否则创建会话时返回 404
  （Plane 侧表现为会话创建失败），不做启动期校验。
- **提问事件**：`ask/user`（`kind: question`）负载带 `tool_call_id`，取该内部 run 最近 200 条
  工具消息里 id 最大的 `ask_user_question` 调用；找不到时不带该键，事件照常投影。Plane 用它
  把提问卡片与随后的 `tool/result` 对应，无需硬编码 yuxi 工具名。工具消息在工具开始执行时
  以独立短事务提交，早于中断信标进入事件流。
- **结构化回答**：`answers` 为 `{question_id: answer}`，与 Synlora 网页端提交的 resume 值同形，
  兼容层原样交给 `create_resume_run_view`；跳过的题不出现。未带 `answers` 时沿用旧的纯文本
  形状 `{"answers": [{"answer": text}]}`。审批桥只读 `text`，行为不变。
- **全部跳过**：`create_resume_run_view` 在校验后把空对象换成
  `{"answers": [{"answer": ALL_QUESTIONS_SKIPPED_ANSWER}]}`，恢复 run 的输入消息与幂等
  request_id 都按归一后的值生成。网页端与 Plane 兼容层共用这一入口。
- **主链路**：Plane 提交 `POST /api/v1/runs/{id}/answer`（`answers` + 文本摘要）→ 路由校验
  负载 → `answer_run` 按中断类型组装 resume → `create_resume_run_view` 创建恢复 run 并映射回
  同一 v1 run id。run 不在提问中断状态时返回 409。

## 替代方案

- 让 Plane 在创建会话时传助手标识：需要改 Plane，且 Plane 单测明确断言请求体不含智能体标识。
- 在投影循环里用 Redis 暂存 `ask_user_question` 的调用 id：多一份需要过期的游标状态，
  而工具消息表已经拥有这一事实。
- 把结构化回答拼成文本走旧通道：多题、多选时靠模型自行理解一段文字，对应关系不可靠。
- answer 请求体只收 `answers`：当前生产的 main 分支只认 `text`，Plane 会同时带一段文本摘要，
  两种形状都要能收。
- 只在兼容层把空对象换成文本：Synlora 网页端的全部跳过同样会再次中断，缺陷的 Owner 是
  创建恢复 run 的入口而不是某一个调用方。

## 后果

- 配置的智能体对部分 Plane 用户不可见时，这些用户无法新建会话，需要运维保证其共享范围。
- 未配置 `PLANE_AGENT_SLUG`、且调用方不带 `answers` 时，行为与之前完全一致。
- 全部跳过后模型收到"用户跳过了全部问题，请按已知信息继续"，与等待回答超时的兜底口径一致。
- 回答内容原样进入模型输入，路由按单值 4000 字符、20 项设界；超限返回 422。
- 模型给不同题目重复的 `question_id` 时回答按标识合并，与 Synlora 网页端相同。
- Plane 侧据此实现提问卡片：带题目的 `ask/user` 投影为 `question.required`，同一
  `tool_call_id` 的 `tool/result` 到达即收起卡片；提问事件不带 `tool_call_id` 时卡片只在
  运行终态收起。该事件在 Plane 有两种持久化形状（浏览器在线时保留 `ask/user`，后台补拉时
  写入 `question.required`），历史回放两种都要识别。

## 验证

- 新增单测 14 项通过：提问事件带 `tool_call_id` 且不被同 run 的其他工具消息干扰、找不到工具
  消息时不带该键、结构化回答（含全部跳过的空对象）原样交给创建恢复 run 的入口、未带结构化
  回答时保持纯文本形状、空对象 resume 归一为跳过说明且其余回答不变、新建会话的智能体回落
  顺序、answer 请求体二选一与上限校验、回答端点透传结构化回答
  （`test_plane_session_compat_service.py`、`test_plane_compat_router.py`、
  `test_agent_run_service.py`）。
- 负向案例：在未改动的 HEAD 代码副本上运行首批新用例，9 项失败，原因分别是提问事件缺
  `tool_call_id`、`answer_run` 不接收 `answers`、`PlaneConfig` 无 `plane_agent_slug`、
  `RunAnswerBody` 不存在；去掉空对象归一化后，`{}` 用例因 resume 仍为空对象而失败，
  非空回答与审批两项照常通过。
- LangGraph 行为复现：在隔离进程里用已安装的 LangGraph 1.2.11 构造带 `interrupt()` 的工具
  节点，`Command(resume={})` 再次产生 `__interrupt__`，`Command(resume={"q-1": "a"})` 正常返回。
- `pytest test/unit -m "not slow"`：2652 项通过、58 项跳过，1 项失败为既有的
  `test_builtin_skill_tool_dependencies_resolve`（deep-research 依赖未注册的 `web_search`）。
- 集成（真实 PostgreSQL、Redis 与 HTTP）：新增
  `test_plane_question_projects_with_tool_call_id_and_accepts_structured_answers`——提问中断经
  真实 SQL 投影出带 `tool_call_id` 的 `ask/user`；空文本与超长回答返回 422；结构化回答创建
  恢复 run、输入消息与幂等键为所提交的回答，映射随恢复 run 更新；全部跳过时恢复输入为跳过
  说明；恢复 run 创建后再次回答返回 409。`test_plane_compat_events_api.py` 补了逐测试关闭
  共享 Redis 客户端的 fixture，同文件三个用例与跨文件合跑均不再因事件循环不同而失败。
  三个兼容层集成文件逐文件 6 项通过，sessions 与 events 同进程合跑 5 项通过。
- 测试环境实跑（2026-12-01，经 Plane 页面与真实 worker）：提问事件带 `tool_call_id`；多选
  回答 `{"task_pref": ["literature", "research_chain"]}` 到达模型并完成；恢复 run 投影出的
  `tool/result` 与提问的 `tool_call_id` 相同。
- 改动文件通过 Ruff 检查与格式检查（`plane_compat_router.py` 未使用的 `logger` import 为
  既有问题）；`python3 scripts/verify_engineering_contracts.py` 通过。
- 未验证：修复后的 Plane 翻页式卡片在真实页面上的表现（需重新部署 Plane），以及全部跳过
  经真实 worker 续跑后的最终回复。
