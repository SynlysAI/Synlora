import assert from 'node:assert/strict'
import test from 'node:test'

import {
  clearLastModelPreference,
  isModelUnavailableError,
  readLastModelPreference,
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
