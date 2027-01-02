import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { after, before, test } from 'node:test'

import { createRenderer, h, nextTick, reactive } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

const storage = { getItem: () => null, setItem: () => {}, removeItem: () => {} }
globalThis.localStorage = storage
globalThis.sessionStorage = storage

const makeNode = (type) => {
  const node = { type, children: [], props: {}, style: {}, parent: null, text: '', value: '' }
  node.focus = () => {}
  node.addEventListener = (eventName, handler) => {
    node.listeners = node.listeners || {}
    node.listeners[eventName] = handler
  }
  node.getRootNode = () => ({})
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

const flush = async (times = 8) => {
  for (let index = 0; index < times; index += 1) {
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
  }
}

const backendError = (status, code, message) =>
  Object.assign(new Error(message), {
    status,
    response: { status, data: { detail: { code, message } } }
  })

const Blank = { render: () => h('div') }

const routes = [
  { path: '/', name: 'Home', component: Blank },
  { path: '/market', name: 'Market', component: Blank },
  { path: '/bots/:instance_id', name: 'BotDetail', component: Blank }
]

/** a-modal 在测试里渲染默认插槽，否则对话框内容不会进入渲染树。 */
const modalStub = {
  name: 'AModalStub',
  setup(_props, { slots }) {
    return () => h('div', { class: 'modal-stub' }, slots.default ? slots.default() : [])
  }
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

const researchScopeOptions = {
  units: [{ org_unit_id: 'unit-1', name: '基因组学组', member_count: 3 }],
  requestable_units: [],
  all_workspace_allowed: false,
  is_administrative: false
}

const draft = {
  draft_id: 'draft-1',
  name: '周报 Bot',
  purpose: '每周汇总个人进展',
  declaration: { capabilities: { requires_tools: ['research.read'] }, surfaces: [] }
}

const template = {
  slug: 'weekly-report',
  name: '周报 Bot',
  description: '每周汇总个人进展',
  bot: {
    purpose: '每周汇总个人进展',
    capabilities: { requires_tools: ['research.read'], result_kind: 'report' }
  }
}

const toolTiers = [
  { key: 'research.read', label: '科研只读' },
  { key: 'research.experiment_read', label: '实验只读' },
  { key: 'administrative.read', label: '行政只读' },
  { key: 'workspace.read', label: '工作区只读' },
  { key: 'workspace.propose', label: '工作区写提案' },
  { key: 'research.propose', label: '科研写提案' }
]

let server

before(async () => {
  server = await createServer({
    root,
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'bot-administrative-scope-mocks',
        enforce: 'pre',
        resolveId(id) {
          if (
            id === 'virtual:bot-api-mock' ||
            id === '@/apis/bot_api' ||
            /\/src\/apis\/bot_api(\.js)?$/.test(id)
          ) {
            return '\0bot-api-mock'
          }
          if (
            id === 'virtual:agent-api-mock' ||
            id === '@/apis/agent_api' ||
            /\/src\/apis\/agent_api(\.js)?$/.test(id)
          ) {
            return '\0agent-api-mock'
          }
          if (id === 'ant-design-vue') return '\0antd-stub'
          return null
        },
        load(id) {
          if (id === '\0bot-api-mock') {
            return 'export const botApi = {}\nexport const requestId = (prefix) => `${prefix}-test`'
          }
          if (id === '\0agent-api-mock') return 'export const agentApi = {}'
          if (id === '\0antd-stub') return 'export const Modal = { confirm() {} }'
          return null
        }
      },
      {
        // 自定义 renderer 需要客户端渲染函数；SSR 模块只产出 ssrRender，
        // 因此把 .vue 改写成客户端编译结果的虚拟模块，避开 vue 插件的 SFC 解析。
        name: 'client-sfc-compile',
        enforce: 'pre',
        resolveId(id, importer) {
          const [clean] = id.split('?')
          if (!clean.endsWith('.vue')) return null
          let filePath = null
          if (clean.startsWith('@/')) filePath = path.join(root, 'src', clean.slice(2))
          else if (clean.startsWith('/')) {
            filePath = clean.startsWith(`${root}/`) ? clean : path.join(root, clean)
          } else if (clean.startsWith('.') && importer) {
            const importerPath = importer.replace('\0sfc-client:', '').replace(/\.js$/, '')
            filePath = path.resolve(path.dirname(importerPath), clean)
          }
          if (!filePath) return null
          return `\0sfc-client:${filePath}.js`
        },
        load(id) {
          if (!id.startsWith('\0sfc-client:')) return null
          const filePath = id.slice('\0sfc-client:'.length, -'.js'.length)
          const { descriptor } = parse(readFileSync(filePath, 'utf8'))
          if (!descriptor.script && !descriptor.scriptSetup) {
            throw new Error(`测试环境需要带脚本的组件：${filePath}`)
          }
          return compileScript(descriptor, { id: filePath, inlineTemplate: true }).content
        }
      }
    ]
  })
})

