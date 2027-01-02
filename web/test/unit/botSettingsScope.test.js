import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createRenderer, h, nextTick } from 'vue'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'

import {
  botScopeWillBeSaved,
  buildBotSettingsInstancePayload
} from '../../src/utils/botSettings.js'

// v-model 在值变化时会读取 getRootNode 并与 Document/ShadowRoot 比较；node 下没有 DOM 全局。
if (!globalThis.Document) globalThis.Document = class Document {}
if (!globalThis.ShadowRoot) globalThis.ShadowRoot = class ShadowRoot {}

const makeNode = (type) => {
  const node = {
    type,
    children: [],
    props: {},
    style: {},
    parent: null,
    text: '',
    value: '',
    listeners: {}
  }
  node.addEventListener = (eventName, handler) => {
    node.listeners[eventName] = handler
  }
  node.getRootNode = () => ({})
  // v-model 的 select 指令会读取 options；自定义 renderer 下补一个空集合。
  if (type === 'select') node.options = []
  return node
}

const renderer = createRenderer({
  createElement: makeNode,
  createText(text) {
    return { ...makeNode('text'), text }
  },
  createComment(text) {
    return { ...makeNode('comment'), text }
  },
  insert(child, parent, anchor = null) {
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    if (index < 0) parent.children.push(child)
    else parent.children.splice(index, 0, child)
  },
  remove(child) {
    const index = child.parent?.children.indexOf(child) ?? -1
    if (index >= 0) child.parent.children.splice(index, 1)
  },
  setText(node, text) {
    node.text = text
  },
  setElementText(node, text) {
    node.text = text
    node.children = []
  },
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1] || null,
  patchProp(node, key, _oldValue, value) {
    node.props[key] = value
  }
})

const find = (node, predicate) => {
  if (predicate(node)) return node
  for (const child of node.children || []) {
    const match = find(child, predicate)
    if (match) return match
  }
  return undefined
}

const textContent = (node) =>
  [node.text, ...(node.children || []).map((child) => textContent(child))].join('')

const buttonWith = (node, label) =>
  find(node, (item) => item.type === 'button' && textContent(item).includes(label))

const backendError = (status, code, message) =>
  Object.assign(new Error(message), {
    status,
    response: { status, data: { detail: { code, message } } }
  })

const panelSource = readFileSync(
  new URL('../../src/components/bots/BotSettingsPanel.vue', import.meta.url),
  'utf8'
)
const panelModule = compileScript(parse(panelSource).descriptor, {
  id: 'bot-settings-scope-test',
  inlineTemplate: true
}).content

const slotStub = `import { h } from 'vue'
export default {
  name: 'BotAvatarPickerStub',
  setup(_props, { slots }) {
    return () => h('div', { class: 'stub' }, slots.default ? slots.default() : [])
  }
}
`

let server
let Panel
let botApi

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../..', import.meta.url)),
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'bot-settings-scope-api-mock',
        enforce: 'pre',
        resolveId(id) {
          if (
            id === 'virtual:bot-api-mock' ||
            id === '@/apis/bot_api' ||
            /\/src\/apis\/bot_api(\.js)?$/.test(id)
          ) {
            return '\0virtual:bot-api-mock'
          }
          if (/\/src\/components\/bots\/BotAvatarPicker(\.vue)?$/.test(id)) {
            return '\0stub:bot-avatar-picker'
          }
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-api-mock') {
            return 'export const botApi = {}\nexport const requestId = (prefix) => `${prefix}-test`'
          }
          if (id === '\0stub:bot-avatar-picker') return slotStub
          return null
        }
      },
      {
        name: 'bot-settings-scope-sfc',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-settings-scope-test') return `\0${id}`
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-settings-scope-test') return panelModule
          return null
        }
      }
    ]
  })
  ;({ default: Panel } = await server.ssrLoadModule('virtual:bot-settings-scope-test'))
  ;({ botApi } = await server.ssrLoadModule('virtual:bot-api-mock'))
})

after(async () => {
  await server?.close()
})

const settle = async () => {
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await nextTick()
}

const instance = (overrides = {}) => ({
  instance_id: 'bot-1',
  revision: 3,
  visibility: 'team',
  approval_mode: 'default',
  can_manage: true,
  counts: { in_progress: 0 },
  bot: { capabilities: { roles: [] } },
  plane_workspace: {
    workspace_id: 'ws-9',
    workspace_slug: 'lab',
    ask_scope: 'members',
    ask_user_ids: []
  },
  ...overrides
})

