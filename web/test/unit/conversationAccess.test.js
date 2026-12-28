import assert from 'node:assert/strict'
import { test } from 'node:test'

import { botRunDestination, isArchivedThread } from '../../src/utils/conversationAccess.js'

test('非主助手的活动会话不再按旧归档处理', () => {
  assert.equal(isArchivedThread({ agent_id: 'plane-topic-patrol', archived: false }), false)
  assert.equal(isArchivedThread({ agent_id: 'legacy-agent', archived: true }), true)
  assert.equal(isArchivedThread({ read_only: true }), true)
})

test('Bot 执行线程进入所属实例的事项页', () => {
  assert.deepEqual(
    botRunDestination({
      metadata: {
        source: 'bot',
        bot_instance_id: 'instance-1',
        bot_item_id: 'item-1'
      }
    }),
    {
      path: '/bots/instance-1',
      query: { panel: 'items', item: 'item-1' }
    }
  )
  assert.equal(botRunDestination({ metadata: { source: 'chat' } }), null)
})
