import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createRenderer, h, nextTick, ref } from 'vue'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'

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

const ModalStub = {
  name: 'a-modal',
  props: { open: { type: Boolean, default: false }, title: { type: String, default: '' } },
  emits: ['cancel'],
  setup(_props, { slots }) {
    return () => h('div', { class: 'modal-stub' }, slots.default ? slots.default() : [])
  }
}

// 无人值守写入批准面板有自己的组件测试；这里只验证治理面板按已加载实例挂载它。
const approvalPanelStub = `import { h } from 'vue'
export default {
  name: 'BotUnattendedApprovalPanelStub',
  props: { instanceId: { type: String, default: '' } },
  emits: ['changed'],
  setup(props) {
    return () => h('div', { class: 'unattended-approval-stub' }, [props.instanceId])
  }
}
`

const panelSource = readFileSync(
  new URL('../../src/components/bots/BotGovernancePanel.vue', import.meta.url),
  'utf8'
)
const panelModule = compileScript(parse(panelSource).descriptor, {
  id: 'bot-governance-test',
  inlineTemplate: true
}).content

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
        name: 'bot-governance-api-mock',
        enforce: 'pre',
        resolveId(id) {
          if (
            id === 'virtual:bot-api-mock' ||
            id === '@/apis/bot_api' ||
            /\/src\/apis\/bot_api(\.js)?$/.test(id)
          ) {
            return '\0virtual:bot-api-mock'
          }
          if (id === '@/utils/time' || /\/src\/utils\/time(\.js)?$/.test(id)) {
            return '\0virtual:time-mock'
          }
          if (/\/src\/components\/bots\/BotUnattendedApprovalPanel(\.vue)?$/.test(id)) {
            return '\0stub:bot-unattended-approval-panel'
          }
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-api-mock') {
            return 'export const botApi = {}\nexport const requestId = (prefix) => `${prefix}-test`'
          }
          if (id === '\0virtual:time-mock') {
            return 'export const formatDateTime = (value) => String(value || "")'
          }
          if (id === '\0stub:bot-unattended-approval-panel') return approvalPanelStub
          return null
        }
      },
      {
        name: 'bot-governance-sfc',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-governance-test') return `\0${id}`
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-governance-test') return panelModule
          return null
        }
      }
    ]
  })
  ;({ default: Panel } = await server.ssrLoadModule('virtual:bot-governance-test'))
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

const governance = (overrides = {}) => ({
  instance_id: 'bot-1',
  bot_slug: 'plane-topic-patrol',
  visibility: 'team',
  owner_uid: 'owner-1',
  status: 'ACTIVE',
  revision: 4,
  archived_at: null,
  scope: {
    org_unit_ids: ['unit-1'],
    all_workspace: false,
    member_count: 3,
    pending: false,
    stale: false
  },
  approval: null,
  admin_archive: null,
  ...overrides
})

const archivedGovernance = () =>
  governance({
    archived_at: '2026-12-30T00:00:00Z',
    admin_archive: {
      actor_uid: 'admin-1',
      reason: '越权可见范围',
      archived_at: '2026-12-30T00:00:00Z'
    }
  })

const mountPanel = async ({
  instanceId = 'bot-1',
  governanceValues,
  refreshValue,
  refreshError = null,
  adminArchiveResponse = null,
  adminArchiveError = null,
  manualArchive = false,
  confirmResult = true
}) => {
  const calls = { governance: [], refresh: [], archives: [] }
  const queue = Array.isArray(governanceValues) ? [...governanceValues] : [governanceValues || governance()]
  const nextValue = () => (queue.length > 1 ? queue.shift() : queue[0])
  globalThis.confirm = () => confirmResult
  botApi.getGovernance = async (id) => {
    calls.governance.push(id)
    const next = nextValue()
    if (next instanceof Error) throw next
    return next
  }
  botApi.refreshScope = async (id) => {
    calls.refresh.push(id)
    if (refreshError) throw refreshError
    return refreshValue || governance()
  }
  botApi.adminArchiveInstance = async (id, payload) => {
    calls.archives.push({ instanceId: id, payload })
    if (adminArchiveError) throw adminArchiveError
    if (manualArchive) {
      return new Promise((resolve) => {
        calls.resolveArchive = resolve
      })
    }
    return adminArchiveResponse || { instance_id: id, archived_at: '2026-12-30T00:00:00Z' }
  }

  const host = makeNode('root')
  const events = { close: 0, changed: 0 }
  const openState = ref(true)
  const app = renderer.createApp(() =>
    h(Panel, {
      open: openState.value,
      instanceId,
      onClose: () => {
        events.close += 1
      },
      onChanged: () => {
        events.changed += 1
      }
    })
  )
  app.component('a-modal', ModalStub)
  app.mount(host)
  await settle()
  return {
    host,
    calls,
    events,
    close: () => {
      openState.value = false
    },
    unmount: () => app.unmount(),
    resolveArchive: (value) => calls.resolveArchive?.(value)
  }
}