after(async () => {
  await server?.close()
})

/** 队列按调用顺序吐出，最后一个值重复使用；Error 表示这次调用失败。 */
const nextFrom = (queue) => (queue.length > 1 ? queue.shift() : queue[0])

const mount = async ({
  componentPath,
  props,
  scopeOptionsValue,
  startPath = '/',
  templateError = null
}) => {
  const { default: Component } = await server.ssrLoadModule(componentPath)
  const { botApi } = await server.ssrLoadModule('virtual:bot-api-mock')
  const { agentApi } = await server.ssrLoadModule('virtual:agent-api-mock')

  const calls = { scopeOptions: 0 }
  const scopeQueue = Array.isArray(scopeOptionsValue) ? [...scopeOptionsValue] : [scopeOptionsValue]
  botApi.listScopeOptions = async () => {
    calls.scopeOptions += 1
    const next = nextFrom(scopeQueue)
    if (next instanceof Error) throw next
    return next
  }
  botApi.listTemplates = async () => {
    if (templateError) throw templateError
    return { templates: [template], tool_tiers: toolTiers }
  }
  botApi.listManageableWorkspaces = async () => ({ workspaces: [] })
  botApi.listInstances = async () => ({ instances: [] })
  botApi.getDraft = async () => ({ draft_id: 'draft-1' })
  agentApi.getAgents = async () => ({ agents: [] })

  const pinia = createPinia()
  setActivePinia(pinia)
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(startPath)
  await router.isReady()

  const state = reactive({ ...props })
  const host = makeNode('root')
  const app = renderer.createApp({ render: () => h(Component, state) })
  app.component('a-modal', modalStub)
  app.use(pinia)
  app.use(router)
  app.mount(host)
  await flush()

  return {
    app,
    botApi,
    calls,
    host,
    state,
    clickButton: (label) => {
      const button = find(
        host,
        (node) => node.type === 'button' && textContent(node).includes(label)
      )
      assert.ok(button, `未找到按钮：${label}`)
      button.props.onClick()
    }
  }
}

const mountDraftTool = (scopeOptionsValue) =>
  mount({
    componentPath: '/src/components/ToolCallingResult/tools/BotDraftTool.vue',
    props: { toolCall: { tool_call_result: { content: JSON.stringify(draft) } } },
    scopeOptionsValue
  })

/** 创建对话框的候选项在 open 变为 true 时才读取。 */
const mountCreateDialog = async (scopeOptionsValue, { templateError = null } = {}) => {
  const mounted = await mount({
    componentPath: '/src/components/bots/BotCreateDialog.vue',
    props: { open: false, initialDraftId: '' },
    scopeOptionsValue,
    templateError
  })
  mounted.state.open = true
  await flush()
  return mounted
}

/** 从创建方式走到配置步骤，并切到团队可见性。 */
const openTeamScopeSection = async ({ clickButton }) => {
  clickButton('配置创建')
  await flush()
  clickButton('周报 Bot')
  await flush()
  clickButton('团队')
  await flush()
}

test('草稿卡：行政人员读不到小组时提示只能申请全员可见', async () => {
  const { app, host, clickButton } = await mountDraftTool(administrativeScopeOptions)
  try {
    clickButton('团队')
    await flush()
    const text = textContent(host)
    assert.match(
      text,
      /你是行政人员（未加入任何科研小组），只能申请覆盖整个工作区，需主 PI 或管理员审批/
    )
    assert.doesNotMatch(text, /小组为空/)
  } finally {
    app.unmount()
  }
})

