# 新建对话记住上次成功使用的模型

状态：implemented
类型：feature
Owner：web/src/components/AgentChatComponent.vue

## 问题

聊天输入框的模型选择按线程保存在内存中。用户在对话里改用模型 A 后，点击“新建对话”会回退到智能体或系统默认模型，上次手动选择丢失；刷新页面后草稿态的选择也会消失。需要让当前用户的新建对话默认沿用最后一次成功发送所使用的模型，同时不改变已有对话各自绑定模型的语义。

## 决策

### 实现方案

在浏览器本地按用户保存“上次成功发送使用的模型”。输入框展示模型由 `resolveChatModelSpec` 统一解析：已有对话按显式选择、`Conversation.metadata.model_spec`、智能体默认模型；新建对话按显式草稿选择、上次成功发送模型、智能体默认模型。偏好只在运行被接受（非 `rejected`）后写入；发送被 `chat_model_not_found` 或 `model_not_accessible` 拒绝时清除偏好并提示重新选择。

- `web/src/utils/modelSelectionMemory.js` 拥有 `yuxi:last_model_spec:<uid>` 的读写、清除和模型不可用错误识别；只保存 `provider_id:model_id`，不保存 API Key。
- `AgentChatComponent.vue` 通过 `resolveChatModelSpec` 解析当前展示模型；新建线程时通过 `buildThreadMetadata` 把当前展示模型写入线程 metadata，确保发送与附件路径不会在线程创建后回退到智能体默认；发送被接受后写入偏好；失败分支清除偏好并区分“模型不存在”与“无权使用”提示；用户切换时清理草稿键。
- 不新增后端接口、数据库列或迁移。

## 替代方案

- **服务端用户配置**：在 `user_config` 增加 `last_model_spec` 并通过 `/api/user/config` 读写，可跨设备一致；代价是新增 schema 迁移、每次模型变化写服务端，并扩大用户配置契约。当前需求只要求同一浏览器记住上次选择，采用本地存储。
- **按智能体记忆**：每个智能体分别保存上次模型；会保留各智能体默认模型的语义，但实现和测试面更大，且与“记住上次选择”的跨智能体预期不一致。
- **每次选择立即记忆**：在模型选择器点选时写入；实现简单，但只点选未发送的模型会影响下次对话，和“上次使用”不一致。

## 后果

偏好按浏览器和用户隔离，换设备或清理站点数据后不保留；这是当前接受的边界。记忆的模型可能被删除或失效，发送时由后端 422 兜底并清除本地偏好，下次新建对话回退智能体默认模型。已有对话的模型 metadata 不受影响。私有模型 spec 会进入 localStorage，但只包含 `provider_id:model_id`，不包含 API Key。

## 验证

`pnpm run test:unit` 418 passed，其中 `modelSelectionMemory.test.js` 覆盖按用户隔离、空输入、storage 不可用、模型不可用错误识别，以及新建/已有对话的模型解析优先级、“上次模型更新后新草稿立即使用最新模型”和新建线程 metadata 携带当前模型的行为测试；`conversationModelBinding.test.js` 覆盖组件装配、发送后写入偏好和失败清除。`pnpm run lint:check`、`pnpm run build` 通过。真实页面以 testuser 验证：发送使用 `HW-LOCAL:qwen3.8` 后新建对话默认同一模型，刷新后仍保留；将偏好改为不存在的 `HW-LOCAL:missing-model` 后发送返回 422，偏好被清除，新建对话回退 `HW-LOCAL:deepseek-v4.1-flash`。未验证跨设备同步，因为该能力不在本次范围。
