/**
 * Plane 科研空间树：节点映射、展示编组与引用文本。
 *
 * Plane 的 `research-workspace-tree.v1` 返回扁平 `nodes` 数组（课题下平铺 + 链接字段）。这里把它编成
 * 用户看到的树：阶段材料挂到阶段、实验外链与附件挂到实验、其余数据面归入固定分组。
 */

export const PLANE_ASSET_TYPES = new Set([
  'ASSET',
  'DATA_PRODUCT',
  'STAGE_MATERIAL',
  'CHAIN_UPLOAD',
  'EXTERNAL_ASSET',
  'EXPERIMENT_ATTACHMENT'
])
export const PLANE_SCOPE_TYPES = new Set(['CHAIN', 'STAGE'])

/** Plane 未返回 `viewer` 时的兜底范围（旧版本 Plane）。 */
export const PLANE_SCOPE_OPTIONS = [
  { value: 'mine', label: '我的' },
  { value: 'mentoring', label: '我指导的' },
  { value: 'group', label: '全组' }
]

/** 范围的一句话定义；「共享」与「全组」同值不同标签，提示按标签区分。 */
export const PLANE_SCOPE_HINTS = {
  mine: '我负责、参与或被指派任务的课题',
  mentoring: '我名下学生的课题',
  group: '我可见的全部课题（含基础研究与产业化）'
}

/** 树内常驻的一行用短句，完整解释放在 ⓘ 弹层。 */
export const PLANE_SCOPE_SHORT_HINTS = {
  mine: PLANE_SCOPE_HINTS.mine,
  mentoring: PLANE_SCOPE_HINTS.mentoring,
  group: '我可见的全部课题'
}

export function planeScopeShortHint(value) {
  return PLANE_SCOPE_SHORT_HINTS[value] || ''
}

export function planeScopeHint(value, label = '') {
  if (value === 'group' && label === '共享') return '我可见的全部课题（含共享给我的）'
  return PLANE_SCOPE_HINTS[value] || ''
}

/** Plane 组织节点的业务板块；未配置时归入「未分组」。 */
export const PLANE_BUSINESS_CATEGORY_LABELS = {
  BASIC_RESEARCH: '基础研究',
  INDUSTRIALIZATION: '产业化',
  MENTOR_GROUP: '导师组'
}
const BUSINESS_CATEGORY_ORDER = ['BASIC_RESEARCH', 'INDUSTRIALIZATION', 'MENTOR_GROUP', 'UNGROUPED']
const UNGROUPED = 'UNGROUPED'
/** L2 及以上才显示文字；L0/L1 只留状态点，减少重复标签。 */
const READINESS_TEXT_MIN = new Set(['L2_READABLE', 'L3_ANALYZABLE', 'L4_VALIDATED'])

export const PLANE_NODE_TYPE_LABELS = {
  WORKSPACE: '工作区',
  ORG_UNIT: '组织',
  STUDENT: '学生',
  CHAIN: '课题',
  STAGE: '阶段',
  STAGE_MATERIAL: '阶段材料',
  EXPERIMENT: '实验',
  EXTERNAL_ASSET: '外部数据',
  RESERVATION: '预约',
  ASSET: '数据文件',
  CHAIN_UPLOAD: '课题上传',
  DATA_PRODUCT: '分析产物',
  EXPERIMENT_ATTACHMENT: '实验附件'
}

/** 阶段代码的中文名；Plane 已下发中文名时以 Plane 为准，这里只兜底旧版本。 */
export const PLANE_STAGE_CODE_LABELS = {
  LITERATURE_REVIEW: '文献调研',
  TOPIC_SELECTION: '选题',
  TOPIC_EVALUATION: '选题评估',
  PRE_EXPERIMENT: '预实验',
  ANALYSIS_PRE_EXPERIMENT: '预实验分析',
  OPENING: '开题',
  EXPERIMENT: '实验',
  ANALYSIS_EXPERIMENT: '实验分析',
  ITERATION: '迭代',
  SUMMARY: '总结',
  PAPER_WRITING: '论文写作',
  COMPLETION: '结题',
  TRANSFER: '转化'
}

