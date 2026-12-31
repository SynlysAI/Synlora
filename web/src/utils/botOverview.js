import { botDisplayName } from './bot_mentions.js'
import { botIsArchived, botStatusLabel, formatBotTimestamp, itemSourceLabel } from './botPresentation.js'

export const OVERVIEW_TABS = [
  { id: 'needs', status: 'NEEDS_YOU', label: '需要你处理' },
  { id: 'active', status: 'IN_PROGRESS', label: '正在负责' }
]

const RETURN_MEMORY_KEY = 'synlora:bot-overview:return'

const clip = (value, limit = 180) => {
  const text = String(value || '')
    .replace(/\s+/g, ' ')
    .trim()
  if (!text) return ''
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text
}

/** 将地址里的页签参数归一到总览的两个页签。 */
export const overviewTabFromQuery = (value) => {
  const normalized = String(value || '').trim()
  if (normalized === 'active' || normalized === 'IN_PROGRESS') return 'active'
  return 'needs'
}

/** 总览页签对应的服务端事项状态。 */
export const overviewStatusForTab = (tab) =>
  overviewTabFromQuery(tab) === 'active' ? 'IN_PROGRESS' : 'NEEDS_YOU'

/** 状态对应的总览页签。 */
export const overviewTabForStatus = (status) =>
  String(status || '') === 'IN_PROGRESS' ? 'active' : 'needs'

/** 总览里的需要处理行优先展示决策摘要，而不是原始标题。 */
export const overviewItemSummary = (item) => {
  const decision = item?.decision && typeof item.decision === 'object' ? item.decision : null
  if (item?.status === 'NEEDS_YOU' && decision) {
    if (decision.kind === 'question') {
      const first = Array.isArray(decision.questions) ? decision.questions[0] : null
      const question = clip(first?.question || '')
      return question ? `需要你回答：${question}` : '需要你回答一个问题'
    }
    if (decision.kind === 'approval') {
      const tool = decision.tool && typeof decision.tool === 'object' ? decision.tool : {}
      const detail = clip(tool.resource || tool.args_preview || '')
      const name = clip(tool.name || '一项操作', 60)
      return detail ? `需要你批准：${name} · ${detail}` : `需要你批准：${name}`
    }
    if (decision.kind === 'proposal') {
      const proposal =
        decision.proposal && typeof decision.proposal === 'object' ? decision.proposal : {}
      return `需要你确认提案：${clip(proposal.summary || decision.summary || '')}`.replace(/：$/, '')
    }
  }
  return clip(item?.summary || item?.title || '')
}

/** 总览事项的机器人、来源、发起人与更新时间。 */
export const overviewItemMetaLabel = (item, instance, now = Date.now()) => {
  const botName = botDisplayName(instance)
  const requester =
    item?.requester &&
    typeof item.requester === 'object' &&
    typeof item.requester.label === 'string'
      ? clip(item.requester.label, 60)
      : ''
  const timestamp = formatBotTimestamp(item?.updated_at || item?.created_at, now)
  return [
    botName,
    itemSourceLabel(item?.source),
    item?.source === 'DISPATCH' ? requester : '',
    timestamp ? `更新于 ${timestamp}` : ''
  ]
    .filter(Boolean)
    .join(' · ')
}

/** 页签计数只汇总当前可派发实例的真实事项计数。 */
export const overviewCountsFromInstances = (instances = []) =>
  instances
    .filter((instance) => instance?.status === 'ACTIVE' && !botIsArchived(instance))
    .reduce(
      (counts, instance) => {
        counts.needs_you += Number(instance?.counts?.needs_you || 0)
        counts.in_progress += Number(instance?.counts?.in_progress || 0)
        return counts
      },
      { needs_you: 0, in_progress: 0 }
    )

/** 队伍卡片的摘要，优先显示真正需要当前用户处理的数量。 */
export const overviewTeamSummary = (instance) => {
  const counts = instance?.counts || {}
  const needsYou = Number(counts.needs_you || 0)
  const inProgress = Number(counts.in_progress || 0)
  if (needsYou) return { text: `${needsYou} 项待你处理`, tone: 'warning' }
  if (inProgress) return { text: `${inProgress} 项进行中`, tone: 'active' }
  const waiting = [
    Number(counts.suggested || 0) ? `${counts.suggested} 条历史发现` : '',
    Number(counts.planned || 0) ? `${counts.planned} 条计划` : ''
  ].filter(Boolean)
  return { text: waiting.join(' · ') || '暂无事项', tone: 'muted' }
}

/** 队伍卡片的状态文字与语气。 */
export const overviewBotStatus = (instance) => {
  if (botIsArchived(instance)) return { label: '已移除', tone: 'muted' }
  if (instance?.status === 'INVALID') {
    return { label: botStatusLabel(instance), tone: 'danger' }
  }
  if (instance?.status === 'PENDING_BINDING' && instance?.binding_error) {
    return { label: '等待重试', tone: 'warning' }
  }
  if (instance?.status === 'ACTIVE') return { label: '可派发', tone: 'active' }
  if (instance?.status === 'PENDING_BINDING') return { label: '等待接入', tone: 'warning' }
  if (instance?.status === 'PAUSED') return { label: '已暂停', tone: 'warning' }
  return { label: '实例失效', tone: 'danger' }
}

/** 记住总览页签、滚动位置与触发项，返回时恢复。 */
export const rememberOverviewReturn = ({ tab, itemId, scrollTop }) => {
  if (typeof sessionStorage === 'undefined') return
  try {
    sessionStorage.setItem(
      RETURN_MEMORY_KEY,
      JSON.stringify({
        tab: overviewTabFromQuery(tab),
        itemId: String(itemId || ''),
        scrollTop: Math.max(0, Number(scrollTop || 0))
      })
    )
  } catch {
    // 隐私模式或存储配额不足时不影响导航。
  }
}

/** 读取返回总览前的页签、滚动位置与触发项。 */
export const readOverviewReturn = () => {
  if (typeof sessionStorage === 'undefined') return null
  try {
    const raw = sessionStorage.getItem(RETURN_MEMORY_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (!parsed || typeof parsed !== 'object') return null
    return {
      tab: overviewTabFromQuery(parsed.tab),
      itemId: typeof parsed.itemId === 'string' ? parsed.itemId : '',
      scrollTop: Math.max(0, Number(parsed.scrollTop || 0))
    }
  } catch {
    return null
  }
}

/** 恢复完成后清除返回记忆，避免下次普通进入总览时跳回旧位置。 */
export const clearOverviewReturn = () => {
  if (typeof sessionStorage === 'undefined') return
  try {
    sessionStorage.removeItem(RETURN_MEMORY_KEY)
  } catch {
    // 忽略存储不可用。
  }
}
