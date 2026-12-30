import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { after, before, test } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createRenderer, h, nextTick } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'

// 列表页会间接加载带持久化的 store；自定义 renderer 下没有 DOM 存储。
const storage = { getItem: () => null, setItem: () => {}, removeItem: () => {} }
globalThis.localStorage = storage
globalThis.sessionStorage = storage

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

const ModalStub = {
  name: 'a-modal',
  props: { open: { type: Boolean, default: false }, title: { type: String, default: '' } },
  emits: ['cancel'],
  setup(_props, { slots }) {
    return () => h('div', { class: 'modal-stub' }, slots.default ? slots.default() : [])
  }
}

const panelSource = readFileSync(
  new URL('../../src/components/bots/BotScopeApprovalsPanel.vue', import.meta.url),
  'utf8'
)
const listPanelSource = readFileSync(
  new URL('../../src/components/bots/BotListPanel.vue', import.meta.url),
  'utf8'
)
const panelModule = compileScript(parse(panelSource).descriptor, {
  id: 'bot-scope-approvals-test',
  inlineTemplate: true
}).content
const listPanelModule = compileScript(parse(listPanelSource).descriptor, {
  id: 'bot-list-panel-test',
  inlineTemplate: true
}).content

/** 列表页只关心入口与条数，子组件用最小 stub 隔离真实请求。 */
const stubbedComponents = new Set([
  'src/components/BotAvatar',
  'src/components/bots/BotCreateDialog',
  'src/components/bots/BotGovernancePanel',
  'src/components/bots/BotScopeApprovalsPanel',
  'src/components/extensions/ExtensionCardGrid',
  'src/components/shared/InfoCard'
])
/** 别名插件先于用户插件执行，这里同时接受 @/ 与已解析的绝对路径。 */
const stubKey = (id) => {
  const clean = String(id).split('?')[0].replace(/\.vue$/, '')
  const index = clean.indexOf('/src/')
  if (index >= 0) return clean.slice(index + 1)
  return clean.startsWith('@/') ? `src/${clean.slice(2)}` : clean
}
const slotStub = (name) => `import { h } from 'vue'
export default {
  name: ${JSON.stringify(name)},
  setup(_props, { slots }) {
    return () => h('div', { class: 'stub' }, slots.default ? slots.default() : [])
  }
}
`
const emittingStub = (name, events) => `import { h } from 'vue'
export default {
  name: ${JSON.stringify(name)},
  emits: ${JSON.stringify(events)},
  setup(_props, { slots, emit }) {
    return () =>
      h('div', { class: 'stub' }, [
        slots.default ? slots.default() : null,
        ...${JSON.stringify(events)}.map((event) =>
          h('button', { class: 'stub-emit', onClick: () => emit(event) }, event)
        )
      ])
  }
}
`

let server
let Panel
let ListPanel
let botApi

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../..', import.meta.url)),
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'bot-scope-approvals-api-mock',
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
          if (id === '\0virtual:bot-api-mock') return 'export const botApi = {}'
          return null
        }
      },
      {
        name: 'bot-list-panel-stubs',
        enforce: 'pre',
        resolveId(id) {
          const key = stubKey(id)
          if (stubbedComponents.has(key)) return `\0stub:${key}`
          return null
        },
        load(id) {
          if (!id.startsWith('\0stub:')) return null
          const key = id.slice('\0stub:'.length)
          if (key === 'src/components/bots/BotScopeApprovalsPanel') {
            return emittingStub(key, ['close', 'decided', 'govern'])
          }
          if (key === 'src/components/bots/BotGovernancePanel') {
            return emittingStub(key, ['close', 'changed'])
          }
          return slotStub(key)
        }
      },
      {
        name: 'bot-scope-approvals-sfc',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-scope-approvals-test') return `\0${id}`
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-scope-approvals-test') return panelModule
          return null
        }
      },
      {
        name: 'bot-list-panel-sfc',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-list-panel-test') return `\0${id}`
          return null
        },
        load(id) {
          if (id === '\0virtual:bot-list-panel-test') return listPanelModule
          return null
        }
      }
    ]
  })
  ;({ default: Panel } = await server.ssrLoadModule('virtual:bot-scope-approvals-test'))
  ;({ default: ListPanel } = await server.ssrLoadModule('virtual:bot-list-panel-test'))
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

