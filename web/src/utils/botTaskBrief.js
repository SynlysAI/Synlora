const copyRef = (value) =>
  value && typeof value === 'object'
    ? {
        provider: String(value.provider || ''),
        kind: String(value.kind || ''),
        object_id: String(value.object_id || ''),
        version: String(value.version || '')
      }
    : null

const copyCapabilities = (value) =>
  (Array.isArray(value) ? value : [])
    .map((item) => ({
      capability_id: String(item?.capability_id || ''),
      version: String(item?.version || '')
    }))
    .filter((item) => item.capability_id && item.version)

const copyDelivery = (value) => {
  if (!value || typeof value !== 'object' || !value.kind) return null
  const delivery = { kind: String(value.kind) }
  for (const key of [
    'object_kind',
    'object_id',
    'path',
    'working_copy_id'
  ]) {
    if (value[key]) delivery[key] = String(value[key])
  }
  if (value.delivery_ref) delivery.delivery_ref = copyRef(value.delivery_ref)
  return delivery
}

/** 从服务端表单建立可编辑草稿，并补上清单声明的默认参数。 */
export const taskBriefDefaults = (form) => {
  const selection = form?.selection || {}
  const params = {}
  for (const field of form?.time_window?.fields || []) {
    if (field.default !== undefined) params[field.key] = field.default
  }
  if (selection.params && typeof selection.params === 'object') {
    Object.assign(params, selection.params)
  }
  return {
    scope: {
      relation_modes: Array.isArray(selection.scope?.relation_modes)
        ? [...selection.scope.relation_modes]
        : [],
      object_ids: Array.isArray(selection.scope?.object_ids)
        ? [...selection.scope.object_ids]
        : []
    },
    target: copyRef(selection.target),
    delivery: copyDelivery(selection.delivery),
    declared_capabilities: copyCapabilities(selection.declared_capabilities),
    params
  }
}

/** 目录加载完成时只在用户未编辑意图时回填，避免迟到响应覆盖输入。 */
export const taskBriefLoadedIntent = (editor, responseIntent) => {
  if (editor?.briefCollaborationDirty) return String(editor.intent || '')
  return String(responseIntent || '')
}

/** 生成只读预览请求，不提交尚未由 Plane 解析的交付引用。 */
export const taskBriefResolvePayload = (draft) => {
  const scope = {}
  const modes = Array.isArray(draft?.scope?.relation_modes)
    ? draft.scope.relation_modes.filter(Boolean)
    : []
  const objectIds = Array.isArray(draft?.scope?.object_ids)
    ? draft.scope.object_ids.filter(Boolean)
    : []
  if (modes.length) scope.relation_modes = modes
  if (objectIds.length) scope.object_ids = objectIds
  return {
    scope,
    target: copyRef(draft?.target),
    delivery: copyDelivery(draft?.delivery),
    declared_capabilities: copyCapabilities(draft?.declared_capabilities),
    params: taskBriefParams(draft)
  }
}

/** 读取清单参数并保留显式填写的空字符串和数值 0。 */
export const taskBriefParams = (draft) => {
  const params = {}
  for (const [key, value] of Object.entries(draft?.params || {})) {
    if (value === undefined || value === null) continue
    params[key] = value
  }
  return params
}

/** 专用派发表单拥有自己的参数时，通用表单不得提交隐藏参数覆盖它。 */
export const taskBriefGenericParams = (draft, { dedicatedForm = false } = {}) =>
  dedicatedForm ? {} : taskBriefParams(draft)

/** 判断草稿是否包含需要创建协作契约或提交参数的选择。 */
export const taskBriefTouched = (draft) =>
  Boolean(
    draft?.scope?.relation_modes?.length ||
      draft?.scope?.object_ids?.length ||
      draft?.target ||
      draft?.delivery ||
      draft?.declared_capabilities?.length ||
      Object.keys(taskBriefParams(draft)).length
  )

/** 从已解析预览构造派发或自动化可提交的协作请求。 */
export const taskBriefCollaboration = (preview, draft, { intent = '' } = {}) => {
  const collaboration = {}
  const scope = preview?.selection?.scope || draft?.scope || {}
  const modes = Array.isArray(scope.relation_modes) ? scope.relation_modes.filter(Boolean) : []
  const objectIds = Array.isArray(scope.object_ids) ? scope.object_ids.filter(Boolean) : []
  if (modes.length || objectIds.length) {
    collaboration.scope = {}
    if (modes.length) collaboration.scope.relation_modes = modes
    if (objectIds.length) collaboration.scope.object_ids = objectIds
  }
  const target = copyRef(preview?.target?.selected)
  if (target) collaboration.target = target
  const delivery = copyRef(preview?.delivery?.resolved?.delivery)
  if (delivery) collaboration.delivery = delivery
  const capabilities = copyCapabilities(
    preview?.selection?.declared_capabilities || draft?.declared_capabilities
  )
  if (capabilities.length) collaboration.declared_capabilities = capabilities
  const intentText = String(intent || '').trim()
  if (intentText) collaboration.intent = intentText.slice(0, 4000)
  return Object.keys(collaboration).length ? collaboration : null
}

/** 合并通用参数与专用派发表单参数，同名字段冲突时显式拒绝。 */
export const mergeTaskBriefParams = (baseParams, extraParams) => {
  const merged = { ...(baseParams || {}) }
  for (const [key, value] of Object.entries(extraParams || {})) {
    if (key in merged && merged[key] !== value) {
      return { params: null, error: `参数 ${key} 同时来自两个表单，请只保留一处。` }
    }
    merged[key] = value
  }
  return { params: Object.keys(merged).length ? merged : null, error: '' }
}

/** 给自动化确认页生成四句可读摘要，不读取领域内部字段。 */
export const taskBriefSummary = (preview, draft, { intent = '' } = {}) => {
  const parts = []
  const intentText = String(intent || '').trim()
  if (intentText) parts.push(`要交付：${intentText}`)
  const modes = preview?.selection?.scope?.relation_modes || draft?.scope?.relation_modes || []
  if (modes.length) {
    const labels = new Map(
      (preview?.scope?.options || []).map((item) => [item.key, item.label])
    )
    parts.push(`看哪些对象：${modes.map((mode) => labels.get(mode) || mode).join('、')}`)
  } else if (preview?.scope?.resolved?.available) {
    parts.push(`看哪些对象：默认范围 ${preview.scope.resolved.object_count} 个`)
  }
  if (preview?.target?.selected?.label) {
    parts.push(`目标：${preview.target.selected.label}`)
  }
  const delivery = preview?.delivery?.resolved
  if (delivery?.available) {
    const kind = (preview.delivery.kinds || []).find(
      (item) => item.kind === delivery.delivery?.kind
    )
    const location = delivery.display_path ? ` · ${delivery.display_path}` : ''
    parts.push(`结果去哪里：${kind?.label || delivery.delivery?.kind || '已绑定交付'}${location}`)
  }
  const selected = (preview?.write_policy?.items || []).filter((item) => item.selected)
  if (selected.length) parts.push(`写入边界：${selected.map((item) => item.title).join('、')}`)
  return parts.join('；')
}
