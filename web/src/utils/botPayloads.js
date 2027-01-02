/**
 * 生成请求幂等键后缀；优先使用加密随机数。
 */
const requestSuffix = () =>
  globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`

/**
 * 构造 Bot 派发请求体；完成标准为空时不发送字段。
 */
export const buildDispatchPayload = (
  intent,
  params = null,
  doneMeans = '',
  collaboration = null
) => ({
  request_id: `bot-${requestSuffix()}`,
  intent,
  ...(doneMeans ? { done_means: doneMeans } : {}),
  ...(params ? { params } : {}),
  ...(collaboration ? { collaboration } : {})
})

/**
 * 构造 Bot 事项关闭请求体；关闭说明为空时不发送字段。
 */
export const buildClosePayload = (reason = 'cancelled', closeNote = '') => ({
  request_id: `bot-close-${requestSuffix()}`,
  reason,
  ...(closeNote ? { close_note: closeNote } : {})
})
