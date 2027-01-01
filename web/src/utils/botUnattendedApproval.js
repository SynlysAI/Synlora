/** 无人值守写入批准的展示与表单工具；约束语义由 Plane 校验，这里只做规范化。 */

export const APPROVAL_RELATION_MODES = [
  { value: 'responsible', label: '我负责' },
  { value: 'mentor', label: '我指导' },
  { value: 'member', label: '我参与' },
  { value: 'viewer', label: '我可见' }
]

export const capabilityKey = (capability) => `${capability?.capability_id || ''}@${capability?.version || ''}`

/** 只有目录声明「需管理员批准」的能力可以创建无人值守批准。 */
export const approvableCapabilities = (catalog) =>
  (catalog?.capabilities || []).filter((item) => item?.unattended_policy === 'approval_required')

export const approvalIsActive = (approval) => String(approval?.effective_status || '') === 'ACTIVE'

/** 批准当前是否仍然生效：能力版本、策略或目录变化后旧批准显示为失效。 */
export const approvalStatusLabel = (approval) => {
  const effective = String(approval?.effective_status || '')
  if (effective === 'ACTIVE') return '已批准'
  if (effective === 'INVALID') return '已失效'
  if (effective === 'REVOKED') return '已撤销'
  return '未知状态'
}

export const approvalStatusTone = (approval) => {
  const effective = String(approval?.effective_status || '')
  if (effective === 'ACTIVE') return 'success'
  if (effective === 'INVALID') return 'warning'
  return 'neutral'
}

export const parseObjectIds = (text) =>
  String(text || '')
    .split(/[\s,，]+/)
    .map((item) => item.trim())
    .filter(Boolean)

/** 按目录能力生成批准约束；目标与交付类型只保留能力声明的子集。 */
export const buildApprovalConstraints = (form, capability) => {
  const constraints = {
    scope_relation_modes: [...(form.scopeRelationModes || [])],
    target_kinds: (form.targetKinds || []).filter((kind) => (capability?.target_kinds || []).includes(kind)),
    delivery_kinds: (form.deliveryKinds || []).filter((kind) => (capability?.delivery_kinds || []).includes(kind))
  }
  const targetObjectIds = parseObjectIds(form.targetObjectIds)
  if (targetObjectIds.length) constraints.target_object_ids = targetObjectIds
  const deliveryObjectIds = parseObjectIds(form.deliveryObjectIds)
  if (deliveryObjectIds.length) constraints.delivery_object_ids = deliveryObjectIds
  return constraints
}

/** 管理员视图的约束摘要；启用者视图没有约束字段，返回空数组。 */
export const approvalConstraintLines = (approval) => {
  const constraints = approval?.constraints
  if (!constraints || typeof constraints !== 'object') return []
  const lines = []
  const modes = constraints.scope_relation_modes || []
  if (modes.length) lines.push(`范围关系：${modes.join('、')}`)
  const targetKinds = constraints.target_kinds || []
  if (targetKinds.length) lines.push(`目标类型：${targetKinds.join('、')}`)
  const targetIds = constraints.target_object_ids || []
  lines.push(targetIds.length ? `目标对象：${targetIds.join('、')}` : '目标对象：该类型下的任意对象')
  const deliveryKinds = constraints.delivery_kinds || []
  if (deliveryKinds.length) lines.push(`交付类型：${deliveryKinds.join('、')}`)
  const deliveryIds = constraints.delivery_object_ids || []
  lines.push(deliveryIds.length ? `交付对象：${deliveryIds.join('、')}` : '交付对象：该类型下的任意位置')
  return lines
}
