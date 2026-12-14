/**
 * 记住当前用户最后一次成功发送使用的聊天模型。
 *
 * 偏好按 uid 隔离写入 localStorage；只保存 `provider_id:model_id`，不保存 API Key。
 */

const STORAGE_KEY_PREFIX = 'yuxi:last_model_spec:'

export const DRAFT_MODEL_KEY = '__draft__'

const resolveStorage = (storage) =>
  storage || (typeof window !== 'undefined' ? window.localStorage : null)

const keyOf = (uid) => `${STORAGE_KEY_PREFIX}${uid}`

export const readLastModelPreference = (uid, storage) => {
  if (!uid) return ''
  const targetStorage = resolveStorage(storage)
  if (!targetStorage) return ''

  try {
    return targetStorage.getItem(keyOf(uid)) || ''
  } catch {
    return ''
  }
}

export const writeLastModelPreference = (uid, spec, storage) => {
  if (!uid || typeof spec !== 'string' || !spec.trim()) return false
  const targetStorage = resolveStorage(storage)
  if (!targetStorage) return false

  try {
    targetStorage.setItem(keyOf(uid), spec.trim())
    return true
  } catch {
    return false
  }
}

export const clearLastModelPreference = (uid, storage) => {
  if (!uid) return false
  const targetStorage = resolveStorage(storage)
  if (!targetStorage) return false

  try {
    targetStorage.removeItem(keyOf(uid))
    return true
  } catch {
    return false
  }
}

export const isModelUnavailableError = (error) => {
  const code = error?.response?.data?.detail?.code
  return code === 'chat_model_not_found' || code === 'model_not_accessible'
}

/**
 * 解析输入框当前应展示的模型。
 *
 * 已有对话：显式选择 > Conversation metadata > 智能体默认。
 * 新建对话：显式草稿选择 > 上次成功发送使用的模型 > 智能体默认。
 */
export const resolveChatModelSpec = ({
  threadId,
  selectedByThread,
  threadModelSpec,
  lastUsedModelSpec,
  agentDefaultModel
}) => {
  const selected = selectedByThread?.[threadId || DRAFT_MODEL_KEY]
  if (selected) return selected
  if (threadId) return threadModelSpec || agentDefaultModel
  return lastUsedModelSpec || agentDefaultModel
}

/**
 * 新建线程时把输入框当前展示的模型写入 metadata，避免线程创建后解析回退到智能体默认。
 */
export const buildThreadMetadata = ({ toolApprovalMode, modelSpec }) => {
  const metadata = { tool_approval_mode: toolApprovalMode }
  if (modelSpec) metadata.model_spec = modelSpec
  return metadata
}
