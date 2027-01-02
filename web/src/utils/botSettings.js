/** 复制通知配置，避免表单编辑直接改动已保存基线。 */
export const cloneBotNotification = (notification = {}) => ({
  recipients: {
    mode: notification.recipients?.mode || 'owner',
    roles: Array.isArray(notification.recipients?.roles) ? [...notification.recipients.roles] : [],
    user_ids: Array.isArray(notification.recipients?.user_ids)
      ? [...notification.recipients.user_ids]
      : [],
    include_owner: notification.recipients?.include_owner !== false
  },
  escalation: {
    enabled: notification.escalation?.enabled !== false,
    after_hours: Number(notification.escalation?.after_hours ?? 24),
    mode: notification.escalation?.mode || 'owner',
    roles: Array.isArray(notification.escalation?.roles) ? [...notification.escalation.roles] : []
  },
  limits: {
    daily_cap: Number(notification.limits?.daily_cap ?? 5),
    cooldown_hours: Number(notification.limits?.cooldown_hours ?? 24)
  }
})

/** 清理与当前通知模式无关的角色，避免切回模式时复活旧值。 */
export const sanitizeBotNotification = (notification = {}) => {
  const current = cloneBotNotification(notification)
  if (current.recipients.mode !== 'roles') current.recipients.roles = []
  if (current.recipients.mode !== 'users') current.recipients.user_ids = []
  if (current.escalation.mode !== 'roles') current.escalation.roles = []
  return current
}

/** 构造通知局部补丁；模式切走后不保留无意义的旧角色列表。 */
export const buildBotNotificationPatch = (notification, baseline = {}) => {
  const current = sanitizeBotNotification(notification)
  const normalizedBaseline = sanitizeBotNotification(baseline)
  const patch = {}
  for (const section of ['recipients', 'escalation', 'limits']) {
    const changed = {}
    for (const key of Object.keys(current[section] || {})) {
      if (
        JSON.stringify(current[section][key]) !==
        JSON.stringify(normalizedBaseline[section]?.[key])
      ) {
        changed[key] = current[section][key]
      }
    }
    if (
      (changed.roles !== undefined || changed.user_ids !== undefined) &&
      changed.mode === undefined
    ) {
      changed.mode = current[section].mode
    }
    if (Object.keys(changed).length) patch[section] = changed
  }
  return Object.keys(patch).length ? patch : null
}

/** 比较两次范围选择是否一致；申请理由不算范围改动。 */
const sameScopeSelection = (left, right) => {
  const leftIds = [...(left?.orgUnitIds || [])].map(String).sort()
  const rightIds = [...(right?.orgUnitIds || [])].map(String).sort()
  return (
    Boolean(left?.allWorkspace) === Boolean(right?.allWorkspace) &&
    leftIds.length === rightIds.length &&
    leftIds.every((id, index) => id === rightIds[index])
  )
}

/**
 * 判断本次保存是否会提交可见范围；未改动的范围不进 payload，
 * 待审批与存量名单实例才能保存与范围无关的设置。
 *
 * @param {object} options
 * @param {object} options.instance 当前实例，提供已保存的可见性。
 * @param {object} options.form 当前表单。
 * @param {object | null} [options.scopeBaseline] 已保存或已申请的范围；缺省时视为需要提交。
 * @param {boolean} [options.workspaceLocked] 工作区实例不允许改范围。
 * @returns {boolean} 是否会在 payload 中带上 scope。
 */
export const botScopeWillBeSaved = ({
  instance,
  form,
  scopeBaseline = null,
  workspaceLocked = false
}) => {
  if (workspaceLocked || form.visibility !== 'team') return false
  // 从非团队切到团队时后端要求必须带范围。
  if (instance?.visibility !== 'team') return true
  if (!scopeBaseline) return true
  return !sameScopeSelection(form.scope, scopeBaseline)
}

/** 按当前设置模块构造实例 PATCH，保证一次保存不会带上其他模块的草稿。 */
export const buildBotSettingsInstancePayload = ({
  section,
  instance,
  form,
  approvalBaseline,
  notificationBaseline,
  scopeBaseline = null,
  workspaceLocked = false,
  approvalLocked = false
}) => {
  const payload = { revision: instance.revision }
  if (section === 'availability') {
    if (!workspaceLocked && form.visibility !== instance.visibility) {
      payload.visibility = form.visibility
    }
    if (botScopeWillBeSaved({ instance, form, scopeBaseline, workspaceLocked })) {
      // 可见范围只走科研小组与全员标记；旧的部门与成员名单已停用。
      payload.scope = {
        org_unit_ids: [...(form.scope?.orgUnitIds || [])],
        all_workspace: Boolean(form.scope?.allWorkspace)
      }
      if (form.scope?.reason) payload.scope_reason = form.scope.reason
    }
  } else if (section === 'capabilities') {
    if (!approvalLocked && form.approvalMode !== approvalBaseline) {
      payload.approval_mode = form.approvalMode
    }
  } else if (section === 'limits') {
    payload.concurrency_limit = form.concurrencyLimit
    payload.daily_unattended_limit = form.dailyUnattendedLimit
  } else if (section === 'notifications') {
    const notification = buildBotNotificationPatch(form.notification, notificationBaseline || {})
    if (notification) payload.notification = notification
  }
  return payload
}
