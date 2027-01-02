import { buildBotEvidence } from './botPresentation.js'
import {
  botResultArtifacts,
  botResultEnvelope,
  botResultEnvelopeText,
  botSafeResultText,
  botResultUnverifiedPaths,
  botUnverifiedOutputPaths
} from './botResultAdapter.js'

export { botSafeResultText, botUnverifiedOutputPaths } from './botResultAdapter.js'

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

const FINDING_CATEGORY_LABELS = {
  overdue_submission: '逾期未交',
  progress_stalled: '进度停滞',
  requirement_unmet: '材料未满足',
  task_blocked: '任务阻塞'
}

const clipText = (value, max = 240) => {
  const text = String(value ?? '').trim()
  if (!text) return ''
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

const readEnvelope = (item) => {
  return botResultEnvelope(item) || {}
}

const itemUnverifiedPaths = (item, extra = []) => [
  ...botResultUnverifiedPaths(item),
  ...botUnverifiedOutputPaths(extra)
]

/** 事项（列表、详情、时间线共用）里未经文件服务确认的相对交付路径。 */
export const botItemUnverifiedPaths = (item) => itemUnverifiedPaths(item)

/** 生成事项摘要的安全纯文本，避免内部结果 JSON 进入列表和时间线。 */
export const botReadableItemSummary = (item) => {
  const envelope = readEnvelope(item)
  const raw = typeof item?.summary === 'string' ? item.summary.trim() : ''
  const text = botSafeResultText(raw) || botResultEnvelopeText(envelope)
  if (text) return text.slice(0, 2000)
  if (
    item?.result?.kind === 'finding' ||
    (Array.isArray(envelope.findings) && envelope.findings.length > 0)
  ) {
    return '已生成只读发现。'
  }
  return raw ? '已收到结果，但结果格式无法展示。' : ''
}

/**
 * 归一结果信封里的发现：只保留用户可读的标题、描述、分类与依据。
 *
 * Args:
 *   item: 事项对象（`bot-item.v1`）。
 * Returns:
 *   最多 20 条 `{ key, title, description, categoryLabel, evidence }`；不暴露置信度等模型内部信号。
 */
export const botChatFindings = (item) => {
  const source = Array.isArray(readEnvelope(item).findings) ? readEnvelope(item).findings : []
  const findings = []
  for (const raw of source.slice(0, 20)) {
    if (!raw || typeof raw !== 'object') continue
    const title = clipText(raw.title, 200)
    if (!title) continue
    findings.push({
      key: `${findings.length}-${title}`,
      title,
      description: clipText(raw.description, 2000),
      categoryLabel: FINDING_CATEGORY_LABELS[String(raw.category || '')] || '',
      evidence: buildBotEvidence(raw.evidence_refs, { limit: 6 })
    })
  }
  return findings
}

/**
 * 提取聊天轮次的用户可见回复，不暴露工具调用或隐藏提示词。
 *
 * Args:
 *   item: 事项对象（`bot-item.v1`）。
 * Returns:
 *   `{ label, tone, text, conclusion, body, findings, evidence }`：`text` 是纯文本回复，
 *   `body` 是可按 markdown 渲染的正文，`conclusion` 是有正文时的短结论行，
 *   `findings` 是发现卡片，`evidence` 是没有发现时的依据兜底。
 */
export const botChatMessage = (item) => {
  const envelope = readEnvelope(item)
  const rawSummary = typeof item?.summary === 'string' ? item.summary : ''
  const summary = botSafeResultText(rawSummary) || botResultEnvelopeText(envelope)
  const report =
    typeof envelope.report?.markdown === 'string'
      ? botSafeResultText(envelope.report.markdown)
      : typeof envelope.answer === 'string'
        ? botSafeResultText(envelope.answer)
        : ''
  const findings = botChatFindings(item)
  const completedFinding =
    item?.status === 'CLOSED' &&
    item?.closed_reason === 'completed' &&
    (item?.result?.kind === 'finding' || (item?.source === 'LOOK_AROUND' && findings.length > 0))
  const status = completedFinding ? { label: '发现', tone: 'muted' } : statusMeta(item)
  const unverifiedPaths = itemUnverifiedPaths(item)
  const base = {
    ...status,
    text: '',
    conclusion: '',
    body: '',
    artifacts: botResultArtifacts(item),
    findings,
    evidence: findings.length ? null : buildBotEvidence(item?.evidence_refs, { limit: 6 }),
    unverifiedPaths
  }
  if (item?.start_failed) {
    return {
      ...base,
      label: '未能启动',
      tone: 'danger',
      text: `运行未能启动：${item.error_code || '未知错误'}。已有输入和材料未改动。`
    }
  }
  if (item?.status === 'NEEDS_YOU') {
    return {
      ...base,
      text: summary || '这一步需要你确认后继续。'
    }
  }
  if (item?.closed_reason === 'completed') {
    // 正文优先取 report.markdown；没有正文时把摘要按 markdown 渲染，兼容只写 summary 的旧回复。
    const body = report || summary
    const conclusion =
      report && summary && summary !== report && summary.length <= 120 ? summary : ''
    return {
      ...base,
      text: body ? '' : '已完成。',
      conclusion,
      body,
      unverifiedPaths: [
        ...new Set([
          ...unverifiedPaths,
          ...botUnverifiedOutputPaths(body, conclusion)
        ])
      ]
    }
  }
  if (item?.status === 'CLOSED') {
    const note = String(item.close_note || '').trim()
    return {
      ...base,
      text: [summary || status.label, note].filter(Boolean).join('\n\n')
    }
  }
  return {
    ...base,
    text: summary || '正在处理这条消息。'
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
