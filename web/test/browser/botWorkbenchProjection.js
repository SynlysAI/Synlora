const clone = (value) => JSON.parse(JSON.stringify(value))

export const workbenchToolTiers = [
  { key: 'research.read', label: '科研只读' },
  { key: 'research.experiment_read', label: '实验只读' },
  { key: 'administrative.read', label: '行政只读' },
  { key: 'workspace.read', label: '工作区只读' },
  { key: 'workspace.propose', label: '工作区写提案' },
  { key: 'research.propose', label: '科研写提案' }
]

const mergeDeep = (base, patch) => {
  if (!patch || typeof patch !== 'object' || Array.isArray(patch)) return patch ?? base
  const result = { ...base }
  for (const [key, value] of Object.entries(patch)) {
    const current = result[key]
    result[key] =
      current && typeof current === 'object' && !Array.isArray(current) && value && typeof value === 'object'
        ? mergeDeep(current, value)
        : clone(value)
  }
  return result
}

const automationPresentation = (state) => {
  if (state === 'approved') {
    return ['可自动化', 'accent', '可按已配置的周期或事件运行。']
  }
  if (state === 'pending_approval') {
    return ['自动化待批准', 'warning', '自动化尚未获得批准，仍可人工派发。']
  }
  if (state === 'blocked') {
    return ['自动化不可用', 'warning', '自动化在当前配置下不可用，仍可人工派发。']
  }
  return ['仅人工派发', 'muted', '当前只接收人工派发。']
}

/**
 * 构造浏览器夹具使用的服务端投影；测试可通过 overrides 注入目录与原因。
 *
 * @param {object} instance
 * @param {object} overrides
 * @returns {object}
 */
