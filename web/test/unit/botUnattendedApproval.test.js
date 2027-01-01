import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createRenderer, h, nextTick } from 'vue'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'

import {
  approvalConstraintLines,
  approvalIsActive,
  approvalStatusLabel,
  approvalStatusTone,
  approvableCapabilities,
  buildApprovalConstraints,
  parseObjectIds
} from '../../src/utils/botUnattendedApproval.js'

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
    if (index === -1) parent.children.push(child)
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

const controlWith = (host, type, label) =>
  find(host, (item) => item.type === type && item.props['aria-label'] === label)

const backendError = (status, code, message) =>
  Object.assign(new Error(message), {
    status,
    response: { status, data: { detail: { code, message } } }
  })

const compileComponent = (path, id) =>
  compileScript(parse(readFileSync(new URL(path, import.meta.url), 'utf8')).descriptor, {
    id,
    inlineTemplate: true
  }).content

const panelModule = compileComponent(
  '../../src/components/bots/BotUnattendedApprovalPanel.vue',
  'bot-unattended-approval-panel-test'
)
const statusModule = compileComponent(
  '../../src/components/bots/BotUnattendedApprovalStatus.vue',
  'bot-unattended-approval-status-test'
)

let server
let Panel
let Status
let botApi

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../..', import.meta.url)),
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'bot-unattended-approval-api-mock',
        enforce: 'pre',
        resolveId(id) {
          if (
            id === 'virtual:bot-api-mock' ||
            id === '@/apis/bot_api' ||
            /\/src\/apis\/bot_api(\.js)?$/.test(id)
          ) {
            return '\0virtual:bot-api-mock'
          }
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-api-mock') {
            return [
              'export const botApi = {}',
              'export const requestIdState = { seq: 0 }',
              'export const requestId = (prefix) => `${prefix}-test-${++requestIdState.seq}`'
            ].join('\n')
          }
          return null
        }
      },
      {
        name: 'bot-unattended-approval-sfc',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-unattended-approval-panel-test') return `\0${id}`
          if (id === 'virtual:bot-unattended-approval-status-test') return `\0${id}`
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-unattended-approval-panel-test') return panelModule
          if (id === '\0virtual:bot-unattended-approval-status-test') return statusModule
          return null
        }
      }
    ]
  })
  ;({ default: Panel } = await server.ssrLoadModule('virtual:bot-unattended-approval-panel-test'))
  ;({ default: Status } = await server.ssrLoadModule('virtual:bot-unattended-approval-status-test'))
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

const catalog = {
  schema_version: 'plane-bot-capability-catalog.v1',
  catalog_revision: 'catalog-1',
  can_approve_unattended: true,
  capabilities: [
    {
      capability_id: 'plane.report.save_draft',
      version: '1',
      title: '保存周报草稿',
      target_kinds: ['periodic_report'],
      delivery_kinds: ['DOMAIN_OBJECT'],
      required_confirmation_rules: [],
      unattended_policy: 'approval_required'
    },
    {
      capability_id: 'plane.report.submit',
      version: '1',
      title: '提交周报',
      target_kinds: ['periodic_report'],
      delivery_kinds: ['DOMAIN_OBJECT'],
      required_confirmation_rules: ['plane.report.submit.confirmation.v1'],
      unattended_policy: 'forbidden'
    }
  ]
}