const definition = {
  editable: false,
  origin: 'preset',
  bot: { capabilities: { roles: [] } },
  context: {},
  automation_state: 'none'
}

const scopeOptions = {
  units: [{ org_unit_id: 'unit-1', name: '基因组学组', member_count: 3 }],
  requestable_units: [{ org_unit_id: 'unit-2', name: '蛋白组学组', member_count: 5 }],
  all_workspace_allowed: false
}

const pendingGovernance = {
  scope: {
    org_unit_ids: [],
    all_workspace: false,
    member_count: 0,
    pending: true,
    stale: false,
    legacy_roster: { department_ids: [], user_uid_count: 0 }
  },
  approval: {
    approval_id: 'approval-1',
    status: 'PENDING',
    requested_org_unit_ids: ['unit-2'],
    requested_all_workspace: false,
    reason: '需要跨组协作'
  },
  admin_archive: null
}

const effectiveGovernance = {
  scope: {
    org_unit_ids: ['unit-1'],
    all_workspace: false,
    member_count: 3,
    pending: false,
    stale: true,
    legacy_roster: { department_ids: [], user_uid_count: 0 }
  },
  approval: null,
  admin_archive: null
}

const administrativeScopeOptions = {
  units: [],
  requestable_units: [],
  all_workspace_allowed: false,
  is_administrative: true
}

const administrativeAdminScopeOptions = {
  units: [{ org_unit_id: 'unit-1', name: '基因组学组', member_count: 3 }],
  requestable_units: [],
  all_workspace_allowed: true,
  is_administrative: true
}

/** 队列按调用顺序吐出，最后一个值重复使用；Error 表示这次调用失败。 */
const nextFrom = (queue) => (queue.length > 1 ? queue.shift() : queue[0])

const mountPanel = async ({
  instanceValue,
  governanceValue,
  scopeOptionsValue = scopeOptions,
  canManage = true,
  section = 'availability',
  projectionValue = null,
  definitionError = false
}) => {
  const calls = {
    scopeOptionArgs: [],
    updates: [],
    refresh: 0,
    governance: 0
  }
  const scopeQueue = Array.isArray(scopeOptionsValue) ? [...scopeOptionsValue] : [scopeOptionsValue]
  const governanceQueue = Array.isArray(governanceValue) ? [...governanceValue] : [governanceValue]
  botApi.getDefinition = async () => {
    if (definitionError) throw backendError(403, 'bot_forbidden', '无权读取定义')
    return definition
  }
  botApi.listScopeOptions = async (...args) => {
    calls.scopeOptionArgs.push(args)
    const next = nextFrom(scopeQueue)
    if (next instanceof Error) throw next
    return next
  }
  botApi.getGovernance = async () => {
    calls.governance += 1
    const next = nextFrom(governanceQueue)
    if (next instanceof Error) throw next
    return next
  }
  botApi.refreshScope = async () => {
    calls.refresh += 1
    return nextFrom(governanceQueue)
  }
  botApi.updateInstance = async (instanceId, payload) => {
    calls.updates.push({ instanceId, payload })
    return { ...instanceValue, revision: instanceValue.revision + 1 }
  }

  const host = makeNode('root')
  const app = renderer.createApp(() =>
    h(Panel, {
      instance: instanceValue,
      projection: projectionValue,
      canManage,
      section
    })
  )
  app.mount(host)
  await settle()
  return { host, calls, unmount: () => app.unmount() }
}

/** 模拟用户切换默认审批模式；自定义 renderer 下需要显式提供 option。 */
const selectApprovalMode = async (host, value) => {
  const select = find(host, (node) => node.type === 'select')
  assert.ok(select, '未找到审批模式下拉框')
  select.options = [{ value, selected: true }]
  select.listeners.change()
  await settle()
}

const capabilityProjection = {
  settings: {
    capabilities: {
      declaration: { roles: [], available_tools: [] },
      confirmation: {
        ordinary: {
          mode: 'default',
          label: '关键审批',
          reason: '普通工具确认说明'
        },
        required: { available: true, reason: '', reason_code: '', items: [] }
      },
      catalog: { available: true, reason: '', reason_code: '', items: [] },
      default_target: {
        available: false,
        reason: '当前没有可持久化的默认目标与交付偏好。',
        reason_code: 'default_target_not_persisted'
      }
    }
  }
}

