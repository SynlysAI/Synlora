import { buildBotEvidence } from './botPresentation.js'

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

const RESULT_SCHEMA = 'plane-agent-result.v1'
const OUTPUT_PATH_RE =
  /(?:^|[^A-Za-z0-9_./-])((?:\.\/)?outputs\/[^\s`"'<>|，。；：！？、（）【】《》()[\]{}]+)/g
const OUTPUT_PATH_TRAILING = /[.,;:!?，。；：！？、）)\]】》”’]+$/u

/** 从不透明文本中提取结果信封；格式不合法时返回 null，绝不把 JSON 当正文。 */
const parseResultEnvelope = (value) => {
  const text = typeof value === 'string' ? value.trim() : ''
  if (!text) return null
  const start = text.indexOf('{')
  const end = text.lastIndexOf('}')
  if (start < 0 || end <= start) return null
  try {
    const parsed = JSON.parse(text.slice(start, end + 1))
    return parsed && typeof parsed === 'object' && parsed.schema === RESULT_SCHEMA ? parsed : null
  } catch {
    return null
  }
}

const resultEnvelopeText = (envelope) => {
  const report = typeof envelope?.report?.markdown === 'string' ? envelope.report.markdown.trim() : ''
  const answer = typeof envelope?.answer === 'string' ? envelope.answer.trim() : ''
  const summary = typeof envelope?.summary === 'string' ? envelope.summary.trim() : ''
  return report || answer || summary
}

const looksLikeStructuredText = (text) => /^[[{]/.test(text) || text.includes(RESULT_SCHEMA)

/** 从文本或结果对象安全提取可读正文；绝不回显机器 JSON 或字符串化对象。 */
export const botSafeResultText = (value) => {
  if (value == null) return ''
  if (typeof value === 'string') {
    const raw = value.trim()
    if (!raw) return ''
    const envelope = parseResultEnvelope(raw)
    if (envelope) return resultEnvelopeText(envelope)
    if (looksLikeStructuredText(raw)) return ''
    return raw
  }
  if (typeof value !== 'object' || Array.isArray(value)) return ''
  if (value.schema === RESULT_SCHEMA) return resultEnvelopeText(value)
  if (value.envelope && typeof value.envelope === 'object') {
    const text = botSafeResultText(value.envelope)
    if (text) return text
  }
  for (const key of ['report', 'answer', 'summary']) {
    if (typeof value[key] === 'string') {
      const text = botSafeResultText(value[key])
      if (text) return text
    }
    if (key === 'report' && typeof value.report?.markdown === 'string') {
      const text = botSafeResultText(value.report.markdown)
      if (text) return text
    }
  }
  return ''
}

const readEnvelope = (item) => {
  if (item?.result?.envelope && typeof item.result.envelope === 'object') return item.result.envelope
  return parseResultEnvelope(item?.summary) || {}
}

/** 找出回答中未经文件服务确认的相对交付路径。 */
export const botUnverifiedOutputPaths = (...values) => {
  const text = values
    .flat()
    .filter((value) => typeof value === 'string')
    .join('\n')
  const paths = []
  for (const match of text.matchAll(OUTPUT_PATH_RE)) {
    const path = String(match[1] || '').trim().replace(OUTPUT_PATH_TRAILING, '')
    if (path && !paths.includes(path)) paths.push(path)
    if (paths.length >= 8) break
  }
  return paths
}

const itemUnverifiedPaths = (item, envelope = readEnvelope(item), extra = []) =>
  botUnverifiedOutputPaths(
    item?.summary,
    item?.result?.summary,
    item?.result?.answer,
    item?.result?.report?.markdown,
    envelope.summary,
    envelope.answer,
    envelope.report?.markdown,
    extra
  )

/** 事项（列表、详情、时间线共用）里未经文件服务确认的相对交付路径。 */
export const botItemUnverifiedPaths = (item) => itemUnverifiedPaths(item)

/** 生成事项摘要的安全纯文本，避免内部结果 JSON 进入列表和时间线。 */
export const botReadableItemSummary = (item) => {
  const envelope = readEnvelope(item)
  const raw = typeof item?.summary === 'string' ? item.summary.trim() : ''
  const text = botSafeResultText(raw) || resultEnvelopeText(envelope)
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
  const summary = botSafeResultText(rawSummary) || resultEnvelopeText(envelope)
  const report =
    typeof envelope.report?.markdown === 'string'
      ? envelope.report.markdown.trim()
      : typeof envelope.answer === 'string'
        ? envelope.answer.trim()
        : ''
  const findings = botChatFindings(item)
  const completedFinding =
    item?.source === 'LOOK_AROUND' &&
    item?.status === 'CLOSED' &&
    item?.closed_reason === 'completed' &&
    (item?.result?.kind === 'finding' || findings.length > 0)
  const status = completedFinding ? { label: '发现', tone: 'muted' } : statusMeta(item)
  const unverifiedPaths = itemUnverifiedPaths(item, envelope)
  const base = {
    ...status,
    text: '',
    conclusion: '',
    body: '',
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
      unverifiedPaths: botUnverifiedOutputPaths(unverifiedPaths, body, conclusion)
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