const mountPanel = async (props = {}) => {
  const host = makeNode('root')
  const events = { close: 0, decided: 0, govern: 0 }
  const app = renderer.createApp(() =>
    h(Panel, {
      open: true,
      onClose: () => {
        events.close += 1
      },
      onDecided: () => {
        events.decided += 1
      },
      onGovern: (instanceId) => {
        events.govern += 1
        events.governInstanceId = instanceId
      },
      ...props
    })
  )
  app.component('a-modal', ModalStub)
  app.mount(host)
  await settle()
  return { host, events, unmount: () => app.unmount() }
}

const SlotStub = {
  setup(_props, { slots }) {
    return () => h('div', { class: 'stub' }, slots.default ? slots.default() : [])
  }
}

/** 挂载真实列表页，只 stub 子组件与 API；入口、条数与重试都来自真实渲染。 */
const mountListPanel = async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/bots', name: 'Bots', component: { render: () => h('div') } },
      { path: '/bot-templates', name: 'BotTemplates', component: { render: () => h('div') } },
      { path: '/agent-manage', name: 'AgentManage', component: { render: () => h('div') } }
    ]
  })
  await router.push('/bots')
  await router.isReady()
  const host = makeNode('root')
  const app = renderer.createApp(() => h(ListPanel))
  app.use(createPinia())
  app.use(router)
  app.component('a-menu', SlotStub)
  app.component('a-menu-item', SlotStub)
  app.mount(host)
  await settle()
  return { host, unmount: () => app.unmount() }
}

const approval = (overrides = {}) => ({
  approval_id: 'approval-1',
  request_id: 'request-1',
  instance_id: 'bot-1',
  requester_uid: 'user-2',
  requested_org_unit_ids: ['unit-1'],
  requested_all_workspace: false,
  reason: '需要让全组都能问',
  status: 'PENDING',
  reviewer_uid: '',
  decision_note: '',
  decided_at: null,
  created_at: '2026-12-30T02:00:00Z',
  bot_slug: 'patrol-bot',
  owner_uid: 'user-2',
  visibility: 'team',
  plane_workspace_id: 'ws-1',
  ...overrides
})

const backendError = (status, code, message) =>
  Object.assign(new Error(message), {
    status,
    response: { status, data: { detail: { code, message } } }
  })

test('读取失败时显示后端 message 与错误码，重试后以服务端列表为准', async () => {
  let listCalls = 0
  const listArgs = []
  botApi.listScopeApprovals = async (...args) => {
    listCalls += 1
    listArgs.push(args)
    if (listCalls === 1) {
      throw backendError(403, 'bot_forbidden', '只有主 PI 或管理员可以执行该操作')
    }
    return { approvals: [approval()] }
  }
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })

  const { host, unmount } = await mountPanel()
  assert.match(textContent(host), /只有主 PI 或管理员可以执行该操作（bot_forbidden）/)
  const retry = buttonWith(host, '重试')
  assert.ok(retry)
  retry.props.onClick()
  await settle()
  assert.equal(listCalls, 2)
  // 列表请求显式带上后端上限，避免角标在 50 条处失真。
  assert.deepEqual(listArgs, [
    ['', 200],
    ['', 200]
  ])
  assert.match(textContent(host), /patrol-bot/)
  unmount()
})

test('没有待裁决申请时显示空态', async () => {
  botApi.listScopeApprovals = async () => ({ approvals: [] })

  const { host, unmount } = await mountPanel()
  assert.match(textContent(host), /没有待裁决的申请/)
  unmount()
})