/** 模拟用户勾选或取消一个科研小组。 */
const toggleUnit = async (host, unitId, checked) => {
  const box = find(host, (node) => node.type === 'input' && node.props.value === unitId)
  assert.ok(box, `未找到小组复选框：${unitId}`)
  box.value = unitId
  box.checked = checked
  box.listeners.change()
  await settle()
}

const fillReason = async (host, text) => {
  const field = find(host, (node) => node.type === 'textarea')
  assert.ok(field, '未找到申请理由输入框')
  // 后端对 scope_reason 限长 500，超长会 422。
  assert.equal(field.props.maxlength, '500')
  field.value = text
  field.listeners.input({ target: field })
  await settle()
}

/** 保存走表单提交；自定义 renderer 下需要显式提供 preventDefault。 */
const submitSave = async (host) => {
  const saveButton = buttonWith(host, '保存')
  assert.ok(saveButton, '未找到保存按钮')
  assert.equal(saveButton.props.disabled, false, '保存按钮应可用')
  const form = find(host, (node) => node.type === 'form')
  assert.ok(form, '未找到表单')
  form.props.onSubmit({ preventDefault() {} })
  await settle()
}

test('未改动的范围不进 payload，审批方式由能力模块单独保存', () => {
  const payload = buildBotSettingsInstancePayload({
    section: 'availability',
    instance: instance(),
    form: {
      visibility: 'team',
      scope: { orgUnitIds: ['unit-2'], allWorkspace: false, reason: '' }
    },
    notificationBaseline: null,
    scopeBaseline: { orgUnitIds: ['unit-2'], allWorkspace: false }
  })
  assert.deepEqual(payload, { revision: 3 })

  const approvalPayload = buildBotSettingsInstancePayload({
    section: 'capabilities',
    instance: instance(),
    form: { approvalMode: 'always_trust' },
    approvalBaseline: 'default',
    notificationBaseline: null
  })
  assert.deepEqual(approvalPayload, { revision: 3, approval_mode: 'always_trust' })
})

test('范围被改动时才带 scope 与申请理由', () => {
  const payload = buildBotSettingsInstancePayload({
    section: 'availability',
    instance: instance(),
    form: {
      visibility: 'team',
      scope: { orgUnitIds: ['unit-1', 'unit-2'], allWorkspace: false, reason: '需要跨组协作' }
    },
    approvalBaseline: 'default',
    notificationBaseline: null,
    scopeBaseline: { orgUnitIds: ['unit-1'], allWorkspace: false }
  })
  assert.deepEqual(payload, {
    revision: 3,
    scope: { org_unit_ids: ['unit-1', 'unit-2'], all_workspace: false },
    scope_reason: '需要跨组协作'
  })
})

test('小组顺序变化不算范围改动', () => {
  assert.equal(
    botScopeWillBeSaved({
      instance: instance(),
      form: { visibility: 'team', scope: { orgUnitIds: ['unit-2', 'unit-1'], allWorkspace: false } },
      scopeBaseline: { orgUnitIds: ['unit-1', 'unit-2'], allWorkspace: false }
    }),
    false
  )
})

test('个人切团队必须带范围，团队切个人不带范围', () => {
  assert.equal(
    botScopeWillBeSaved({
      instance: instance({ visibility: 'personal' }),
      form: { visibility: 'team', scope: { orgUnitIds: ['unit-1'], allWorkspace: false } },
      scopeBaseline: { orgUnitIds: [], allWorkspace: false }
    }),
    true
  )
  assert.equal(
    botScopeWillBeSaved({
      instance: instance(),
      form: { visibility: 'personal', scope: { orgUnitIds: ['unit-1'], allWorkspace: false } },
      scopeBaseline: { orgUnitIds: ['unit-1'], allWorkspace: false }
    }),
    false
  )
})

test('工作区锁定实例与缺省基线保持原有行为', () => {
  assert.equal(
    botScopeWillBeSaved({
      instance: instance({ visibility: 'workspace' }),
      form: { visibility: 'team', scope: { orgUnitIds: ['unit-1'], allWorkspace: false } },
      scopeBaseline: { orgUnitIds: [], allWorkspace: false },
      workspaceLocked: true
    }),
    false
  )
  assert.equal(
    botScopeWillBeSaved({
      instance: instance(),
      form: { visibility: 'team', scope: { orgUnitIds: [], allWorkspace: false } }
    }),
    true
  )
})

