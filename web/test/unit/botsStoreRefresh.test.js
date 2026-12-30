import assert from 'node:assert/strict'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import test from 'node:test'

import { createPinia, setActivePinia } from 'pinia'
import { createServer } from 'vite'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

const newInstance = { instance_id: 'bot-new', status: 'ACTIVE' }
const staleInstance = { instance_id: 'bot-stale', status: 'ACTIVE' }

const withStore = async (run) => {
  const server = await createServer({
    root,
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'bots-store-refresh-api-mock',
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
      }
    ]
  })
  try {
    setActivePinia(createPinia())
    const { useBotsStore } = await server.ssrLoadModule('/src/stores/bots.js')
    const { botApi } = await server.ssrLoadModule('virtual:bot-api-mock')
    await run({ store: useBotsStore(), botApi })
  } finally {
    await server.close()
  }
}

const instanceIds = (store) => store.instances.map((instance) => instance.instance_id)

test('在途加载期间的强制刷新必须发出新请求并以最新响应为准', async () => {
  await withStore(async ({ store, botApi }) => {
    const resolvers = []
    botApi.listInstances = () => new Promise((resolve) => resolvers.push(resolve))

    const stale = store.loadInstances()
    const fresh = store.loadInstances({ force: true })
    assert.equal(resolvers.length, 2, '强制刷新被丢弃：在途加载期间必须发出第二次请求')
    assert.equal(store.isLoading, true)

    resolvers[1]({ instances: [newInstance], plane_account_linked: true })
    await fresh
    assert.deepEqual(instanceIds(store), ['bot-new'])
    assert.equal(store.isLoading, false)
    assert.equal(store.hasLoaded, true)

    resolvers[0]({ instances: [staleInstance] })
    await stale
    assert.deepEqual(instanceIds(store), ['bot-new'], '旧响应不得覆盖最新结果')
    assert.equal(store.isLoading, false)
    assert.equal(store.error, '')
  })
})

test('被取代的旧请求先返回时不得提前结束加载或写入结果', async () => {
  await withStore(async ({ store, botApi }) => {
    const resolvers = []
    botApi.listInstances = () => new Promise((resolve) => resolvers.push(resolve))

    const stale = store.loadInstances()
    const fresh = store.loadInstances({ force: true })
    resolvers[0]({ instances: [staleInstance] })
    await stale
    assert.equal(store.isLoading, true, '最新请求仍在途时不得提前结束加载')
    assert.deepEqual(instanceIds(store), [])

    resolvers[1]({ instances: [newInstance] })
    await fresh
    assert.deepEqual(instanceIds(store), ['bot-new'])
    assert.equal(store.isLoading, false)
  })
})

test('被取代的旧请求失败仍抛给调用方且不写入错误', async () => {
  await withStore(async ({ store, botApi }) => {
    const settlers = []
    botApi.listInstances = () =>
      new Promise((resolve, reject) => settlers.push({ resolve, reject }))

    const stale = store.loadInstances()
    const fresh = store.loadInstances({ force: true })
    settlers[0].reject(new Error('stale failed'))
    await assert.rejects(stale, /stale failed/)
    assert.equal(store.error, '', '被取代的旧请求失败不得写入 error')

    settlers[1].resolve({ instances: [newInstance] })
    await fresh
    assert.deepEqual(instanceIds(store), ['bot-new'])
    assert.equal(store.error, '')
    assert.equal(store.isLoading, false)
  })
})

test('非强制并发仍只发一次请求，已加载后不重复请求', async () => {
  await withStore(async ({ store, botApi }) => {
    let calls = 0
    botApi.listInstances = async () => {
      calls += 1
      return { instances: [newInstance] }
    }

    await Promise.all([store.loadInstances(), store.loadInstances()])
    assert.equal(calls, 1, '非强制并发必须继续去重')
    await store.loadInstances()
    assert.equal(calls, 1, '已加载后的非强制调用不得再发请求')
    await store.loadInstances({ force: true })
    assert.equal(calls, 2)
  })
})

test('强制刷新失败保留旧列表并暴露错误', async () => {
  await withStore(async ({ store, botApi }) => {
    let calls = 0
    botApi.listInstances = async () => {
      calls += 1
      if (calls === 1) return { instances: [staleInstance] }
      throw new Error('boom')
    }

    await store.loadInstances()
    await assert.rejects(store.loadInstances({ force: true }), /boom/)
    assert.deepEqual(instanceIds(store), ['bot-stale'], '刷新失败必须保留旧列表')
    assert.equal(store.error, '常驻 Bot 加载失败')
    assert.equal(store.isLoading, false)
  })
})
