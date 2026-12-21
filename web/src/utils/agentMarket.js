/** 市场分类的展示名；未知值回落到「通用」。 */
export const MARKET_CATEGORIES = [
  { key: 'research', label: '研究' },
  { key: 'writing', label: '写作' },
  { key: 'data', label: '数据' },
  { key: 'experiment', label: '实验' },
  { key: 'general', label: '通用' }
]

/** 市场状态到展示标签与色调的映射，供卡片徽标复用。 */
export const MARKET_STATUS_LABELS = {
  published: { label: '已上架', color: 'gray' },
  pending: { label: '审核中', color: 'gold' },
  rejected: { label: '已退回', color: 'gray' },
  private: { label: '未上架', color: 'default' }
}

/** Plane 拥有的 8 个页面种类；清单 entry_hints 只能从中选择。 */
export const PAGE_KIND_OPTIONS = [
  { value: 'workspace', label: '工作区首页（workspace）' },
  { value: 'research_project', label: '科研项目（research_project）' },
  { value: 'research_chain', label: '研究链概览（research_chain）' },
  { value: 'research_stage', label: '研究链阶段（research_stage）' },
  { value: 'research_node', label: '研究链节点（research_node）' },
  { value: 'research_task', label: '节点任务（research_task）' },
  { value: 'administrative_project', label: '行政项目（administrative_project）' },
  { value: 'administrative_task', label: '工作项（administrative_task）' }
]

const PARAM_TYPES = ['string', 'integer', 'number', 'boolean']
const PARAM_TYPE_LABELS = { string: '文本', integer: '整数', number: '数字', boolean: '布尔' }

/** 返回分类的展示名。 */
export const categoryLabel = (key) =>
  MARKET_CATEGORIES.find((item) => item.key === key)?.label || MARKET_CATEGORIES.at(-1).label

/** 把 params_schema 的类型映射成表单选项标签。 */
export const paramTypeLabel = (type) => PARAM_TYPE_LABELS[type] || type

/** 能力摘要行的计数：为 0 的不显示，只读预置只给「只读」。 */
export const capabilityCounts = (summary) => {
  if (!summary) return []
  if (summary.readonly) return [{ key: 'readonly', label: '只读', value: null }]
  const counts = []
  if (summary.tools?.length) counts.push({ key: 'tools', label: '工具', value: summary.tools.length })
  if (summary.skills?.length) counts.push({ key: 'skills', label: '技能', value: summary.skills.length })
  if (summary.subagents?.length)
    counts.push({ key: 'subagents', label: '子智能体', value: summary.subagents.length })
  if (summary.knowledges) counts.push({ key: 'knowledges', label: '知识库', value: summary.knowledges })
  return counts
}

/** 把清单里的 schedule 转成表单行；没有 schedule 时给一份带默认值的空行。 */
const scheduleToForm = (schedule) => {
  const def = schedule?.default || {}
  const properties = schedule?.params_schema?.properties || {}
  const required = new Set(schedule?.params_schema?.required || [])
  return {
    every: def.every || 'daily',
    at: def.at || '08:00',
    weekday: def.weekday ?? 1,
    params: Object.entries(properties).map(([name, field]) => ({
      name,
      title: field.title || '',
      type: PARAM_TYPES.includes(field.type) ? field.type : 'string',
      default: field.default ?? '',
      required: required.has(name)
    }))
  }
}

/** 把后端清单转成表单模型；自建智能体默认只开对话入口。 */
export const manifestToForm = (manifest, { superadmin = false } = {}) => {
  const surfaces = new Set(manifest?.surfaces || ['chat'])
  return {
    chat: surfaces.has('chat') || surfaces.size === 0,
    schedule: surfaces.has('schedule') && superadmin,
    scheduleForm: scheduleToForm(manifest?.schedule),
    hints: (manifest?.entry_hints || []).map((hint) => ({
      page_kinds: [...(hint.page_kinds || [])],
      label: hint.label || ''
    }))
  }
}

/** 把表单模型组装回清单；定时开关关闭时不输出 task / schedule。 */
export const buildManifestFromForm = (form) => {
  const surfaces = []
  if (form.chat) surfaces.push('chat')
  if (form.schedule) surfaces.push('schedule')
  const manifest = { schema: 'synlora-agent-manifest.v1', surfaces }
  if (form.schedule) {
    const { scheduleForm } = form
    const properties = {}
    const required = []
    for (const param of scheduleForm.params) {
      if (!param.name?.trim()) continue
      const field = { type: PARAM_TYPES.includes(param.type) ? param.type : 'string' }
      if (param.title?.trim()) field.title = param.title.trim()
      const fallback = param.type === 'integer' || param.type === 'number' ? 0 : param.type === 'boolean' ? false : ''
      field.default = param.default === '' || param.default == null ? fallback : param.default
      properties[param.name.trim()] = field
      if (param.required) required.push(param.name.trim())
    }
    const def = { every: scheduleForm.every, at: scheduleForm.at, timezone: 'Asia/Shanghai' }
    if (scheduleForm.every === 'weekly') def.weekday = Number(scheduleForm.weekday) || 1
    manifest.task = { roles: [], requires_tools: ['research.read'], result_kind: 'report' }
    manifest.schedule = { scope: 'workspace', default: def }
    if (Object.keys(properties).length) {
      manifest.schedule.params_schema = { type: 'object', properties, additionalProperties: false }
      if (required.length) manifest.schedule.params_schema.required = required
    }
  }
  const hints = form.hints
    .filter((hint) => hint.label?.trim() && hint.page_kinds.length)
    .map((hint) => ({ page_kinds: [...hint.page_kinds], label: hint.label.trim() }))
  if (hints.length) manifest.entry_hints = hints
  return manifest
}

/** 比较两份清单是否等价（键排序后序列化）。 */
export const manifestEquals = (left, right) =>
  JSON.stringify(sortKeys(left ?? null)) === JSON.stringify(sortKeys(right ?? null))

const sortKeys = (value) => {
  if (Array.isArray(value)) return value.map(sortKeys)
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.keys(value)
        .sort()
        .map((key) => [key, sortKeys(value[key])])
    )
  }
  return value
}
