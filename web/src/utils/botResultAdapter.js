const RESULT_SCHEMA = 'plane-agent-result.v1'
const OUTPUT_PATH_RE =
  /(?:^|[^A-Za-z0-9_./-])((?:\.\/)?outputs\/[^\s`"'<>|，。；：！？、（）【】《》()[\]{}]+)/g
const OUTPUT_PATH_TRAILING = /[.,;:!?，。；：！？、）)\]】》”’]+$/u
const SAFE_REFERENCE_URI = /^(?:plane|synlora|artifact):[^\s]+$/i
const UNAVAILABLE_ARTIFACT_STATES = new Set([
  'deleted',
  'revoked',
  'unavailable',
  'expired',
  'denied',
  'invalid'
])
const ARTIFACT_KIND_LABELS = {
  THREAD_ARTIFACT: '对话产物',
  PROJECT_FILE: '项目文件',
  DOMAIN_OBJECT: '业务对象',
  periodic_report: '业务对象',
  chain_task: '业务对象'
}
const HOST_PATH_RE = /(?:^|[\\/])(?:home|tmp|private|var|etc|mnt|opt|users)(?:[\\/]|$)/i
const ABSOLUTE_PATH_TOKEN_RE =
  /(?:^|[\s:：,，。;；()（）[\]【】《》「」『』{}“”‘’"'=<>|`！？、])(?:\/(?!\/)|~[\\/]|[A-Za-z]:[\\/]|\/{3,})/i
