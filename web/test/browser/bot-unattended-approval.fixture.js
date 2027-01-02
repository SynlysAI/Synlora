// 无人值守写入批准的真实浏览器验收夹具：真实组件 + 真实样式，botApi 用可控状态替身。
// 用法：vite --config test/browser/bot-unattended-approval.vite.config.js
//   ?view=settings|governance&scenario=approved|empty|mixed|owner|error&theme=light|dark
import { createApp, h, ref } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import Antd, { ConfigProvider } from 'ant-design-vue'
import zhCN from 'ant-design-vue/es/locale/zh_CN'
import 'ant-design-vue/dist/reset.css'
import '@/assets/css/main.css'
import BotGovernancePanel from '@/components/bots/BotGovernancePanel.vue'
import BotSettingsView from '@/views/BotSettingsView.vue'
import { botApi } from '@/apis/bot_api'
import { useThemeStore } from '@/stores/theme'
import { workbenchProjection, workbenchToolTiers } from './botWorkbenchProjection.js'

const params = new URLSearchParams(window.location.search)
const view = params.get('view') === 'governance' ? 'governance' : 'settings'
const scenario = params.get('scenario') || 'approved'
const theme = params.get('theme') === 'dark' ? 'dark' : 'light'
// 与应用一致：主题由 theme store 读取 localStorage，并经 ConfigProvider 传给 Ant 组件。
localStorage.setItem('theme', theme)

const INSTANCE_ID = '11111111-1111-4111-8111-111111111111'
const canManage = scenario !== 'owner'
const clone = (value) => JSON.parse(JSON.stringify(value))

const instance = {
  instance_id: INSTANCE_ID,
  bot_slug: 'plane-weekly-report',
  visibility: 'personal',
  status: 'ACTIVE',
  can_manage: true,
  display: { name: '个人周报', avatar: { kind: 'builtin', key: 'review-owl' } },
  counts: { needs_you: 0, in_progress: 0, suggested: 0, planned: 0 },
  automation_state: 'approved',
  memory_enabled: true,
  look_around_enabled: false,
  memory_upkeep_enabled: false,
  concurrency_limit: 2,
  daily_unattended_limit: 20,
  revision: 1,
  bot: { purpose: '整理本人本周进展与授权材料。' }
}

const approval = (overrides = {}) => ({
  schema_version: 'plane-bot-unattended-approval.v1',
  approval_id: '33333333-3333-4333-8333-333333333333',
  instance_id: INSTANCE_ID,
  capability_id: 'plane.report.save_draft',
  capability_version: '1',
  policy_revision: 'policy-1',
  catalog_revision: 'catalog-1',
  constraints: {
    scope_relation_modes: ['responsible'],
    target_kinds: ['periodic_report'],
    target_object_ids: ['22222222-2222-4222-8222-222222222222'],
    delivery_kinds: ['DOMAIN_OBJECT']
  },
  status: 'ACTIVE',
  effective_status: 'ACTIVE',
  approved_by: 'aaaaaaaa-0000-4000-8000-000000000002',
  approved_at: '2027-01-01T08:00:00Z',
  revoked_by: null,
  revoked_at: null,
  revoke_reason: '',
  ...overrides
})

const STATUS_KEYS = [
  'schema_version',
  'approval_id',
  'instance_id',
  'capability_id',
  'capability_version',
  'status',
  'effective_status',
  'revoked_at',
  'revoke_reason'
]

const initialApprovals = {
  empty: [],
  mixed: [
    approval(),
    approval({
      approval_id: '44444444-4444-4444-8444-444444444444',
      capability_id: 'plane.chain_task.create',
      status: 'REVOKED',
      effective_status: 'REVOKED',
      revoked_at: '2027-01-01T09:00:00Z',
      revoke_reason: '范围调整'
    }),
    approval({
      approval_id: '55555555-5555-4555-8555-555555555555',
      capability_id: 'plane.project_file.write',
      effective_status: 'INVALID'
    })
  ]
}

const approvals = ref(
  clone(initialApprovals[scenario] ?? [approval()])
)
const project = (item) =>
  canManage ? clone(item) : Object.fromEntries(STATUS_KEYS.map((key) => [key, item[key]]))

/** 与 Plane 目录同形的完整能力描述；``parse_catalog`` 会拒绝缺字段或未知字段。 */
const capability = (capabilityId, actionKey, title, overrides = {}) => ({
  capability_id: capabilityId,
  version: '1',
  provider: 'plane',
  protocol_version: 1,
  title,
  description: '',
  action_key: actionKey,
  input_schema: {
    type: 'object',
    additionalProperties: false,
    required: ['body_markdown'],
    properties: { body_markdown: { type: 'string', minLength: 1, maxLength: 500 } }
  },
  target_kinds: ['periodic_report'],
  delivery_kinds: ['DOMAIN_OBJECT'],
  required_confirmation_rules: [],
  risk: 'medium',
  reversible: true,
  unattended_policy: 'approval_required',
  lifecycle: 'active',
  policy_id: 'plane.weekly-report.v1',
  ...overrides
})

