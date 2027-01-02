import assert from 'node:assert/strict'
import test from 'node:test'

import {
  buildBotNotificationPatch,
  buildBotSettingsInstancePayload,
  cloneBotNotification,
  sanitizeBotNotification
} from '../../src/utils/botSettings.js'

const instance = {
  revision: 7,
  visibility: 'personal',
  notification: {
    recipients: { mode: 'owner', roles: [], include_owner: true },
    escalation: { enabled: true, after_hours: 24, mode: 'owner', roles: [] },
    channels: { inbox: true, email: false, webhook: false },
    limits: { daily_cap: 5, cooldown_hours: 24 }
  }
}

const form = {
  approvalMode: 'default',
  visibility: 'personal',
  team: { department_ids: [3], user_uids: ['u1'] },
  concurrencyLimit: 4,
  dailyUnattendedLimit: 30,
  notification: cloneBotNotification(instance.notification)
}

test('运行限额保存不会带上其他设置模块的草稿', () => {
  const payload = buildBotSettingsInstancePayload({
    section: 'limits',
    instance,
    form,
    approvalBaseline: 'default',
    notificationBaseline: instance.notification
  })
  assert.deepEqual(payload, {
    revision: 7,
    concurrency_limit: 4,
    daily_unattended_limit: 30
  })
})

test('工作区锁定实例的可见性不进入 payload，审批模式由能力模块保存', () => {
  const payload = buildBotSettingsInstancePayload({
    section: 'availability',
    instance: { ...instance, visibility: 'workspace' },
    form: { ...form, visibility: 'team', approvalMode: 'always_trust' },
    approvalBaseline: 'default',
    notificationBaseline: instance.notification,
    workspaceLocked: true
  })
  assert.deepEqual(payload, { revision: 7 })

  const approvalPayload = buildBotSettingsInstancePayload({
    section: 'capabilities',
    instance: { ...instance, visibility: 'workspace' },
    form: { ...form, approvalMode: 'always_trust' },
    approvalBaseline: 'default',
    notificationBaseline: instance.notification
  })
  assert.deepEqual(approvalPayload, { revision: 7, approval_mode: 'always_trust' })
})

test('锁定审批模式的周报 Bot 不会提交 approval_mode', () => {
  const payload = buildBotSettingsInstancePayload({
    section: 'capabilities',
    instance,
    form: { ...form, approvalMode: 'always_trust' },
    approvalBaseline: 'default',
    notificationBaseline: instance.notification,
    approvalLocked: true
  })
  assert.deepEqual(payload, { revision: 7 })
})

test('通知保存只发送发生变化的字段', () => {
  const notification = cloneBotNotification(instance.notification)
  notification.limits.daily_cap = 9
  const patch = buildBotNotificationPatch(notification, instance.notification)
  assert.deepEqual(patch, { limits: { daily_cap: 9 } })
  assert.equal(buildBotNotificationPatch(instance.notification, instance.notification), null)
})

test('切离角色模式会清掉旧角色，切回时不会复活已保存过的配置', () => {
  const notification = cloneBotNotification(instance.notification)
  notification.recipients.mode = 'owner'
  notification.recipients.roles = ['mentor']
  const sanitized = sanitizeBotNotification(notification)
  assert.deepEqual(sanitized.recipients.roles, [])
  assert.equal(sanitized.recipients.mode, 'owner')
})

test('具体成员模式保留 user_ids，切离后清空并只提交变化字段', () => {
  const userId = '22222222-2222-4222-8222-222222222222'
  const notification = cloneBotNotification({
    recipients: {
      mode: 'users',
      roles: ['mentor'],
      user_ids: [userId],
      include_owner: false
    },
    escalation: { enabled: true, after_hours: 24, mode: 'owner', roles: [] },
    limits: { daily_cap: 5, cooldown_hours: 24 }
  })
  assert.deepEqual(notification.recipients.user_ids, [userId])
  assert.deepEqual(sanitizeBotNotification(notification).recipients.roles, [])

  const baseline = cloneBotNotification({
    recipients: { mode: 'users', user_ids: [], include_owner: false }
  })
  const patch = buildBotNotificationPatch(notification, baseline)
  assert.deepEqual(patch, { recipients: { mode: 'users', user_ids: [userId] } })

  notification.recipients.mode = 'owner'
  assert.deepEqual(sanitizeBotNotification(notification).recipients.user_ids, [])
})
