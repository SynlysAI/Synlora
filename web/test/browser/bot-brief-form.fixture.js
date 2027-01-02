import { createApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import Antd from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
import '@/assets/css/main.css'
import BotsView from '@/views/BotsView.vue'
import BotSettingsView from '@/views/BotSettingsView.vue'
import { botApi } from '@/apis/bot_api'
import { workbenchProjection } from './botWorkbenchProjection.js'

const params = new URLSearchParams(window.location.search)
const theme = params.get('theme') === 'dark' ? 'dark' : 'light'
document.documentElement.dataset.theme = theme
if (theme === 'dark') document.documentElement.classList.add('dark')

const clone = (value) => JSON.parse(JSON.stringify(value))
const now = '2027-01-02T10:00:00+08:00'

const reportTarget = {
  provider: 'plane',
  kind: 'periodic_report',
  object_id: '33333333-3333-4333-8333-333333333333',
  version: 'report-v1'
}
const chainTarget = {
  provider: 'plane',
  kind: 'research_chain',
  object_id: '44444444-4444-4444-8444-444444444444',
  version: 'chain-v1'
}

const capabilities = [
  {
    capability_id: 'plane.report.save_draft',
    version: '1',
    title: '保存报告草稿',
    description: '把完整正文保存为可编辑草稿，不提交也不发送通知。',
    action_key: 'report.save_draft',
    target_kinds: ['periodic_report'],
    delivery_kinds: ['DOMAIN_OBJECT'],
    required_confirmation_rules: [],
    risk: 'medium',
    reversible: true,
    unattended_policy: 'approval_required',
    lifecycle: 'active',
    available: true,
    reason_code: '',
    reason: '',
    policy: { label: '获得平台批准后自动执行，否则只生成提案', reason: '仍需资源 Owner 授权。' },
    input_fields: [
      {
        key: 'body_markdown',
        label: '正文',
        type: 'string',
        required: true,
        choices: [],
        description: '完整报告正文。'
      }
    ]
  },
  {
    capability_id: 'plane.report.submit',
    version: '1',
    title: '提交周报',
    description: '提交完整周报并创建正式快照与审阅路由。',
    action_key: 'report.submit',
    target_kinds: ['periodic_report'],
    delivery_kinds: ['DOMAIN_OBJECT'],
    required_confirmation_rules: ['plane.report.submit.confirmation.v1'],
    risk: 'high',
    reversible: false,
    unattended_policy: 'forbidden',
    lifecycle: 'active',
    available: true,
    reason_code: '',
    reason: '',
    policy: { label: '必须由人工确认后执行', reason: '仍需资源 Owner 授权。' },
    input_fields: [
      {
        key: 'body_markdown',
        label: '正文',
        type: 'string',
        required: true,
        choices: [],
        description: '正式周报正文。'
      },
      {
        key: 'reviewer_id',
        label: '审阅人 ID',
        type: 'string',
        required: false,
        choices: [],
        description: '只能填写当前可选的审阅人。'
      }
    ]
  },
  {
    capability_id: 'plane.chain_task.create',
    version: '1',
    title: '创建科研任务',
    description: '在指定课题阶段创建一项任务。',
    action_key: 'chain_task.create',
    target_kinds: ['research_chain'],
    delivery_kinds: ['DOMAIN_OBJECT'],
    required_confirmation_rules: [],
    risk: 'medium',
    reversible: true,
    unattended_policy: 'approval_required',
    lifecycle: 'active',
    available: true,
    reason_code: '',
    reason: '',
    policy: { label: '获得平台批准后自动执行，否则只生成提案', reason: '仍需资源 Owner 授权。' },
    input_fields: [
      {
        key: 'stage_code',
        label: '阶段代码',
        type: 'string',
        required: true,
        choices: []
      }
    ]
  },
  {
    capability_id: 'plane.example.retired',
    version: '1',
    title: '已停用能力',
    description: '保留不可用原因，便于用户核对目录变化。',
    action_key: 'example.retired',
    target_kinds: [],
    delivery_kinds: [],
    required_confirmation_rules: [],
    risk: 'high',
    reversible: false,
    unattended_policy: 'forbidden',
    lifecycle: 'retired',
    available: false,
    reason_code: 'capability_unavailable',
    reason: '能力当前不可用。',
    policy: { label: '必须由人工确认后执行', reason: '仍需资源 Owner 授权。' },
    input_fields: []
  }
]

const targetChoices = [
  {
    ...reportTarget,
    key: 'report-choice',
    label: '年度报告',
    status: 'DRAFT'
  },
  {
    ...chainTarget,
    key: 'chain-choice',
    label: '高分子课题',
    status: 'ACTIVE'
  }
]

const scopeObject = (choice, reason) => ({
  ...choice,
  key: `${choice.key}-scope`,
  reasons: [reason],
  valid_until: null
})

const defaultTimeWindowFields = [
  {
    key: 'lookback_days',
    label: '回看天数',
    description: '只检查最近这段时间内的变化。',
    type: 'integer',
    required: false,
    choices: [],
    default: 7,
    minimum: 1,
    maximum: 30
  }
]

const weeklyTimeWindowFields = [
  {
    key: 'action',
    label: '处理动作',
    description: '',
    type: 'string',
    required: false,
    choices: ['read', 'save_draft', 'submit', 'change_period', 'void'],
    default: 'save_draft'
  },
  {
    key: 'period_offset',
    label: '周报周期',
    description: '',
    type: 'integer',
    required: false,
    choices: [-1, 0],
    default: 0
  },
  {
    key: 'source_period_key',
    label: '来源周报周期',
    description: '周期映射或作废时填写，例如 2026-W52。',
    type: 'string',
    required: false,
    choices: [],
    min_length: 1,
    max_length: 8
  },
  {
    key: 'target_period_key',
    label: '目标周报周期',
    description: '仅周期映射时填写。',
    type: 'string',
    required: false,
    choices: [],
    min_length: 1,
    max_length: 8
  },
  {
    key: 'reason_code',
    label: '变更原因类别',
    description: '',
    type: 'string',
    required: false,
    choices: ['DEFAULT_PERIOD', 'WRONG_PERIOD', 'BACKFILL', 'IMPORT_ERROR', 'DUPLICATE', 'OTHER']
  },
  {
    key: 'reason',
    label: '变更说明',
    description: '',
    type: 'string',
    required: false,
    choices: [],
    min_length: 1,
    max_length: 500
  }
]

const formTimeWindowFields =
  params.get('scenario') === 'weekly' ? weeklyTimeWindowFields : defaultTimeWindowFields
const formDefaultParams = Object.fromEntries(
  formTimeWindowFields
    .filter((field) => Object.prototype.hasOwnProperty.call(field, 'default'))
    .map((field) => [field.key, field.default])
)

const buildForm = (surface = 'dispatch', automationId = '') => ({
  instance_id: 'bot-report',
  surface,
  available: true,
  reason_code: '',
  reason: '',
  catalog_revision: 'fixture-catalog-1',
  scope: {
    available: true,
    reason_code: '',
    reason: '',
    options: [
      { key: 'responsible', label: '我负责', description: '由我负责的对象。' },
      { key: 'mentor', label: '我指导', description: '当前有效指导关系中的对象。' },
      { key: 'member', label: '我参与', description: '我作为成员参与的对象。' },
      { key: 'viewer', label: '我可查看', description: '当前权限允许查看的对象。' }
    ],
    resolved: {
      available: true,
      reason_code: '',
      reason: '',
      relation_modes: ['responsible', 'mentor'],
      objects: [scopeObject(targetChoices[0], 'responsible')],
      object_count: 1,
      truncated: false,
      next_cursor: null
    }
  },
  target: {
    available: true,
    reason_code: '',
    reason: '',
    required: false,
    groups: [
      {
        kind: 'periodic_report',
        label: '周期报告',
        choices: [targetChoices[0]],
        truncated: false
      },
      {
        kind: 'research_chain',
        label: '科研课题',
        choices: [targetChoices[1]],
        truncated: false
      }
    ],
    truncated: false,
    selected: null,
    errors: []
  },
  delivery: {
    available: true,
    reason_code: '',
    reason: '',
    required: false,
    kinds: [
      {
        kind: 'THREAD_ARTIFACT',
        label: '当前对话产物',
        description: '保存为本次持续对话的产物。',
        available: true,
        reason_code: '',
        reason: '',
        fields: []
      },
      {
        kind: 'DOMAIN_OBJECT',
        label: '已有业务对象',
        description: '交付到已解析的领域对象。',
        available: false,
        reason_code: 'target_required',
        reason: '领域对象交付需要先选择目标。',
        fields: []
      }
    ],
    resolved:
      surface === 'automation' && !automationId
        ? {
            available: true,
            reason_code: '',
            reason: '',
            delivery: {
              provider: 'synlora',
              kind: 'THREAD_ARTIFACT',
              object_id: 'current',
              version: '1'
            },
            display_path: '',
            exists: false,
            binding_label: '运行创建后绑定当前持续对话'
          }
        : null,
    selected_kind: surface === 'automation' && !automationId ? 'THREAD_ARTIFACT' : ''
  },
  time_window: {
    available: true,
    reason_code: '',
    reason: '',
    fields: clone(formTimeWindowFields)
  },
  write_policy: {
    available: true,
    reason_code: '',
    reason: '',
    items: clone(capabilities)
  },
  selection: {
    scope: {},
    target: null,
    delivery:
      surface === 'automation' && !automationId
        ? { kind: 'THREAD_ARTIFACT' }
        : null,
    declared_capabilities: [],
    params: clone(formDefaultParams)
  },
  can_submit: true,
  errors: [],
  intent: automationId ? '生成周度摘要' : ''
})

const selectedChoice = (target) =>
  targetChoices.find(
    (choice) =>
      choice.provider === target?.provider &&
      choice.kind === target?.kind &&
      choice.object_id === target?.object_id &&
      choice.version === target?.version
  )

const resolvePreview = (payload, surface = 'dispatch', automationId = '') => {
  const form = buildForm(surface, automationId)
  const selection = {
    scope: payload.scope || {},
    target: payload.target || null,
    delivery: payload.delivery || null,
    declared_capabilities: payload.declared_capabilities || [],
    params: payload.params || {}
  }
  const chosenIds = new Set(
    selection.declared_capabilities.map((item) => `${item.capability_id}@${item.version}`)
  )
  for (const item of form.write_policy.items) {
    item.selected = chosenIds.has(`${item.capability_id}@${item.version}`)
  }
  const selectedCapabilities = form.write_policy.items.filter((item) => item.selected)
  form.target.required =
    selectedCapabilities.some((item) => item.target_kinds.length) &&
    form.write_policy.items.filter((item) => item.selected).length > 0
  const targetChoice = selectedChoice(selection.target)
  if (targetChoice) {
    form.target.selected = clone(targetChoice)
    const domainKind = form.delivery.kinds.find((item) => item.kind === 'DOMAIN_OBJECT')
    domainKind.available = true
    domainKind.reason_code = ''
    domainKind.reason = ''
  }
  const modes = selection.scope.relation_modes || []
  const objectIds = selection.scope.object_ids || []
  const resolvedObjects = objectIds.length
    ? [scopeObject(targetChoices[0], modes[0] || 'responsible')]
    : modes.includes('viewer')
      ? [scopeObject(targetChoices[0], 'viewer'), scopeObject(targetChoices[1], 'viewer')]
      : [scopeObject(targetChoices[0], modes[0] || 'responsible')]
  form.scope.resolved = {
    available: true,
    reason_code: '',
    reason: '',
    relation_modes: modes.length ? modes : ['responsible', 'mentor'],
    objects: resolvedObjects,
    object_count: resolvedObjects.length,
    truncated: false,
    next_cursor: null
  }
  const errors = []
  if (selection.target && !targetChoice) {
    errors.push({
      section: 'target',
      reason_code: 'bot_collaboration_target_changed',
      reason: '所选目标已失效或版本已变化，请重新选择。'
    })
  }
  if (
    selectedCapabilities.length &&
    selectedCapabilities.every((item) => item.target_kinds.length) &&
    !targetChoice
  ) {
    errors.push({
      section: 'target',
      reason_code: 'target_required',
      reason: '所选能力需要先确定目标。'
    })
  }
  if (selection.delivery?.kind === 'THREAD_ARTIFACT') {
    form.delivery.resolved = {
      available: true,
      reason_code: '',
      reason: '',
      delivery: {
        provider: 'synlora',
        kind: 'THREAD_ARTIFACT',
        object_id: 'current',
        version: '1'
      },
      display_path: '',
      exists: false,
      binding_label: '运行创建后绑定当前持续对话'
    }
  } else if (
    selectedCapabilities.some((item) => item.delivery_kinds.length) &&
    targetChoice &&
    selection.delivery?.kind === 'DOMAIN_OBJECT'
  ) {
    form.delivery.resolved = {
      available: true,
      reason_code: '',
      reason: '',
      delivery: {
        provider: 'plane',
        kind: 'DOMAIN_OBJECT',
        object_id: targetChoice.object_id,
        version: targetChoice.version
      },
      display_path: '',
      exists: false
    }
  } else if (selectedCapabilities.some((item) => item.delivery_kinds.length)) {
    errors.push({
      section: 'delivery',
      reason_code: 'delivery_required',
      reason: '所选能力需要先确定交付位置。'
    })
  }
  if (
    surface === 'automation' &&
    (selection.scope.relation_modes?.length ||
      selection.target ||
      selectedCapabilities.length) &&
    !form.delivery.resolved?.delivery
  ) {
    if (!errors.some((item) => item.section === 'delivery')) {
      errors.push({
        section: 'delivery',
        reason_code: 'delivery_required',
        reason: '自动运行必须提前绑定交付位置。'
      })
    }
  }
  form.selection = selection
  form.delivery.selected_kind = selection.delivery?.kind || ''
  form.errors = errors
  form.can_submit = errors.length === 0
  return form
}

const artifact = {
  provider: 'plane',
  kind: 'PROJECT_FILE',
  object_id: 'artifact-1',
  version: 'commit-1',
  resource_uri: 'plane://artifacts/artifact-1',
  path: 'docs/weekly-report.md',
  project_name: '示例项目',
  access: '项目成员',
  commit: 'commit-1',
  updated_at: '2027-01-02T09:55:00Z'
}

const reportItem = {
  item_id: 'item-report',
  instance_id: 'bot-report',
  status: 'CLOSED',
  closed_reason: 'completed',
  source: 'DISPATCH',
  title: '生成本周报告摘要',
  intent: '生成本周报告摘要',
  summary: '本周报告摘要已生成；另有旧路径 outputs/legacy.md 尚未确认。',
  requester: { kind: 'user', uid: 'u1', label: '示例成员' },
  run: { run_id: 'run-report', thread_id: 'thread-report', status: 'completed' },
  evidence_refs: ['task:2f3a9c7e'],
  result: {
    envelope: {
      schema: 'plane-agent-result.v1',
      report: {
        markdown: '## 本周报告摘要\n\n- 共完成 2 项核对。'
      }
    },
    artifact,
    report_id: 'report-1',
    report_url: '/workspace/reports/report-1',
    snapshot_version: 2,
    delivery: {
      provider: 'plane',
      kind: 'DOMAIN_OBJECT',
      object_id: 'report-1',
      version: 'report-v2'
    },
    committed_at: '2027-01-02T09:55:00Z'
  },
  created_at: now,
  updated_at: now
}

const taskItem = {
  ...reportItem,
  item_id: 'item-task',
  title: '创建科研任务',
  intent: '创建科研任务',
  summary: '已创建科研任务。',
  result: {
    envelope: {
      schema: 'plane-agent-result.v1',
      answer: '科研任务已创建，可在任务列表中继续查看。'
    },
    artifact: {
      provider: 'plane',
      kind: 'chain_task',
      object_id: 'task-1',
      version: 'task-v1',
      title: '完成阶段材料复核',
      status: 'ASSIGNED'
    }
  }
}

const queuedMemberId = '22222222-2222-4222-8222-222222222222'
const skippedMemberId = '33333333-3333-4333-8333-333333333333'
const queuedItem = {
  ...reportItem,
  item_id: 'item-queued',
  status: 'PLANNED',
  closed_reason: null,
  title: '等待容量后生成周报',
  intent: '等待容量后生成周报',
  summary: '等待执行容量，系统会自动继续。',
  run: null,
  result: null,
  evidence_refs: []
}

const runRecord = {
  run_id: 'run-report',
  thread_id: 'thread-report',
  instance_id: 'bot-report',
  item_id: 'item-report',
  kind: 'dispatch',
  status: 'completed',
  requester: { kind: 'user', uid: 'u1', label: '示例成员' },
  started_at: '2027-01-02T09:54:00Z',
  finished_at: '2027-01-02T09:55:00Z',
  result: reportItem.result
}

const notificationProjection = (itemId = '') => ({
  schema_version: 'synlora-bot-notification-settings.v1',
  instance_id: 'bot-report',
  ...(itemId ? { item_id: itemId } : {}),
  available: true,
  reason_code: '',
  reason: '',
  delivery_recheck: 'workspace_membership_active',
  directory: {
    members: [
      { user_id: queuedMemberId, display_name: '林研究员' },
      { user_id: skippedMemberId, display_name: '已退出成员' },
      {
        user_id: '44444444-4444-4444-8444-444444444444',
        display_name: '周研究员'
      }
    ],
    selectors: [
      { key: 'owner', label: 'Bot 启用者', kind: 'dynamic', subject_required: false },
      { key: 'ask_scope', label: '可向我提问的人', kind: 'dynamic', subject_required: false },
      {
        key: 'roles',
        label: '当前事项的指定角色',
        kind: 'dynamic',
        subject_required: true
      },
      { key: 'users', label: '指定成员', kind: 'members', subject_required: false }
    ],
    roles: [
      { key: 'mentor', label: '导师', subject_required: true },
      { key: 'main_pi', label: '主 PI', subject_required: true }
    ]
  },
  current: {
    recipients: {
      available: true,
      enabled: true,
      selector: 'users',
      status: 'resolved',
      reason_code: '',
      reason: '当前可投递',
      recipients: [{ user_id: queuedMemberId, display_name: '林研究员' }],
      skipped: [
        {
          user_id: skippedMemberId,
          display_name: '已退出成员',
          reason_code: 'workspace_membership_inactive',
          reason: '已不是当前工作区成员'
        }
      ],
      context: itemId
        ? {
            item_id: itemId,
            subject_user_id: queuedMemberId,
            subject_source: 'task'
          }
        : null,
      resolved_at: now
    },
    escalation: {
      available: true,
      enabled: false,
      selector: 'owner',
      status: 'resolved',
      reason_code: '',
      reason: '当前可投递',
      recipients: [{ user_id: queuedMemberId, display_name: '林研究员' }],
      skipped: [],
      context: null,
      resolved_at: now
    }
  }
})

const queuedExecution = {
  schema_version: 'synlora-bot-execution-detail.v1',
  item_id: 'item-queued',
  run_id: '',
  queue: {
    item_id: 'item-queued',
    trigger: { code: 'dispatch', label: '用户派发' },
    requester: { kind: 'user', label: '示例成员' },
    queued_at: '2027-01-02T09:50:00Z',
    attempts: 2,
    next_attempt_at: '2027-01-02T09:52:00Z',
    updated_at: '2027-01-02T09:51:00Z',
    state: 'waiting',
    state_label: '等待执行',
    reason_code: 'waiting_capacity',
    reason: '等待执行容量，系统会自动继续',
    last_error_code: 'bot_run_busy'
  },
  run: null,
  attempts: [],
  attempts_truncated: false
}

const reportExecution = {
  schema_version: 'synlora-bot-execution-detail.v1',
  item_id: 'item-report',
  run_id: 'run-report',
  queue: null,
  run: {
    run_id: 'run-report',
    status_code: 'completed',
    status_label: '已完成',
    created_at: '2027-01-02T09:54:00Z',
    started_at: '2027-01-02T09:54:00Z',
    finished_at: '2027-01-02T09:55:00Z',
    error_code: ''
  },
  attempts: [
    {
      attempt_no: 1,
      worker: 'worker-demo',
      started_at: '2027-01-02T09:54:00Z',
      heartbeat_at: '2027-01-02T09:54:30Z',
      lease_expires_at: '2027-01-02T09:56:00Z',
      finished_at: '2027-01-02T09:55:00Z',
      outcome: 'completed',
      outcome_label: '已完成',
      error_code: ''
    }
  ],
  attempts_truncated: false
}

const state = {
  calls: [],
  instance: {
    instance_id: 'bot-report',
    bot_slug: 'plane-report',
    visibility: 'personal',
    owner_uid: 'u1',
    status: 'ACTIVE',
    can_manage: true,
    display: { name: '报告助手', avatar: { kind: 'builtin', key: 'review-owl' } },
    counts: { needs_you: 0, in_progress: 0, suggested: 0, planned: 0 },
    plane_workspace: {
      workspace_id: 'ws-fixture',
      workspace_slug: 'lab',
      ask_scope: 'members',
      ask_user_ids: []
    },
    automation_state: 'approved',
    approval_mode: 'default',
    memory_enabled: true,
    look_around_enabled: false,
    memory_upkeep_enabled: false,
    concurrency_limit: 2,
    daily_unattended_limit: 20,
    notification: {
      recipients: {
        mode: 'users',
        roles: [],
        user_ids: [queuedMemberId, skippedMemberId],
        include_owner: false
      },
      escalation: { enabled: false, after_hours: 24, mode: 'owner', roles: [] },
      limits: { daily_cap: 5, cooldown_hours: 24 }
    },
    revision: 1,
    bot: {
      purpose: '整理报告的草稿与提交提案。',
      approval: 'default',
      capabilities: {
        roles: ['custom.analyst'],
        requires_tools: ['research.read'],
        result_kind: 'report'
      },
      automation_defaults: {
        schedule: { every: 'daily', at: '09:00', timezone: 'Asia/Shanghai' },
        params_schema: {
          type: 'object',
          properties: {
            lookback_days: {
              type: 'integer',
              minimum: 1,
              maximum: 30,
              default: 7,
              title: '回看天数'
            }
          }
        }
      }
    },
  },
  item: reportItem,
  items: [queuedItem, reportItem, taskItem],
  automationPayload: null
}
if (params.get('scenario') === 'weekly') {
  state.instance.bot_slug = 'plane-weekly-report'
  state.instance.display.name = '个人周报'
  state.instance.automation_state = 'none'
  state.instance.bot.capabilities.roles = ['research.weekly_report']
  state.instance.bot.capabilities.requires_tools = ['research.read']
  state.instance.bot.capabilities.result_kind = 'report'
  state.instance.bot.automation_defaults = {
    params_schema: {
      type: 'object',
      additionalProperties: false,
      properties: {
        action: {
          type: 'string',
          enum: ['read', 'save_draft', 'submit', 'change_period', 'void'],
          default: 'save_draft',
          title: '处理动作'
        }
      }
    }
  }
}

botApi.listInstances = async () => ({
  instances: [clone(state.instance)],
  projections: [workbenchProjection(state.instance)],
  plane_account_linked: true
})
botApi.getInstance = async () => clone(state.instance)
botApi.updateInstance = async (_instanceId, payload) => {
  state.calls.push(['updateInstance', clone(payload)])
  return clone({ ...state.instance, revision: Number(state.instance.revision || 1) + 1 })
}
botApi.getWorkbenchProjection = async () => ({
  projections: [workbenchProjection(state.instance)]
})
botApi.getTaskBriefForm = async (_instanceId, query = {}) => {
  state.calls.push(['getTaskBriefForm', query.surface || 'dispatch', query.automation_id || ''])
  return clone(buildForm(query.surface || 'dispatch', query.automation_id || ''))
}
botApi.resolveTaskBriefForm = async (_instanceId, payload, query = {}) => {
  state.calls.push(['resolveTaskBriefForm', query.surface || 'dispatch', clone(payload)])
  return clone(resolvePreview(payload, query.surface || 'dispatch', query.automation_id || ''))
}
botApi.getNotificationSettings = async () => clone(notificationProjection())
botApi.getItemNotificationSettings = async (itemId) =>
  clone(notificationProjection(itemId))
botApi.resolveNotificationSelection = async (_instanceId, payload) => {
  state.calls.push(['resolveNotificationSelection', clone(payload)])
  const selection = payload.selection || {}
  const userIds = Array.isArray(selection.user_ids) ? selection.user_ids : []
  const skipped = userIds.includes(skippedMemberId) ? [skippedMemberId] : []
  const recipients = userIds
    .filter((userId) => userId !== skippedMemberId)
    .map((userId) => ({
      user_id: userId,
      display_name:
        userId === queuedMemberId
          ? '林研究员'
          : userId === '44444444-4444-4444-8444-444444444444'
            ? '周研究员'
            : userId
    }))
  return {
    section: payload.section,
    resolution: {
      available: true,
      enabled: true,
      selector: selection.mode || 'owner',
      status: recipients.length ? 'resolved' : 'no_match',
      reason_code: recipients.length ? '' : 'no_current_recipients',
      reason: recipients.length ? '当前可投递' : '没有仍具备资格的收件人',
      recipients,
      skipped: skipped.map((userId) => ({
        user_id: userId,
        display_name: '已退出成员',
        reason_code: 'workspace_membership_inactive',
        reason: '已不是当前工作区成员'
      })),
      context: null,
      resolved_at: now
    },
    directory_delivery_recheck: 'workspace_membership_active'
  }
}
botApi.listChat = async () => ({ items: [clone(reportItem)] })
botApi.listItems = async () => ({ items: clone(state.items) })
botApi.listOverviewItems = async () => ({ items: [], next_cursor: null })
botApi.getItem = async (itemId) =>
  clone(state.items.find((item) => item.item_id === itemId) || reportItem)
botApi.itemEvents = async (itemId) => ({
  events:
    itemId === 'item-queued'
      ? [
          {
            seq: 1,
            type: 'item.progress',
            payload: { phase: 'queued', text: '等待执行容量，系统会自动继续' },
            created_at: now
          }
        ]
      : [
          { seq: 1, type: 'run.started', payload: {}, created_at: now },
          { seq: 2, type: 'run.completed', payload: {}, created_at: now }
        ]
})
botApi.listProposals = async () => ({ proposals: [] })
botApi.dispatch = async (instanceId, intent, params, doneMeans, collaboration) => {
  state.calls.push(['dispatch', clone({ instanceId, intent, params, doneMeans, collaboration })])
  return clone({
    ...reportItem,
    item_id: 'item-dispatched',
    title: intent,
    intent
  })
}
botApi.listAutomations = async () => ({ automations: [] })
botApi.createAutomation = async (_instanceId, payload) => {
  state.automationPayload = clone(payload)
  state.calls.push(['createAutomation', clone(payload)])
  return {
    automation_id: 'automation-1',
    instance_id: 'bot-report',
    kind: payload.kind,
    params: payload.params,
    enabled: payload.enabled,
    revision: 1,
    created_at: now,
    updated_at: now,
    schedule: payload.schedule
  }
}
botApi.updateAutomation = async (_instanceId, automationId, payload) => {
  state.automationPayload = clone(payload)
  state.calls.push(['updateAutomation', automationId, clone(payload)])
  return {
    automation_id: automationId,
    instance_id: 'bot-report',
    kind: payload.kind || 'SCHEDULE',
    params: payload.params || {},
    enabled: payload.enabled !== false,
    revision: 2,
    created_at: now,
    updated_at: now,
    schedule: payload.schedule
  }
}
botApi.deleteAutomation = async () => ({})
botApi.runAutomationNow = async () => clone(reportItem)
botApi.listRuns = async () => ({ runs: [clone(runRecord)], next_cursor: null })
botApi.getExecutionQueue = async () => ({
  schema_version: 'synlora-bot-execution-queue.v1',
  instance_id: 'bot-report',
  items: [clone(queuedExecution.queue)]
})
botApi.getItemExecutionDetail = async (itemId) =>
  clone(itemId === 'item-queued' ? queuedExecution : reportExecution)
botApi.getRun = async () => clone(runRecord)
botApi.runEvents = async () => ({ events: [] })
botApi.cancelRun = async () => clone(runRecord)
botApi.getMemory = async () => ({
  instance_id: 'bot-report',
  content: '',
  revision: 1,
  revisions: []
})
botApi.getDefinition = async () => ({
  bot_slug: 'plane-report',
  name: '报告助手',
  description: '整理报告的草稿与提交提案。',
  origin: 'custom',
  editable: true,
  bot: clone(state.instance.bot),
  editable_bot: clone(state.instance.bot),
  automation_state: 'approved',
  context: {}
})
botApi.listScopeOptions = async () => ({
  workspace_id: 'ws-fixture',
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
botApi.getWorkspaceManagement = async () => ({
  can_manage: false,
  workspace: {
    workspace_id: 'ws-fixture',
    workspace_name: '示例工作区',
    workspace_slug: 'lab'
  },
  bots: [
    {
      instance_id: 'bot-report',
      binding: {
        revision: 1,
        status: 'ACTIVE',
        ask_scope: 'members',
        ask_user_ids: []
      },
      allowed_actions: [],
      effective_status: 'ACTIVE'
    }
  ]
})
botApi.listUnattendedApprovals = async () => ({
  schema_version: 'plane-bot-unattended-approval.v1',
  can_manage: false,
  approvals: []
})

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/bots', component: BotsView },
    { path: '/bots/:instance_id/settings/:section?', component: BotSettingsView },
    { path: '/bots/:instance_id', component: BotsView },
    { path: '/:pathMatch(.*)*', component: { template: '<div>other</div>' } }
  ]
})
const routeQuery = {}
for (const key of ['panel', 'item', 'tab']) {
  if (params.has(key)) routeQuery[key] = params.get(key)
}
const overview = params.get('view') === 'overview'
const notifications = params.get('view') === 'notifications'
await router.push({
  path: notifications
    ? '/bots/bot-report/settings/notifications'
    : overview
      ? '/bots'
      : '/bots/bot-report',
  query: routeQuery
})
await router.isReady()

window.__botFixture = state

const app = createApp({
  render: () => h('div', { class: 'fixture-root' }, [h(RouterView)])
})
app.use(createPinia())
app.use(router)
app.use(Antd)
app.mount('#app')
