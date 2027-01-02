import assert from 'node:assert/strict'
import test from 'node:test'

import { buildClosePayload, buildDispatchPayload } from '../../src/utils/botPayloads.js'

test('派发载荷在填写完成标准时带上 done_means', () => {
  const payload = buildDispatchPayload('检查课题', null, '给出三条可核对结论')
  assert.equal(payload.intent, '检查课题')
  assert.equal(payload.done_means, '给出三条可核对结论')
  assert.equal(payload.params, undefined)
  assert.match(payload.request_id, /^bot-/)
})

test('派发载荷在未填写完成标准时不带 done_means', () => {
  const payload = buildDispatchPayload('检查课题')
  assert.equal('done_means' in payload, false)
})

test('派发载荷在存在任务简报时带上已解析协作字段', () => {
  const collaboration = {
    scope: { relation_modes: ['responsible'] },
    target: {
      provider: 'plane',
      kind: 'periodic_report',
      object_id: 'report-1',
      version: 'report-v1'
    }
  }
  const payload = buildDispatchPayload('检查课题', { lookback_days: 7 }, '', collaboration)
  assert.deepEqual(payload.params, { lookback_days: 7 })
  assert.deepEqual(payload.collaboration, collaboration)
})

test('关闭载荷在填写说明时带上 close_note', () => {
  const payload = buildClosePayload('dismissed', '本月不再跟进')
  assert.equal(payload.reason, 'dismissed')
  assert.equal(payload.close_note, '本月不再跟进')
  assert.match(payload.request_id, /^bot-close-/)
})

test('关闭载荷在未填写说明时不带 close_note', () => {
  const payload = buildClosePayload('cancelled')
  assert.equal('close_note' in payload, false)
})
