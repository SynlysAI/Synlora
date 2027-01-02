import { botResultArtifacts, botResultUnverifiedPaths } from './botResultAdapter.js'

const STATUS_LABELS = {
  PROPOSED: '等待确认',
  ACCEPTED: '等待执行',
  EXECUTING: '执行中',
  COMMITTED: '已完成',
  FAILED: '执行失败',
  INVALID: '已失效',
  EXPIRED: '已过期',
  CANCELLED: '已取消',
  REJECTED: '已拒绝'
}

const compactText = (value, limit = 240) => {
  const text =
    typeof value === 'string'
      ? value.trim()
      : value === null || value === undefined || typeof value === 'object'
        ? ''
        : String(value)
  if (!text) return ''
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text
}

/** 提案主状态的统一展示文案。 */
export const proposalStatusLabel = (status) => STATUS_LABELS[String(status || '')] || '处理中'

/** 当前提案是否仍可由用户确认。 */
export const proposalActionable = (proposal, now = Date.now()) => {
  if (!proposal || String(proposal.status || '') !== 'PROPOSED') return false
  if (proposal.can_accept === false) return false
  const expiresAt = Date.parse(String(proposal.expires_at || ''))
  return !Number.isFinite(expiresAt) || expiresAt > now
}

/** 当前能力是否要求用户确认已安装的强制规则。 */
export const proposalNeedsConfirmation = (proposal) =>
  Array.isArray(proposal?.required_confirmation_rules) &&
  proposal.required_confirmation_rules.length > 0

/** 把领域差异投影为通用文本行，不按 Bot 名称或领域写分支。 */
export const proposalDiffLines = (proposal) => {
  const diff = proposal?.diff && typeof proposal.diff === 'object' ? proposal.diff : {}
  const lines = []
  const summary = compactText(diff.summary, 400)
  if (summary) lines.push(summary)
  const changes = Array.isArray(diff.changes)
    ? diff.changes
    : Array.isArray(diff.fields)
      ? diff.fields
      : []
  changes.slice(0, 8).forEach((change) => {
    if (!change || typeof change !== 'object') return
    const label = compactText(change.label || change.field || change.name, 80)
    const before = compactText(change.before ?? change.from, 120)
    const after = compactText(change.after ?? change.to, 120)
    if (label && (before || after)) {
      lines.push(`${label}：${before || '—'} → ${after || '—'}`)
    } else if (label) {
      lines.push(label)
    }
  })
  if (diff.before && diff.after && typeof diff.before === 'object' && typeof diff.after === 'object') {
    const keys = Array.from(new Set([...Object.keys(diff.before), ...Object.keys(diff.after)])).slice(
      0,
      8
    )
    keys.forEach((key) => {
      const before = compactText(diff.before[key], 100)
      const after = compactText(diff.after[key], 100)
      if (before !== after) lines.push(`${key}：${before || '—'} → ${after || '—'}`)
    })
  }
  if (diff.effects && typeof diff.effects === 'object') {
    Object.entries(diff.effects)
      .slice(0, 8)
      .forEach(([key, value]) => {
        if (value === null || value === undefined || typeof value === 'object') return
        lines.push(`${key}：${compactText(value, 120)}`)
      })
  }
  return [...new Set(lines.filter(Boolean))].slice(0, 12)
}

/** 生成接受精确提案所需的绑定参数；强制规则必须随确认一起提交。 */
export const proposalConfirmationPayload = (proposal) => {
  const payload = {
    proposal_version: Number(proposal?.proposal_version || 0),
    confirmation_digest: String(proposal?.confirmation_digest || '')
  }
  if (proposalNeedsConfirmation(proposal)) {
    payload.confirmed_rules = proposal.required_confirmation_rules.map(String)
  }
  return payload
}

/** 提案的执行结果只展示结构化结果中的可读摘要。 */
export const proposalResultText = (proposal) => {
  const failure = proposal?.failure && typeof proposal.failure === 'object' ? proposal.failure : null
  if (failure) return compactText(failure.message || failure.code, 240)
  const result = proposal?.result && typeof proposal.result === 'object' ? proposal.result : null
  if (!result) {
    if (proposal?.status === 'ACCEPTED') return '等待执行，系统会自动继续。'
    if (proposal?.status === 'EXECUTING') return '正在执行领域命令。'
    return ''
  }
  const parts = []
  if (result.status) parts.push(`结果：${compactText(result.status, 60)}`)
  if (result.snapshot_version) parts.push(`版本：${compactText(result.snapshot_version, 40)}`)
  return parts.join(' · ') || '领域命令已完成。'
}

const proposalResultSource = (proposal) =>
  proposal?.result && typeof proposal.result === 'object'
    ? { result: proposal.result }
    : proposal

/** 只把提案中明确提交的产物交给统一产物卡。 */
export const proposalArtifacts = (proposal) =>
  botResultArtifacts(proposalResultSource(proposal))

/** 汇总提案结果里尚未由文件服务确认的输出路径。 */
export const proposalUnverifiedPaths = (proposal) =>
  botResultUnverifiedPaths(proposalResultSource(proposal))

/** 生成目标与交付的通用类型摘要。 */
export const proposalBindingSummary = (proposal) => {
  const target = proposal?.target && typeof proposal.target === 'object' ? proposal.target : {}
  const delivery = proposal?.delivery && typeof proposal.delivery === 'object' ? proposal.delivery : {}
  const parts = []
  if (target.kind) parts.push(`目标：${target.kind}`)
  if (delivery.kind) parts.push(`交付：${delivery.kind}`)
  return parts.join(' · ')
}
