import { getToolCallId, parseToolCallResult } from '../components/ToolCallingResult/toolRegistry.js'
import { isDecisionExpired } from './botItemState.js'

const BOT_ITEM_TOOL_IDS = new Set(['bot_start', 'bot_await', 'bot_status'])
const ANSWERABLE_DECISION_KINDS = new Set(['question', 'approval'])

/**
 * 从线程消息的工具结果里收集本线程派发过的 Bot 事项标识。
 *
 * Args:
 *   messages: 线程消息列表。
 *
 * Returns:
 *   按首次出现顺序去重的事项标识数组。
 */
export const collectBotItemIds = (messages = []) => {
  const ids = []
  const seen = new Set()
  for (const message of Array.isArray(messages) ? messages : []) {
    if (message?.type !== 'ai' || !Array.isArray(message.tool_calls)) continue
    for (const toolCall of message.tool_calls) {
      if (!BOT_ITEM_TOOL_IDS.has(getToolCallId(toolCall))) continue
      const result = parseToolCallResult(toolCall)
      const itemId = String(result?.item_id || '')
      if (!itemId || seen.has(itemId)) continue
      seen.add(itemId)
      ids.push(itemId)
    }
  }
  return ids
}

/**
 * 事项是否仍需当前用户处理决定。
 *
 * Args:
 *   item: 事项对象。
 *
 * Returns:
 *   处于待你处理且当前用户可回答时为 true。
 */
export const isPendingBotDecision = (item) =>
  Boolean(item) &&
  item.status === 'NEEDS_YOU' &&
  Boolean(item.decision) &&
  item.decision.can_answer !== false

/**
 * 线程内待处理决定：保持收集顺序，只保留仍需处理的。
 *
 * Args:
 *   items: 事项列表。
 *
 * Returns:
 *   仍需当前用户处理的事项数组。
 */
export const selectPendingBotDecisions = (items = []) =>
  (Array.isArray(items) ? items : []).filter(isPendingBotDecision)

/**
 * 事项是否仍需当前用户处理并且能在主对话里处理。
 *
 * Args:
 *   item: 事项对象。
 *   now: 判定用的当前时间戳，默认取系统时间。
 *
 * Returns:
 *   仍可回答（未过期且为主对话可回答的种类）时为 true。
 */
export const isBlockingBotDecision = (item, now = Date.now()) =>
  isPendingBotDecision(item) &&
  ANSWERABLE_DECISION_KINDS.has(String(item.decision?.kind || '')) &&
  !isDecisionExpired(item.decision, now)

/**
 * 线程内仍会阻塞发送的决定。
 *
 * Args:
 *   items: 事项列表。
 *   now: 判定用的当前时间戳，默认取系统时间。
 *
 * Returns:
 *   仍可处理的事项数组。
 */
export const selectBlockingBotDecisions = (items = [], now = Date.now()) =>
  (Array.isArray(items) ? items : []).filter((item) => isBlockingBotDecision(item, now))

/**
 * 阻塞发送时的提示文案。
 *
 * Args:
 *   count: 待处理决定数量。
 *
 * Returns:
 *   有待处理决定时返回提示文案，否则返回空字符串。
 */
export const botDecisionBlockText = (count) =>
  count > 0 ? `Bot 有 ${count} 项决定需要你处理，处理后才能继续发送。` : ''
