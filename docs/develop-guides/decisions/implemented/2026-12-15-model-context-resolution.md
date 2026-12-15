# 模型上下文窗口统一解析与传播

状态：implemented
类型：bug-fix
Owner：backend/package/yuxi/models/context.py

## 问题

同一个模型在系统里存在多个上下文来源：管理员配置的 `context_length`、LangChain profile、供应商 `/models` 元数据、models.dev 目录和硬编码 100K。自动摘要、Token 用量、overflow 裁剪、模型列表和状态面板各自读取不同来源。生产 GLM 5.4 的 `context_length` 为空，Token 用量快照因此没有 `context_window` 和 `summary_trigger_tokens`，状态面板圆环没有分母并显示“--”；摘要中间件却独立回退 100K，界面承诺的“模型目录或默认 100K”在运行时并不存在。

## 决策

模型上下文和压缩阈值分别由两个唯一 Owner 解析：

- `yuxi.models.context.resolve_model_context` 负责模型能力。优先级为显式 `context_length` > models.dev 供应商精确匹配 > LangChain profile > models.dev model id 全局最小正上下文 > 默认 100K。目录按 model id 精确匹配，大小写不敏感，不做模糊猜测。
- `yuxi.agents.context_limits.resolve_context_limits` 负责压缩策略。显式 `summary_threshold` 优先；上下文未知时保持 100K；其余按上下文 80% 向下取整到整 K。摘要中间件、Token 用量、overflow 裁剪、模型 API 和前端都读取这一结果。
- 后端目录 `model_context_catalog.json` 由前端同一份 `@opencode-ai/models` 快照生成，包含供应商精确映射和 model id 全局最小值；同步测试阻止目录漂移。运行时不联网，目录不可用时回退 100K 并记录 warning。
- `GET /api/system/model-providers/models/v2` 返回生效 `context_length`、来源、自动阈值和来源；admin-only `GET /models/context` 返回候选值和目录版本，便于核查。
- 状态面板圆环按压缩阈值计算，悬浮提示展示完整上下文和阈值；来源为默认值时明确显示“按 100K 估算”。旧线程刷新时，只用同一 Run 的 manifest 补齐缺失字段，不跨 Run 猜测。

### 实现方案

模型能力解析从 `ModelInfo`、`model.profile` 和目录读取候选值，生成带来源的 `ModelContext`；压缩策略生成 `ContextLimits`。摘要中间件接收 resolved context 作为 `max_input_tokens`，使 overflow 裁剪和比例阈值与自动压缩使用同一上下文；Token 用量快照写入 `context_window`、`context_window_source`、`summary_trigger_tokens` 和 `summary_trigger_source`。模型供应商写入路径只接受正整数或空值，远端非法值归一化为空。前端模型选择器和管理页使用 v2 生效值，`context_length` 字段保持可留空作为显式覆盖。

## 替代方案

- 保存模型时把目录值写入 `context_length`：需要重新保存或一次性回填，目录与数据库形成两份来源，拒绝采用。
- 固定 100K 默认：无法满足 GLM 5.4 等已知模型的实际上下文，拒绝采用。
- 运行时调用 models.dev API：引入启动和网络依赖，失败会阻塞对话，拒绝采用。

## 后果

目录上下文大于 100K 的模型会推迟自动压缩，小于 100K 的会提前压缩；这是修正而非回归。目录可能滞后，来源和版本对管理员可见，显式配置始终优先。多来源相差超过 20% 时记录 warning，不自动取最小值，避免不可解释的过早压缩。旧快照只在 manifest 与 `current_run_id` 一致时补齐，无法补齐时保持“上限未知”。模型列表接口不加载模型实例，目录未收录但存在 LangChain profile 的模型在列表中按目录/默认值展示，运行时快照仍以 profile 为准。

## 验证

| 验收主张 | 失败面 | 语义 Owner | 直接证据 / 命令 | 负向案例 | 当前结果 |
|---|---|---|---|---|---|
| 留空模型配置使用目录上下文 | 空值固定落到 100K | `yuxi/models/context.py` | `test_model_context.py`、`test_context_limits.py` | 目录未收录时回退 default | Passed |
| 状态面板圆环有分母 | 快照缺少 `summary_trigger_tokens` | `token_usage.py` | `test_token_usage_middleware.py` 三种快照 | 默认 100K 快照仍返回阈值 | Passed |
| 压缩阈值与圆环口径一致 | 摘要与用量各自解析 | `context_limits.py` | `test_summary_middleware.py`、`test_summary_graph_config.py` | 显式 `summary_threshold` 覆盖自动阈值 | Passed |
| 模型接口返回生效上下文 | v2 接口缺字段 | `model_provider_router.py` | `test_model_provider_router.py`、`test_private_model_provider_access.py` | 非 chat 模型返回 null | Passed |
| 旧快照按同一 Run 补齐 | 跨 Run 猜测上下文 | `chat_service.py` | `test_token_usage_context_enrichment.py` | `current_run_id` 不匹配时不补齐 | Passed |
| 主动压缩使用同一解析结果 | 默认 `summary_threshold=0` 写入 0 并丢上下文 | `context_compression_service.py` | `test_context_compression_service.py` | 显式阈值仍为 2K，自动阈值按目录上下文计算 | Passed |
| 后端目录与前端快照同步 | 目录漂移导致运行时/展示不一致 | `web/scripts/model-context-catalog.mjs` | `model_context_catalog_sync.test.js` | 包版本或目录变化时 CI 失败 | Passed |
| 真实 PostgreSQL 下压缩与私有模型可见性不变 | 路由/持久化回归 | `test_context_compression_router.py`、`test_private_model_provider_access.py` | 真实 PostgreSQL integration | 显式阈值仍为 200K；admin 调试接口对私有模型不可见 | Passed |

最小回归命令：

```bash
cd backend && uv run --group test pytest \
  test/unit/models/test_model_context.py \
  test/unit/agents/test_context_limits.py \
  test/unit/middlewares/test_summary_middleware.py \
  test/unit/middlewares/test_token_usage_middleware.py \
  test/unit/services/test_model_provider_service.py \
  test/unit/server/test_model_provider_router.py \
  test/unit/services/test_token_usage_context_enrichment.py \
  test/unit/services/test_context_compression_service.py -q
cd web && pnpm run test:unit
```

E2E 由 CI 的 `PostgreSQL, readiness and deterministic Agent path` 在完整 Compose 与 deterministic replay provider 上通过；本地未单独复现该环境。生产发布后仍需按模型管理页和状态面板复核 GLM 5.4 的 1M 目录值与圆环阈值。
