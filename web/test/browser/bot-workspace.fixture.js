import { createApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import Antd from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
import '@/assets/css/main.css'
import BotsView from '@/views/BotsView.vue'
import BotSettingsView from '@/views/BotSettingsView.vue'
import BotTemplatesView from '@/views/BotTemplatesView.vue'
import { botApi } from '@/apis/bot_api'

const params = new URLSearchParams(window.location.search)
const scenario = params.get('scenario') || 'empty'
const pending = params.get('pending') === 'true'
const theme = params.get('theme') === 'dark' ? 'dark' : 'light'
document.documentElement.dataset.theme = theme
if (theme === 'dark') document.documentElement.classList.add('dark')

const now = '2026-12-27T10:05:00+08:00'
const clone = (value) => JSON.parse(JSON.stringify(value))

const instance = {
  instance_id: 'bot-1',
  bot_slug: 'plane-topic-patrol',
  visibility: 'workspace',
  status: 'ACTIVE',
  can_manage: true,
  display: { name: '课题巡检', avatar: { kind: 'builtin', key: 'patrol-owl' } },
  counts: { needs_you: 0, in_progress: 0, suggested: 0, planned: 0 },
  approval_mode: 'default',
  memory_enabled: true,
  automation_state: 'approved',
  last_activity_at: now,
  plane_workspace: {
    workspace_id: 'ws-1',
    workspace_slug: 'lab',
    ask_scope: 'members',
    ask_user_ids: []
  },
  bot: {
    purpose: pending
      ? '根据名称回填的巡检职责。'
      : '定时巡检回看窗口内有事件的研究链，输出带证据的进度风险。',
    purpose_pending: pending,
    approval: 'default',
    capabilities: {
      roles: ['research.topic_patrol'],
      requires_tools: ['research.read'],
      result_kind: 'findings'
    },
    entry_hints: [
      { page_kinds: ['research_chain'], label: '巡检本课题的进度风险' },
      { page_kinds: [], label: '找出本周需要导师关注的阶段' }
    ]
  }
}

const approvalItem = {
  item_id: 'item-approval',
  instance_id: 'bot-1',
  status: 'NEEDS_YOU',
  source: 'DISPATCH',
  title: '需要批准：在工作项补一条实验记录',
  summary: 'Bot 准备写入温度时间数据已上传的说明，不会改动原始实验数据。',
  done_means: '写入后回读确认说明已出现在正确工作项',
  intent: '把温度时间数据已上传的说明补进工作项',
  requester: { label: '李同学' },
  decision: {
    kind: 'approval',
    tool: { name: 'plane_add_comment', resource: 'issue=2f3a9c7e' }
  },
  run: { run_id: 'run-approval', thread_id: 'thread-approval', status: 'waiting_approval' },
  created_at: '2026-12-27T09:15:00+08:00',
  updated_at: '2026-12-27T10:02:00+08:00'
}

const activeItem = {
  item_id: 'item-active',
  instance_id: 'bot-1',
  status: 'IN_PROGRESS',
  source: 'DISPATCH',
  title: '巡检本课题的进度风险',
  summary: '正在对比研究链阶段与任务记录，完成后会把发现写进事项。',
  done_means: '每条风险都附研究链或任务证据',
  intent: '巡检本课题的进度风险',
  requester: { label: '李同学' },
  run: { run_id: 'run-active', thread_id: 'thread-active', status: 'running' },
  evidence_refs: ['chain_stage:8c1e5d2a', 'task:2f3a9c7e'],
  created_at: '2026-12-27T09:02:00+08:00',
  updated_at: '2026-12-27T10:04:00+08:00'
}

const suggestedItem = {
  item_id: 'item-suggested',
  instance_id: 'bot-1',
  status: 'SUGGESTED',
  source: 'LOOK_AROUND',
  title: '建议补充阶段材料',
  summary: '发现阶段评审缺少一份实验记录。',
  updated_at: '2026-12-27T09:40:00+08:00',
  created_at: '2026-12-27T09:30:00+08:00'
}

const failedItem = {
  item_id: 'item-failed',
  instance_id: 'bot-1',
  status: 'CLOSED',
  source: 'DISPATCH',
  title: '复核阶段评审材料',
  summary: '运行创建失败：模型暂不可用',
  done_means: '列出通过与否的材料清单',
  close_note: '模型配置补齐后可重新发起',
  closed_reason: 'failed',
  closed_at: '2026-12-27T10:00:00+08:00',
  run: { run_id: 'run-failed', thread_id: 'thread-failed', status: 'failed' },
  created_at: '2026-12-27T09:50:00+08:00',
  updated_at: '2026-12-27T10:00:00+08:00'
}

const timelineEvents = [
  {
    seq: 1,
    type: 'item.created',
    created_at: '2026-12-27T09:02:00+08:00',
    payload: { done_means: '每条风险都附证据' }
  },
  {
    seq: 2,
    type: 'run.started',
    created_at: '2026-12-27T09:02:01+08:00',
    payload: { run_id: 'run-active' }
  },
  {
    seq: 3,
    type: 'item.progress',
    created_at: '2026-12-27T09:03:00+08:00',
    payload: { phase: 'tool', text: '读取研究链阶段' }
  },
  {
    seq: 4,
    type: 'item.progress',
    created_at: '2026-12-27T09:04:00+08:00',
    payload: { phase: 'tool', text: '读取任务记录' }
  },
  {
    seq: 5,
    type: 'item.progress',
    created_at: '2026-12-27T09:05:00+08:00',
    payload: { phase: 'read', text: '核对阶段证据' }
  },
  {
    seq: 6,
    type: 'item.result',
    created_at: '2026-12-27T09:06:00+08:00',
    payload: {
      result: { envelope: { summary: '完成巡检' } },
      evidence_refs: ['chain_stage:8c1e5d2a']
    }
  }
]

const state = {
  instance,
  items: [],
  chat: [],
  events: {},
  automations: [],
  memory: null,
  memoryRevisions: {},
  templates: [],
  listItemsCalls: 0,
  listChatCalls: 0,
  getInstanceCalls: 0,
  dispatchCalls: 0,
  failItemsOnce: false,
  failChatOnce: false,
  nextDispatch: null,
  workspaceOperation: null,
  workspaceCanManage: scenario !== 'workspace-readonly',
  workspaceCalls: [],
  workspacePayloads: []
}

if (scenario === 'items') {
  state.items = [approvalItem, activeItem, suggestedItem, failedItem]
  state.chat = [approvalItem, activeItem, failedItem]
  state.instance.counts = { needs_you: 1, in_progress: 1, suggested: 1, planned: 0 }
}
if (scenario === 'timeline') {
  state.items = [activeItem]
  state.chat = [activeItem]
  state.events['item-active'] = timelineEvents
  state.instance.counts = { needs_you: 0, in_progress: 1, suggested: 0, planned: 0 }
}
if (scenario === 'memory') {
  state.instance.memory_enabled = true
  state.instance.memory_upkeep_enabled = true
  state.memory = {
    instance_id: 'bot-1',
    content: '# 记忆\n- 只看回看窗口内的链\n- 输出先给结论',
    revision: 1,
    pending_review_revision: 2,
    updated_at: '2026-12-27T09:00:00+08:00',
    revisions: [
      {
        revision: 2,
        author_kind: 'upkeep',
        created_at: '2026-12-28T03:00:00+08:00',
        size: 60,
        preview: '# 记忆 - 只看回看窗口内的链 - 输出先给结论 - 新事实：S3 中期记录待补',
        pending: true
      },
      {
        revision: 1,
        author_kind: 'owner',
        created_at: '2026-12-26T15:00:00+08:00',
        size: 34,
        preview: '# 记忆 - 只看回看窗口内的链 - 输出先给结论',
        pending: false
      }
    ]
  }
  state.memoryRevisions = {
    2: {
      instance_id: 'bot-1',
      revision: 2,
      content: '# 记忆\n- 只看回看窗口内的链\n- 输出先给结论\n- 新事实：S3 中期记录待补',
      author_kind: 'upkeep',
      author_uid: 'u-1',
      created_at: '2026-12-28T03:00:00+08:00',
      size: 60,
      pending: true,
      previous_revision: 1,
      previous_content: '# 记忆\n- 只看回看窗口内的链\n- 输出先给结论'
    },
    1: {
      instance_id: 'bot-1',
      revision: 1,
      content: '# 记忆\n- 只看回看窗口内的链\n- 输出先给结论',
      author_kind: 'owner',
      author_uid: 'u-1',
      created_at: '2026-12-26T15:00:00+08:00',
      size: 34,
      pending: false,
      previous_revision: 0,
      previous_content: ''
    }
  }
}
if (scenario === 'automation') {
  state.instance.look_around_enabled = false
  state.instance.memory_enabled = true
  state.instance.memory_upkeep_enabled = false
  state.automations = [
    {
      automation_id: 'auto-schedule',
      instance_id: 'bot-1',
      kind: 'SCHEDULE',
      params: { lookback_days: 7 },
      enabled: true,
      next_run_at: '2026-12-28T08:00:00+08:00',
      last_run: { item_id: 'item-active', status: 'completed', at: '2026-12-27T08:00:00+08:00' },
      revision: 1,
      schedule: { every: 'daily', at: '08:00', timezone: 'Asia/Shanghai' }
    },
    {
      automation_id: 'auto-look',
      instance_id: 'bot-1',
      kind: 'LOOK_AROUND',
      params: {},
      enabled: true,
      next_run_at: '2026-12-28T12:00:00+08:00',
      revision: 1,
      schedule: {
        every: 'workdays',
        at: '08:00',
        times: ['08:00', '12:00'],
        timezone: 'Asia/Shanghai'
      }
    },
    {
      automation_id: 'auto-memory',
      instance_id: 'bot-1',
      kind: 'MEMORY_UPKEEP',
      params: {},
      enabled: true,
      next_run_at: '2026-12-29T03:00:00+08:00',
      revision: 1,
      schedule: { every: 'daily', at: '03:00', timezone: 'Asia/Shanghai' }
    },
    {
      automation_id: 'auto-event',
      instance_id: 'bot-1',
      kind: 'EVENT',
      params: {},
      events: [{ event_key: 'research_chain.task_updated', filters: {} }],
      enabled: false,
      revision: 1
    }
  ]
}
if (scenario === 'templates') {
  state.templates = [
    {
      slug: 'plane-topic-patrol',
      name: '课题巡检',
      description: '定时回看研究链与任务，输出带证据的进度风险。',
      origin: 'preset',
      automation_state: 'approved',
      capability_summary: { readonly: true, tools: [{ slug: 'get_context', name: '读取上下文' }] },
      bot: {
        purpose: '定时回看研究链与任务，输出带证据的进度风险。',
        avatar: { kind: 'builtin', key: 'patrol-owl' },
        category: 'patrol',
        capabilities: { roles: ['research.topic_patrol'], requires_tools: ['research.read'] },
        memory: { enabled: true },
        entry_hints: [
          { page_kinds: ['research_chain'], label: '巡检本课题的进度风险' },
          { page_kinds: [], label: '找出本周需要导师关注的阶段' }
        ],
        template: { is_template: true, version: '1.2.0' }
      }
    },
    {
      slug: 'plane-weekly-report',
      name: '周报助手',
      description: '整理本周进展，生成待确认的周报草稿。',
      origin: 'preset',
      automation_state: 'none',
      capability_summary: { readonly: true },
      bot: {
        purpose: '整理本周进展，生成待确认的周报草稿。',
        avatar: { kind: 'builtin', key: 'review-owl' },
        category: 'review',
        capabilities: { roles: ['research.weekly_report'], requires_tools: ['research.read'] },
        memory: { enabled: true },
        entry_hints: [{ page_kinds: [], label: '整理本周进展为周报草稿' }],
        template: { is_template: true, version: '1.0.0' }
      }
    }
  ]
}
if (scenario === 'workspace-resume') {
  state.instance.status = 'ACTIVE'
  state.workspaceOperation = {
    request_id: 'operation-pause-existing',
    action: 'pause',
    phase: 'started',
    expected_revision: 2,
    plane_revision: null,
    last_error: '',
    updated_at: now
  }
}
if (scenario === 'workspace-scope-resume') {
  state.workspaceOperation = {
    request_id: 'operation-scope-existing',
    action: 'set_scope',
    phase: 'started',
    expected_revision: 2,
    plane_revision: null,
    last_error: '',
    updated_at: now,
    request: {
      ask_scope: 'users',
      ask_user_ids: ['11111111-1111-4111-8111-111111111111']
    }
  }
}

let dispatchSequence = 0
botApi.listInstances = async () => ({
  instances: [clone(state.instance)],
  plane_account_linked: true
})
botApi.getInstance = async () => {
  state.getInstanceCalls += 1
  return clone(state.instance)
}
botApi.listChat = async () => {
  state.listChatCalls += 1
  if (state.failChatOnce) {
    state.failChatOnce = false
    throw { message: 'fixture chat offline' }
  }
  return { items: clone(state.chat) }
}
botApi.listItems = async () => {
  state.listItemsCalls += 1
  if (state.failItemsOnce) {
    state.failItemsOnce = false
    throw { message: 'fixture items offline' }
  }
  return { items: clone(state.items) }
}
botApi.getItem = async (itemId) => {
  const item = [...state.items, ...state.chat].find((entry) => entry.item_id === itemId)
  if (!item) throw { message: '事项不存在' }
  return clone(item)
}
botApi.itemEvents = async (itemId) => ({ events: clone(state.events[itemId] || []) })
botApi.dispatch = async (_instanceId, intent, _params, doneMeans) => {
  state.dispatchCalls += 1
  dispatchSequence += 1
  const item = state.nextDispatch
    ? clone(state.nextDispatch)
    : {
        item_id: `item-dispatch-${dispatchSequence}`,
        instance_id: 'bot-1',
        status: 'IN_PROGRESS',
        source: 'DISPATCH',
        title: intent,
        intent,
        summary: '事项已创建，最新进度会在这里更新。',
        done_means: doneMeans || null,
        requester: { label: '李同学' },
        run: {
          run_id: `run-dispatch-${dispatchSequence}`,
          thread_id: 'thread-dispatch',
          status: 'running'
        },
        created_at: now,
        updated_at: now
      }
  state.nextDispatch = null
  state.items = [item, ...state.items.filter((entry) => entry.item_id !== item.item_id)]
  state.chat = [...state.chat, item]
  state.events[item.item_id] = [
    { seq: 1, type: 'item.created', created_at: now, payload: { done_means: item.done_means } },
    { seq: 2, type: 'run.started', created_at: now, payload: {} }
  ]
  return clone(item)
}
botApi.answer = async (itemId) => {
  const item =
    [...state.items, ...state.chat].find((entry) => entry.item_id === itemId) || approvalItem
  const updated = { ...clone(item), status: 'IN_PROGRESS', decision: null }
  state.items = state.items.map((entry) => (entry.item_id === itemId ? updated : entry))
  state.chat = state.chat.map((entry) => (entry.item_id === itemId ? updated : entry))
  return clone(updated)
}
botApi.acceptItem = async (itemId) => {
  const item = state.items.find((entry) => entry.item_id === itemId) || suggestedItem
  const updated = { ...clone(item), status: 'PLANNED' }
  state.items = state.items.map((entry) => (entry.item_id === itemId ? updated : entry))
  return clone(updated)
}
botApi.closeItem = async (itemId, reason, note) => {
  const item = state.items.find((entry) => entry.item_id === itemId) || suggestedItem
  const updated = {
    ...clone(item),
    status: 'CLOSED',
    closed_reason: reason,
    close_note: note || null
  }
  state.items = state.items.map((entry) => (entry.item_id === itemId ? updated : entry))
  return clone(updated)
}
botApi.rerun = async (itemId) => {
  const item = state.items.find((entry) => entry.item_id === itemId) || failedItem
  return { ...clone(item), item_id: 'item-rerun', status: 'IN_PROGRESS', closed_reason: undefined }
}
botApi.listAutomations = async () => ({ automations: clone(state.automations) })
botApi.updateAutomation = async (_instanceId, automationId, payload) => {
  const automation = state.automations.find((entry) => entry.automation_id === automationId)
  if (!automation) throw { message: '自动化不存在' }
  if ('enabled' in payload) automation.enabled = Boolean(payload.enabled)
  automation.revision += 1
  return clone(automation)
}
botApi.runAutomationNow = async (_instanceId, automationId) => {
  const automation = state.automations.find((entry) => entry.automation_id === automationId)
  const item = {
    ...clone(activeItem),
    item_id: `item-now-${automationId}`,
    title: `立即运行：${automation?.kind || '自动化'}`,
    run: { run_id: 'run-now', thread_id: 'thread-now', status: 'running' }
  }
  state.items = [item, ...state.items]
  return clone(item)
}
botApi.deleteAutomation = async (_instanceId, automationId) => {
  state.automations = state.automations.filter((entry) => entry.automation_id !== automationId)
}
botApi.listRuns = async () => ({ runs: [], next_cursor: null })
botApi.getMemory = async () =>
  clone(
    state.memory || {
      instance_id: 'bot-1',
      content: '',
      revision: 0,
      pending_review_revision: 0,
      updated_at: null,
      revisions: []
    }
  )
botApi.getMemoryRevision = async (_instanceId, revision) => {
  if (state.memoryRevisions[revision]) return clone(state.memoryRevisions[revision])
  const row = state.memory?.revisions?.find((entry) => entry.revision === Number(revision))
  if (!row) throw { message: '修订不存在' }
  return clone({
    instance_id: 'bot-1',
    revision: row.revision,
    content: state.memory?.content || '',
    author_kind: row.author_kind,
    created_at: row.created_at,
    size: row.size,
    pending: row.pending,
    previous_revision: 0,
    previous_content: ''
  })
}
botApi.reviewMemory = async (_instanceId, revision, accepted = true) => {
  const detail = state.memoryRevisions[revision]
  if (!detail || !state.memory) throw { message: '修订不存在' }
  if (accepted) {
    state.memory.content = detail.content
    state.memory.revision = detail.revision
    state.memory.updated_at = now
  }
  state.memory.pending_review_revision = 0
  state.memory.revisions = state.memory.revisions.map((entry) => ({
    ...entry,
    pending: false
  }))
  detail.pending = false
  return {
    instance_id: 'bot-1',
    revision: detail.revision,
    reviewed: true,
    accepted
  }
}
botApi.saveMemory = async (_instanceId, content) => {
  if (!state.memory) throw { message: '记忆不存在' }
  const next =
    Math.max(state.memory.revision, ...state.memory.revisions.map((entry) => entry.revision)) + 1
  state.memory.content = content
  state.memory.revision = next
  state.memory.pending_review_revision = 0
  state.memory.updated_at = now
  state.memory.revisions = [
    {
      revision: next,
      author_kind: 'owner',
      created_at: now,
      size: content.length,
      preview: content.replace(/\n/g, ' ').slice(0, 80),
      pending: false
    },
    ...state.memory.revisions.map((entry) => ({ ...entry, pending: false }))
  ]
  return { instance_id: 'bot-1', revision: next, content }
}
botApi.restoreMemory = async (_instanceId, revision) => {
  const detail = state.memoryRevisions[revision]
  return botApi.saveMemory('bot-1', detail?.content || '')
}
botApi.listTemplates = async () => ({ templates: clone(state.templates) })
botApi.listTeamOptions = async () => ({ departments: [], users: [] })
botApi.attachWorkspace = async () => clone(state.instance)
botApi.listPlaneWorkspaces = async () => ({ workspaces: [] })
botApi.listManageableWorkspaces = async () => ({
  workspaces: [
    {
      workspace_id: 'ws-1',
      workspace_slug: 'lab',
      workspace_name: '科研工作区',
      feature_enabled: true
    }
  ]
})

const workspaceManagementView = () => {
  const pausedOperation = state.workspaceOperation?.action === 'pause'
  const operationAction = state.workspaceOperation?.action || ''
  const canManage = state.workspaceCanManage
  return {
    workspace: {
      workspace_id: 'ws-1',
      workspace_slug: 'lab',
      workspace_name: '科研工作区',
      feature_enabled: true
    },
    can_manage: canManage,
    members: canManage
      ? [
          { id: '11111111-1111-4111-8111-111111111111', display_name: '李同学' },
          { id: '22222222-2222-4222-8222-222222222222', display_name: '王同学' }
        ]
      : [],
    bots: [
      {
        ...clone(state.instance),
        binding: {
          instance_id: 'bot-1',
          bot_slug: state.instance.bot_slug,
          status: pausedOperation ? 'PAUSED' : 'ACTIVE',
          revision: pausedOperation ? 3 : 2,
          ask_scope: 'members',
          ask_user_ids: [],
          updated_at: now
        },
        operation: clone(state.workspaceOperation),
        effective_status: pausedOperation ? 'pause_incomplete' : 'active',
        effective: !pausedOperation,
        allowed_actions: canManage
          ? operationAction
            ? [operationAction]
            : ['set_scope', 'pause', 'unpublish']
          : []
      }
    ]
  }
}

botApi.getWorkspaceManagement = async (workspaceId, instanceId = '') => {
  state.workspaceCalls.push({ workspaceId, instanceId })
  return clone(workspaceManagementView())
}
botApi.publishWorkspaceBot = async (workspaceId, payload) => {
  state.workspacePayloads.push({ action: 'publish', workspaceId, payload: clone(payload) })
  return { instance: clone(state.instance), effective_status: 'active' }
}
botApi.updateWorkspaceScope = async (instanceId, payload) => {
  state.workspacePayloads.push({ action: 'set_scope', instanceId, payload: clone(payload) })
  return { instance: clone(state.instance) }
}
botApi.pauseWorkspaceBot = async (instanceId, payload) => {
  state.workspacePayloads.push({ action: 'pause', instanceId, payload: clone(payload) })
  state.workspaceOperation = null
  return { instance: clone(state.instance) }
}
botApi.resumeWorkspaceBot = async (instanceId, payload) => {
  state.workspacePayloads.push({ action: 'resume', instanceId, payload: clone(payload) })
  return { instance: clone(state.instance) }
}
botApi.unpublishWorkspaceBot = async (instanceId, payload) => {
  state.workspacePayloads.push({ action: 'unpublish', instanceId, payload: clone(payload) })
  return { instance: clone(state.instance) }
}

window.__botFixture = state

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/bots/:instance_id', component: BotsView },
    { path: '/bot-templates', component: BotTemplatesView },
    {
      path: '/bots/:instance_id/settings/:section',
      component: BotSettingsView
    },
    { path: '/:pathMatch(.*)*', component: { template: '<div>other</div>' } }
  ]
})
if (scenario === 'templates') await router.push('/bot-templates')
else if (scenario === 'workspace-readonly') {
  await router.push('/bots/bot-1/settings/workspace?manage=1')
} else if (scenario === 'workspace-resume') {
  await router.push('/bots/bot-1/settings/workspace?manage=1')
} else if (scenario === 'workspace-scope-resume') {
  await router.push('/bots/bot-1/settings/workspace?manage=1')
} else if (scenario === 'workspace-settings') {
  await router.push('/bots/bot-1/settings/workspace?manage=1')
} else if (scenario === 'memory') await router.push('/bots/bot-1?panel=memory')
else if (scenario === 'automation') await router.push('/bots/bot-1?panel=automations')
else await router.push('/bots/bot-1')
await router.isReady()

const app = createApp({
  render: () => h('div', { class: 'fixture-root' }, [h(RouterView)])
})
app.use(createPinia())
app.use(router)
app.use(Antd)
app.mount('#app')
