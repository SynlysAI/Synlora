import { BOT_ITEM_GROUPS, itemStatusLabel } from './botPresentation.js'

const MAX_TIMEOUT_MS = 2 ** 31 - 1
const KNOWN_STATUSES = new Set(BOT_ITEM_GROUPS.map((group) => group.status))

/**
 * 决策是否已过期。
 *
 * Args:
 *   decision: 事项的 decision 字段。
 *   now: 判定用的当前时间戳，默认取系统时间。
 *
 * Returns:
 *   有可解析的过期时间且已到期时为 true。
 */
export const isDecisionExpired = (decision, now = Date.now()) => {
  const expiresAt = Date.parse(String(decision?.expires_at || ''))
  return Number.isFinite(expiresAt) && expiresAt <= now
}

/**
 * 距离决策过期的毫秒数，用于安排到期定时器。
 *
 * Args:
 *   decision: 事项的 decision 字段。
 *   now: 判定用的当前时间戳，默认取系统时间。
 *
 * Returns:
 *   毫秒数，已过期为 0，没有可解析的过期时间为 null。
 */
export const decisionExpiryDelay = (decision, now = Date.now()) => {
  const expiresAt = Date.parse(String(decision?.expires_at || ''))
  if (!Number.isFinite(expiresAt)) return null
  const delay = expiresAt - now
  if (delay <= 0) return 0
  return Math.min(delay, MAX_TIMEOUT_MS)
}

/**
 * 决策轮次指纹；同一事项换一轮决策时必须重置本地草稿。
 *
 * Args:
 *   item: 事项对象。
 *
 * Returns:
 *   由事项、决策种类、运行、创建与过期时间以及问题标识组成的字符串。
 */
export const decisionFingerprint = (item) => {
  const decision = item?.decision && typeof item.decision === 'object' ? item.decision : {}
  const questions = Array.isArray(decision.questions) ? decision.questions : []
  return [
    String(item?.item_id || ''),
    String(decision.kind || ''),
    String(decision.run_id || ''),
    String(decision.created_at || ''),
    String(decision.expires_at || ''),
    questions.map((question) => String(question?.question_id || '')).join(',')
  ].join('|')
}

/**
 * 事项面板是否展示「重新发起」。
 *
 * Args:
 *   item: `bot-item.v1` 事项对象。
 *
 * Returns:
 *   只有失败或决策过期的已关闭事项可以重跑；记忆维护事项由维护服务接管，不能重跑。
 */
export const canRerunBotItem = (item) =>
  Boolean(item) &&
  item.status === 'CLOSED' &&
  ['failed', 'expired'].includes(item.closed_reason) &&
  item.source !== 'MEMORY_UPKEEP'

/**
 * 按固定分组排列事项；未知状态归入「其他」，不静默丢弃。
 *
 * Args:
 *   items: 事项列表。
 *
 * Returns:
 *   只含非空分组的数组，每项为 `{ status, label, items }`；「其他」排在「已关闭」之前。
 */
export const groupBotItems = (items = []) => {
  const list = Array.isArray(items) ? items : []
  const grouped = BOT_ITEM_GROUPS.map((group) => ({
    status: group.status,
    label: group.label,
    items: list.filter((item) => String(item?.status || '') === group.status)
  })).filter((group) => group.items.length)
  const others = list.filter((item) => !KNOWN_STATUSES.has(String(item?.status || '')))
  if (!others.length) return grouped
  const otherGroup = { status: 'OTHER', label: '其他', items: others }
  const closedIndex = grouped.findIndex((group) => group.status === 'CLOSED')
  if (closedIndex === -1) return [...grouped, otherGroup]
  return [...grouped.slice(0, closedIndex), otherGroup, ...grouped.slice(closedIndex)]
}

/**
 * 事项状态的用户语言展示；未知状态不暴露内部枚举。
 *
 * Args:
 *   item: 事项对象。
 *
 * Returns:
 *   已知状态返回既有中文状态文案，未知状态返回「待确认状态」。
 */
export const botItemStatusDisplay = (item) =>
  item?.start_failed || KNOWN_STATUSES.has(String(item?.status || ''))
    ? itemStatusLabel(item)
    : '待确认状态'