export const PLANE_STAGE_STATUS_LABELS = {
  NOT_STARTED: '未开始',
  IN_PROGRESS: '进行中',
  AWAITING_ADVISOR: '待导师审核',
  AWAITING_PI: '待 PI 审核',
  NEEDS_REVISION: '需修改',
  APPROVED: '已通过'
}

const STATUS_TONES = {
  NOT_STARTED: 'gray',
  IN_PROGRESS: 'blue',
  AWAITING_ADVISOR: 'amber',
  AWAITING_PI: 'amber',
  NEEDS_REVISION: 'red',
  APPROVED: 'green'
}

/** 界面不出现 L0–L4：只用用户能理解的就绪度文案。 */
export const PLANE_READINESS_LABELS = {
  L0_STORAGE: '仅存储',
  L1_SEARCHABLE: 'AI 可检索',
  L2_READABLE: 'AI 可读',
  L3_ANALYZABLE: '可分析',
  L4_VALIDATED: '已验证'
}

const READINESS_TONES = {
  L0_STORAGE: 'gray',
  L1_SEARCHABLE: 'gray',
  L2_READABLE: 'teal',
  L3_ANALYZABLE: 'blue',
  L4_VALIDATED: 'green'
}

const EXPERIMENT_DATA_TYPES = new Set(['EXTERNAL_ASSET', 'EXPERIMENT_ATTACHMENT'])
/** 课题下固定分组的顺序；为空的分组不渲染。 */
const CHAIN_GROUPS = [
  { type: 'experiments', label: '实验记录' },
  { type: 'assets', label: '数据文件' },
  { type: 'uploads', label: '课题上传' },
  { type: 'reservations', label: '仪器预约' },
  { type: 'products', label: '分析产物' },
  { type: 'materials', label: '阶段材料' },
  { type: 'other', label: '其他' }
]

const typeOf = (node) => String(node?.type || '').toUpperCase()
const objectId = (node) => String(node?.plane_object?.id || '')
const sortValue = (node) => Number(node?.data?.sort_order ?? 0)

/**
 * 把扁平载荷编成展示树：阶段材料挂阶段，实验外链与附件挂实验，其余数据面归入固定分组。
 * 未开始且没有材料的阶段默认隐藏（showPendingStages 打开时按普通阶段行显示）；
 * 空课题默认隐藏（showEmptyChains 打开时显示并标记「空课题」）。
 * @param {Array<Object>} nodes Plane 返回的 nodes
 * @param {Object} [options]
 * @param {string} [options.scope] 当前范围；非「我的」时课题按负责人排序
 * @param {boolean} [options.showPendingStages] 显示未开始且没有材料的阶段
 * @param {boolean} [options.showEmptyChains] 显示空课题
 * @returns {Array<Object>} a-tree 可渲染的嵌套节点
 */
