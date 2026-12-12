# 模型供应商支持仅自己可见的私有模型

状态：implemented
类型：feature
Owner：backend/package/yuxi/models/providers/service.py

## 问题

`model_providers` 原本是全局表，所有启用模型进入同一份 Redis 缓存，`ModelInfo` 没有归属信息；供应商 CRUD、远端模型拉取和连接测试全部要求管理员，`GET /api/system/model-providers/models/v2` 对任意登录用户返回全部全局模型。普通用户无法配置自己的模型与 API Key，管理员也无法在全局模型之外配置仅自己使用的模型。运行时模型解析只校验 spec 是否存在且为 chat，`POST /api/chat/call` 直接接受任意 `model_spec`，因此引入用户私有模型后必须把授权落在 repository 可见性查询与运行时解析边界，不能只做前端列表过滤。

## 决策

### 实现方案

`model_providers` 增加 `owner_uid`（可空，外键 `users(uid) ON DELETE CASCADE`）：`NULL` 表示全局模型，非空表示该用户私有。私有 provider 的 `provider_id` 由服务端按 `u-<uid 哈希 8>-<展示名 slug>` 生成，冲突追加随机后缀；全局 provider 禁止 `u-` 前缀。business schema 从 14 升到 15，`storage-migrator` 在 v9~v14 存量库上补列、索引与外键，全新安装由 `create_all` 创建。

后端新增 `ModelProviderActor(uid, is_admin)` 与 repository 可见性查询：管理员可见全局模型与自己创建的私有模型，普通用户仅可见自己的私有模型。供应商读取、更新、删除、远端模型拉取与连接测试都先经该查询，未命中返回 404。创建时管理员默认 global、普通用户默认 private；普通用户请求 global 返回 403；`visibility` 创建后不可修改。

私有 provider 仅允许 chat：拒绝 `api_key_env`（避免借 provider 探测服务器环境变量）、`is_builtin=true`、embedding/rerank 能力与端点。`base_url`、绝对 `models_endpoint` 与每个 `enabled_models[].base_url_override` 必须为 http/https，默认解析并阻止私网、回环与云元数据地址；内网部署可通过 `YUXI_PRIVATE_MODEL_ALLOW_PRIVATE_NETWORK=true` 显式放行。`models_endpoint` 先 strip 再校验，避免前导空白绕过；空白 `base_url_override` 规范化为 `null`，避免运行时把空格串当作有效地址。私有 provider 的远端模型拉取默认使用 `SSRFGuardTransport`，显式放行内网时不再挂该 transport，与保存时校验语义一致；远端错误响应体不回显给调用者。`models_endpoint` 留空且 provider 具备 chat 能力（含未声明能力的旧数据）时按 `base_url + /models` 拉取 chat 模型，不再静默返回空列表；embedding/rerank-only provider 不额外请求 chat 端点，避免 chat 端点失败导致整体拉取失败。该校验发生在保存时，运行时请求仍由模型 SDK 发出。

通过 `LangChainChatAdapter.call` 的模型连接测试与直接调用失败时只回显 HTTP 状态码与受限字符集/长度的错误码（如 `HTTP 429, code 1308`），不回显私有 `base_url`、响应体或超出该字符集/长度的文本；全局模型的错误仍保留 URL 与异常诊断。该错误脱敏的语义 Owner 是 `backend/package/yuxi/models/chat.py`。OpenAI 兼容路径因此能区分额度耗尽、鉴权失败和网络错误，同时不扩大私有端点信息的暴露面。Agent Run 的错误持久化走 `run_worker` 的独立异常路径，不在本条范围内。

