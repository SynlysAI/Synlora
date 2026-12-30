import assert from 'node:assert/strict'
import test from 'node:test'

import { botStartView } from '../../src/utils/botStartReceipt.js'

test('运行创建失败按失败收敛，不显示成已交给 Bot', () => {
  const view = botStartView(
    {
      status: 'ok',
      instance_id: 'inst-1',
      item_id: 'item-1',
      item_status: 'CLOSED',
      start_failed: true,
      error_code: 'bot_concurrency_full'
    },
    '课题巡检'
  )

  assert.equal(view.kind, 'receipt')
  assert.equal(view.tone, 'danger')
  assert.match(view.message, /运行未能启动：bot_concurrency_full/)
  assert.equal(view.item.item_id, 'item-1')
  assert.doesNotMatch(view.message, /已交给/)
})

test('成功派发按事项真实状态给出回执', () => {
  const planned = botStartView(
    { status: 'ok', instance_id: 'inst-1', item_id: 'item-1', item_status: 'PLANNED' },
    '课题巡检'
  )
  assert.equal(planned.kind, 'receipt')
  assert.equal(planned.tone, 'success')
  assert.match(planned.message, /已加入计划/)

  const needsYou = botStartView(
    { status: 'ok', instance_id: 'inst-1', item_id: 'item-2', item_status: 'NEEDS_YOU' },
    '课题巡检'
  )
  assert.equal(needsYou.tone, 'warning')
  assert.match(needsYou.message, /需要你处理一项决定/)
})

test('工具显式失败与缺事项都收敛为失败，不停在派发中', () => {
  const failed = botStartView({ status: 'error', code: 'bot_forbidden', message: '运行身份不存在' })
  assert.equal(failed.kind, 'error')
  assert.equal(failed.message, '运行身份不存在')

  const noItem = botStartView({ status: 'ok', instance_id: 'inst-1' })
  assert.equal(noItem.kind, 'error')
  assert.match(noItem.message, /派发未返回事项/)
})

test('工具尚未返回时保持派发中，结果无法解析时收敛为失败', () => {
  assert.deepEqual(botStartView(null), { kind: 'pending' })
  const unparsable = botStartView(null, '课题巡检', { hasResult: true })
  assert.equal(unparsable.kind, 'error')
  assert.match(unparsable.message, /派发结果无法解析/)
})

test('回执保留事项与实例标识，供查看事项链接使用', () => {
  const view = botStartView({
    status: 'ok',
    instance_id: 'inst-1',
    item_id: 'item-1',
    item_status: 'IN_PROGRESS'
  })
  assert.equal(view.item.instance_id, 'inst-1')
  assert.equal(view.item.item_id, 'item-1')
})