test('读取期间显示加载态，不提前渲染可裁决按钮', async () => {
  let release = null
  botApi.listScopeApprovals = () =>
    new Promise((resolve) => {
      release = resolve
    })
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })

  const { host, unmount } = await mountPanel()
  assert.match(textContent(host), /正在读取待裁决申请/)
  assert.equal(buttonWith(host, '批准'), undefined)

  release({ approvals: [approval()] })
  await settle()
  assert.match(textContent(host), /patrol-bot/)
  assert.ok(buttonWith(host, '批准'))
  unmount()
})

test('列表展示 Bot、申请人、目标范围、理由与申请时间，小组名按工作区只解析一次', async () => {
  const optionCalls = []
  botApi.listScopeApprovals = async () => ({
    approvals: [
      approval({
        approval_id: 'approval-all',
        bot_slug: 'all-bot',
        requested_all_workspace: true,
        requested_org_unit_ids: []
      }),
      approval({ requested_org_unit_ids: ['unit-1', 'unit-9'] })
    ]
  })
  botApi.listScopeOptions = async (workspaceId) => {
    optionCalls.push(workspaceId)
    return { units: [{ org_unit_id: 'unit-1', name: '基因组学组' }], requestable_units: [] }
  }

  const { host, unmount } = await mountPanel()
  await settle()
  const text = textContent(host)
  assert.match(text, /all-bot/)
  assert.match(text, /全员可见（整个工作区）/)
  assert.match(text, /user-2/)
  assert.match(text, /需要让全组都能问/)
  assert.match(text, /申请时间 2026-12-30 10:00/)
  assert.match(text, /基因组学组/)
  assert.match(text, /unit-9/)
  assert.deepEqual(optionCalls, ['ws-1'])
  unmount()
})

test('小组名读取失败时回退原始 id，且不阻塞申请列表', async () => {
  botApi.listScopeApprovals = async () => ({ approvals: [approval()] })
  botApi.listScopeOptions = async () => {
    throw backendError(422, 'plane_workspace_required', '请先关联 Plane 工作区')
  }

  const { host, unmount } = await mountPanel()
  const text = textContent(host)
  assert.match(text, /patrol-bot/)
  assert.match(text, /unit-1/)
  unmount()
})

test('批准按服务端结果刷新列表，请求期间禁用按钮', async () => {
  const calls = { list: 0, decide: [] }
  let release = null
  botApi.listScopeApprovals = async () => {
    calls.list += 1
    return { approvals: calls.list === 1 ? [approval()] : [] }
  }
  botApi.listScopeOptions = async () => ({
    units: [{ org_unit_id: 'unit-1', name: '基因组学组' }],
    requestable_units: []
  })
  botApi.decideScopeApproval = (instanceId, payload) => {
    calls.decide.push({ instanceId, payload })
    return new Promise((resolve) => {
      release = resolve
    })
  }

  const { host, events, unmount } = await mountPanel()
  const noteInput = find(host, (node) => node.type === 'input')
  noteInput.value = '  同意  '
  noteInput.listeners.input({ target: noteInput })
  await settle()

  buttonWith(host, '批准').props.onClick()
  await settle()
  assert.equal(buttonWith(host, '批准').props.disabled, true)
  assert.equal(buttonWith(host, '驳回').props.disabled, true)
  assert.deepEqual(calls.decide, [
    { instanceId: 'bot-1', payload: { approval_id: 'approval-1', approve: true, note: '同意' } }
  ])

  release({ instance_id: 'bot-1' })
  await settle()
  assert.equal(calls.list, 2)
  assert.equal(events.decided, 1)
  assert.match(textContent(host), /没有待裁决的申请/)
  unmount()
})

test('裁决失败时显示后端 message 与错误码，且不重拉列表', async () => {
  let listCalls = 0
  botApi.listScopeApprovals = async () => {
    listCalls += 1
    return { approvals: [approval()] }
  }
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })
  botApi.decideScopeApproval = async () => {
    throw backendError(409, 'bot_request_conflict', '范围申请与现有范围冲突')
  }

  const { host, events, unmount } = await mountPanel()
  buttonWith(host, '驳回').props.onClick()
  await settle()
  assert.match(textContent(host), /范围申请与现有范围冲突（bot_request_conflict）/)
  assert.equal(listCalls, 1)
  assert.equal(events.decided, 0)
  unmount()
})