const inputField = (host) => find(host, (node) => node.type === 'input')
const reasonField = (host) => find(host, (node) => node.type === 'textarea')

const fillField = async (field, text) => {
  field.value = text
  field.listeners.input({ target: field })
  await settle()
}

const submitLookup = async (host) => {
  const form = find(host, (node) => node.type === 'form')
  assert.ok(form, '未找到实例 ID 查询表单')
  await form.props.onSubmit({ preventDefault() {} })
  await settle()
}

test('打开时按实例 ID 读取治理事实并展示范围摘要', async () => {
  const { host, calls, unmount } = await mountPanel({ instanceId: 'bot-1' })
  assert.deepEqual(calls.governance, ['bot-1'])
  const text = textContent(host)
  assert.match(text, /plane-topic-patrol/)
  assert.match(text, /owner-1/)
  assert.match(text, /1 个科研小组（3 人）/)
  unmount()
})

test('未填写实例 ID 时不发请求，手工输入后再读取', async () => {
  const { host, calls, unmount } = await mountPanel({ instanceId: '' })
  assert.deepEqual(calls.governance, [])
  const lookupButton = buttonWith(host, '读取')
  assert.equal(lookupButton.props.disabled, true)

  await fillField(inputField(host), 'bot-2')
  await submitLookup(host)
  assert.deepEqual(calls.governance, ['bot-2'])
  unmount()
})

test('读取到治理事实后按实例挂载无人值守写入批准面板', async () => {
  const { host, unmount } = await mountPanel({ instanceId: 'bot-1' })
  const stub = find(host, (node) => node.props?.class === 'unattended-approval-stub')
  assert.ok(stub, '未挂载无人值守写入批准面板')
  assert.equal(textContent(stub), 'bot-1')

  // 输入改成另一个实例后旧事实清空，批准面板不再按旧实例展示。
  await fillField(inputField(host), 'bot-2')
  assert.equal(Boolean(find(host, (node) => node.props?.class === 'unattended-approval-stub')), false)
  unmount()
})

test('读取失败展示后端消息并可重试', async () => {
  const { host, calls, unmount } = await mountPanel({
    governanceValues: [backendError(403, 'bot_forbidden', '只有主 PI 或管理员可以执行该操作'), governance()]
  })
  assert.match(textContent(host), /只有主 PI 或管理员可以执行该操作/)
  buttonWith(host, '重试').props.onClick()
  await settle()
  assert.equal(calls.governance.length, 2)
  assert.match(textContent(host), /plane-topic-patrol/)
  unmount()
})

test('刷新范围调用 refreshScope 并提示已刷新', async () => {
  const refreshed = governance({
    scope: { org_unit_ids: ['unit-1'], all_workspace: false, member_count: 5, pending: false, stale: false }
  })
  const { host, calls, unmount } = await mountPanel({ refreshValue: refreshed })
  buttonWith(host, '刷新范围').props.onClick()
  await settle()
  assert.deepEqual(calls.refresh, ['bot-1'])
  assert.match(textContent(host), /已按当前组织成员刷新范围快照/)
  unmount()
})

test('未填写原因不发起代归档，取消二次确认也不发起', async () => {
  const { host, calls, unmount } = await mountPanel({})
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.deepEqual(calls.archives, [])
  assert.match(textContent(host), /代归档必须填写原因/)

  const field = reasonField(host)
  assert.equal(field.props.maxlength, '500')
  await fillField(field, '越权可见范围')
  unmount()

  const cancelled = await mountPanel({ confirmResult: false })
  await fillField(reasonField(cancelled.host), '越权可见范围')
  buttonWith(cancelled.host, '代为归档').props.onClick()
  await settle()
  assert.deepEqual(cancelled.calls.archives, [])
  cancelled.unmount()
})

test('代归档成功后重读治理事实并回传 changed', async () => {
  const { host, calls, events, unmount } = await mountPanel({
    governanceValues: [governance(), archivedGovernance()]
  })
  await fillField(reasonField(host), '越权可见范围')
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.deepEqual(calls.archives, [
    {
      instanceId: 'bot-1',
      payload: {
        request_id: 'bot-admin-archive-test',
        reason: '越权可见范围',
        owner_uid: 'owner-1',
        revision: 4
      }
    }
  ])
  assert.equal(calls.governance.length, 2)
  const text = textContent(host)
  assert.match(text, /由 admin-1 代为归档：越权可见范围/)
  assert.match(text, /已代为归档该 Bot/)
  assert.equal(events.changed, 1)
  assert.equal(Boolean(buttonWith(host, '代为归档')), false)
  unmount()
})

test('代归档响应带治理事实时直接采用，不再重读', async () => {
  const archived = archivedGovernance()
  const { host, calls, events, unmount } = await mountPanel({
    governanceValues: [governance()],
    adminArchiveResponse: archived
  })
  await fillField(reasonField(host), '越权可见范围')
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.equal(calls.governance.length, 1)
  assert.match(textContent(host), /由 admin-1 代为归档：越权可见范围/)
  assert.equal(events.changed, 1)
  unmount()
})

