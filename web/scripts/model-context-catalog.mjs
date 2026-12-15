/**
 * 从 models.dev 快照构建后端使用的模型上下文目录。
 *
 * 目录只保留运行时需要的上下文窗口：供应商精确匹配优先，其次按模型 ID
 * 取所有供应商中的最小正上下文。生成的 JSON 由后端随包发布，不在运行时联网。
 */

const sortObject = (value) =>
  Object.fromEntries(
    Object.entries(value).sort(([left], [right]) => (left < right ? -1 : left > right ? 1 : 0))
  )

export const buildModelContextCatalog = (providers, version) => {
  const byProvider = {}
  const byModel = {}

  for (const [rawProviderId, provider] of Object.entries(providers || {})) {
    const providerId = rawProviderId.toLowerCase()
    const models = {}
    for (const [rawModelId, model] of Object.entries(provider.models || {})) {
      const context = model?.limit?.context
      if (!Number.isInteger(context) || context <= 0) continue
      const modelId = rawModelId.toLowerCase()
      models[modelId] = Math.min(models[modelId] ?? Number.POSITIVE_INFINITY, context)
      byModel[modelId] = Math.min(byModel[modelId] ?? Number.POSITIVE_INFINITY, context)
    }
    if (Object.keys(models).length) byProvider[providerId] = sortObject(models)
  }

  return {
    _meta: {
      source: '@opencode-ai/models',
      version
    },
    providers: sortObject(byProvider),
    models: sortObject(byModel)
  }
}