const UNC_PATH_TOKEN_RE =
  /(?:^|[\s：,，。;；()（）[\]【】《》「」『』{}“”‘’"'=<>|`！？、])(?:\/\/)[^/\s]+[\\/][^/\s]+/i
const UNC_BACKSLASH_PATH_TOKEN_RE =
  /(?:^|[\s:：,，。;；()（）[\]【】《》「」『』{}“”‘’"'=<>|`！？、])(?:\\\\)[^/\s]+/i
const LOCAL_FILE_URI_RE =
  /(?:^|[\s:：,，。;；()（）[\]【】《》「」『』{}“”‘’"'=<>|`！？、])file:\//i

const clip = (value, limit) => {
  const text = String(value ?? '').trim()
  if (!text) return ''
  return text.length > limit ? `${text.slice(0, limit - 1)}…` : text
}

const safeLabel = (value, limit) => {
  const text = clip(value, limit)
  if (!text) return ''
  if (
    hasAbsolutePath(text) ||
    HOST_PATH_RE.test(text)
  ) {
    return ''
  }
  return text
}

/** 从不透明文本中提取结果信封；格式不合法时返回 null，绝不把 JSON 当正文。 */
export const parseBotResultEnvelope = (value) => {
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

/** 读取事项、结果或信封里的规范结果对象。 */
export const botResultEnvelope = (source) => {
  if (!source || typeof source !== 'object') return null
  if (source.schema === RESULT_SCHEMA) return source
  if (source.result?.envelope && typeof source.result.envelope === 'object') {
    return source.result.envelope
  }
  if (source.result && typeof source.result === 'object') {
    if (source.result.schema === RESULT_SCHEMA) return source.result
    const nested = parseBotResultEnvelope(source.result)
    if (nested) return nested
  }
  if (source.envelope && typeof source.envelope === 'object') return source.envelope
  return parseBotResultEnvelope(source.summary)
}

/** 读取结果或信封的协议名，供既有运行语义判断使用，不直接解释对象内容。 */
export const botResultSchema = (source) => {
  if (!source || typeof source !== 'object') return ''
  for (const value of [
    source.schema,
    source.result?.schema,
    source.result?.envelope?.schema,
    source.envelope?.schema
  ]) {
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return ''
}

const looksLikeStructuredText = (text) => /^[[{]/.test(text) || text.includes(RESULT_SCHEMA)

const envelopeTextPart = (value) => {
  if (typeof value !== 'string') return ''
  const text = value.trim()
  return text && !looksLikeStructuredText(text) ? text : ''
}

/** 取结果信封里的可读正文，优先级与既有回答一致。 */
export const botResultEnvelopeText = (envelope) => {
  const report = envelopeTextPart(envelope?.report?.markdown)
  const answer = envelopeTextPart(envelope?.answer)
  const summary = envelopeTextPart(envelope?.summary)
  return report || answer || summary
}

/** 从文本或结果对象安全提取可读正文；绝不回显机器 JSON 或字符串化对象。 */
export const botSafeResultText = (value) => {
  if (value == null) return ''
  if (typeof value === 'string') {
    const raw = value.trim()
    if (!raw) return ''
    const envelope = parseBotResultEnvelope(raw)
    if (envelope) return botResultEnvelopeText(envelope)
    if (looksLikeStructuredText(raw)) return ''
    return raw
  }
  if (typeof value !== 'object' || Array.isArray(value)) return ''
  if (value.schema === RESULT_SCHEMA) return botResultEnvelopeText(value)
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

/** 找出回答中未经文件服务确认的相对交付路径。 */
export const botUnverifiedOutputPaths = (...values) => {
  const text = values
    .flat()
    .filter((value) => typeof value === 'string')
    .join('\n')
  const paths = []
  for (const match of text.matchAll(OUTPUT_PATH_RE)) {
    const path = String(match[1] || '')
      .trim()
      .replace(OUTPUT_PATH_TRAILING, '')
    if (path && !paths.includes(path)) paths.push(path)
    if (paths.length >= 8) break
  }
  return paths
}

const safeUrl = (value) => {
  const text = String(value || '').trim()
  const hasControlCharacter = [...text].some((character) => {
    const code = character.charCodeAt(0)
    return code < 32 || code === 127
  })
  if (!text || text.length > 2048 || hasControlCharacter) return ''
  if (text.startsWith('/') && !text.startsWith('//')) {
    try {
      const url = new URL(text, 'http://synlora.local')
      return url.origin === 'http://synlora.local' ? `${url.pathname}${url.search}${url.hash}` : ''
    } catch {
      return ''
    }
  }
  try {
    const url = new URL(text)
    if (url.username || url.password) return ''
    return ['http:', 'https:'].includes(url.protocol) ? url.toString() : ''
  } catch {
    return ''
  }
}

const safeDisplayPath = (value) => {
  let text = String(value || '')
    .trim()
    .replaceAll('\\', '/')
  while (text.startsWith('./')) text = text.slice(2)
  if (
    !text ||
    text.length > 1024 ||
    hasAbsolutePath(text)
  ) {
    return ''
  }
  const parts = text.split('/')
  if (parts.some((part) => !part || part === '.' || part === '..')) return ''
  return parts.join('/')
}

const safeReference = (raw) => {
  const value = String(raw || '').trim()
  const remainder = value.replace(/^[^:]+:/, '')
  if (
    value &&
    value.length <= 2048 &&
    SAFE_REFERENCE_URI.test(value) &&
    !remainder.startsWith('///') &&
    !(remainder.startsWith('/') && !remainder.startsWith('//')) &&
    !LOCAL_FILE_URI_RE.test(remainder) &&
    !ABSOLUTE_PATH_TOKEN_RE.test(remainder) &&
    !UNC_BACKSLASH_PATH_TOKEN_RE.test(remainder)
  ) {
    return value
  }
  return ''
}

const hasAbsolutePath = (value) => {
  const text = String(value || '')
  return (
    text.startsWith('/') ||
    text.startsWith('~') ||
    text.startsWith('//') ||
    text.startsWith('\\\\') ||
    ABSOLUTE_PATH_TOKEN_RE.test(text) ||
    UNC_PATH_TOKEN_RE.test(text) ||
    UNC_BACKSLASH_PATH_TOKEN_RE.test(text) ||
    LOCAL_FILE_URI_RE.test(text) ||
    /^[A-Za-z]:[\\/]/.test(text)
  )
}

const artifactReference = (raw) => {
  const explicit = safeReference(raw.resource_uri || raw.reference)
  if (explicit) return explicit
  const provider = clip(raw.provider, 64)
  const kind = clip(raw.kind, 128)
  const objectId = safeLabel(raw.object_id || raw.id, 512)
  const version = safeLabel(raw.version || raw.commit || raw.snapshot_version, 128)
  if (!provider || !kind || !objectId) return ''
  return `${provider}:${kind}:${objectId}${version ? `@${version}` : ''}`
}

const artifactTitle = (raw, path) => {
  const explicit = safeLabel(raw.title || raw.name || raw.file_name, 200)
  if (explicit) return explicit
  if (path) return path.split('/').pop().slice(0, 200)
  return '已提交产物'
}

const normalizeArtifact = (raw) => {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const path = safeDisplayPath(raw.display_path || raw.path)
  const openUrl = safeUrl(
    raw.open_url || raw.url || raw.href || raw.report_url || raw.resource_url || raw.resource_uri
  )
  const downloadUrl = safeUrl(raw.download_url)
  const status = clip(raw.status, 32).toLowerCase()
  const unavailable =
    raw.available === false ||
    UNAVAILABLE_ARTIFACT_STATES.has(status) ||
    Boolean(raw.unavailable_reason)
  const version = safeLabel(raw.version || raw.commit || raw.snapshot_version, 128)
  const kind = clip(raw.kind || raw.delivery?.kind, 128)
  const reference = artifactReference(raw)
  if (!openUrl && !downloadUrl && !reference) return null
  return {
    key: reference || openUrl || `${path}:${version}`,
    title: artifactTitle(raw, path),
    kindLabel: ARTIFACT_KIND_LABELS[kind] || '产物',
    project: safeLabel(raw.project_name || raw.project, 200),
    location: path,
    access: safeLabel(raw.access || raw.access_scope, 120),
    version,
    updatedAt: safeLabel(raw.updated_at || raw.committed_at, 64),
    availabilityLabel: unavailable ? '已不可访问' : '可访问',
    unavailableReason: unavailable
      ? safeLabel(raw.unavailable_reason || raw.reason, 240) ||
        '文件已删除或当前账号无权访问。'
      : '',
    openUrl: unavailable ? '' : openUrl,
    downloadUrl: unavailable ? '' : downloadUrl,
    reference
  }
}

const artifactSources = (source) => {
  if (!source || typeof source !== 'object') return []
  const candidates = []
  const envelopes = [botResultEnvelope(source)].filter(Boolean)
  const roots = [source, source.result, ...envelopes].filter(
    (item) => item && typeof item === 'object' && !Array.isArray(item)
  )
  for (const root of roots) {
    if (Array.isArray(root.artifacts)) candidates.push(...root.artifacts)
    if (root.artifact && typeof root.artifact === 'object') candidates.push(root.artifact)
    if (root.report_url) {
      candidates.push({
        title: root.title || root.report?.title || '已保存结果',
        provider: root.delivery?.provider || root.provider,
        kind: root.delivery?.kind || 'DOMAIN_OBJECT',
        object_id: root.report_id || root.delivery?.object_id,
        version: root.delivery?.version || root.snapshot_version || root.target_version,
        report_url: root.report_url,
        updated_at: root.committed_at
      })
    }
  }
  return candidates
}

/** 把已提交的领域结果投影为统一产物；未确认输出路径不会进入结果。 */
export const botResultArtifacts = (source) => {
  const artifacts = []
  const seen = new Set()
  for (const raw of artifactSources(source)) {
    const artifact = normalizeArtifact(raw)
    if (!artifact || seen.has(artifact.key)) continue
    seen.add(artifact.key)
    artifacts.push(artifact)
    if (artifacts.length >= 20) break
  }
  return artifacts
}

/** 汇总结果文本与只有相对路径、没有提交证明的产物路径，供警告区复用。 */
export const botResultUnverifiedPaths = (source) => {
  const envelope = botResultEnvelope(source)
  const values = [
    source?.summary,
    source?.result?.summary,
    source?.result?.answer,
    source?.result?.report?.markdown,
    envelope?.summary,
    envelope?.answer,
    envelope?.report?.markdown
  ]
  const structuredPaths = []
  for (const raw of artifactSources(source)) {
    if (normalizeArtifact(raw)) continue
    const path = safeDisplayPath(raw?.path || raw?.display_path)
    if (path && !structuredPaths.includes(path)) structuredPaths.push(path)
  }
  return [...new Set([...botUnverifiedOutputPaths(...values), ...structuredPaths])].slice(0, 8)
}

export { RESULT_SCHEMA }
