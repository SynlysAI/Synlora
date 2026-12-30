# 阶段评估模型墙钟与 Plane 材料读取观测

状态：implemented
类型：feature
Owner：backend/package/yuxi/agents/middlewares/token_usage.py

相关行为由 `backend/package/yuxi/services/plane_mcp_client.py` 与 Plane 的
`research/services/stage_evaluations.py`、`mcp/reading.py` 共同拥有。Plane 拥有材料、
评分规则、输出 schema、版本和业务成功判定；Synlora 拥有通用执行、工具调度、模型调用、
取消和运行记录。

## 问题

阶段 3 固定评估在 93 的最近七天基线中，模型输出与格式修复是主要耗时，而现有审计只有
Model 审计的开始/结束片段：最终回答的 `duration_ms` 可能从首个可展示文本开始，首输出前的
模型等待落在未分类空隙里。`plane_read_resource` 的批量分支已经存在，但 Plane 端逐项读取，
Synlora 也无法把 Plane 服务端计时与 MCP/工具总耗时区分，导致无法判断剩余瓶颈在模型、
数据库/材料读取还是网络编排。

## 决策

### 实现方案

- Plane 在阶段评估 MCP 结果的外层 `_meta.plane_timing` 返回数值计时：`server_ms`、
  `batch_wait_ms`、`lookup_ms_sum`、`content_ms_sum`、条目/失败/超时计数。计时不进入
  `content` 或 `structuredContent`，模型不会读到。
- Synlora 新增 `call_tool_with_meta`，对 `plane_read_resource` 使用
  `content_and_artifact`；artifact 只保留白名单内的数值 Plane 计时，持久化在既有 Tool
  审计输出里。其他工具和模型可见正文不变。
- `TokenUsageMiddleware` 在既有 Run/Thread 用量快照中累加 `model_wall_ms`，覆盖从模型
  请求到完整响应返回的墙钟（含首输出前的内部推理/排队等待）；不新增一次模型调用，也不改变
  普通会话的模型或工具选择。
- Plane 的批量材料读取由 Plane 拥有并发、ACL、输入顺序和 24k 输出预算；Synlora 的
  `httpx.AsyncClient` 在 Run 取消时取消在途工具请求，Plane worker 只读并受单项/总预算约束。
  不建立全局执行队列、第二套任务模型或新的 Run 状态。
- 阶段评估输出/工作流版本、评分和结果归一化由 Plane 拥有（见 Plane ADR 0006）；Synlora
  只渲染通用 workflow 元数据，不复制评分规则或估计业务结论。

## 替代方案

| 方案 | 不采用的原因 |
| --- | --- |
| 在 Synlora 把 Plane 计时拼入工具文本 | 会增加模型 token、改变业务工具契约，并暴露内部实现字段。 |
| 让 Synlora 按工具名猜测 Plane 业务语义 | 评分、材料 ACL 与输出 schema 属于 Plane；通用执行层不应复制领域规则。 |
| 只依赖 Model/Tool 的 `duration_ms` | 最终回答首输出前的模型等待未覆盖，无法区分模型墙钟和纯编排等待。 |
| 为观测新增一次摘要/分类模型调用 | 增加普通会话成本且引入额外失败面，违反不增加模型调用的约束。 |

## 后果

- 运行记录可区分模型调用墙钟、工具总耗时、Plane 服务端计时及未覆盖的编排空隙；工具
  artifact 只包含数值，不保存材料正文、提示词或凭据。
- 旧记录没有 Plane timing artifact 与 `model_wall_ms` 时，读取方按缺失处理，不改变
  历史结论和事件语义。
- 没有自动切换模型或端点；候选模型必须通过独立质量与输出门槛并由部署配置明确拥有。

## 验证

- `docker exec develop-api-1 python -m pytest test/unit/services/test_plane_mcp_client.py
  test/unit/services/test_plane_session_compat_service.py test/unit/agents/test_weekly_report_bot.py
  test/unit/services/test_agent_request_queue_service.py test/unit/middlewares/test_token_usage_middleware.py -q`：
  153 passed；覆盖计时 artifact 白名单、非模型文本透传、Run 取消在途材料请求和模型墙钟累计。
- Plane 侧 v2/v3 输出、批量读取并发/超时/部分失败与 MCP `_meta` 的契约测试见 Plane
  `docs/verification/agent-stage-evaluation-opt3-20261229/README.md`。
- 未部署到 93；生产上线后的七天对照与人工抽检仍未执行，不能把受测模型探针结果写成生产
  验收通过。
