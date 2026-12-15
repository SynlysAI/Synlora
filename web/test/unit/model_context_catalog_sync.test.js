import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { providers } from '@opencode-ai/models/snapshot'
import { buildModelContextCatalog } from '../../scripts/model-context-catalog.mjs'

const packageVersion = JSON.parse(
  readFileSync(new URL('../../node_modules/@opencode-ai/models/package.json', import.meta.url), 'utf8')
).version

const committed = JSON.parse(
  readFileSync(
    new URL(
      '../../../backend/package/yuxi/models/providers/model_context_catalog.json',
      import.meta.url
    ),
    'utf8'
  )
)

test('后端模型上下文目录与前端快照保持同步', () => {
  assert.deepEqual(committed, buildModelContextCatalog(providers, packageVersion))
  assert.equal(committed.models['glm-5.4'], 1_000_000)
  assert.equal(committed._meta.version, packageVersion)
})
