/** 复制通知配置，避免表单编辑直接改动已保存基线。 */
export const cloneBotNotification = (notification = {}) => ({
  recipients: {
    mode: notification.recipients?.mode || 'owner',
    roles: Array.isArray(notification.recipients?.roles) ? [...notification.recipients.roles] : [],
    include_owner: notification.recipients?.include_owner !== false
  },
  escalation: {
    enabled: notification.escalation?.enabled !== false,
    after_hours: Number(notification.escalation?.after_hours ?? 24),
    mode: notification.escalation?.mode || 'owner',
    roles: Array.isArray(notification.escalation?.roles) ? [...notification.escalation.roles] : []
  },
  channels: {
    inbox: notification.channels?.inbox !== false,
    email: notification.channels?.email === true,
    webhook: notification.channels?.webhook === true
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
  if (current.escalation.mode !== 'roles') current.escalation.roles = []
  return current
}

/** 构造通知局部补丁；模式切走后不保留无意义的旧角色列表。 */
export const buildBotNotificationPatch = (notification, baseline = {}) => {
  const current = sanitizeBotNotification(notification)
  const patch = {}
  for (const section of ['recipients', 'escalation', 'channels', 'limits']) {
    const changed = {}
    for (const key of Object.keys(current[section] || {})) {
      if (JSON.stringify(current[section][key]) !== JSON.stringify(baseline[section]?.[key])) {
        changed[key] = current[section][key]
      }
    }
    if (changed.roles !== undefined && changed.mode === undefined) {
      changed.mode = current[section].mode
    }
    if (Object.keys(changed).length) patch[section] = changed
  }
  return Object.keys(patch).length ? patch : null
}

/** 按当前设置模块构造实例 PATCH，保证一次保存不会带上其他模块的草稿。 */
export const buildBotSettingsInstancePayload = ({
  section,
  instance,
  form,
  approvalBaseline,
  notificationBaseline,
  workspaceLocked = false,
  approvalLocked = false
}) => {
  const payload = { revision: instance.revision }
  if (section === 'access') {
    if (!approvalLocked && form.approvalMode !== approvalBaseline) {
      payload.approval_mode = form.approvalMode
    }
    if (!workspaceLocked && form.visibility !== instance.visibility) {
      payload.visibility = form.visibility
    }
    if (!workspaceLocked && form.visibility === 'team') payload.team = form.team
  } else if (section === 'automation') {
    payload.memory_enabled = form.memoryEnabled
    payload.look_around_enabled = form.lookAroundEnabled
    payload.memory_upkeep_enabled = form.memoryUpkeepEnabled
  } else if (section === 'limits') {
    payload.concurrency_limit = form.concurrencyLimit
    payload.daily_unattended_limit = form.dailyUnattendedLimit
  } else if (section === 'notifications') {
    const notification = buildBotNotificationPatch(form.notification, notificationBaseline || {})
    if (notification) payload.notification = notification
  }
  return payload
}
