import assert from 'node:assert/strict'
import test from 'node:test'
import { createServer } from 'vite'
import { effectScope, ref } from 'vue'

globalThis.localStorage = {
  getItem: () => null,
  setItem: () => {},
  removeItem: () => {},
  clear: () => {}
}

test('Plane 节点预览加载成功、错误与不支持状态', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  try {
    const { usePlaneNodePreview } = await server.ssrLoadModule('/src/composables/usePlaneNodePreview.js')
    const node = ref({ node_id: 'asset:a', label: 'run.csv', data: { version: 2 } })
    const calls = []
    const fetchPreview = async ({ nodeId, version }) => {
      calls.push({ nodeId, version })
      return { nodeId, version }
    }
    const normalize = async (response, base) => ({
      ...response,
      ...base,
      supported: true,
      previewType: 'text',
      content: 'a,b\n',
      previewUrl: ''
    })

    const readyScope = effectScope()
    const ready = readyScope.run(() => usePlaneNodePreview({ node, fetchPreview, normalize }))
    await ready.load()
    assert.deepEqual(calls[0], { nodeId: 'asset:a', version: 2 })
    assert.equal(ready.status.value, 'ready')
    assert.equal(ready.preview.value.content, 'a,b\n')
    readyScope.stop()

    const errorScope = effectScope()
    const failed = errorScope.run(() =>
      usePlaneNodePreview({
        node,
        fetchPreview: async () => {
          throw new Error('boom')
        },
        normalize
      })
    )
    await failed.load()
    assert.equal(failed.status.value, 'error')
    assert.equal(failed.errorMessage.value, 'boom')
    errorScope.stop()

    const unsupportedScope = effectScope()
    const unsupported = unsupportedScope.run(() =>
      usePlaneNodePreview({
        node,
        fetchPreview,
        normalize: async (_response, base) => ({
          ...base,
          supported: false,
          previewType: 'unsupported',
          message: 'no preview',
          content: ''
        })
      })
    )
    await unsupported.load()
    assert.equal(unsupported.status.value, 'unsupported')
    assert.equal(unsupported.preview.value.message, 'no preview')
    unsupportedScope.stop()
  } finally {
    await server.close()
  }
})

test('Plane 节点预览 404 时刷新树并重试一次', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  try {
    const { usePlaneNodePreview } = await server.ssrLoadModule('/src/composables/usePlaneNodePreview.js')
    const node = ref({ node_id: 'asset:a', label: 'run.csv', data: { version: 2 } })
    const normalize = async (response, base) => ({
      ...response,
      ...base,
      supported: true,
      previewType: 'text',
      content: 'ok',
      previewUrl: ''
    })
    const notFound = (code = 'plane_data_node_not_found') => {
      const error = new Error('数据节点不存在或不在可见范围，请刷新后重试。')
      error.status = 404
      error.response = { status: 404, data: { detail: { code, message: error.message } } }
      return error
    }
    const settle = () => new Promise((resolve) => setTimeout(resolve, 20))

    // 首次 404：刷新一次树，第二次请求成功。
    let calls = 0
    let refreshes = 0
    const scope = effectScope()
    const retried = scope.run(() =>
      usePlaneNodePreview({
        node,
        normalize,
        onNotFound: async () => {
          refreshes += 1
        },
        fetchPreview: async () => {
          calls += 1
          if (calls === 1) throw notFound()
          return { nodeId: 'asset:a', version: 2 }
        }
      })
    )
    await settle()
    assert.equal(refreshes, 1)
    assert.equal(calls, 2)
    assert.equal(retried.status.value, 'ready')
    scope.stop()

    // 刷新树会把节点替换成同 id/version 的新对象：不能因此重置重试标记并再次刷新。
    let replacedCalls = 0
    let replacedRefreshes = 0
    const replacedNode = ref({ node_id: 'asset:a', label: 'run.csv', data: { version: 2 } })
    const replacedScope = effectScope()
    const replaced = replacedScope.run(() =>
      usePlaneNodePreview({
        node: replacedNode,
        normalize,
        onNotFound: async () => {
          replacedRefreshes += 1
          replacedNode.value = { ...replacedNode.value }
        },
        fetchPreview: async () => {
          replacedCalls += 1
          if (replacedCalls === 1) throw notFound()
          return { nodeId: 'asset:a', version: 2 }
        }
      })
    )
    await settle()
    assert.equal(replacedRefreshes, 1)
    assert.equal(replacedCalls, 2)
    assert.equal(replaced.status.value, 'ready')
    replacedScope.stop()

    // 连续 404：只重试一次，并给出可理解的文案。
    let failedCalls = 0
    let failedRefreshes = 0
    const failedScope = effectScope()
    const failed = failedScope.run(() =>
      usePlaneNodePreview({
        node,
        normalize,
        onNotFound: async () => {
          failedRefreshes += 1
        },
        fetchPreview: async () => {
          failedCalls += 1
          throw notFound()
        }
      })
    )
    await settle()
    assert.equal(failedRefreshes, 1)
    assert.equal(failedCalls, 2)
    assert.equal(failed.status.value, 'error')
    assert.match(failed.errorMessage.value, /已删除或你已无权访问/)
    failedScope.stop()

    // 快照返回新版本也只允许刷新一次。
    const changingNode = ref({ ...node.value, data: { version: 2 } })
    const requestedVersions = []
    const changingScope = effectScope()
    const changed = changingScope.run(() =>
      usePlaneNodePreview({
        node: changingNode,
        normalize,
        onNotFound: async () => {
          changingNode.value = { ...changingNode.value, data: { version: 3 } }
        },
        fetchPreview: async ({ version }) => {
          requestedVersions.push(version)
          throw notFound()
        }
      })
    )
    await settle()
    assert.deepEqual(requestedVersions, [2, 3])
    assert.equal(changed.status.value, 'error')
    changingScope.stop()

    // 其他 404（如未绑定 Plane）不是快照过期，不触发刷新。
    let otherCalls = 0
    let otherRefreshes = 0
    const otherScope = effectScope()
    const other = otherScope.run(() =>
      usePlaneNodePreview({
        node,
        normalize,
        onNotFound: async () => {
          otherRefreshes += 1
        },
        fetchPreview: async () => {
          otherCalls += 1
          throw notFound('plane_binding_missing')
        }
      })
    )
    await settle()
    assert.equal(otherRefreshes, 0)
    assert.equal(otherCalls, 1)
    assert.equal(other.status.value, 'error')
    otherScope.stop()

    // 没有 code 的 404（代理/未知路由）不是快照过期，不刷新、不重试。
    let bareCalls = 0
    let bareRefreshes = 0
    const bareScope = effectScope()
    const bare = bareScope.run(() =>
      usePlaneNodePreview({
        node,
        normalize,
        onNotFound: async () => {
          bareRefreshes += 1
        },
        fetchPreview: async () => {
          bareCalls += 1
          const error = new Error('Not Found')
          error.status = 404
          throw error
        }
      })
    )
    await settle()
    assert.equal(bareRefreshes, 0)
    assert.equal(bareCalls, 1)
    assert.equal(bare.status.value, 'error')
    bareScope.stop()
  } finally {
    await server.close()
  }
})
