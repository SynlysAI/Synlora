import assert from 'node:assert/strict'
import { test } from 'node:test'

import { canRerunBotRun } from '../../src/utils/botRuns.js'

test('运行页只对可重跑的终态显示重跑', () => {
  assert.equal(canRerunBotRun(null), false)
  assert.equal(canRerunBotRun({ status: 'pending' }), false)
  assert.equal(canRerunBotRun({ status: 'running' }), false)
  assert.equal(canRerunBotRun({ status: 'interrupted' }), false)
  assert.equal(canRerunBotRun({ status: 'failed' }), true)
  assert.equal(canRerunBotRun({ status: 'cancelled' }), true)
  assert.equal(canRerunBotRun({ status: 'completed', kind: 'dispatch' }), true)
  assert.equal(canRerunBotRun({ status: 'completed', kind: 'look_around' }), false)
  assert.equal(canRerunBotRun({ status: 'failed', kind: 'look_around' }), true)
})
