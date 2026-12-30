import { botDispatchReceipt } from './botPresentation.js'

/** 把 bot_start 工具返回映射成回执判定所需的事项形状。 */
const itemView = (result) => {
  const itemId = String(result.item_id || '')
  if (!itemId) return null
  return {
    item_id: itemId,
    instance_id: String(result.instance_id || ''),
    status: String(result.item_status || ''),
    start_failed: result.start_failed === true,
    error_code: String(result.error_code || '')
  }
}

/**
 * 主对话派发回执的展示判定；启动失败按真实状态收敛，不显示成成功。
 *
 * Args:
 *   result: bot_start 工具返回的解析结果，尚未返回时为 null。
 *   botLabel: Bot 的展示名。
 *   options: `{ hasResult }` 表示工具是否已返回内容，用于区分「尚未返回」与「结果无法解析」。
 *
 * Returns:
 *   `{ kind: 'pending' }`、`{ kind: 'error', message }` 或
 *   `{ kind: 'receipt', tone, message, item }`。
 */
export const botStartView = (result, botLabel = '常驻 Bot', { hasResult = false } = {}) => {
  if (!result || typeof result !== 'object') {
    return hasResult
      ? { kind: 'error', message: '派发结果无法解析，请到常驻 Bot 页面确认。' }
      : { kind: 'pending' }
  }
  if (result.status === 'error' || result.status === 'failed') {
    return {
      kind: 'error',
      message: String(result.message || result.code || '请稍后重试')
    }
  }
  const item = itemView(result)
  if (!item) {
    return { kind: 'error', message: '派发未返回事项，请到常驻 Bot 页面确认。' }
  }
  return { kind: 'receipt', ...botDispatchReceipt(item, botLabel), item }
}