test('待审批实例按申请中的范围 hydrate 并展示，范围候选项带实例工作区', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: pendingGovernance
  })
  assert.deepEqual(calls.scopeOptionArgs, [['ws-9']])
  assert.match(textContent(host), /申请中的范围：蛋白组学组/)
  const requested = find(host, (node) => node.type === 'input' && node.props.value === 'unit-2')
  assert.equal(requested.checked, true)
  assert.match(textContent(host), /当前模块已保存/)
  unmount()
})

test('只读可见与可用不依赖管理态定义读取', async () => {
  const { host, unmount } = await mountPanel({
    instanceValue: instance({ visibility: 'workspace', can_manage: false }),
    governanceValue: effectiveGovernance,
    canManage: false,
    definitionError: true
  })
  const text = textContent(host)
  assert.doesNotMatch(text, /无权读取定义/)
  assert.match(text, /可见范围/)
  unmount()

  const shared = await mountPanel({
    instanceValue: instance({ visibility: 'team', can_manage: false }),
    governanceValue: effectiveGovernance,
    canManage: false,
    definitionError: true
  })
  const sharedText = textContent(shared.host)
  assert.doesNotMatch(sharedText, /无权读取定义/)
  assert.match(sharedText, /可见范围/)
  shared.unmount()
})

test('待审批申请已被取代时提示重新提交范围，不再显示等待审批', async () => {
  const superseded = {
    ...pendingGovernance,
    approval: { ...pendingGovernance.approval, status: 'SUPERSEDED' }
  }
  const { host, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: superseded
  })
  const text = textContent(host)
  assert.match(text, /范围尚未生效，请重新提交范围申请/)
  assert.match(text, /范围未生效（需重新提交申请）/)
  assert.doesNotMatch(text, /范围待管理员审批/)
  unmount()
})

test('审批模块只提交 approval_mode，不混入范围字段', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance,
    section: 'capabilities',
    projectionValue: capabilityProjection
  })
  await selectApprovalMode(host, 'always_trust')
  await submitSave(host)
  assert.deepEqual(calls.updates, [
    { instanceId: 'bot-1', payload: { revision: 3, approval_mode: 'always_trust' } }
  ])
  unmount()
})

test('能力模块不展示范围治理提示，普通工具确认单独保存', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: pendingGovernance,
    section: 'capabilities',
    projectionValue: capabilityProjection
  })
  await selectApprovalMode(host, 'always_trust')
  assert.match(textContent(host), /有未保存更改/)
  await submitSave(host)
  assert.deepEqual(calls.updates, [
    { instanceId: 'bot-1', payload: { revision: 3, approval_mode: 'always_trust' } }
  ])
  const text = textContent(host)
  assert.doesNotMatch(text, /批准前只有启用者可见/)
  assert.doesNotMatch(text, /申请中的范围/)
  unmount()
})

test('能力模块保留不可用能力原因与必须确认的操作', async () => {
  const projection = {
    settings: {
      capabilities: {
        declaration: { roles: [], available_tools: [] },
        confirmation: {
          ordinary: { mode: 'default', label: '关键审批', reason: '普通工具确认说明' },
          required: {
            available: true,
            reason: '',
            reason_code: '',
            items: [
              {
                capability_id: 'plane.example.submit',
                version: '1',
                title: '提交示例',
                rules: ['example.submit.confirmation.v1'],
                available: true,
                reason: '',
                reason_code: ''
              }
            ]
          }
        },
        catalog: {
          available: true,
          reason: '',
          reason_code: '',
          items: [
            {
              capability_id: 'plane.example.retired',
              version: '1',
              title: '已退出能力',
              description: '保留不可用原因。',
              action_key: 'example.retired',
              target_kinds: [],
              delivery_kinds: [],
              required_confirmation_rules: [],
              risk: 'medium',
              reversible: true,
              unattended_policy: 'approval_required',
              lifecycle: 'retired',
              available: false,
              reason_code: 'capability_unavailable',
              reason: '能力当前不可用。'
            }
          ]
        },
        default_target: {
          available: false,
          reason: '当前没有可持久化的默认目标与交付偏好。',
          reason_code: 'default_target_not_persisted'
        }
      }
    }
  }
  const { host, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance,
    section: 'capabilities',
    projectionValue: projection
  })
  const text = textContent(host)
  assert.match(text, /提交示例/)
  assert.match(text, /example\.submit\.confirmation\.v1/)
  assert.match(text, /已退出能力/)
  assert.match(text, /能力当前不可用/)
  assert.match(text, /capability_unavailable/)
  assert.doesNotMatch(text, /目标要求/)
  unmount()
})

