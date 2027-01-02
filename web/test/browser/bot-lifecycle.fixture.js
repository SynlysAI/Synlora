import { createApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import Antd from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
import '@/assets/css/main.css'
import BotSettingsView from '@/views/BotSettingsView.vue'
import BotArchiveView from '@/views/BotArchiveView.vue'
import { botApi } from '@/apis/bot_api'
import { workbenchProjection, workbenchToolTiers } from './botWorkbenchProjection.js'

const params = new URLSearchParams(window.location.search)
const scenario = params.get('scenario') || 'active'
const theme = params.get('theme') === 'dark' ? 'dark' : 'light'
document.documentElement.dataset.theme = theme
if (theme === 'dark') document.documentElement.classList.add('dark')

const clone = (value) => JSON.parse(JSON.stringify(value))
const revision = { value: 1 }
const state = {
  calls: [],
  instance: {
    instance_id: 'bot-lifecycle',
    bot_slug: 'plane-weekly-report',
    visibility: 'personal',
    status: 'ACTIVE',
    can_manage: true,
    display: { name: '个人周报', avatar: { kind: 'builtin', key: 'review-owl' } },
    counts: { needs_you: 0, in_progress: 0, suggested: 0, planned: 0 },
    automation_state: 'none',
    memory_enabled: true,
    look_around_enabled: false,
    memory_upkeep_enabled: false,
    concurrency_limit: 2,
    daily_unattended_limit: 20,
    revision: 1,
    bot: { purpose: '整理本人本周进展与授权材料。' }
  },
  archived: false,
  templates: [
    {
      slug: 'plane-weekly-report',
      name: '个人周报',
      description: '整理本人本周进展，生成草稿。',
      origin: 'preset',
      automation_state: 'none',
      bot: {
        purpose: '整理本人本周进展，生成草稿。',
        avatar: { kind: 'builtin', key: 'review-owl' },
        memory: { enabled: true },
        template: { is_template: true, version: '1.0.0' }
      }
    },
    {
      slug: 'custom-weekly',
      name: '自建周报',
      description: '个人创建后已移除的周报 Bot。',
      origin: 'custom',
      automation_state: 'none',
      bot: {
        purpose: '个人创建后已移除的周报 Bot。',
        avatar: { kind: 'builtin', key: 'review-owl' },
        memory: { enabled: false }
      }
    }
  ]
}

if (scenario === 'pending-error') {
  state.instance.status = 'PENDING_BINDING'
  state.instance.plane_workspace = {
    workspace_id: 'ws-1',
    workspace_slug: 'public',
    ask_scope: 'members',
    ask_user_ids: []
  }
  state.instance.binding_error = 'binding_failed'
} else if (scenario === 'invalid') {
  state.instance.status = 'INVALID'
  state.instance.invalid_reason = 'binding_revoked'
  state.instance.plane_workspace = {
    workspace_id: 'ws-1',
    workspace_slug: 'public',
    ask_scope: 'members',
    ask_user_ids: []
  }
} else if (scenario === 'archived') {
  state.instance.status = 'PAUSED'
  state.instance.archived_at = '2026-12-28T01:00:00Z'
  state.instance.revision = 2
  state.archived = true
} else if (scenario === 'workspace') {
  state.instance.visibility = 'workspace'
  state.instance.plane_workspace = {
    workspace_id: 'ws-1',
    workspace_slug: 'public',
    ask_scope: 'members',
    ask_user_ids: []
  }
} else if (scenario === 'archive-page' || scenario === 'archive-compat') {
  state.archived = true
}

const archivedInstance = {
  ...state.instance,
  instance_id: 'bot-archived',
  bot_slug: 'custom-weekly',
  display: { name: '自建周报', avatar: { kind: 'builtin', key: 'review-owl' } },
  status: 'PAUSED',
  archived_at: '2026-12-28T01:00:00Z',
  revision: 3
}

botApi.listInstances = async (query = {}) => {
  state.calls.push(['listInstances', query.archived || 'exclude'])
  if (query.archived === 'only') {
    const instances = state.archived ? [clone(archivedInstance)] : []
    return {
      instances,
      projections: instances.map((instance) => workbenchProjection(instance)),
      plane_account_linked: false
    }
  }
  const instances = state.archived ? [] : [clone(state.instance)]
  return {
    instances,
    projections: instances.map((instance) => workbenchProjection(instance)),
    plane_account_linked: false
  }
}
botApi.getInstance = async () => clone(state.instance)
botApi.getWorkbenchProjection = async () => ({
  projections: [workbenchProjection(state.instance)]
})
botApi.getDefinition = async () => ({
  bot_slug: state.instance.bot_slug,
  name: state.instance.display?.name || state.instance.bot_slug,
  description: state.instance.bot?.purpose || '',
  origin: 'preset',
  editable: false,
  bot: clone(state.instance.bot || {}),
  editable_bot: null,
  automation_state: state.instance.automation_state || 'none',
  context: {}
})
botApi.listScopeOptions = async () => ({
  workspace_id: 'ws-1',
  authority: 'member',
  units: [],
  requestable_units: [],
  all_workspace_allowed: false,
  is_administrative: false
})
botApi.getGovernance = async () => ({
  scope: {
    org_unit_ids: [],
    all_workspace: false,
    member_count: 1,
    pending: false,
    stale: false
  },
  pending_approval: null,
  archived: null
})
botApi.listTeamOptions = async () => ({ departments: [], users: [] })
botApi.listTemplates = async () => ({
  templates: clone(state.templates),
  tool_tiers: clone(workbenchToolTiers)
})
botApi.updateInstance = async (_instanceId, payload) => {
  state.calls.push(['updateInstance', payload.status || ''])
  state.instance = {
    ...state.instance,
    status: payload.status || state.instance.status,
    binding_error: payload.status === 'ACTIVE' ? '' : state.instance.binding_error,
    revision: revision.value + 1
  }
  revision.value += 1
  return clone(state.instance)
}
botApi.archiveInstance = async () => {
  state.calls.push(['archiveInstance'])
  state.archived = true
  state.instance = {
    ...state.instance,
    status: 'PAUSED',
    archived_at: '2026-12-28T02:00:00Z',
    revision: state.instance.revision + 1
  }
  return clone(state.instance)
}
botApi.reactivateInstance = async () => {
  state.calls.push(['reactivateInstance'])
  state.archived = false
  state.instance = {
    ...state.instance,
    status: state.instance.plane_workspace ? 'PENDING_BINDING' : 'ACTIVE',
    archived_at: null,
    invalid_reason: '',
    binding_error: '',
    revision: state.instance.revision + 1
  }
  if (state.instance.plane_workspace) {
    state.instance.binding_error = 'binding_failed'
  }
  return clone(state.instance)
}
botApi.attachWorkspace = async () => clone(state.instance)
botApi.listPlaneWorkspaces = async () => ({ workspaces: [] })

window.__lifecycleFixture = state

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/bots/:instance_id/settings/:section', component: BotSettingsView },
    { path: '/bots/archived', component: BotArchiveView },
    { path: '/bot-templates', redirect: '/bots/archived' },
    { path: '/bots', component: { render: () => h('main', { 'data-testid': 'bots-home' }, 'Bot 总览') } },
    { path: '/bots/:instance_id', component: { render: () => h('main', 'Bot 首页') } },
    { path: '/:pathMatch(.*)*', component: { render: () => h('main', 'other') } }
  ]
})
if (scenario === 'archive-page') await router.push('/bots/archived')
else if (scenario === 'archive-compat') await router.push('/bot-templates')
else await router.push('/bots/bot-lifecycle/settings/lifecycle')
await router.isReady()

const app = createApp({
  render: () => h('div', { class: 'fixture-root' }, [h(RouterView)])
})
app.use(createPinia())
app.use(router)
app.use(Antd)
app.mount('#app')
