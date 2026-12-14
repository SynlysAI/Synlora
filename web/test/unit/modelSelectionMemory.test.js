import assert from 'node:assert/strict'
import test from 'node:test'

import {
  DRAFT_MODEL_KEY,
  buildThreadMetadata,
  clearLastModelPreference,
  isModelUnavailableError,
  readLastModelPreference,
  resolveChatModelSpec,
  writeLastModelPreference
} from '../../src/utils/modelSelectionMemory.js'

const createStorage = () => {
  const data = new Map()
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key),
    data
  }
}

test('按用户写入、读取和清除上次使用的模型', () => {
  const storage = createStorage()

  assert.equal(writeLastModelPreference('user-a', 'provider:model-a', storage), true)
  assert.equal(readLastModelPreference('user-a', storage), 'provider:model-a')
  assert.equal(clearLastModelPreference('user-a', storage), true)
  assert.equal(readLastModelPreference('user-a', storage), '')
})

test('不同用户之间互相隔离', () => {
  const storage = createStorage()

  writeLastModelPreference('user-a', 'provider:model-a', storage)
  writeLastModelPreference('user-b', 'provider:model-b', storage)

  assert.equal(readLastModelPreference('user-a', storage), 'provider:model-a')
  assert.equal(readLastModelPreference('user-b', storage), 'provider:model-b')
  assert.equal(readLastModelPreference('user-c', storage), '')
})

test('缺少 uid 或模型 spec 时不写入', () => {
  const storage = createStorage()

  assert.equal(writeLastModelPreference('', 'provider:model', storage), false)
  assert.equal(writeLastModelPreference('user-a', '', storage), false)
  assert.equal(writeLastModelPreference('user-a', '   ', storage), false)
  assert.equal(storage.data.size, 0)
})

test('localStorage 不可用时读写降级为失败而不是抛错', () => {
  const brokenStorage = {
    getItem() {
      throw new Error('storage unavailable')
    },
    setItem() {
      throw new Error('storage unavailable')
    },
    removeItem() {
      throw new Error('storage unavailable')
    }
  }

  assert.equal(readLastModelPreference('user-a', brokenStorage), '')
  assert.equal(writeLastModelPreference('user-a', 'provider:model', brokenStorage), false)
  assert.equal(clearLastModelPreference('user-a', brokenStorage), false)
})

test('识别模型不存在或无权使用的业务错误', () => {
  assert.equal(
    isModelUnavailableError({
      response: { data: { detail: { code: 'chat_model_not_found', message: 'x' } } }
    }),
    true
  )
  assert.equal(
    isModelUnavailableError({
      response: { data: { detail: { code: 'model_not_accessible', message: 'x' } } }
    }),
    true
  )
  assert.equal(
    isModelUnavailableError({
      response: { data: { detail: { code: 'run_interrupted', message: 'x' } } }
    }),
    false
  )
  assert.equal(isModelUnavailableError(null), false)
})

test('新建对话按显式草稿选择、上次使用、智能体默认的顺序解析', () => {
  assert.equal(
    resolveChatModelSpec({
      threadId: null,
      selectedByThread: { [DRAFT_MODEL_KEY]: 'draft:model' },
      threadModelSpec: 'thread:model',
      lastUsedModelSpec: 'last:model',
      agentDefaultModel: 'default:model'
    }),
    'draft:model'
  )
  assert.equal(
    resolveChatModelSpec({
      threadId: null,
      selectedByThread: {},
      threadModelSpec: 'thread:model',
      lastUsedModelSpec: 'last:model',
      agentDefaultModel: 'default:model'
    }),
    'last:model'
  )
  assert.equal(
    resolveChatModelSpec({
      threadId: null,
      selectedByThread: {},
      threadModelSpec: 'thread:model',
      lastUsedModelSpec: '',
      agentDefaultModel: 'default:model'
    }),
    'default:model'
  )
})

test('已有对话按当前选择、Conversation、智能体默认的顺序解析，不读取上次使用模型', () => {
  assert.equal(
    resolveChatModelSpec({
      threadId: 'thread-1',
      selectedByThread: { 'thread-1': 'selected:model' },
      threadModelSpec: 'thread:model',
      lastUsedModelSpec: 'last:model',
      agentDefaultModel: 'default:model'
    }),
    'selected:model'
  )
  assert.equal(
    resolveChatModelSpec({
      threadId: 'thread-1',
      selectedByThread: {},
      threadModelSpec: 'thread:model',
      lastUsedModelSpec: 'last:model',
      agentDefaultModel: 'default:model'
    }),
    'thread:model'
  )
  assert.equal(
    resolveChatModelSpec({
      threadId: 'thread-1',
      selectedByThread: {},
      threadModelSpec: '',
      lastUsedModelSpec: 'last:model',
      agentDefaultModel: 'default:model'
    }),
    'default:model'
  )
})

test('上次使用的模型更新后，新草稿立即使用最新模型', () => {
  const selectedByThread = {}

  assert.equal(
    resolveChatModelSpec({
      threadId: null,
      selectedByThread,
      threadModelSpec: '',
      lastUsedModelSpec: 'old:model',
      agentDefaultModel: 'default:model'
    }),
    'old:model'
  )
  assert.equal(
    resolveChatModelSpec({
      threadId: null,
      selectedByThread,
      threadModelSpec: '',
      lastUsedModelSpec: 'new:model',
      agentDefaultModel: 'default:model'
    }),
    'new:model'
  )
})

test('新建线程 metadata 携带当前展示模型', () => {
  assert.deepEqual(buildThreadMetadata({ toolApprovalMode: 'default', modelSpec: 'last:model' }), {
    tool_approval_mode: 'default',
    model_spec: 'last:model'
  })
  assert.deepEqual(buildThreadMetadata({ toolApprovalMode: 'default', modelSpec: '' }), {
    tool_approval_mode: 'default'
  })
})
