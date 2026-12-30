import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { after, before, test } from 'node:test'

import { createRenderer, h, nextTick } from 'vue'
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
  node.addEventListener = () => {}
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

const flush = async (times = 6) => {
  for (let index = 0; index < times; index += 1) {
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
  }
}

const oldInstance = { instance_id: 'bot-old', status: 'ACTIVE', display: { name: '旧 Bot' } }
const newInstance = { instance_id: 'bot-new', status: 'ACTIVE', display: { name: '个人周报' } }

const botListing = {
  id: 'listing-1',
  asset_type: 'bot',
  title: '个人周报',
  description: '每周汇总个人进展',
  official: true,
  status: 'active',
  version: '1.0.0',
  updated_at: '2026-12-30T00:00:00Z',
  example_prompt: '生成这周的周报',
  capabilities: ['汇总进展'],
  audience: { label: '工作区成员' },
  source_slug: 'weekly-report',
  automation_state: 'approved',
  can_manage: false
}

const agentListing = {
  ...botListing,
  id: 'listing-2',
  asset_type: 'agent',
  title: '文献助手',
  official: false,
  author: { name: '李同学' },
  source_slug: 'literature-helper'
}

const draft = {
  draft_id: 'draft-1',
  name: '个人周报',
  purpose: '每周汇总个人进展',
  declaration: { capabilities: { requires_tools: ['research.read'] }, surfaces: [] }
}

const Blank = { render: () => h('div') }

const routes = [
  { path: '/', name: 'Home', component: Blank },
  { path: '/market', name: 'Market', component: Blank },
  { path: '/market/:listing_id', name: 'MarketDetail', component: Blank },
  { path: '/agent-manage', name: 'AgentManage', component: Blank },
  { path: '/bots/:instance_id', name: 'BotDetail', component: Blank }
]

let server

