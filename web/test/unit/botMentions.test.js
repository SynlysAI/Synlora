import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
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

test('Bot 提及项构造为结构化 token，不再插入纯文本 @名称', () => {
  const source = readFileSync(
    new URL('../../src/components/MessageInputComponent.vue', import.meta.url),
    'utf8'
  )
  const start = source.indexOf('const botItems =')
  const end = source.indexOf('// 初始化设置 mentionItems')
  assert.ok(start > 0 && end > start, '应能定位 Bot 提及项构造')
  const block = source.slice(start, end)

  assert.match(block, /type: 'bot'/)
  assert.match(block, /value: bot\.instance_id/)
  assert.doesNotMatch(block, /rawInsert/)
})