export function buildResearchTree(
  nodes,
  { scope = 'mine', showPendingStages = false, showEmptyChains = false } = {}
) {
  const byId = new Map()
  for (const node of Array.isArray(nodes) ? nodes : []) {
    if (node?.node_id) byId.set(String(node.node_id), node)
  }

  const childIds = new Map()
  const isChild = new Set()
  const link = (parentId, childId) => {
    if (!byId.has(parentId) || !byId.has(childId)) return
    const siblings = childIds.get(parentId) || []
    if (!siblings.includes(childId)) siblings.push(childId)
    childIds.set(parentId, siblings)
    isChild.add(childId)
  }
  for (const node of byId.values()) {
    const id = String(node.node_id)
    for (const childId of Array.isArray(node.children) ? node.children : []) link(id, String(childId))
    if (node.parent_id) link(String(node.parent_id), id)
  }
  const kids = (id) => (childIds.get(String(id)) || []).map((childId) => byId.get(childId))

  const wrap = (node, children = [], extra = {}) => ({
    key: String(node.node_id),
    title: planeNodeTitle(node),
    isLeaf: children.length === 0,
    children,
    planeNode: node,
    ...extra
  })
  const wrapData = (node) => wrap(node, [], { kind: 'data' })
  const dataCount = (items) =>
    items.reduce(
      (total, item) =>
        total +
        (PLANE_ASSET_TYPES.has(typeOf(item.planeNode)) ? 1 : 0) +
        dataCount(item.children || []),
      0
    )

  const buildChain = (chain) => {
    const chainKey = String(chain.node_id)
    const items = kids(chainKey)
    const stages = items.filter((item) => typeOf(item) === 'STAGE').sort((a, b) => sortValue(a) - sortValue(b))
    const materialCount = new Map(stages.map((stage) => [objectId(stage), 0]))
    const materialsByStage = new Map()
    const orphanMaterials = []
    for (const material of items.filter((item) => typeOf(item) === 'STAGE_MATERIAL')) {
      const stageId = String(material.data?.stage_id || '')
      if (!materialCount.has(stageId)) {
        orphanMaterials.push(material)
        continue
      }
      materialCount.set(stageId, materialCount.get(stageId) + 1)
      materialsByStage.set(stageId, [...(materialsByStage.get(stageId) || []), material])
    }
    const hasStartedStage = stages.some(
      (stage) => String(stage.data?.status || '').toUpperCase() !== 'NOT_STARTED'
    )
    const hasContent = items.some((item) => typeOf(item) !== 'STAGE')
    const hasPendingStages = stages.some((stage) => {
      const status = String(stage.data?.status || '').toUpperCase()
      return status === 'NOT_STARTED' && (materialsByStage.get(objectId(stage)) || []).length === 0
    })
    // 空课题从原始内容判定，不随「显示未开始阶段」开关变化。
    const empty = !hasStartedStage && !hasContent

    const shownStages = []
    for (const stage of stages) {
      const materials = (materialsByStage.get(objectId(stage)) || []).map(wrapData)
      const node = wrap(stage, materials, { kind: 'stage', count: materials.length })
      const started = String(stage.data?.status || '').toUpperCase() !== 'NOT_STARTED'
      // 未开始且没有材料的阶段默认完全隐藏；开关打开时按普通阶段行显示。
      if (started || materials.length > 0 || showPendingStages) shownStages.push(node)
    }

    const experiments = items.filter((item) => typeOf(item) === 'EXPERIMENT')
    const nested = new Set()
    const experimentNodes = experiments.map((experiment) => {
      const attached = items.filter(
        (item) =>
          EXPERIMENT_DATA_TYPES.has(typeOf(item)) && String(item.data?.experiment_id || '') === objectId(experiment)
      )
      attached.forEach((item) => nested.add(String(item.node_id)))
      return wrap(experiment, attached.map(wrapData), { kind: 'experiment' })
    })
    const orphanExperimentData = items.filter(
      (item) => EXPERIMENT_DATA_TYPES.has(typeOf(item)) && !nested.has(String(item.node_id))
    )

    const grouped = {
      experiments: [...experimentNodes, ...orphanExperimentData.map(wrapData)],
      materials: orphanMaterials.map(wrapData)
    }
    for (const item of items) {
      const type = typeOf(item)
      if (['STAGE', 'STAGE_MATERIAL', 'EXPERIMENT', ...EXPERIMENT_DATA_TYPES].includes(type)) continue
      const groupType = { ASSET: 'assets', CHAIN_UPLOAD: 'uploads', RESERVATION: 'reservations', DATA_PRODUCT: 'products' }[
        type
      ] || 'other'
      grouped[groupType] = [...(grouped[groupType] || []), wrapData(item)]
    }
    const children = [...shownStages]
    for (const group of CHAIN_GROUPS) {
      const members = grouped[group.type]
      if (!members || members.length === 0) continue
      children.push({
        key: `${chainKey}:${group.type}`,
        title: group.label,
        isLeaf: false,
        children: members,
        kind: 'group',
        groupType: group.type,
        count: members.length,
        selectable: false
      })
    }
    return wrap(chain, children, {
      kind: 'chain',
      count: dataCount(children),
      empty,
      hasPendingStages
    })
  }

  const visiting = new Set()
  const isVisibleChain = (node) =>
    node.kind !== 'chain' ||
    !node.empty ||
    showEmptyChains ||
    (showPendingStages && node.hasPendingStages)
  const sortChains = (chains) =>
    chains.sort((a, b) => {
      const emptyRank = Number(Boolean(a.empty)) - Number(Boolean(b.empty))
      return (
        emptyRank ||
        String(a.planeNode?.data?.owner_name || '').localeCompare(
          String(b.planeNode?.data?.owner_name || ''),
          'zh'
        ) ||
        String(a.title).localeCompare(String(b.title), 'zh')
      )
    })
  const buildNode = (node) => {
    const key = String(node.node_id)
    if (visiting.has(key)) return null
    visiting.add(key)
    let result
    if (typeOf(node) === 'CHAIN') result = buildChain(node)
    else {
      const children = kids(key)
        .map((child) => (typeOf(child) === 'CHAIN' ? buildChain(child) : buildNode(child)))
        .filter(Boolean)
        .filter(isVisibleChain)
      if (typeOf(node) === 'WORKSPACE' && scope !== 'mine') sortChains(children)
      result = wrap(node, children, {
        kind: typeOf(node) === 'WORKSPACE' ? 'workspace' : 'node',
        count: dataCount(children)
      })
    }
    visiting.delete(key)
    return result
  }

  const roots = [...byId.values()]
    .filter((node) => !isChild.has(String(node.node_id)))
    .map(buildNode)
    .filter(Boolean)

  const categoryRank = (category) => {
    const index = BUSINESS_CATEGORY_ORDER.indexOf(category)
    return index === -1 ? BUSINESS_CATEGORY_ORDER.length : index
  }

  /** 单工作区且根下全是课题、且 Plane 下发了小组数据时，编成「板块 → 小组 → 课题」。 */
  const groupChains = (tree) => {
    if (tree.length !== 1) return tree
    const root = tree[0]
    if (root.kind !== 'workspace') return tree
    const chainNodes = (root.children || []).filter((child) => child.kind === 'chain')
    const hasGroupData = chainNodes.some((child) => child.planeNode?.data?.group)
    // 旧版 Plane 或根下混有非课题节点：保持平铺，不丢节点。
    if (!hasGroupData || chainNodes.length !== (root.children || []).length) {
      return root.children?.length ? [root] : []
    }

    const divisions = new Map()
    for (const chain of chainNodes) {
      if (!isVisibleChain(chain)) continue
      const group = chain.planeNode?.data?.group || {}
      const rawCategory = String(group.business_category || '')
      // 只认 Plane 已知板块；未知值与缺省都归入同一个「未分组」，避免出现两个同名板块。
      const category = Object.hasOwn(PLANE_BUSINESS_CATEGORY_LABELS, rawCategory) ? rawCategory : UNGROUPED
      const teamId = String(group.id || group.name || UNGROUPED)
      const teamName = String(group.name || '未分组')
      if (!divisions.has(category)) divisions.set(category, new Map())
      const teams = divisions.get(category)
      if (!teams.has(teamId)) teams.set(teamId, { title: teamName, chains: [] })
      teams.get(teamId).chains.push(chain)
    }

    const divisionNodes = []
    for (const category of [...divisions.keys()].sort((a, b) => categoryRank(a) - categoryRank(b))) {
      const teams = divisions.get(category)
      const teamNodes = [...teams.entries()]
        .sort(([aId, a], [bId, b]) => {
          const ungrouped = Number(aId === UNGROUPED) - Number(bId === UNGROUPED)
          return ungrouped || a.title.localeCompare(b.title, 'zh')
        })
        .map(([teamId, team]) => ({
          key: `team:${category}:${teamId}`,
          title: team.title,
          isLeaf: false,
          children: sortChains(team.chains),
          kind: 'team',
          count: team.chains.length,
          selectable: false
        }))
      const chains = teamNodes.reduce((total, team) => total + team.count, 0)
      if (!chains) continue
      const division = {
        key: `division:${category}`,
        title: PLANE_BUSINESS_CATEGORY_LABELS[category] || '未分组',
        isLeaf: false,
        children: teamNodes,
        kind: 'division',
        count: chains,
        selectable: false
      }
      // 板块与小组都缺省时，避免「未分组 → 未分组」的重复层级。
      if (category === UNGROUPED && teamNodes.length === 1 && teamNodes[0].title === '未分组') {
        division.children = teamNodes[0].children
      }
      divisionNodes.push(division)
    }
    return divisionNodes
  }

  return groupChains(roots)
}