export const workbenchProjection = (instance, overrides = {}) => {
  const instanceId = String(instance.instance_id || 'bot-1')
  const state = String(overrides.automationState || instance.automation_state || 'none')
  const [badgeLabel, badgeTone, summary] = automationPresentation(state)
  const automationAvailable = state !== 'none'
  const automationEntry = automationAvailable
    ? { available: true, reason_code: '', reason: '' }
    : {
        available: false,
        reason_code: 'automation_not_declared',
        reason: '该 Bot 仅支持人工派发，不提供自动化。'
      }
  const workspaceBound = Boolean(
    instance.plane_workspace?.workspace_id || instance.plane_workspace_id
  )
  const canManage = instance.can_manage === true
  const managementOnly = !canManage
  const managementReasonCode =
    instance.visibility === 'workspace' ? 'workspace_management_only' : 'management_required'
  const managementReason =
    instance.visibility === 'workspace'
      ? '工作区实例的其他设置仅对实时管理员开放。'
      : '其他设置仅对启用者开放。'
  const upkeepAvailable = Boolean(instance.memory_enabled) && state === 'approved'
  const upkeepReason = !instance.memory_enabled
    ? { reason_code: 'memory_disabled', reason: '实例记忆尚未开启。' }
    : state === 'none'
      ? {
          reason_code: 'automation_not_declared',
          reason: '该 Bot 仅支持人工派发，没有夜间整理计划。'
        }
      : state === 'approved'
        ? { reason_code: '', reason: '' }
        : { reason_code: 'automation_not_approved', reason: '自动化尚未获得批准，夜间整理保持关闭。' }
  const base = {
    instance_id: instanceId,
    can_manage: canManage,
    identity: {
      requires_plane_workspace: false,
      has_plane_capabilities: Boolean(instance.plane_workspace),
      roles: [],
      tools: [],
      capability_items: []
    },
    navigation: [
      { id: 'conversation', label: '对话', available: true, reason_code: '', reason: '' },
      { id: 'tasks', label: '任务', available: true, reason_code: '', reason: '' },
      { id: 'automations', label: '自动化', ...automationEntry },
      { id: 'memory', label: '记忆与资料', available: true, reason_code: '', reason: '' },
      { id: 'settings', label: '设置', available: true, reason_code: '', reason: '' }
    ],
    automation: {
      state,
      badge: { label: badgeLabel, tone: badgeTone },
      summary: { label: badgeLabel, description: summary },
      entry: automationEntry,
      create: automationEntry.available
        ? { available: state === 'approved', reason_code: '', reason: '' }
        : automationEntry,
      run_block:
        state === 'approved'
          ? { available: true, reason_code: '', reason: '' }
          : {
              available: false,
              reason_code: 'automation_not_approved',
              reason: '无值守尚未获批准'
            }
    },
    chat: { dispatch_form: null },
    memory: {
      enabled: Boolean(instance.memory_enabled),
      upkeep: {
        enabled: Boolean(instance.memory_upkeep_enabled),
        available: upkeepAvailable,
        can_change: canManage && upkeepAvailable,
        ...upkeepReason
      }
    },
    settings: {
      default_module: 'profile',
      modules: [
        {
          id: 'profile',
          label: '基本资料',
          description: '名称、头像与职责',
          available: !managementOnly,
          reason_code: managementOnly ? managementReasonCode : '',
          reason: managementOnly ? managementReason : ''
        },
        {
          id: 'availability',
          label: '可见与可用',
          description: '可见范围、谁能问与工作区上下架',
          available: true
        },
        {
          id: 'capabilities',
          label: '能力与默认目标',
          description: '可用能力、目标要求与确认方式',
          available: !managementOnly,
          reason_code: managementOnly ? managementReasonCode : '',
          reason: managementOnly ? managementReason : ''
        },
        {
          id: 'automation',
          label: '自动化与限额',
          description: '自动化、无人值守与运行上限',
          available: !managementOnly,
          reason_code: managementOnly ? managementReasonCode : '',
          reason: managementOnly ? managementReason : ''
        },
        {
          id: 'notifications',
          label: '通知与升级',
          description: '收件人、升级与频率',
          available: workspaceBound && !managementOnly,
          reason_code: !workspaceBound
            ? 'plane_binding_required'
            : managementOnly
              ? managementReasonCode
              : '',
          reason: !workspaceBound
            ? '通知收件人与角色需要实例先接入 Plane 工作区。'
            : managementOnly
              ? managementReason
              : ''
        },
        {
          id: 'advanced',
          label: '高级运行',
          description: '模型、步数与上下文限额',
          available: !managementOnly,
          reason_code: managementOnly ? managementReasonCode : '',
          reason: managementOnly ? managementReason : ''
        },
        {
          id: 'lifecycle',
          label: '实例管理',
          description: '暂停、恢复与移除',
          available: !managementOnly && instance.visibility !== 'workspace',
          reason_code:
            instance.visibility === 'workspace'
              ? 'workspace_managed_access'
              : managementOnly
                ? managementReasonCode
                : '',
          reason:
            instance.visibility === 'workspace'
              ? '工作区实例由工作区管理上下架。'
              : managementOnly
                ? managementReason
                : ''
        }
      ],
      availability: {
        workspace_binding: workspaceBound
          ? { available: true, reason_code: '', reason: '' }
          : {
              available: false,
              reason_code: 'plane_workspace_not_bound',
              reason: '实例尚未接入 Plane 工作区。'
            }
      },
      capabilities: {
        declaration: { roles: [], tools: [], available_tools: [] },
        catalog: workspaceBound
          ? { available: true, reason_code: '', reason: '', catalog_revision: 'fixture', items: [] }
          : {
              available: false,
              reason_code: 'plane_workspace_not_bound',
              reason: '实例尚未接入 Plane 工作区。',
              items: []
            },
        confirmation: {
          ordinary: {
            mode: instance.approval_mode || 'default',
            label: instance.approval_mode === 'always_trust' ? '完全允许' : '关键审批',
            reason: '普通工具确认不授予业务权限。'
          },
          required: { available: true, reason_code: '', reason: '', items: [] }
        },
        default_target: {
          available: false,
          reason_code: 'default_target_not_persisted',
          reason: '当前没有可持久化的默认目标与交付偏好。'
        }
      },
      automation: automationEntry,
      limits: { available: true, reason_code: '', reason: '' },
      notifications: workspaceBound
        ? { available: true, reason_code: '', reason: '' }
        : {
            available: false,
            reason_code: 'plane_binding_required',
            reason: '通知收件人与角色需要实例先接入 Plane 工作区。'
          },
      advanced: { available: true, reason_code: '', reason: '' },
      lifecycle: {
        available: !managementOnly && instance.visibility !== 'workspace',
        reason_code:
          instance.visibility === 'workspace'
            ? 'workspace_managed_access'
            : managementOnly
              ? managementReasonCode
              : '',
        reason:
          instance.visibility === 'workspace'
            ? '工作区实例由工作区管理上下架。'
            : managementOnly
              ? managementReason
              : ''
      }
    }
  }
  if (managementOnly) {
    base.settings.default_module = 'availability'
    delete base.settings.capabilities
    delete base.settings.automation
    delete base.settings.limits
    delete base.settings.notifications
    delete base.settings.advanced
  }
  return mergeDeep(base, overrides.projection || {})
}
