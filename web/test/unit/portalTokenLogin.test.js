import assert from 'node:assert/strict'
import test from 'node:test'

import { createPinia, setActivePinia } from 'pinia'
import { createServer } from 'vite'

const storageStore = new Map()

globalThis.localStorage = {
  getItem: (key) => (storageStore.has(key) ? storageStore.get(key) : null),
  setItem: (key, value) => storageStore.set(key, value),
  removeItem: (key) => storageStore.delete(key)
}

/** 安装可变的 window/location/history 替身，返回 replaceState 调用记录。 */
function installWindow(initialHash) {
  const replaceCalls = []
  globalThis.window = {
    location: { hash: initialHash, pathname: '/', search: '' },
    history: { replaceState: (...args) => replaceCalls.push(args) }
  }
  return replaceCalls
}

async function setup() {
  const server = await createServer({ server: { middlewareMode: true }, appType: 'custom' })
  setActivePinia(createPinia())
  const authApiModule = await server.ssrLoadModule('/src/apis/auth_api.js')
  const { useUserStore } = await server.ssrLoadModule('/src/stores/user.js')
  return { server, authApi: authApiModule.authApi, useUserStore }
}

test('门户 hash 令牌一次性消费并建立会话', async () => {
  const { server, authApi, useUserStore } = await setup()
  try {
    const replaceCalls = installWindow('#token=' + encodeURIComponent('jwt-门户令牌'))
    let fetchedToken = ''
    authApi.fetchMeWithToken = async (token) => {
      fetchedToken = token
      return { user_id: 7, username: 'plane_alice', uid: 'plane:u1', role: 'user' }
    }

    const store = useUserStore()
    const ok = await store.consumePortalToken()

    assert.equal(ok, true)
    assert.equal(fetchedToken, 'jwt-门户令牌')
    assert.equal(store.token, 'jwt-门户令牌')
    assert.equal(store.username, 'plane_alice')
    assert.equal(store.userId, 7)
    assert.equal(localStorage.getItem('user_token'), 'jwt-门户令牌')
    // 令牌只消费一次：hash 已从地址中移除
    assert.equal(replaceCalls.length, 1)
    assert.deepEqual(replaceCalls[0], [null, '', '/'])
  } finally {
    await server.close()
  }
})

test('门户令牌校验失败不覆盖既有会话', async () => {
  const { server, authApi, useUserStore } = await setup()
  try {
    storageStore.set('user_token', 'existing-jwt')
    const replaceCalls = installWindow('#token=expired-token')
    let fetchCalls = 0
    authApi.fetchMeWithToken = async () => {
      fetchCalls += 1
      throw new Error('401 unauthorized')
    }

    const store = useUserStore()
    const ok = await store.consumePortalToken()

    assert.equal(ok, false)
    assert.equal(fetchCalls, 1)
    // hash 已清除，但既有会话不被失效
    assert.equal(replaceCalls.length, 1)
    assert.equal(store.token, 'existing-jwt')
    assert.equal(localStorage.getItem('user_token'), 'existing-jwt')
  } finally {
    await server.close()
  }
})

test('地址无令牌时不发起请求', async () => {
  const { server, authApi, useUserStore } = await setup()
  try {
    installWindow('')
    let fetchCalls = 0
    authApi.fetchMeWithToken = async () => {
      fetchCalls += 1
      throw new Error('不应调用')
    }

    const store = useUserStore()
    const ok = await store.consumePortalToken()

    assert.equal(ok, false)
    assert.equal(fetchCalls, 0)
  } finally {
    await server.close()
  }
})