/**
 * 统计「未开始且没有材料」的阶段数；从原始节点计算，不随树过滤变化。
 * @param {Array<Object>} nodes Plane 返回的 nodes
 * @returns {number}
 */
export function countPendingStages(nodes) {
  const list = Array.isArray(nodes) ? nodes : []
  const materialCounts = new Map()
  for (const node of list) {
    if (typeOf(node) !== 'STAGE_MATERIAL') continue
    const stageId = String(node.data?.stage_id || '')
    materialCounts.set(stageId, (materialCounts.get(stageId) || 0) + 1)
  }
  return list.filter(
    (node) =>
      typeOf(node) === 'STAGE' &&
      String(node.data?.status || '').toUpperCase() === 'NOT_STARTED' &&
      !(materialCounts.get(objectId(node)) || 0)
  ).length
}

/**
 * 统计空课题：没有已开始阶段，也没有数据文件 / 实验 / 预约等可见内容。
 * @param {Array<Object>} nodes Plane 返回的 nodes
 * @returns {number}
 */
export function countEmptyChains(nodes) {
  const list = Array.isArray(nodes) ? nodes : []
  const byId = new Map()
  for (const node of list) {
    if (node?.node_id) byId.set(String(node.node_id), node)
  }
  const childIds = new Map()
  const link = (parentId, childId) => {
    if (!byId.has(parentId) || !byId.has(childId)) return
    const siblings = childIds.get(parentId) || []
    if (!siblings.includes(childId)) siblings.push(childId)
    childIds.set(parentId, siblings)
  }
  for (const node of byId.values()) {
    const id = String(node.node_id)
    for (const childId of Array.isArray(node.children) ? node.children : []) link(id, String(childId))
    if (node.parent_id) link(String(node.parent_id), id)
  }
  let count = 0
  for (const node of byId.values()) {
    if (typeOf(node) !== 'CHAIN') continue
    const children = (childIds.get(String(node.node_id)) || []).map((childId) => byId.get(childId))
    const hasContent = children.some((child) => {
      if (typeOf(child) === 'STAGE') {
        return String(child.data?.status || '').toUpperCase() !== 'NOT_STARTED'
      }
      return true
    })
    if (!hasContent) count += 1
  }
  return count
}

