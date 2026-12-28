const ACTIVE_STATUSES = new Set(['PLANNED', 'IN_PROGRESS'])

const closedReasonLabel = (reason) =>
  ({
    completed: '已完成',
    failed: '运行失败',
    cancelled: '已取消',
    dismissed: '已忽略',
    expired: '已过期',
    superseded: '已合并'
  })[reason] || '已关闭'

const statusMeta = (item) => {
  if (item?.status === 'PLANNED') return { label: '排队中', tone: 'working' }
  if (item?.status === 'IN_PROGRESS') return { label: '处理中', tone: 'working' }
  if (item?.status === 'NEEDS_YOU') return { label: '待你处理', tone: 'attention' }
  if (item?.status === 'CLOSED') {
    const label = closedReasonLabel(item.closed_reason)
    if (item.closed_reason === 'completed') return { label, tone: 'success' }
    if (item.closed_reason === 'failed') return { label, tone: 'danger' }
    return { label, tone: 'muted' }
  }
  return { label: item?.status || '处理中', tone: 'muted' }
}

/** 提取聊天轮次的用户可见回复，不暴露工具调用或隐藏提示词。 */
export const botChatMessage = (item) => {
  const envelope =
    item?.result?.envelope && typeof item.result.envelope === 'object' ? item.result.envelope : {}
  const summary = String(item?.summary || envelope.summary || '').trim()
  const detail = String(envelope.report?.markdown || '').trim()
  const status = statusMeta(item)
  if (item?.start_failed) {
    return {
      label: '未能启动',
      tone: 'danger',
      text: `运行未能启动：${item.error_code || '未知错误'}。已有输入和材料未改动。`,
      detail: ''
    }
  }
  if (item?.status === 'NEEDS_YOU') {
    return {
      text: summary || '这一步需要你确认后继续。',
      detail: '',
      ...status
    }
  }
  if (item?.closed_reason === 'completed') {
    return {
      text: summary || '已完成。',
      detail: detail && detail !== summary ? detail : '',
      ...status
    }
  }
  if (item?.status === 'CLOSED') {
    const note = String(item.close_note || '').trim()
    return {
      text: [summary || status.label, note].filter(Boolean).join('\n\n'),
      detail: '',
      ...status
    }
  }
  return {
    text: summary || '正在处理这条消息。',
    detail: '',
    ...status
  }
}

/** 判断主对话是否仍有一条顺序执行的轮次，避免新消息越过未完成上下文。 */
export const botChatComposerState = (items = []) => {
  const last = items[items.length - 1]
  if (!last) return { disabled: false, reason: '' }
  if (ACTIVE_STATUSES.has(last.status)) {
    return { disabled: true, reason: '上一条消息仍在处理中，完成后可以继续。' }
  }
  if (last.status === 'NEEDS_YOU') {
    return { disabled: true, reason: '请先处理上一条消息中的问题，再继续对话。' }
  }
  return { disabled: false, reason: '' }
}

/** 只有实际运行中的轮次需要轮询，待回答轮次由用户操作恢复。 */
export const botChatShouldPoll = (items = []) =>
  items.some((item) => ACTIVE_STATUSES.has(item?.status))