test('草稿卡：行政人员持有平台权限时提示不声称需要审批', async () => {
  const { app, host, clickButton } = await mountDraftTool(administrativeAdminScopeOptions)
  try {
    clickButton('团队')
    await flush()
    const text = textContent(host)
    assert.match(text, /作为主 PI \/ 管理员可直接启用任意小组或全员可见/)
    assert.doesNotMatch(text, /需主 PI 或管理员审批/)
    assert.doesNotMatch(text, /小组为空/)
  } finally {
    app.unmount()
  }
})

test('草稿卡：读取失败不伪装成小组为空，重试后恢复候选项', async () => {
  const { app, host, calls, clickButton } = await mountDraftTool([
    backendError(503, 'plane_unavailable', 'Plane 服务不可达'),
    researchScopeOptions
  ])
  try {
    clickButton('团队')
    await flush()
    const failed = textContent(host)
    assert.match(failed, /Plane 服务不可达/)
    assert.doesNotMatch(failed, /小组为空/)
    clickButton('重试')
    await flush()
    assert.equal(calls.scopeOptions, 2)
    const recovered = textContent(host)
    assert.doesNotMatch(recovered, /Plane 服务不可达/)
    assert.match(recovered, /基因组学组/)
  } finally {
    app.unmount()
  }
})

test('创建对话框：行政人员读不到小组时提示只能申请全员可见', async () => {
  const { app, host, clickButton } = await mountCreateDialog(administrativeScopeOptions)
  try {
    await openTeamScopeSection({ clickButton })
    const text = textContent(host)
    assert.match(
      text,
      /你是行政人员（未加入任何科研小组），只能申请覆盖整个工作区，需主 PI 或管理员审批/
    )
    assert.doesNotMatch(text, /小组为空/)
  } finally {
    app.unmount()
  }
})

test('创建对话框：行政人员持有平台权限时提示不声称需要审批', async () => {
  const { app, host, clickButton } = await mountCreateDialog(administrativeAdminScopeOptions)
  try {
    await openTeamScopeSection({ clickButton })
    const text = textContent(host)
    assert.match(text, /作为主 PI \/ 管理员可直接启用任意小组或全员可见/)
    assert.doesNotMatch(text, /需主 PI 或管理员审批/)
    assert.doesNotMatch(text, /小组为空/)
  } finally {
    app.unmount()
  }
})

test('创建对话框：读取失败不伪装成小组为空，重试后恢复候选项', async () => {
  const { app, host, calls, clickButton } = await mountCreateDialog([
    backendError(503, 'plane_unavailable', 'Plane 服务不可达'),
    researchScopeOptions
  ])
  try {
    await openTeamScopeSection({ clickButton })
    const failed = textContent(host)
    assert.match(failed, /Plane 服务不可达/)
    assert.doesNotMatch(failed, /小组为空/)
    clickButton('重试')
    await flush()
    assert.equal(calls.scopeOptions, 2)
    const recovered = textContent(host)
    assert.doesNotMatch(recovered, /Plane 服务不可达/)
    assert.match(recovered, /基因组学组/)
  } finally {
    app.unmount()
  }
})

test('创建对话框：工具档位目录失败时阻止进入配置', async () => {
  const { app, host, clickButton } = await mountCreateDialog(researchScopeOptions, {
    templateError: backendError(503, 'plane_unavailable', '模板目录暂时不可用')
  })
  try {
    clickButton('配置创建')
    await flush()
    clickButton('专用智能体')
    await flush()
    clickButton('通用助手')
    await flush()
    const text = textContent(host)
    assert.match(text, /工具档位目录尚未加载/)
    assert.doesNotMatch(text, /完整配置/)
  } finally {
    app.unmount()
  }
})

test('创建对话框：首次带草稿或模板打开时先加载档位再进入配置', async () => {
  for (const initialProps of [{ initialDraftId: 'draft-1' }, { initialTemplate: template }]) {
    const mounted = await mount({
      componentPath: '/src/components/bots/BotCreateDialog.vue',
      props: { open: false, ...initialProps },
      scopeOptionsValue: researchScopeOptions
    })
    mounted.state.open = true
    await flush()
    try {
      const text = textContent(mounted.host)
      assert.match(text, /完整配置/)
      assert.doesNotMatch(text, /工具档位目录尚未加载/)
    } finally {
      mounted.app.unmount()
    }
  }
})