test('代归档成功后读不到治理事实时禁用动作并提示重新读取', async () => {
  const { host, calls, unmount } = await mountPanel({
    governanceValues: [governance(), backendError(503, 'plane_unavailable', 'Plane 不可用')]
  })
  await fillField(reasonField(host), '越权可见范围')
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.equal(calls.archives.length, 1)
  assert.match(textContent(host), /治理事实未能刷新/)
  assert.equal(Boolean(buttonWith(host, '代为归档')), false)
  assert.equal(buttonWith(host, '刷新范围').props.disabled, true)
  unmount()
})

test('加载后修改实例 ID 会清空旧事实并收起动作，避免按旧事实操作新实例', async () => {
  const { host, calls, unmount } = await mountPanel({ instanceId: 'bot-1' })
  assert.ok(buttonWith(host, '代为归档'))
  await fillField(inputField(host), 'bot-2')
  assert.equal(Boolean(buttonWith(host, '代为归档')), false)
  assert.equal(Boolean(buttonWith(host, '刷新范围')), false)
  assert.equal(calls.archives.length, 0)

  await submitLookup(host)
  assert.deepEqual(calls.governance, ['bot-1', 'bot-2'])
  unmount()
})

test('刷新遇到实例已归档时标记过期并禁用动作', async () => {
  const { host, unmount } = await mountPanel({
    refreshError: backendError(409, 'bot_instance_archived', '该 Bot 已移除，不能刷新范围')
  })
  buttonWith(host, '刷新范围').props.onClick()
  await settle()
  assert.match(textContent(host), /该 Bot 已移除，不能刷新范围/)
  assert.equal(Boolean(buttonWith(host, '代为归档')), false)
  assert.equal(buttonWith(host, '刷新范围').props.disabled, true)
  unmount()
})

test('代归档冲突且重读治理事实失败时标记过期并禁用动作', async () => {
  const { host, calls, unmount } = await mountPanel({
    governanceValues: [governance(), backendError(503, 'plane_unavailable', 'Plane 不可用')],
    adminArchiveError: backendError(409, 'bot_instance_archived', '该 Bot 已移除，不能重复代归档')
  })
  await fillField(reasonField(host), '越权可见范围')
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.equal(calls.archives.length, 1)
  assert.equal(calls.governance.length, 2)
  assert.equal(Boolean(buttonWith(host, '代为归档')), false)
  assert.equal(buttonWith(host, '刷新范围').props.disabled, true)
  unmount()
})

test('代归档遇到版本冲突时重读治理事实并保留入口', async () => {
  const { host, calls, unmount } = await mountPanel({
    governanceValues: [governance(), governance({ revision: 5 })],
    adminArchiveError: backendError(409, 'bot_revision_conflict', '实例版本已变化，请刷新后重试')
  })
  await fillField(reasonField(host), '越权可见范围')
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.equal(calls.governance.length, 2)
  assert.ok(buttonWith(host, '代为归档'))
  unmount()
})

test('代归档成功时即使弹窗在返回前关闭也回传 changed', async () => {
  const { host, events, close, unmount, resolveArchive } = await mountPanel({ manualArchive: true })
  await fillField(reasonField(host), '越权可见范围')
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.equal(events.changed, 0)
  close()
  await settle()
  resolveArchive(archivedGovernance())
  await new Promise((resolve) => setTimeout(resolve, 0))
  assert.equal(events.changed, 1)
  unmount()
})

test('代归档失败展示后端消息并保留入口', async () => {
  const { host, calls, unmount } = await mountPanel({
    adminArchiveError: backendError(403, 'bot_forbidden', '只有主 PI 或管理员可以执行该操作')
  })
  await fillField(reasonField(host), '越权可见范围')
  buttonWith(host, '代为归档').props.onClick()
  await settle()
  assert.equal(calls.archives.length, 1)
  assert.match(textContent(host), /只有主 PI 或管理员可以执行该操作/)
  assert.ok(buttonWith(host, '代为归档'))
  unmount()
})

test('已归档实例不显示操作入口并回显代归档人', async () => {
  const { host, unmount } = await mountPanel({ governanceValues: archivedGovernance() })
  assert.equal(Boolean(buttonWith(host, '代为归档')), false)
  assert.equal(Boolean(buttonWith(host, '刷新范围')), false)
  assert.match(textContent(host), /由 admin-1 代为归档：越权可见范围/)
  unmount()
})

test('工作区实例不显示代为归档入口', async () => {
  const { host, unmount } = await mountPanel({
    governanceValues: governance({ visibility: 'workspace' })
  })
  assert.equal(Boolean(buttonWith(host, '代为归档')), false)
  assert.match(textContent(host), /工作区实例请在 Plane「工作区设置 › Bot」中下架/)
  unmount()
})
