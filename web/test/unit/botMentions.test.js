import assert from 'node:assert/strict'
import { test } from 'node:test'

import { botDisplayName, botMentionName } from '../../src/utils/bot_mentions.js'

const instance = (id, name, status = 'ACTIVE') => ({
  instance_id: id,
  bot_slug: id,
  status,
  display: { name }
})

test('同名多实例用可见性生成唯一标记并准确命中', () => {
  const bots = [
    { ...instance('personal', '课题巡检'), visibility: 'personal' },
    { ...instance('workspace', '课题巡检'), visibility: 'workspace' }
  ]
  const marker = botMentionName(bots[1], bots)
  assert.equal(marker, '课题巡检（工作区）')
  assert.equal(botDisplayName(bots[1]), '课题巡检')
  assert.notEqual(botMentionName(bots[0], bots), marker)
})