test('刷新范围不覆盖未保存的范围改动，保存时按用户选择提交', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance
  })
  await toggleUnit(host, 'unit-2', true)
  await fillReason(host, '需要跨组协作')
  buttonWith(host, '刷新范围').props.onClick()
  await settle()
  const requested = find(host, (node) => node.type === 'input' && node.props.value === 'unit-2')
  assert.equal(requested.checked, true)
  await submitSave(host)
  assert.deepEqual(calls.updates, [
    {
      instanceId: 'bot-1',
      payload: {
        revision: 3,
        scope: { org_unit_ids: ['unit-1', 'unit-2'], all_workspace: false },
        scope_reason: '需要跨组协作'
      }
    }
  ])
  unmount()
})

test('真的提交范围时才拦截空范围与缺失的申请理由', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance
  })
  await toggleUnit(host, 'unit-1', false)
  await submitSave(host)
  assert.match(textContent(host), /团队范围至少选择一个科研小组/)
  assert.deepEqual(calls.updates, [])
  unmount()
})

test('提交范围后读不到治理事实时不声称新配置已生效', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance
  })
  await toggleUnit(host, 'unit-2', true)
  await fillReason(host, '需要跨组协作')
  botApi.getGovernance = async () => {
    throw backendError(503, 'bot_scope_unverified', '无法确认组织身份')
  }
  await submitSave(host)
  assert.equal(calls.updates.length, 1)
  const text = textContent(host)
  assert.match(text, /是否需要审批暂时无法确认/)
  assert.doesNotMatch(text, /后续运行会使用新配置/)
  unmount()
})

test('行政人员读不到小组时给出审批提示，不把空列表说成小组为空', async () => {
  const { host, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance,
    scopeOptionsValue: administrativeScopeOptions
  })
  const text = textContent(host)
  assert.match(text, /你是行政人员（未加入任何科研小组），只能申请覆盖整个工作区，需主 PI 或管理员审批/)
  assert.doesNotMatch(text, /小组为空/)
  unmount()
})

test('只所属小组读不到人数时不显示成 0 人', async () => {
  const { host, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance,
    scopeOptionsValue: {
      ...scopeOptions,
      requestable_units: [{ org_unit_id: 'unit-2', name: '蛋白组学组', member_count: null }]
    }
  })
  const text = textContent(host)
  assert.match(text, /蛋白组学组/)
  assert.doesNotMatch(text, /（0 人）/)
  assert.doesNotMatch(text, /0 人/)
  unmount()
})

test('行政人员持有平台权限时提示不声称需要审批', async () => {
  const { host, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance,
    scopeOptionsValue: administrativeAdminScopeOptions
  })
  const text = textContent(host)
  assert.match(text, /作为主 PI \/ 管理员可直接启用任意小组或全员可见/)
  assert.doesNotMatch(text, /需主 PI 或管理员审批/)
  assert.doesNotMatch(text, /小组为空/)
  unmount()
})

test('范围候选项读取失败时不显示小组为空，重试成功后恢复候选项', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance(),
    governanceValue: effectiveGovernance,
    scopeOptionsValue: [backendError(503, 'plane_unavailable', 'Plane 服务不可达'), scopeOptions]
  })
  const failed = textContent(host)
  assert.match(failed, /Plane 服务不可达/)
  assert.doesNotMatch(failed, /小组为空/)
  buttonWith(host, '重试').props.onClick()
  await settle()
  assert.equal(calls.scopeOptionArgs.length, 2)
  const recovered = textContent(host)
  assert.doesNotMatch(recovered, /Plane 服务不可达/)
  assert.match(recovered, /基因组学组/)
  unmount()
})

test('保存后审批方式改动且有进行中运行时提示当前运行仍按启动时的审批模式', async () => {
  const { host, calls, unmount } = await mountPanel({
    instanceValue: instance({ counts: { in_progress: 2 } }),
    governanceValue: effectiveGovernance,
    section: 'capabilities',
    projectionValue: capabilityProjection
  })
  await selectApprovalMode(host, 'always_trust')
  await submitSave(host)
  assert.equal(calls.updates.length, 1)
  assert.match(textContent(host), /当前运行仍按启动时的审批模式/)
  unmount()
})