const catalog = {
  schema_version: 'plane-bot-capability-catalog.v1',
  catalog_revision: 'catalog-1',
  can_approve_unattended: true,
  capabilities: [
    capability('plane.report.save_draft', 'report.save_draft', '保存周报草稿', {
      target_kinds: ['periodic_report'],
      unattended_policy: 'approval_required'
    }),
    capability('plane.chain_task.create', 'chain_task.create', '创建科研任务', {
      target_kinds: ['research_chain'],
      unattended_policy: 'approval_required'
    }),
    capability('plane.report.submit', 'report.submit', '提交周报', {
      target_kinds: ['periodic_report'],
      unattended_policy: 'forbidden',
      required_confirmation_rules: ['plane.report.submit.confirmation.v1'],
      risk: 'high',
      reversible: false
    })
  ]
}

const backendError = (status, code, message) =>
  Object.assign(new Error(message), {
    status,
    response: { status, data: { detail: { code, message } } }
  })

botApi.listInstances = async () => ({
  instances: [clone(instance)],
  projections: [workbenchProjection(instance)],
  plane_account_linked: true
})
botApi.getInstance = async () => clone(instance)
botApi.getWorkbenchProjection = async () => ({
  projections: [workbenchProjection(instance)]
})
botApi.getDefinition = async () => ({
  bot_slug: instance.bot_slug,
  name: instance.display.name,
  description: instance.bot.purpose,
  origin: 'preset',
  editable: false,
  bot: clone(instance.bot),
  editable_bot: null,
  automation_state: 'approved',
  context: {}
})
botApi.listTeamOptions = async () => ({ departments: [], users: [] })
botApi.listTemplates = async () => ({ templates: [], tool_tiers: clone(workbenchToolTiers) })
botApi.listScopeOptions = async () => ({
  workspace_id: 'ws-1',
  authority: { is_main_pi: false, is_research_admin: false },
  units: [],
  requestable_units: [],
  all_workspace_allowed: true,
  is_administrative: false
})
botApi.getGovernance = async () => ({
  instance_id: INSTANCE_ID,
  bot_slug: instance.bot_slug,
  visibility: 'personal',
  owner_uid: 'owner-1',
  status: 'ACTIVE',
  revision: 1,
  archived_at: null,
  scope: {
    org_unit_ids: [],
    all_workspace: true,
    member_count: 3,
    pending: false,
    revision: 1,
    refreshed_at: '2027-01-01T08:00:00Z',
    stale: false,
    legacy_roster: { department_ids: [], user_uid_count: 0 }
  },
  approval: null,
  admin_archive: null
})
botApi.refreshScope = async () => botApi.getGovernance()
botApi.updateInstance = async () => clone(instance)
botApi.adminArchiveInstance = async () => botApi.getGovernance()
botApi.listUnattendedApprovals = async () => {
  if (scenario === 'error') {
    throw backendError(409, 'bot_plane_binding_required', '该实例尚未接入 Plane 工作区')
  }
  return {
    schema_version: 'plane-bot-unattended-approval.v1',
    can_manage: canManage,
    approvals: approvals.value.map(project)
  }
}
botApi.getCapabilityCatalog = async () => clone(catalog)
botApi.createUnattendedApproval = async (_instanceId, payload) => {
  const created = approval({
    approval_id: globalThis.crypto?.randomUUID?.() || `approval-${approvals.value.length + 1}`,
    capability_id: payload.capability_id,
    capability_version: payload.capability_version,
    constraints: payload.constraints
  })
  approvals.value = [created, ...approvals.value]
  return clone(created)
}
botApi.revokeUnattendedApproval = async (_instanceId, approvalId, payload) => {
  const target = approvals.value.find((item) => item.approval_id === approvalId)
  if (!target) throw backendError(404, 'bot_collaboration_approval_not_found', '该实例没有这项无人值守写入批准')
  target.status = 'REVOKED'
  target.effective_status = 'REVOKED'
  target.revoked_at = '2027-01-01T10:00:00Z'
  target.revoke_reason = payload.reason || '管理员撤销'
  return clone(target)
}

const pinia = createPinia()
const themeStore = useThemeStore(pinia)
window.__unattendedApprovalFixture = { scenario, view, canManage, approvals, themeStore }

const app = createApp({
  render: () =>
    h(
      ConfigProvider,
      { theme: themeStore.currentTheme, locale: zhCN },
      {
        default: () =>
          h('div', { class: 'fixture-root', style: 'padding:16px;max-width:760px;margin:0 auto;' }, [
            view === 'governance'
              ? h(BotGovernancePanel, { open: true, instanceId: INSTANCE_ID })
              : h(RouterView)
          ])
      }
    )
})
app.use(pinia)
if (view === 'settings') {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/bots/:instance_id/settings/:section', component: BotSettingsView },
      { path: '/:pathMatch(.*)*', component: { render: () => h('main', 'other') } }
    ]
  })
  await router.push(`/bots/${INSTANCE_ID}/settings/automation`)
  await router.isReady()
  app.use(router)
}
app.use(Antd)
app.mount('#app')
