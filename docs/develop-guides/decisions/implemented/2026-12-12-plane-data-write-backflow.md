# Plane 数据引用与产物回流

状态：implemented
类型：feature
Owner：backend/package/yuxi/services/plane_data_backflow_service.py

## 问题

Synlora 0.11.0 只在展示层渲染数据引用 chip，不写 Plane 的引用、账本或数据产物：
Plane 的写/审计路径当时只有会话鉴权的 HTTP API，Synlora 没有可用的机器凭证。
Plane 11.66.0 在统一 MCP 中补齐 5 个数据写工具后，Synlora 需要决定由谁、在什么时机、
以什么幂等语义调用它们。

## 决策

### 实现方案

- **服务端回流，不进 Agent 工具面。** 引用落库（`plane_record_data_citation`）与产物回流
  （`plane_create_data_product`）由 `plane_session_compat_service` 在工具结果投影和产物交付
  成功后调用，使用线程级 `pum_` 凭证。Agent 仍只装配只读数据工具，避免每个引用都触发审批，
  也避免模型漏调。
- **引用幂等。** `source_id` 取线程稳定 `uuid5`，Plane 按 `(asset, source)` 幂等；同一会话
  重复引用同一资产只保留一条 citation。没有 `asset_revision_id` 的外部引用（例如 SpecLabOS）
  直接跳过，不伪造资产。
- **产物带血缘。** 交付成功后创建 `DATA_PRODUCT`，`input_asset_ids` 取本轮工具结果中的
  固定资产引用；`run_id` 使用 `v1_run_id:delivery_id`，同一 run 的多个产物不会互相重放。
- **账本不重复记。** Plane 的 `plane_read_instrument_data` / `plane_get_data_asset` 已自动写
  访问账本，Synlora 不再调用 `plane_record_data_access`，避免同一读取出现两条记录。
- **绑定与索引走审批。** `plane_link_data`、`plane_request_index` 加入 `PLANE_WRITE_TOOL_NAMES`，
  仅在 `PLANE_WRITE_TOOLS_ENABLED` 开启且会话 `allowed_tools` 包含时装配，执行前由审批中间件
  拦截确认。
- **开关默认关闭。** `PLANE_DATA_BACKFLOW_ENABLED=false` 时不发起任何服务端回流；开启还需要
  Plane 连接为动态科研 `read_write`，且 Plane 侧启用 `RESEARCH_MCP_WRITE_ENABLED` 与工作区
  `research_mcp_write_enabled`。
- **旁路失败不阻塞。** 回流异常只记录 warning，不影响事件投影、对话或产物交付状态。

## 替代方案

- 让 Agent 自己调用写工具：每个引用都要审批，模型可能漏调，且工具面变大。
- 由前端调用：没有机器凭证，且写入不可审计。
- 在对话主链路同步写：MCP 凭证过期或 Plane 不可达会拖慢/阻断对话；改为投影与交付旁路。

## 后果

- 回流依赖线程 MCP 凭证有效期；凭证过期时跳过并告警，用户发送下一条消息后可恢复。
- 引用 chip 的展示口径（前端 `messageProcessor`）与服务端提取逻辑需保持一致；两边都以
  `asset_revision_id` 为准。
- 同一会话跨 run 重复引用同一资产不会新增 citation；这是刻意的幂等，不是丢失。
- `plane_record_data_access` 仍保留给 Plane 无法观察的外部读取；Synlora 当前不调用。

## 验证

- `pytest test/unit/services/test_plane_data_backflow_service.py`：7 passed（提取、跳过外部引用、
  幂等、失败续跑、凭证缺失）。
- `pytest test/unit/services/test_plane_session_compat_service.py`：39 passed（含开关开/关的投影钩子）。
- `pytest test/unit/services/test_plane_mcp_client.py`：16 passed。
