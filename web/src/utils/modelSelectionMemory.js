/**
 * 记住当前用户最后一次成功发送使用的聊天模型。
 *
 * 偏好按 uid 隔离写入 localStorage；只保存 `provider_id:model_id`，不保存 API Key。
 */

const STORAGE_KEY_PREFIX = 'yuxi:last_model_spec:'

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
