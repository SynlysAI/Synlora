/**
 * Plane 科研空间树节点映射。
 *
 * Plane 的 `research-workspace-tree.v1` 返回扁平 `nodes` 数组，`children` 是节点 ID 列表；
 * 这里把它转换成 Ant Design Vue `a-tree` 需要的嵌套结构，并保留原始节点数据。
 */

export const PLANE_ASSET_TYPES = new Set([
  'ASSET',
  'DATA_PRODUCT',
  'STAGE_MATERIAL',
  'CHAIN_UPLOAD',
  'EXTERNAL_ASSET'
])

export const PLANE_SCOPE_OPTIONS = [
  { value: 'mine', label: '我的' },
  { value: 'mentoring', label: '我指导的' },
  { value: 'group', label: '全组' }
]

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
  ASSET: '数据资产',
  CHAIN_UPLOAD: '课题上传',
  DATA_PRODUCT: '数据产物'
}

/**
 * 把 Plane 扁平节点列表转换成树组件数据。
 * @param {Array<Object>} nodes Plane 返回的 nodes
 * @returns {Array<Object>} a-tree 可渲染的嵌套节点
 */
export function buildPlaneTree(nodes) {
  const list = Array.isArray(nodes) ? nodes : []
  const byId = new Map()
  for (const node of list) {
    if (!node?.node_id) continue
    byId.set(String(node.node_id), node)
  }

  const childrenByParent = new Map()
  const appendChild = (parentId, child) => {
    if (!childrenByParent.has(parentId)) childrenByParent.set(parentId, [])
    const children = childrenByParent.get(parentId)
    if (!children.some((item) => String(item.node_id) === String(child.node_id))) {
      children.push(child)
    }
  }

  // `children` 是契约里的权威关系；Plane 省略它时回落 `parent_id`。
  for (const node of list) {
    if (!node?.node_id) continue
    const childIds = Array.isArray(node.children) ? node.children : []
    if (childIds.length > 0) {
      for (const childId of childIds) {
        const child = byId.get(String(childId))
        if (child) appendChild(String(node.node_id), child)
      }
    }
    if (node.parent_id && byId.has(String(node.parent_id))) {
      const parentId = String(node.parent_id)
      const parentChildren = childrenByParent.get(parentId) || []
      if (!parentChildren.some((item) => String(item.node_id) === String(node.node_id))) {
        appendChild(parentId, node)
      }
    }
  }

  const visited = new Set()
  const mapNode = (node) => {
    const key = String(node.node_id)
    if (visited.has(key)) return null
    visited.add(key)
    const children = childrenByParent.get(String(node.node_id)) || []
    return {
      key,
      title: node.label || key,
      isLeaf: children.length === 0,
      children: children.map(mapNode).filter(Boolean),
      planeNode: node
    }
  }

  const childIds = new Set()
  for (const children of childrenByParent.values()) {
    for (const child of children) childIds.add(String(child.node_id))
  }

  return list
    .filter((node) => node?.node_id && !childIds.has(String(node.node_id)))
    .map(mapNode)
    .filter(Boolean)
}

/**
 * 判断节点是否可以作为数据引用带入对话。
 * @param {Object} node Plane 节点
 * @returns {boolean}
 */
export function isPlaneAssetNode(node) {
  return PLANE_ASSET_TYPES.has(String(node?.type || '').toUpperCase())
}

/**
 * 生成带入对话的数据引用文本。
 * @param {Object} node Plane 节点
 * @returns {string}
 */
export function formatPlaneDataMention(node) {
  const label = node?.label || node?.data?.title || '数据资产'
  const assetId = node?.data?.asset_id || node?.data?.logical_asset_id || ''
  const version = node?.data?.version ?? node?.data?.revision_number
  const parts = [label]
  if (assetId) parts.push(`asset_id=${assetId}`)
  if (version !== undefined && version !== null && version !== '') parts.push(`version=${version}`)
  return `[数据: ${parts.join(' | ')}]`
}