before(async () => {
  server = await createServer({
    root,
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'market-bot-use-refresh-mocks',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'ant-design-vue') return '\0antd-stub'
          if (id === 'virtual:bot-api-mock' || id === '@/apis/bot_api') return '\0bot-api-mock'
          if (id === 'virtual:market-api-mock' || id === '@/apis/market_api') {
            return '\0market-api-mock'
          }
          if (/\/src\/apis\/bot_api(\.js)?$/.test(id)) return '\0bot-api-mock'
          if (/\/src\/apis\/market_api(\.js)?$/.test(id)) return '\0market-api-mock'
          return null
        },
        load(id) {
          if (id === '\0antd-stub') {
            return `export const Modal = { confirm() {} }
export const message = { success() {}, error() {} }`
          }
          if (id === '\0bot-api-mock') return 'export const botApi = {}'
          if (id === '\0market-api-mock') return 'export const marketApi = {}'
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
          }
          else if (clean.startsWith('.') && importer) {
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

/**
 * 挂载真实入口组件，并记录「列表读取 / 市场使用 / 路由跳转」的先后顺序。
 */
const mountEntry = async ({ componentPath, props, startPath, listResponses }) => {
  const { default: Component } = await server.ssrLoadModule(componentPath)
  const { botApi } = await server.ssrLoadModule('virtual:bot-api-mock')
  const { marketApi } = await server.ssrLoadModule('virtual:market-api-mock')
  const { useBotsStore } = await server.ssrLoadModule('/src/stores/bots.js')

  const events = []
  let listCalls = 0
  botApi.listInstances = async () => {
    listCalls += 1
    events.push(`list:${listCalls}`)
    const response = listResponses[Math.min(listCalls - 1, listResponses.length - 1)]
    if (response instanceof Error) throw response
    return response
  }
  marketApi.getListing = async () => ({ listing: props.listing })
  marketApi.useListing = async () => {
    events.push('use')
    return props.useResponse
  }
  botApi.getDraft = async () => props.draftResponse

  const pinia = createPinia()
  setActivePinia(pinia)
  const store = useBotsStore()
  await store.loadInstances()

  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(startPath)
  await router.isReady()
  const push = router.push.bind(router)
  router.push = async (to) => {
    events.push('push')
    return push(to)
  }

  const host = makeNode('root')
  const app = renderer.createApp({ render: () => h(Component, props.componentProps || {}) })
  app.use(pinia)
  app.use(router)
  app.mount(host)
  await flush()

  return {
    app,
    botApi,
    events,
    host,
    marketApi,
    router,
    store,
    listCallCount: () => listCalls,
    clickButton: (label) => {
      const button = find(host, (node) => node.type === 'button' && textContent(node).includes(label))
      assert.ok(button, `未找到按钮：${label}`)
      button.props.onClick()
    }
  }
}

test('市场启用常驻 Bot 后先刷新侧栏列表再进入实例详情', async () => {
  const entry = await mountEntry({
    componentPath: '/src/views/MarketDetailView.vue',
    startPath: '/market/listing-1',
    props: {
      listing: botListing,
      useResponse: { asset_type: 'bot', instance_id: 'bot-new', path: '/bots/bot-new' },
      componentProps: {}
    },
    listResponses: [{ instances: [oldInstance] }, { instances: [oldInstance, newInstance] }]
  })
  try {
    entry.clickButton('启用 Bot')
    await flush()

    assert.equal(entry.listCallCount(), 2, '启用 Bot 后必须强制刷新侧栏列表')
    assert.deepEqual(
      entry.store.instances.map((instance) => instance.instance_id),
      ['bot-old', 'bot-new']
    )
    assert.equal(entry.router.currentRoute.value.path, '/bots/bot-new')
    assert.deepEqual(entry.events, ['list:1', 'use', 'list:2', 'push'], '刷新必须先于跳转')
  } finally {
    entry.app.unmount()
  }
})

test('市场复制智能体不刷新常驻 Bot 列表', async () => {
  const entry = await mountEntry({
    componentPath: '/src/views/MarketDetailView.vue',
    startPath: '/market/listing-2',
    props: {
      listing: agentListing,
      useResponse: { asset_type: 'agent', agent_slug: 'literature-copy', path: '/agent-manage' },
      componentProps: {}
    },
    listResponses: [{ instances: [oldInstance] }]
  })
  try {
    entry.clickButton('复制并编辑')
    await flush()

    assert.equal(entry.listCallCount(), 1, '智能体副本不属于常驻 Bot 列表')
    assert.equal(entry.router.currentRoute.value.path, '/agent-manage')
    assert.deepEqual(entry.events, ['list:1', 'use', 'push'])
  } finally {
    entry.app.unmount()
  }
})

test('侧栏刷新失败仍进入实例详情并保留旧列表', async () => {
  const entry = await mountEntry({
    componentPath: '/src/views/MarketDetailView.vue',
    startPath: '/market/listing-1',
    props: {
      listing: botListing,
      useResponse: { asset_type: 'bot', instance_id: 'bot-new', path: '/bots/bot-new' },
      componentProps: {}
    },
    listResponses: [{ instances: [oldInstance] }, new Error('list failed')]
  })
  try {
    entry.clickButton('启用 Bot')
    await flush()

    assert.equal(entry.router.currentRoute.value.path, '/bots/bot-new')
    assert.deepEqual(
      entry.store.instances.map((instance) => instance.instance_id),
      ['bot-old'],
      '刷新失败必须保留旧列表'
    )
    assert.equal(entry.store.error, '常驻 Bot 加载失败')
    assert.equal(entry.store.isLoading, false)
  } finally {
    entry.app.unmount()
  }
})

test('草稿工具命中已应用实例时先刷新侧栏列表再跳转', async () => {
  const entry = await mountEntry({
    componentPath: '/src/components/ToolCallingResult/tools/BotDraftTool.vue',
    startPath: '/',
    props: {
      listing: botListing,
      draftResponse: { draft_id: 'draft-1', applied_instance_id: 'bot-new' },
      componentProps: { toolCall: { tool_call_result: { content: JSON.stringify(draft) } } }
    },
    listResponses: [{ instances: [oldInstance] }, { instances: [oldInstance, newInstance] }]
  })
  try {
    entry.clickButton('检查全部配置')
    await flush()

    assert.equal(entry.listCallCount(), 2, '已应用草稿跳转前必须强制刷新侧栏列表')
    assert.deepEqual(
      entry.store.instances.map((instance) => instance.instance_id),
      ['bot-old', 'bot-new']
    )
    assert.equal(entry.router.currentRoute.value.path, '/bots/bot-new')
    assert.deepEqual(entry.events, ['list:1', 'list:2', 'push'], '刷新必须先于跳转')
  } finally {
    entry.app.unmount()
  }
})

test('新建弹窗命中已应用草稿时先刷新侧栏列表再跳转', async () => {
  const entry = await mountEntry({
    componentPath: '/src/components/bots/BotCreateDialog.vue',
    startPath: '/agent-manage?tab=bots&create=1&draft_id=draft-1',
    props: {
      listing: botListing,
      draftResponse: { draft_id: 'draft-1', applied_instance_id: 'bot-new' },
      componentProps: { open: true, initialDraftId: 'draft-1' }
    },
    listResponses: [{ instances: [oldInstance] }, { instances: [oldInstance, newInstance] }]
  })
  try {
    assert.equal(entry.listCallCount(), 2, '已应用草稿跳转前必须强制刷新侧栏列表')
    assert.deepEqual(
      entry.store.instances.map((instance) => instance.instance_id),
      ['bot-old', 'bot-new']
    )
    assert.equal(entry.router.currentRoute.value.path, '/bots/bot-new')
    assert.deepEqual(entry.events, ['list:1', 'list:2', 'push'], '刷新必须先于跳转')
  } finally {
    entry.app.unmount()
  }
})