/**
 * 按关键词过滤展示树，保留命中节点的祖先路径。
 * @param {Array<Object>} tree buildResearchTree 的结果
 * @param {string} query 课题、负责人或文件名关键词
 * @returns {{tree: Array<Object>, expandKeys: Array<string>}} 过滤后的树与需要展开的节点
 */
export function filterResearchTree(tree, query) {
  const keyword = String(query || '').trim().toLowerCase()
  if (!keyword) return { tree, expandKeys: [] }
  const expandKeys = []
  const matches = (node) =>
    [node.title, node.planeNode?.data?.owner_name].some((value) =>
      String(value || '')
        .toLowerCase()
        .includes(keyword)
    )
  const walk = (node) => {
    const selfMatched = matches(node)
    const children = (node.children || []).map(walk).filter(Boolean)
    if (selfMatched) {
      // 命中板块/小组/课题名时保留其全部子项，避免搜索结果只剩一个空分组行。
      if ((node.children || []).length > 0) expandKeys.push(node.key)
      return node
    }
    if (children.length === 0) return null
    expandKeys.push(node.key)
    return children.length === (node.children || []).length
      ? node
      : { ...node, children, isLeaf: children.length === 0 }
  }
  return { tree: (tree || []).map(walk).filter(Boolean), expandKeys }
}

