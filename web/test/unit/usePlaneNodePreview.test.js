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
