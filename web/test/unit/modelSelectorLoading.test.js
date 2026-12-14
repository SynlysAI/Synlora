import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { createServer } from 'vite'
import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'

/** 提供可控的慢请求，验证真实组件的可观察状态。 */
function deferred() {
  let resolve
  let reject
  const promise = new Promise((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

const models = { fixture: { models: [{ spec: 'fixture:chat', display_name: '测试模型' }] } }

test('模型弹层的加载、关闭和失败重试', async (t) => {
  const previousStorage = globalThis.localStorage
  globalThis.localStorage = { getItem: () => null, setItem() {} }
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'model-selector-requests',
        enforce: 'pre',
        load(id) {
          if (id.endsWith('/src/apis/system_api.js'))
            return 'export const modelProviderApi = globalThis.__modelSelectorApi'
          if (id.endsWith('/src/stores/user.js'))
            return 'export const useUserStore = () => ({ isAdmin: false })'
          if (id.endsWith('/src/utils/modelMetadata.js'))
            return `
          export const loadModelMetadataCatalog = () => globalThis.__modelSelectorCatalog.promise
          export const resolveModelDisplayMetadata = () => ({ matched: false })`
        }
      }
    ]
  })
  try {
    let request
    let requestedType
    let requestedOptions
    globalThis.__modelSelectorApi = {
      getV2Models: (type, options) => {
        requestedType = type
        requestedOptions = options
        return request.promise
      },
      refreshModelCache: async () => ({ success: true })
    }
    const { default: ModelSelector } = await server.ssrLoadModule(
      '/src/components/ModelSelectorComponent.vue'
    )
    const setup = async (overrides = {}) => {
      let component
      await renderToString(
        createSSRApp({
          setup() {
            component = ModelSelector.setup(
              { disabled: false, size: 'nano', model_spec: '', modelType: 'chat', ...overrides },
              { expose() {}, emit() {} }
            )
            return () => h('div')
          }
        })
      )
      return component
    }

    await t.test(
      '未完成请求时立即展开，关闭后完成请求也不重新打开',
      { timeout: 2000 },
      async () => {
        request = deferred()
        globalThis.__modelSelectorCatalog = deferred()
        const component = await setup()
        component.handleOpenChange(true)
        assert.equal(component.dropdownOpen.value, true)
        assert.equal(component.loadingV2Models.value, true)
        component.handleOpenChange(false)
        request.resolve({ success: true, data: models })
        await component.fetchV2Models()
        assert.equal(component.dropdownOpen.value, false)
        assert.equal(component.loadingV2Models.value, false)
        assert.deepEqual(component.v2Models.value, models)
      }
    )

    await t.test('includePrivate 会传递到模型目录请求', async () => {
      request = deferred()
      const component = await setup({ includePrivate: true })
      component.handleOpenChange(true)
      request.resolve({ success: true, data: models })
      await component.fetchV2Models()
      assert.deepEqual(requestedOptions, { includePrivate: true })
    })

    await t.test('目录先显示，不等待可选元数据', { timeout: 2000 }, async () => {
      request = deferred()
      globalThis.__modelSelectorCatalog = deferred()
      const component = await setup()
      component.handleOpenChange(true)
      request.resolve({ success: true, data: models })
      await component.fetchV2Models()
      assert.equal(component.loadingV2Models.value, false)
      assert.equal(component.hasFilteredModels.value, true)
      assert.equal(component.dropdownOpen.value, true)
    })

    await t.test('请求失败保留展开并提供错误，重试成功清除错误', { timeout: 2000 }, async () => {
      request = deferred()
      globalThis.__modelSelectorCatalog = deferred()
      const component = await setup()
      component.handleOpenChange(true)
      request.reject(new Error('fixture unavailable'))
      await component.fetchV2Models()
      assert.equal(component.dropdownOpen.value, true)
      assert.equal(component.loadingV2Models.value, false)
      assert.ok(component.modelsError.value)
      request = deferred()
      const retry = component.fetchV2Models()
      request.resolve({ success: true, data: models })
      await retry
      assert.equal(component.modelsError.value, '')
      assert.deepEqual(component.v2Models.value, models)
    })
    await t.test('Embedding 和 Re-ranker 只展示各自目录，禁用时不打开', async () => {
      for (const modelType of ['embedding', 'rerank']) {
        request = deferred()
        const component = await setup({ modelType })
        component.handleOpenChange(true)
        request.resolve({ success: true, data: models })
        await component.fetchV2Models()
        assert.equal(requestedType, modelType)
        assert.deepEqual(component.v2Models.value, models)
        const disabled = await setup({ modelType, disabled: true })
        disabled.handleOpenChange(true)
        assert.equal(disabled.dropdownOpen.value, false)
        assert.equal(disabled.loadingV2Models.value, false)
      }
    })
    await t.test('表单包装器保留 update:value 与 change 的选择结果', async () => {
      for (const name of ['EmbeddingModelSelector', 'RerankModelSelector']) {
        const { default: Wrapper } = await server.ssrLoadModule(`/src/components/${name}.vue`)
        const events = []
        let component
        await renderToString(
          createSSRApp({
            setup() {
              component = Wrapper.setup({}, { expose() {}, emit: (...event) => events.push(event) })
              return () => h('div')
            }
          })
        )
        component.handleSelect('fixture:selected')
        assert.deepEqual(events, [
          ['update:value', 'fixture:selected'],
          ['change', 'fixture:selected']
        ])
      }
    })

    await t.test('模型列表扁平化：仅重复或私有模型显示供应商副标题', async () => {
      const component = await setup()
      component.v2Models.value = {
        'HW-LOCAL': {
          models: [
            { spec: 'HW-LOCAL:glm-5.3', id: 'glm-5.3', display_name: 'glm-5.3' },
            { spec: 'HW-LOCAL:qwen3.8', id: 'qwen3.8', display_name: 'qwen3.8' }
          ]
        },
        GLM: {
          is_private: true,
          models: [
            {
              spec: 'GLM:glm-5.3',
              id: 'glm-5.3',
              display_name: 'glm-5.3',
              is_private: true
            },
            {
              spec: 'GLM:glm-5.4',
              id: 'glm-5.4',
              display_name: 'glm-5.4',
              is_private: true
            }
          ]
        }
      }

      const flat = component.flatModels.value
      assert.deepEqual(
        flat.map((model) => model.spec),
        ['HW-LOCAL:glm-5.3', 'HW-LOCAL:qwen3.8', 'GLM:glm-5.3', 'GLM:glm-5.4']
      )
      const bySpec = Object.fromEntries(flat.map((model) => [model.spec, model]))
      assert.equal(bySpec['HW-LOCAL:glm-5.3'].showProvider, true)
      assert.equal(bySpec['HW-LOCAL:qwen3.8'].showProvider, false)
      assert.equal(bySpec['GLM:glm-5.3'].showProvider, true)
      assert.equal(bySpec['GLM:glm-5.4'].showProvider, true)
      assert.equal(bySpec['HW-LOCAL:glm-5.3'].providerName, 'HW-LOCAL')
      assert.equal(bySpec['GLM:glm-5.4'].providerName, 'GLM')

      component.modelSearchKeyword.value = 'qwen'
      assert.deepEqual(
        component.flatModels.value.map((model) => model.spec),
        ['HW-LOCAL:qwen3.8']
      )
    })

    await t.test('模板不再渲染供应商组标题', () => {
      const source = readFileSync(
        new URL('../../src/components/ModelSelectorComponent.vue', import.meta.url),
        'utf8'
      )
      assert.doesNotMatch(source, /model-provider-title/)
      assert.match(source, /v-for="model in flatModels"/)
    })
  } finally {
    await server.close()
    globalThis.localStorage = previousStorage
    delete globalThis.__modelSelectorApi
    delete globalThis.__modelSelectorCatalog
  }
})