const adminApproval = (overrides = {}) => ({
  schema_version: 'plane-bot-unattended-approval.v1',
  approval_id: 'approval-1',
  instance_id: 'bot-1',
  capability_id: 'plane.report.save_draft',
  capability_version: '1',
  status: 'ACTIVE',
  effective_status: 'ACTIVE',
  approved_by: 'admin-1',
  approved_at: '2027-01-01T00:00:00Z',
  revoked_at: null,
  revoke_reason: '',
  constraints: {
    scope_relation_modes: ['responsible'],
    target_kinds: ['periodic_report'],
    target_object_ids: ['report-1'],
    delivery_kinds: ['DOMAIN_OBJECT']
  },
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

/** 启用者视图只带状态字段，没有约束、批准人与批准时间。 */
const statusApproval = (overrides = {}) => {
  const approval = adminApproval(overrides)
  return Object.fromEntries(STATUS_KEYS.map((key) => [key, approval[key]]))
}

const mountPanel = async ({
  instanceId = 'bot-1',
  listValues,
  catalogValue = catalog,
  createError = null,
  revokeError = null
}) => {
  const calls = { list: [], catalog: [], created: [], revoked: [] }
  const listQueue = Array.isArray(listValues) ? [...listValues] : [listValues]
  const nextList = () => (listQueue.length > 1 ? listQueue.shift() : listQueue[0])
  botApi.listUnattendedApprovals = async (id) => {
    calls.list.push(id)
    const next = nextList()
    if (next instanceof Error) throw next
    return next
  }
  botApi.getCapabilityCatalog = async (id) => {
    calls.catalog.push(id)
    if (catalogValue instanceof Error) throw catalogValue
    return catalogValue
  }
  botApi.createUnattendedApproval = async (id, payload) => {
    calls.created.push({ instanceId: id, payload })
    if (createError) throw createError
    return adminApproval()
  }
  botApi.revokeUnattendedApproval = async (id, approvalId, payload) => {
    calls.revoked.push({ instanceId: id, approvalId, payload })
    if (revokeError) throw revokeError
    return adminApproval({ status: 'REVOKED', effective_status: 'REVOKED', revoke_reason: payload.reason })
  }

  const host = makeNode('root')
  const events = { changed: 0 }
  const app = renderer.createApp(() =>
    h(Panel, {
      instanceId,
      onChanged: () => {
        events.changed += 1
      }
    })
  )
  app.mount(host)
  await settle()
  return { host, calls, events, unmount: () => app.unmount() }
}

const mountStatus = async ({ instanceId = 'bot-1', listValue }) => {
  const calls = []
  botApi.listUnattendedApprovals = async (id) => {
    calls.push(id)
    if (listValue instanceof Error) throw listValue
    return listValue
  }
  const host = makeNode('root')
  const app = renderer.createApp(() => h(Status, { instanceId }))
  app.mount(host)
  await settle()
  return { host, calls, unmount: () => app.unmount() }
}

const ownerList = (approvals = []) => ({
  schema_version: 'plane-bot-unattended-approval.v1',
  can_manage: false,
  approvals
})

const adminList = (approvals = []) => ({
  schema_version: 'plane-bot-unattended-approval.v1',
  can_manage: true,
  approvals
})

test('执行方式与约束工具只暴露可批准能力并保持约束子集', () => {
  assert.deepEqual(
    approvableCapabilities(catalog).map((item) => item.capability_id),
    ['plane.report.save_draft']
  )
  assert.equal(approvalStatusLabel({ effective_status: 'ACTIVE' }), '已批准')
  assert.equal(approvalStatusLabel({ effective_status: 'INVALID' }), '已失效')
  assert.equal(approvalStatusLabel({ effective_status: 'REVOKED' }), '已撤销')
  assert.equal(approvalStatusTone({ effective_status: 'INVALID' }), 'warning')
  assert.equal(approvalIsActive({ effective_status: 'REVOKED' }), false)
  assert.deepEqual(parseObjectIds(' report-1, report-2\nreport-3 '), ['report-1', 'report-2', 'report-3'])
  assert.deepEqual(
    buildApprovalConstraints(
      {
        scopeRelationModes: ['responsible'],
        targetKinds: ['periodic_report', 'chain_task'],
        deliveryKinds: ['DOMAIN_OBJECT'],
        targetObjectIds: 'report-1',
        deliveryObjectIds: ''
      },
      catalog.capabilities[0]
    ),
    {
      scope_relation_modes: ['responsible'],
      target_kinds: ['periodic_report'],
      delivery_kinds: ['DOMAIN_OBJECT'],
      target_object_ids: ['report-1']
    }
  )
  assert.deepEqual(approvalConstraintLines(statusApproval()), [])
  assert.deepEqual(approvalConstraintLines(adminApproval()), [
    '范围关系：responsible',
    '目标类型：periodic_report',
    '目标对象：report-1',
    '交付类型：DOMAIN_OBJECT',
    '交付对象：该类型下的任意位置'
  ])
})

test('启用者只读批准状态，没有创建或撤销入口', async () => {
  const { host, calls, unmount } = await mountPanel({
    listValues: ownerList([statusApproval()])
  })
  assert.deepEqual(calls.list, ['bot-1'])
  assert.deepEqual(calls.catalog, [])
  const text = textContent(host)
  assert.match(text, /plane\.report\.save_draft@1/)
  assert.match(text, /已批准/)
  assert.match(text, /批准由平台管理员处理/)
  assert.equal(Boolean(buttonWith(host, '撤销')), false)
  assert.equal(Boolean(buttonWith(host, '批准无人值守写入')), false)
  unmount()
})

test('管理员创建批准时提交确切能力版本与约束并重读列表', async () => {
  const { host, calls, events, unmount } = await mountPanel({
    listValues: [adminList([]), adminList([adminApproval()])]
  })
  assert.deepEqual(calls.catalog, ['bot-1'])
  controlWith(host, 'input', '范围关系：我负责').props.onChange({ target: { checked: true } })
  controlWith(host, 'input', '目标对象 ID').props.onInput({ target: { value: 'report-1, report-2' } })
  await settle()

  const form = find(host, (node) => node.type === 'form')
  await form.props.onSubmit({ preventDefault() {} })
  await settle()

  assert.equal(calls.created.length, 1)
  assert.equal(calls.created[0].instanceId, 'bot-1')
  const { request_id: createdRequestId, ...createdPayload } = calls.created[0].payload
  assert.match(createdRequestId, /^bot-unattended-approval-test-\d+$/)
  assert.deepEqual(createdPayload, {
    capability_id: 'plane.report.save_draft',
    capability_version: '1',
    constraints: {
      scope_relation_modes: ['responsible'],
      target_kinds: ['periodic_report'],
      delivery_kinds: ['DOMAIN_OBJECT'],
      target_object_ids: ['report-1', 'report-2']
    }
  })
  assert.equal(calls.list.length, 2)
  assert.equal(events.changed, 1)
  assert.match(textContent(host), /已批准 plane\.report\.save_draft@1 的无人值守写入/)
  assert.match(textContent(host), /留空表示不限制范围关系/)
  unmount()
})

test('取消全部目标类型时不发起创建并提示至少选择一种', async () => {
  const { host, calls, unmount } = await mountPanel({ listValues: adminList([]) })
  controlWith(host, 'input', '目标类型：periodic_report').props.onChange({ target: { checked: false } })
  await settle()
  const form = find(host, (node) => node.type === 'form')
  await form.props.onSubmit({ preventDefault() {} })
  await settle()
  assert.deepEqual(calls.created, [])
  assert.match(textContent(host), /至少选择一种目标类型和一种交付类型/)
  unmount()
})

test('管理员撤销批准时提交原因并重读列表', async () => {
  const { host, calls, events, unmount } = await mountPanel({
    listValues: [adminList([adminApproval()]), adminList([adminApproval({ status: 'REVOKED', effective_status: 'REVOKED', revoke_reason: '范围调整' })])]
  })
  controlWith(host, 'input', '撤销原因').props.onInput({ target: { value: ' 范围调整 ' } })
  await settle()
  buttonWith(host, '撤销').props.onClick()
  await settle()
  assert.deepEqual(calls.revoked, [
    { instanceId: 'bot-1', approvalId: 'approval-1', payload: { reason: '范围调整' } }
  ])
  assert.equal(calls.list.length, 2)
  assert.equal(events.changed, 1)
  const text = textContent(host)
  assert.match(text, /已撤销/)
  assert.match(text, /撤销原因：范围调整/)
  assert.equal(Boolean(buttonWith(host, '撤销')), false)
  unmount()
})

test('创建失败展示后端消息并保留表单', async () => {
  const { host, calls, unmount } = await mountPanel({
    listValues: adminList([]),
    createError: backendError(422, 'bot_collaboration_unattended_forbidden', '该能力不允许无人值守写入')
  })
  const form = find(host, (node) => node.type === 'form')
  await form.props.onSubmit({ preventDefault() {} })
  await settle()
  assert.equal(calls.created.length, 1)
  assert.match(textContent(host), /该能力不允许无人值守写入/)
  assert.ok(find(host, (node) => node.type === 'form'))
  unmount()
})

test('创建失败后原样重试沿用同一 request_id，表单变化后换新', async () => {
  const { host, calls, unmount } = await mountPanel({
    listValues: adminList([]),
    createError: backendError(503, 'bot_collaboration_unavailable', '批准服务暂不可用')
  })
  await find(host, (node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  await settle()
  await find(host, (node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  await settle()
  assert.equal(calls.created.length, 2)
  assert.equal(calls.created[0].payload.request_id, calls.created[1].payload.request_id)

  controlWith(host, 'input', '目标对象 ID').props.onInput({ target: { value: 'report-9' } })
  await settle()
  await find(host, (node) => node.type === 'form').props.onSubmit({ preventDefault() {} })
  await settle()
  assert.equal(calls.created.length, 3)
  assert.notEqual(calls.created[2].payload.request_id, calls.created[0].payload.request_id)
  assert.deepEqual(calls.created[2].payload.constraints.target_object_ids, ['report-9'])
  unmount()
})

test('读取失败展示后端消息并可重试', async () => {
  const { host, calls, unmount } = await mountPanel({
    listValues: [backendError(403, 'bot_forbidden', '只有主 PI 或管理员可以执行该操作'), ownerList([])]
  })
  assert.match(textContent(host), /只有主 PI 或管理员可以执行该操作/)
  buttonWith(host, '重试').props.onClick()
  await settle()
  assert.equal(calls.list.length, 2)
  assert.match(textContent(host), /还没有无人值守写入批准/)
  unmount()
})

test('能力目录读取失败只影响新增表单，列表仍然可见', async () => {
  const { host, unmount } = await mountPanel({
    listValues: adminList([adminApproval()]),
    catalogValue: backendError(503, 'bot_collaboration_unavailable', '能力目录暂不可用')
  })
  const text = textContent(host)
  assert.match(text, /plane\.report\.save_draft@1/)
  assert.match(text, /能力目录暂不可用/)
  assert.equal(Boolean(buttonWith(host, '批准无人值守写入')), false)
  unmount()
})

test('实例设置只读批准状态，不出现任何批准入口', async () => {
  const empty = await mountStatus({ listValue: ownerList([]) })
  assert.match(textContent(empty.host), /尚未获得无人值守写入批准/)
  assert.equal(Boolean(buttonWith(empty.host, '撤销')), false)
  empty.unmount()

  const listed = await mountStatus({
    listValue: ownerList([
      statusApproval(),
      statusApproval({
        approval_id: 'approval-2',
        capability_id: 'plane.chain_task.create',
        status: 'REVOKED',
        effective_status: 'REVOKED',
        revoke_reason: '不再允许自动创建任务'
      }),
      statusApproval({
        approval_id: 'approval-3',
        capability_id: 'plane.project_file.write',
        effective_status: 'INVALID'
      })
    ])
  })
  const text = textContent(listed.host)
  assert.match(text, /plane\.report\.save_draft@1/)
  assert.match(text, /已批准/)
  assert.match(text, /已撤销/)
  assert.match(text, /撤销原因：不再允许自动创建任务/)
  assert.match(text, /已失效/)
  assert.match(text, /需要重新批准/)
  assert.match(text, /这里只显示状态，不能修改/)
  assert.equal(find(listed.host, (node) => node.type === 'button'), undefined)
  assert.equal(find(listed.host, (node) => node.type === 'input'), undefined)
  listed.unmount()
})

test('实例设置读取批准状态失败时显示后端消息', async () => {
  const { host, unmount } = await mountStatus({
    listValue: backendError(409, 'bot_plane_binding_required', '该实例尚未接入 Plane 工作区')
  })
  assert.match(textContent(host), /该实例尚未接入 Plane 工作区/)
  unmount()
})
