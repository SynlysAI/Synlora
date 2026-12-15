import test from 'node:test'
import assert from 'node:assert/strict'
import { providers } from '@opencode-ai/models/snapshot'
import { createServer } from 'vite'
import { resolveModelDisplayMetadata } from '../../src/utils/modelMetadata.js'

test('构建投影保留完整模型覆盖与显示结果，并缩减序列化体积', async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
  try {
    const { loadModelMetadataCatalog } = await server.ssrLoadModule('/src/utils/modelMetadata.js')
    const { providers: compact } = await loadModelMetadataCatalog()
    assert.deepEqual(Object.keys(compact), Object.keys(providers))
    for (const [providerId, provider] of Object.entries(providers)) {
      assert.deepEqual(Object.keys(compact[providerId].models), Object.keys(provider.models))
      for (const id of Object.keys(provider.models)) {
        assert.deepEqual(
          resolveModelDisplayMetadata(compact, providerId, { id }),
          resolveModelDisplayMetadata(providers, providerId, { id }),
          `${providerId}/${id}`
        )
      }
    }
    assert.ok(JSON.stringify(compact).length < JSON.stringify(providers).length * 0.4)
    const remote = {
      id: 'missing',
      input_modalities: ['image'],
      context_length: 1234,
      pricing: { prompt: '0.000001', completion: '0.000002' }
    }
    assert.deepEqual(resolveModelDisplayMetadata(compact, 'missing', remote), {
      matched: false,
      inputModalities: ['image'],
      context: 1234,
      contextLabel: '1K',
      contextSource: 'configured',
      contextSourceLabel: '模型配置',
      isOneMillionContext: false,
      vision: true,
      price: { input: 1, output: 2 }
    })

    const globalMatch = resolveModelDisplayMetadata(compact, 'custom-provider', { id: 'glm-5.4' })
    assert.equal(globalMatch.context, 1_000_000)
    assert.equal(globalMatch.contextSource, 'catalog')
    assert.equal(globalMatch.contextSourceLabel, '模型目录')
    assert.equal(globalMatch.matched, true)

    const unknown = resolveModelDisplayMetadata(compact, 'custom-provider', { id: 'unknown-model' })
    assert.equal(unknown.context, null)
    assert.equal(unknown.contextSource, null)
    assert.equal(unknown.contextLabel, '')

    const defaultContext = resolveModelDisplayMetadata(compact, 'custom-provider', {
      id: 'unknown-model',
      context_length: 100_000,
      context_length_source: 'default'
    })
    assert.equal(defaultContext.context, 100_000)
    assert.equal(defaultContext.contextSource, 'default')
    assert.equal(defaultContext.contextLabel, '100K')
    assert.equal(defaultContext.contextSourceLabel, '默认')

    const configured = resolveModelDisplayMetadata(compact, 'custom-provider', {
      id: 'glm-5.4',
      context_length: 1_048_576,
      context_length_source: 'configured'
    })
    assert.equal(configured.context, 1_048_576)
    assert.equal(configured.contextSource, 'configured')
  } finally {
    await server.close()
  }
})
