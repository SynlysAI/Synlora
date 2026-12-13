import assert from 'node:assert/strict'
import test from 'node:test'
import { createServer } from 'vite'

test('批量引用选择支持勾选、收集与清空', async () => {
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  try {
    const { usePlaneTreeBatch } = await server.ssrLoadModule('/src/composables/usePlaneTreeBatch.js')
    const batch = usePlaneTreeBatch()
    const asset = { node_id: 'asset:a', label: 'XRD.csv' }
    const chain = { node_id: 'chain:c', label: '课题 A' }

    assert.equal(batch.count.value, 0)
    batch.toggle(asset)
    assert.equal(batch.isChecked('asset:a'), true)
    assert.equal(batch.count.value, 1)
    batch.toggle(chain)
    assert.deepEqual(batch.collect(), [asset, chain])

    batch.toggle(asset)
    assert.equal(batch.isChecked('asset:a'), false)
    assert.deepEqual(batch.collect(), [chain])

    batch.enter()
    assert.equal(batch.batchMode.value, true)
    batch.exit()
    assert.equal(batch.batchMode.value, false)
    assert.equal(batch.count.value, 0)
    assert.deepEqual(batch.collect(), [])
  } finally {
    await server.close()
  }
})