/**
 * 节点的展示名：阶段名仍是英文代码时按代码兜底成中文。
 */
export function planeNodeTitle(node) {
  const label = String(node?.label || '').trim()
  const code = String(node?.data?.stage_code || '').trim()
  if (typeOf(node) === 'STAGE' && code && (label === code || !label)) return PLANE_STAGE_CODE_LABELS[code] || label || code
  return label || String(node?.node_id || '')
}

export function planeStageStatus(status) {
  const key = String(status || '').toUpperCase()
  return { label: PLANE_STAGE_STATUS_LABELS[key] || '', tone: STATUS_TONES[key] || 'gray' }
}

export function planeReadiness(readiness) {
  const key = String(readiness || '').toUpperCase()
  return { label: PLANE_READINESS_LABELS[key] || '', tone: READINESS_TONES[key] || 'gray' }
}

/**
 * 树行右侧的元信息：分组显示课题数，课题始终显示负责人，文件就绪度只给 L2+ 文字。
 * @param {Object} node buildResearchTree 的展示节点
 * @param {Object} [options]
 * @param {boolean} [options.compact] 窄面板：文件就绪度只留状态点
 * @returns {{label: string, tone: string, dot?: boolean, title: string}|null}
 */
export function planeNodeMeta(node, { compact = false } = {}) {
  const data = node?.planeNode?.data || {}
  if (node?.kind === 'division' || node?.kind === 'team') {
    return { label: `${node.count || 0} 个课题`, tone: 'gray', title: `${node.count || 0} 个课题` }
  }
  if (node?.kind === 'chain') {
    const owner = String(data.owner_name || '')
    const parts = []
    if (owner) parts.push(owner)
    if (node.empty) parts.push('空课题')
    else if (node.count > 0) parts.push(`${node.count} 个文件`)
    if (!parts.length) return null
    return { label: parts.join(' · '), tone: 'gray', title: parts.join(' · ') }
  }
  if (node?.kind === 'stage') {
    const status = planeStageStatus(data.status)
    if (!status.label && !(node.count > 0)) return null
    return {
      label: [status.label, node.count > 0 ? `${node.count}` : ''].filter(Boolean).join(' · '),
      tone: status.tone,
      dot: true,
      title: `${status.label}${node.count > 0 ? ` · ${node.count} 份材料` : ''}`
    }
  }
  if (node?.kind === 'group') {
    return { label: `${node.count || 0}`, tone: 'gray', title: `${node.count || 0} 项` }
  }
  if (node?.kind === 'data') {
    const readiness = planeReadiness(data.readiness)
    if (!readiness.label) return null
    const showText = READINESS_TEXT_MIN.has(String(data.readiness || '').toUpperCase())
    return {
      label: compact || !showText ? '' : readiness.label,
      tone: readiness.tone,
      dot: true,
      title: readiness.label
    }
  }
  return null
}

/**
 * 判断节点是否可以作为数据引用带入对话。
 */
export function isPlaneAssetNode(node) {
  return PLANE_ASSET_TYPES.has(typeOf(node))
}

export function isPlaneScopeNode(node) {
  return PLANE_SCOPE_TYPES.has(typeOf(node))
}

const sanitizeMentionLabel = (label) =>
  String(label ?? '')
    .replace(/[[\]|]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 80)