test('批准成功后以服务端重读结果为准，不做本地移除', async () => {
  let listCalls = 0
  let decideCalls = 0
  botApi.listScopeApprovals = async () => {
    listCalls += 1
    return { approvals: [approval()] }
  }
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })
  botApi.decideScopeApproval = async () => {
    decideCalls += 1
    return { instance_id: 'bot-1' }
  }

  const { host, unmount } = await mountPanel()
  buttonWith(host, '批准').props.onClick()
  await settle()
  assert.equal(decideCalls, 1)
  assert.equal(listCalls, 2)
  // 服务端重读仍返回同一条时界面必须继续显示，证明没有本地乐观移除。
  assert.match(textContent(host), /patrol-bot/)
  assert.ok(buttonWith(host, '批准'))
  unmount()
})

test('读取被拒时展示后端拒绝原因，不本地判定权限也不显示空态', async () => {
  botApi.listScopeApprovals = async () => {
    throw backendError(403, 'bot_forbidden', '只有主 PI 或管理员可以执行该操作')
  }

  const { host, unmount } = await mountPanel()
  const text = textContent(host)
  assert.match(text, /只有主 PI 或管理员可以执行该操作（bot_forbidden）/)
  assert.doesNotMatch(text, /没有待裁决的申请/)
  assert.equal(buttonWith(host, '批准'), undefined)
  assert.equal(buttonWith(host, '驳回'), undefined)
  unmount()
})

test('批准全员可见申请前必须显式确认，取消时不发裁决请求', async () => {
  const prompts = []
  const decideCalls = []
  botApi.listScopeApprovals = async () => ({
    approvals: [approval({ requested_all_workspace: true, requested_org_unit_ids: [] })]
  })
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })
  botApi.decideScopeApproval = async (instanceId, payload) => {
    decideCalls.push({ instanceId, payload })
    return { instance_id: instanceId }
  }
  globalThis.confirm = (message) => {
    prompts.push(message)
    return false
  }

  try {
    const { host, unmount } = await mountPanel()
    buttonWith(host, '批准').props.onClick()
    await settle()
    assert.equal(prompts.length, 1)
    assert.match(prompts[0], /不可撤销/)
    assert.deepEqual(decideCalls, [])
    unmount()
  } finally {
    delete globalThis.confirm
  }
})

test('确认后批准全员可见申请，并按服务端结果重读列表', async () => {
  let listCalls = 0
  const decideCalls = []
  botApi.listScopeApprovals = async () => {
    listCalls += 1
    return { approvals: listCalls === 1 ? [approval({ requested_all_workspace: true })] : [] }
  }
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })
  botApi.decideScopeApproval = async (instanceId, payload) => {
    decideCalls.push({ instanceId, payload })
    return { instance_id: instanceId }
  }
  globalThis.confirm = () => true

  try {
    const { host, events, unmount } = await mountPanel()
    buttonWith(host, '批准').props.onClick()
    await settle()
    assert.deepEqual(decideCalls, [
      { instanceId: 'bot-1', payload: { approval_id: 'approval-1', approve: true } }
    ])
    assert.equal(listCalls, 2)
    assert.equal(events.decided, 1)
    assert.match(textContent(host), /没有待裁决的申请/)
    unmount()
  } finally {
    delete globalThis.confirm
  }
})

test('驳回不需要确认，直接按服务端结果重读列表', async () => {
  const decideCalls = []
  botApi.listScopeApprovals = async () => ({
    approvals: [approval({ requested_all_workspace: true, requested_org_unit_ids: [] })]
  })
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })
  botApi.decideScopeApproval = async (instanceId, payload) => {
    decideCalls.push({ instanceId, payload })
    return { instance_id: instanceId }
  }
  globalThis.confirm = () => {
    throw new Error('驳回不应触发确认')
  }

  try {
    const { host, unmount } = await mountPanel()
    buttonWith(host, '驳回').props.onClick()
    await settle()
    assert.deepEqual(decideCalls, [
      { instanceId: 'bot-1', payload: { approval_id: 'approval-1', approve: false } }
    ])
    unmount()
  } finally {
    delete globalThis.confirm
  }
})

