import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const source = readFileSync(
  new URL('../../src/components/AgentChatComponent.vue', import.meta.url),
  'utf8'
)

test('组件通过 resolveChatModelSpec 解析当前展示模型', () => {
  const modelBlock = source.slice(
    source.indexOf('const currentModelSpec = computed'),
    source.indexOf('const handleModelSelect')
  )

  assert.match(modelBlock, /resolveChatModelSpec\(\{/)
  assert.match(modelBlock, /threadId: currentChatId\.value/)
  assert.match(modelBlock, /selectedByThread: selectedModelByThread/)
  assert.match(modelBlock, /threadModelSpec: currentThread\.value\?\.metadata\?\.model_spec/)
  assert.match(modelBlock, /lastUsedModelSpec: lastUsedModelSpec\.value/)
  assert.match(modelBlock, /agentDefaultModel: agentDefaultModel\.value/)
})

test('发送当前展示模型并在请求被接受后同步 Conversation metadata', () => {
  const sendBlock = source.slice(
    source.indexOf('const handleSendMessage'),
    source.indexOf('const handleDirectSteer')
  )

  assert.match(sendBlock, /const modelSpec = currentModelSpec\.value \|\| null/)
  assert.match(sendBlock, /model_spec: modelSpec/)
  assert.match(sendBlock, /status !== 'rejected' && modelSpec/)
  assert.match(sendBlock, /thread\.metadata = \{ \.\.\.\(thread\.metadata \|\| \{\}\), model_spec: modelSpec \}/)
  assert.ok(
    sendBlock.indexOf('const modelSpec = currentModelSpec.value || null') <
      sendBlock.indexOf('threadId = await ensureActiveThread')
  )
})

test('新建线程把当前展示模型写入 metadata', () => {
  const createThreadBlock = source.slice(
    source.indexOf('const createThread = async'),
    source.indexOf('// 获取线程消息')
  )

  assert.match(createThreadBlock, /buildThreadMetadata\(\{/)
  assert.match(createThreadBlock, /modelSpec: currentModelSpec\.value/)
})

test('新建对话从本地偏好恢复上次成功使用的模型', () => {
  const modelBlock = source.slice(
    source.indexOf('const lastUsedModelSpec'),
    source.indexOf('const handleModelSelect')
  )

  assert.match(modelBlock, /readLastModelPreference\(userStore\.uid\)/)
  assert.match(modelBlock, /delete selectedModelByThread\[DRAFT_MODEL_KEY\]/)
  assert.match(modelBlock, /lastUsedModelSpec: lastUsedModelSpec\.value/)
})

test('发送被接受后记录本次模型', () => {
  const sendBlock = source.slice(
    source.indexOf('const handleSendMessage'),
    source.indexOf('const handleDirectSteer')
  )

  assert.match(sendBlock, /writeLastModelPreference\(userStore\.uid, modelSpec\)/)
})

test('模型不可用时清除本地偏好并提示重新选择', () => {
  const sendBlock = source.slice(
    source.indexOf('const handleSendMessage'),
    source.indexOf('const handleDirectSteer')
  )

  assert.match(sendBlock, /isModelUnavailableError\(error\)/)
  assert.match(sendBlock, /clearLastModelPreference\(userStore\.uid\)/)
  assert.match(sendBlock, /上次使用的模型已不可用/)
})

test('路由选择即使已预写当前线程也会加载消息', () => {
  const routeSelectionBlock = source.slice(
    source.indexOf('const selectThreadFromRoute'),
    source.indexOf('const handleQuestionSubmit')
  )

  assert.doesNotMatch(
    routeSelectionBlock,
    /if \(currentThreadId\.value === threadId\) \{\s*return true\s*\}/
  )
  assert.match(routeSelectionBlock, /await selectChat\(threadId\)/)
})