/**
 * 生成数据引用文本。`node=` 是解析句柄（材料、上传、外链等没有 asset_id 的节点也能解析）；
 * 只带 `asset_id + version` 的旧引用仍可解析，但新引用不再重复携带 asset_id。
 * @param {Object} node Plane 节点
 * @returns {string}
 */
export function formatPlaneDataMention(node) {
  if (!isPlaneAssetNode(node) || !node?.node_id) return ''
  const data = node?.data || {}
  const parts = [`node=${node.node_id}`]
  const version = data.version ?? data.revision_number
  if (version !== undefined && version !== null && version !== '') parts.push(`version=${version}`)
  return `[数据: ${[sanitizeMentionLabel(node.label || data.title || '数据'), ...parts].join(' | ')}]`
}

/**
 * 生成课题 / 阶段的「范围引用」文本，让 Agent 把分析限定在该范围内。
 * @param {Object} node Plane 节点
 * @returns {string}
 */
export function formatPlaneScopeMention(node) {
  if (!isPlaneScopeNode(node)) return ''
  // 阶段节点的父节点就是课题（`chain:<uuid>`），载荷里没有单独的 chain_id 字段。
  const chainId =
    typeOf(node) === 'CHAIN' ? objectId(node) : String(node?.parent_id || '').replace(/^chain:/, '')
  const label = sanitizeMentionLabel(planeNodeTitle(node))
  if (typeOf(node) === 'CHAIN') return chainId ? `[课题: ${label} | chain=${chainId}]` : ''
  const stageCode = String(node?.data?.stage_code || '')
  return chainId && stageCode ? `[阶段: ${label} | chain=${chainId} | stage=${stageCode}]` : ''
}

/**
 * 节点可带入对话的引用文本；不可引用的节点返回空串。
 */
export function planeNodeMention(node) {
  return formatPlaneDataMention(node) || formatPlaneScopeMention(node)
}

/** 可预览的树节点：除外部链接外的数据节点。 */
export function isPlanePreviewableNode(node) {
  return isPlaneAssetNode(node) && typeOf(node) !== 'EXTERNAL_ASSET'
}

/**
 * 把扁平树节点编成 @ 弹窗可用的引用项。
 * @param {Array<Object>} nodes Plane 返回的 nodes
 * @returns {Array<Object>} `{ raw, label, kind, type, description, nodeId }`
 */
export function buildPlaneMentionItems(nodes) {
  const list = Array.isArray(nodes) ? nodes : []
  const byId = new Map()
  for (const node of list) {
    if (node?.node_id) byId.set(String(node.node_id), node)
  }
  const chainOf = (node) => {
    if (typeOf(node) === 'CHAIN') return node
    return byId.get(String(node?.parent_id || '')) || null
  }
  const stageOf = (node) => {
    const stageId = String(node?.data?.stage_id || '')
    return stageId
      ? list.find((item) => typeOf(item) === 'STAGE' && String(item?.plane_object?.id || '') === stageId)
      : null
  }
  const priority = { CHAIN: 0, STAGE: 1 }
  const items = []
  for (const node of list) {
    const raw = planeNodeMention(node)
    if (!raw) continue
    const type = typeOf(node)
    const kind = type === 'CHAIN' ? 'chain' : type === 'STAGE' ? 'stage' : 'data'
    const chain = chainOf(node)
    const stage = stageOf(node)
    let description = PLANE_NODE_TYPE_LABELS[type] || '节点'
    if (kind === 'chain') {
      const owner = String(node?.data?.owner_name || '').trim()
      if (owner) description = `课题 · ${owner}`
    } else if (kind === 'stage') {
      const chainLabel = chain ? planeNodeTitle(chain) : ''
      if (chainLabel) description = `阶段 · ${chainLabel}`
    } else {
      const stageLabel = stage ? planeNodeTitle(stage) : ''
      const chainLabel = chain ? planeNodeTitle(chain) : ''
      if (stageLabel) description = `${PLANE_NODE_TYPE_LABELS[type] || '数据'} · ${stageLabel}`
      else if (chainLabel) description = `${PLANE_NODE_TYPE_LABELS[type] || '数据'} · ${chainLabel}`
    }
    items.push({
      raw,
      label: planeNodeTitle(node),
      kind,
      type,
      description,
      nodeId: String(node.node_id)
    })
  }
  return items.sort((left, right) => {
    const rank = (priority[left.type] ?? 2) - (priority[right.type] ?? 2)
    return rank || left.label.localeCompare(right.label, 'zh-CN')
  })
}