test('列表页读到待裁决申请后显示入口与条数', async () => {
  botApi.listInstances = async () => ({ instances: [] })
  const listArgs = []
  botApi.listScopeApprovals = async (...args) => {
    listArgs.push(args)
    return { approvals: [approval(), approval({ approval_id: 'approval-2' })] }
  }

  const { host, unmount } = await mountListPanel()
  const entry = buttonWith(host, '范围审批')
  assert.ok(entry)
  assert.match(textContent(entry), /2/)
  assert.ok(buttonWith(host, '实例治理'), '同一次权限读取成功应同时开放实例治理入口')
  assert.deepEqual(listArgs, [['', 200]])
  assert.doesNotMatch(textContent(host), /暂时无法读取/)
  unmount()
})

test('列表页读取被拒时隐藏入口且不显示错误', async () => {
  botApi.listInstances = async () => ({ instances: [] })
  botApi.listScopeApprovals = async () => {
    throw backendError(403, 'bot_forbidden', '只有主 PI 或管理员可以执行该操作')
  }

  const { host, unmount } = await mountListPanel()
  assert.equal(buttonWith(host, '范围审批'), undefined)
  assert.equal(buttonWith(host, '实例治理'), undefined)
  assert.doesNotMatch(textContent(host), /暂时无法读取/)
  unmount()
})

test('治理按钮把实例 ID 回传给列表页', async () => {
  botApi.listScopeApprovals = async () => ({ approvals: [approval()] })
  botApi.listScopeOptions = async () => ({ units: [], requestable_units: [] })
  const { host, events, unmount } = await mountPanel()
  const govern = buttonWith(host, '治理')
  assert.ok(govern)
  govern.props.onClick()
  await settle()
  assert.equal(events.govern, 1)
  assert.equal(events.governInstanceId, 'bot-1')
  unmount()
})

test('列表页读取上游故障时显示暂时无法读取并可重试', async () => {
  botApi.listInstances = async () => ({ instances: [] })
  let listCalls = 0
  botApi.listScopeApprovals = async () => {
    listCalls += 1
    if (listCalls === 1) {
      throw backendError(422, 'plane_workspace_required', '请先关联 Plane 工作区，再审批可见范围')
    }
    if (listCalls === 2) {
      throw backendError(503, 'bot_scope_unverified', '无法确认组织身份，操作已拒绝')
    }
    return { approvals: [approval()] }
  }

  const { host, unmount } = await mountListPanel()
  assert.match(textContent(host), /范围审批暂时无法读取/)
  assert.equal(buttonWith(host, '范围审批'), undefined)
  const retry = buttonWith(host, '重试')
  assert.ok(retry)
  retry.props.onClick()
  await settle()
  assert.equal(listCalls, 2)
  assert.match(textContent(host), /范围审批暂时无法读取/)
  buttonWith(host, '重试').props.onClick()
  await settle()
  assert.equal(listCalls, 3)
  assert.ok(buttonWith(host, '范围审批'))
  assert.doesNotMatch(textContent(host), /暂时无法读取/)
  unmount()
})

test('审批面板裁决后列表页按服务端结果重读条数', async () => {
  botApi.listInstances = async () => ({ instances: [] })
  let listCalls = 0
  botApi.listScopeApprovals = async () => {
    listCalls += 1
    return { approvals: listCalls === 1 ? [approval()] : [] }
  }

  const { host, unmount } = await mountListPanel()
  assert.match(textContent(buttonWith(host, '范围审批')), /1/)
  buttonWith(host, 'decided').props.onClick()
  await settle()
  assert.equal(listCalls, 2)
  assert.match(textContent(buttonWith(host, '范围审批')), /0/)
  unmount()
})