`ModelInfo` 增加 `owner_uid` 并随缓存序列化；缓存键升级为 `yuxi:model_cache:v2`，与旧版本缓存隔离，避免旧进程重建后缺少 `owner_uid` 的条目被新版本误判为全局模型。`GET /models/v2` 增加 `include_private`（默认 false），仅返回全局模型或当前用户自己的私有模型，并带 `is_private` 标记；供应商名称只从全局与当前用户私有 provider 的轻量查询获取。错误信息枚举可用模型时只列全局模型。运行时在 `resolve_agent_run_model_spec(..., uid=...)` 集中校验归属，普通请求、定时任务、子智能体与上下文压缩的调用点全部传 uid；`POST /api/chat/call` 复用同一校验。Agent 配置保存时校验 `kind="llm"` 字段的 spec 可访问，缓存未命中时 fail-closed；共享 Agent 的 API 序列化会按当前用户脱敏无权私有模型 spec。系统配置的 model 字段拒绝私有模型，缓存未命中时同样 fail-closed；通用配置接口 `PUT /api/system/config/options/{key}` 拒绝内部 `system_options` 键，避免绕过系统配置校验。日志中的私有模型 spec 统一替换为 `<private-model>`，缓存未命中时按 `u-` 私有命名空间兜底，不再记录私有 `base_url`。

运行时授权入口 `require_accessible_chat_model` 在缓存查找前拒绝非字符串或空白 spec，`POST /api/chat/call` 先把未类型化的 `meta.model_spec` 规范化为去空白字符串，避免不可哈希值导致 500。Agent 配置的 `kind="llm"` 字段在保存时同时要求当前用户 uid 存在、spec 可解析且模型类型为 chat；缺少 uid 时 fail-closed，不能写入任何模型。模型状态检查接口对全局模型只向管理员回显含 Base URL 的诊断，embedding/rerank 的 `test_connection` 失败消息同样按此门控；普通用户得到通用“模型连接失败”。私有模型所有者仍保留适配器脱敏后的 HTTP 状态码与错误码，流式调用失败也走同一脱敏路径。定时任务创建和更新在保存 `model_spec` 时调用同一授权校验，避免任务保存后才在 dispatch 失败；幂等重放已有创建请求时不重新校验已保存模型。模型管理页的手动添加标识对普通用户不再显示“管理员”。

前端向所有登录用户开放“模型供应商” tab：管理员创建时可切换“仅自己可见”，非管理员固定私有。私有模式隐藏 Provider ID、API Key Env 与 embedding/rerank 字段，能力锁定 chat。`ModelSelectorComponent` 增加 `includePrivate`，聊天输入、Agent 运行时配置与定时任务编辑器传 true；系统配置、知识库、评估、图谱与 embedding/rerank 选择器保持只展示全局模型。私有 provider/模型显示“私有/仅自己”标识；非管理员隐藏刷新缓存按钮并提供“配置我的模型”入口。

## 替代方案

- **新建独立的用户模型表与命名空间 spec（如 `uid:provider:model`）**。需要改所有 spec 解析、Agent/会话/Run 持久化与缓存键，迁移面显著大于单表加 `owner_uid`，且现有全局 provider 行为不变更安全。
- **允许私有 embedding/rerank**。知识库可共享，检索与索引在服务端无用户上下文，会让其他用户间接使用私有 API Key；本决定限定 chat，embedding/rerank 继续由管理员全局配置。
- **管理员可查看/管理全部私有模型**。便于支持与审计，但破坏“私有”语义并扩大密钥暴露面；本决定仅管理员可见自己的私有模型。
- **不校验 `base_url` 网络地址**。实现最小，但普通用户可借模型请求探测内网与云元数据服务；本决定默认阻止并允许环境变量放行。
- **新增用户级默认模型**。当前请求只要求“可配置、可使用”，新增默认模型会扩展 `UserConfig` 与聊天 fallback，超出本次范围。

## 后果

私有 API Key 会进入 PostgreSQL 与 Redis 缓存，和既有全局 provider 相同；本决定不改变加密存储方式，但通过可见性查询与运行时校验缩小可读/可用范围。`base_url` 的 SSRF 校验只在保存时执行，运行时由模型 SDK 直连，不能完全消除 DNS rebinding；需要更强隔离的部署应在网络层限制 egress。

共享 Agent 若引用创建者的私有模型，其他用户运行时会在模型解析处 fail-closed，错误为 `model_not_accessible`；这是刻意的授权边界，但会让共享 Agent 对其他用户不可用。共享 Agent 的 API 序列化在模型缓存可解析归属时会把无权私有模型 spec 脱敏为空；缓存未命中时按 `u-` 私有命名空间兜底脱敏，运行时仍 fail-closed。软删除用户的私有 provider 仍保留在数据库与缓存中，只是不再可访问；硬删除由外键级联清理。系统级配置后端拒绝私有模型；知识库、评估与图谱的前端选择器只展示全局模型，后端不强制校验管理员手工写入的私有 spec，管理员配置这些共享资源时应只选择全局模型。模型连接测试与直接调用的私有模型错误因此能提示额度耗尽等可操作原因，但仍不包含响应体细节；空 `models_endpoint` 无需手工填写即可拉取模型。

