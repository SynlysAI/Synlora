import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test, { after, before } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'

const readSource = (path) => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8')

let server
let NotificationSelector
let NotificationResolution
let ExecutionDetails

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../..', import.meta.url)),
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  ;({ default: NotificationSelector } = await server.ssrLoadModule(
    '/src/components/bots/BotNotificationSelector.vue'
  ))
  ;({ default: NotificationResolution } = await server.ssrLoadModule(
    '/src/components/bots/BotNotificationResolution.vue'
  ))
  ;({ default: ExecutionDetails } = await server.ssrLoadModule(
    '/src/components/bots/BotExecutionDetails.vue'
  ))
})

after(async () => {
  await server?.close()
})

test('通知选择器只显示目录提供的角色与成员，并保留失效成员标签和原因', async () => {
  const directory = {
    members: [
      {
        user_id: '22222222-2222-4222-8222-222222222222',
        display_name: '林研究员'
      },
      {
        user_id: '44444444-4444-4444-8444-444444444444',
        display_name: '周研究员'
      }
    ],
    selectors: [
      { key: 'owner', label: 'Bot 启用者', kind: 'dynamic', subject_required: false },
      { key: 'users', label: '指定成员', kind: 'members', subject_required: false }
    ],
    roles: []
  }
  const resolution = {
    available: true,
    status: 'resolved',
    recipients: [{ user_id: '22222222-2222-4222-8222-222222222222', display_name: '林研究员' }],
    skipped: [
      {
        user_id: '33333333-3333-4333-8333-333333333333',
        display_name: '已退出成员',
        reason: '已不是当前工作区成员',
        reason_code: 'workspace_membership_inactive'
      }
    ],
    enabled: true
  }
  const app = createSSRApp({
    render: () =>
      h('div', [
        h(NotificationSelector, {
          modelValue: {
            mode: 'users',
            roles: [],
            user_ids: [
              '22222222-2222-4222-8222-222222222222',
              '33333333-3333-4333-8333-333333333333'
            ],
            include_owner: false
          },
          directory,
          resolution,
          allowUsers: true,
          showIncludeOwner: true
        }),
        h(NotificationResolution, { resolution, title: '当前收件人' })
      ])
  })
  const html = await renderToString(app)
  for (const text of [
    '指定成员',
    '林研究员',
    '已退出成员',
    '已不是当前工作区成员',
    '不会改投其他人',
    '周研究员'
  ]) {
    assert.match(html, new RegExp(text))
  }
  assert.match(html, /aria-label="移除成员 已退出成员"/)
  assert.doesNotMatch(html, /research\.weekly_report|research\.topic_patrol|周报|巡检/)
})

test('通知解析展示服务端给出的当前命中与跳过原因，不自行改投', async () => {
  const app = createSSRApp({
    render: () =>
      h(NotificationResolution, {
        title: '当前收件人',
        resolution: {
          available: true,
          enabled: true,
          recipients: [{ user_id: 'u1', display_name: '林研究员' }],
          skipped: [
            {
              user_id: 'u2',
              display_name: '已退出成员',
              reason: '已不是当前工作区成员',
              reason_code: 'workspace_membership_inactive'
            }
          ],
        }
      })
  })
  const html = await renderToString(app)
  assert.match(html, /当前可投递/)
  assert.match(html, /林研究员/)
  assert.match(html, /已退出成员/)
  assert.match(html, /已不是当前工作区成员/)
  assert.doesNotMatch(html, /启用者仍会另行收到通知/)
  assert.doesNotMatch(html, /workspace_membership_inactive/)
})

test('执行详情只呈现服务端等待原因、Run 状态与 Worker attempt 分类', async () => {
  const app = createSSRApp({
    render: () =>
      h(ExecutionDetails, {
        detail: {
          item_id: 'item-1',
          queue: {
            state_label: '等待执行',
            reason: '等待执行容量，系统会自动继续',
            trigger: { label: '用户派发' },
            requester: { label: '林研究员' },
            attempts: 2,
            queued_at: '2027-01-02T10:00:00Z',
            next_attempt_at: '2027-01-02T10:02:00Z',
            last_error_code: 'bot_run_busy'
          },
          run: {
            run_id: 'run-1',
            status_label: '未能完成',
            error_code: 'worker_lease_expired',
            finished_at: '2027-01-02T10:03:00Z'
          },
          attempts: [
            {
              attempt_no: 1,
              worker: 'worker-abc',
              outcome: 'lease_expired',
              outcome_label: '租约已过期',
              started_at: '2027-01-02T10:00:00Z',
              heartbeat_at: '2027-01-02T10:00:30Z',
              lease_expires_at: '2027-01-02T10:02:00Z',
              finished_at: '2027-01-02T10:03:00Z',
              error_code: 'worker_lease_expired'
            }
          ],
          attempts_truncated: false
        }
      })
  })
  const html = await renderToString(app)
  for (const text of [
    '等待执行',
    '等待执行容量，系统会自动继续',
    '第 1 次 · 租约已过期',
    'worker-abc',
    '未能完成',
    'worker_lease_expired'
  ]) {
    assert.match(html, new RegExp(text))
  }
})

test('设置、事项与运行面板接入通知和执行投影，不再使用逗号角色输入', () => {
  const settings = readSource('components/bots/BotSettingsPanel.vue')
  assert.match(settings, /BotNotificationSelector/)
  assert.match(settings, /BotNotificationResolution/)
  assert.match(settings, /resolveNotificationSelection/)
  assert.match(settings, /notificationSelectionsEligible/)
  assert.doesNotMatch(settings, /recipientRolesText|escalationRolesText/)
  assert.doesNotMatch(settings, /角色（逗号分隔）|升级角色（逗号分隔）/)

  const items = readSource('components/bots/BotItemsPanel.vue')
  assert.match(items, /getItemExecutionDetail/)
  assert.match(items, /getItemNotificationSettings/)
  assert.match(items, /BotExecutionDetails/)
  assert.match(items, /BotNotificationResolution/)
  assert.match(items, /排队详情/)

  const runs = readSource('components/bots/BotRunsPanel.vue')
  assert.match(runs, /getExecutionQueue/)
  assert.match(runs, /getItemExecutionDetail/)
  assert.match(runs, /BotExecutionDetails/)
  assert.match(runs, /等待启动/)
})
