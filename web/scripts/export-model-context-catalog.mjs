import { readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { providers } from '@opencode-ai/models/snapshot'
import { buildModelContextCatalog } from './model-context-catalog.mjs'

const packageVersion = JSON.parse(
  readFileSync(
    fileURLToPath(new URL('../node_modules/@opencode-ai/models/package.json', import.meta.url)),
    'utf8'
  )
).version

const catalog = buildModelContextCatalog(providers, packageVersion)
const outputPath = fileURLToPath(
  new URL('../../backend/package/yuxi/models/providers/model_context_catalog.json', import.meta.url)
)

writeFileSync(outputPath, `${JSON.stringify(catalog, null, 2)}\n`)
console.log(
  `wrote ${Object.keys(catalog.models).length} model contexts to ${outputPath} ` +
    `(@opencode-ai/models ${packageVersion})`
)