## 验证

后端 unit 全量 `docker compose exec api uv run --no-sync pytest test/unit -m "not slow" --timeout=60`：2797 passed、58 skipped；其中私有 provider 约束、ID 生成、`models_endpoint` 前导空白、空白 `base_url_override` 规范化、私有远端模型默认/放行时的 SSRF guard、缓存 `owner_uid` 过滤、缓存未命中日志脱敏、`resolve_agent_run_model_spec` 越权 422、非字符串/空白 spec 422、Agent 配置非 chat 模型与缺 uid fail-closed、系统配置 fail-closed、共享 Agent spec 脱敏（含缓存未命中时的 `u-` 私有命名空间）、定时任务保存时模型校验均有直接断言。真实 HTTP + PostgreSQL 集成：`test_private_model_provider_access.py` 5 passed、`test_schema_migration_version.py` 19 passed、`test_model_provider_uid_header.py` 1 passed（共 25 passed；普通用户创建/查看/更新/删除自己的私有 provider；管理员列表与 `/models/v2` 不含他人私有；普通用户 `/models/v2` 保留全局 provider 展示名；他人 GET/PUT/DELETE/remote-models/status 404；普通用户创建 global 403；`api_key_env`/embedding 能力 400；他人用私有 spec 调用 `/api/chat/call` 返回 422；非字符串 `meta.model_spec` 返回 422；普通用户检查全局模型状态不回显 URL，管理员保留诊断；v14→v15 补列/索引/外键并幂等）。前端 `pnpm run lint:check`、`pnpm run test:unit`（416 passed）、`pnpm run build` 均通过；此前浏览器实测管理员与普通用户：管理员可见“仅自己”私有 provider 及模型“私有”标识，普通用户只能看到自己的私有 provider/模型，系统配置模型选择器不展示私有模型；本次补丁未重复浏览器实测，按钮文案与供应商名称改动由 lint/unit/build 覆盖。`cd docs && pnpm run build` 通过；`python3 scripts/verify_engineering_contracts.py` 与 `python3 -m unittest scripts.test_verify_engineering_contracts` 通过；`cd backend && uv lock --check` 通过；`git diff --check` 通过。

错误回显、端点回退与授权收紧的补充验证：`test/unit/services/test_model_provider_service.py`、`test_model_selectors.py`、`test_agent_run_service.py`、`test_agent_config_service.py`、`test_scheduled_agent_service.py` 定向 219 passed，覆盖空/None/空白 `models_endpoint` 回退、embedding/rerank-only 不额外请求 chat 端点、显式绝对端点保持原样、状态码范围与错误码白名单、响应体与伪造 code 不回显、全局模型 URL 诊断仅管理员可见、非字符串/空白 spec 422、Agent 配置非 chat 模型与缺 uid fail-closed、定时任务保存时模型校验；`docker compose exec api uv run --no-sync --group test pytest test/unit -m "not slow"` 2797 passed、58 skipped（以容器默认用户运行；以 root 运行时 sandbox provisioner 的 uid 断言会因 root 环境失败，与本变更无关）。真实 HTTP 对额度耗尽的私有模型返回 `Error calling private model (HTTP 429, code 1308)`；将 `models_endpoint` 置空后 `remote-models` 仍返回 13 个模型。`python3 scripts/verify_engineering_contracts.py`、`python3 -m unittest scripts.test_verify_engineering_contracts`、`cd docs && pnpm run build`、`git diff --check` 通过。

未执行真实模型端到端调用；本次改动不改变 Run/FIFO/SSE 生命周期，运行时授权由真实 HTTP 集成测试与单元测试覆盖。软删除用户的私有 provider 保留行为已在本记录后果中说明，未单独做删除用户后的缓存收敛测试。