const REFERENCE_PATTERN = /\[(数据|课题|阶段): ([^\]\n]{0,600})\]/g
const REFERENCE_KEYS = new Set(['node', 'asset_id', 'version', 'chain', 'stage'])

/**
 * 把消息文本切成「普通文本 / 科研空间引用」片段，保留字符区间供渲染层拼接。
 * @param {string} text 用户输入或消息正文
 * @returns {Array<Object>} `{ kind: 'text', text }` 或 `{ kind: 'plane', raw, reference }`
 */
export function splitPlaneReferenceSegments(text = '') {
  const value = String(text)
  const segments = []
  let cursor = 0
  for (const match of value.matchAll(REFERENCE_PATTERN)) {
    const parts = match[2].split(' | ')
    const fields = {}
    parts.slice(1).forEach((segment) => {
      const field = /^([a-z_]+)=(.+)$/.exec(segment.trim())
      if (field && REFERENCE_KEYS.has(field[1]) && !(field[1] in fields)) fields[field[1]] = field[2].trim()
    })
    // 没有任何可识别字段的方括号只是普通文字（例如用户手写的“[数据: 见附件]”）。
    if (Object.keys(fields).length === 0) continue
    const start = match.index
    if (start > cursor) segments.push({ kind: 'text', text: value.slice(cursor, start) })
    const reference = {
      raw: match[0],
      kind: { 数据: 'data', 课题: 'chain', 阶段: 'stage' }[match[1]],
      label: sanitizeMentionLabel(parts[0]),
      nodeId: fields.node || '',
      assetId: fields.asset_id || '',
      version: fields.version || '',
      chainId: fields.chain || '',
      stageCode: fields.stage || ''
    }
    // 旧引用只有 asset_id + version：Plane 的数据节点端点同样接受这一对参数。
    reference.resolvable =
      reference.kind === 'data' ? Boolean(reference.nodeId || reference.assetId) : Boolean(reference.chainId)
    segments.push({ kind: 'plane', raw: match[0], reference, start, end: start + match[0].length })
    cursor = start + match[0].length
  }
  if (cursor < value.length) segments.push({ kind: 'text', text: value.slice(cursor) })
  return segments
}

/**
 * 从消息文本里解析科研空间引用。
 * @param {string} text 用户输入或消息正文
 * @returns {Array<Object>} `{ raw, kind, label, nodeId, assetId, version, chainId, stageCode, resolvable }`
 */
export function parsePlaneReferences(text = '') {
  return splitPlaneReferenceSegments(text)
    .filter((segment) => segment.kind === 'plane')
    .map((segment) => segment.reference)
}

/**
 * 从一段文本里移除指定的引用原文（用于删除引用栏里的 chip）。
 */
export function removePlaneReference(text, raw) {
  return String(text || '')
    .replace(raw, '')
    .replace(/[ \t]{2,}/g, ' ')
    .trim()
}

/**
 * Plane 课题详情页地址；缺少任一要素时返回空串（按钮不显示）。
 */
export function planeChainUrl(webUrl, slug, chainId) {
  if (!webUrl || !slug || !chainId) return ''
  return `${String(webUrl).replace(/\/$/, '')}/${encodeURIComponent(slug)}/research/chains/${encodeURIComponent(chainId)}`
}
