import assert from 'node:assert/strict'
import { test } from 'node:test'

import { botDisplayName, botMentionName, parseBotDispatch } from '../../src/utils/bot_mentions.js'

const instance = (id, name, status = 'ACTIVE') => ({
  instance_id: id,
  bot_slug: id,
  status,
  display: { name }
})

test('主会话 @Bot 按最长名称匹配，并把剩余正文作为意图', () => {
  const bots = [instance('short', '巡检'), instance('long', '课题巡检')]
  const matched = parseBotDispatch('@课题巡检 检查最近变化', bots)
  assert.equal(matched.instance.instance_id, 'long')
  assert.equal(matched.intent, '检查最近变化')
  assert.equal(botDisplayName(matched.instance), '课题巡检')
})

test('@Bot 名称后必须有空白，且空意图不吞掉正文', () => {
  const bots = [instance('patrol', '课题巡检')]
  assert.equal(parseBotDispatch('@课题巡检任务 不应匹配', bots), null)
  assert.deepEqual(parseBotDispatch('@课题巡检', bots), {
    instance: bots[0],
    intent: ''
  })
})

test('@Bot 可位于正文中间，前后正文合并为同一意图', () => {
  const bots = [instance('patrol', '课题巡检')]
  assert.deepEqual(parseBotDispatch('请 @课题巡检 检查最近变化', bots), {
    instance: bots[0],
    intent: '请 检查最近变化'
  })
})

test('同名多实例用可见性生成唯一标记并准确命中', () => {
  const bots = [
    { ...instance('personal', '课题巡检'), visibility: 'personal' },
    { ...instance('workspace', '课题巡检'), visibility: 'workspace' }
  ]
  const marker = botMentionName(bots[1], bots)
  assert.equal(marker, '课题巡检（工作区）')
  const matched = parseBotDispatch(`请 @${marker} 检查`, bots)
  assert.equal(matched.instance.instance_id, 'workspace')
  assert.equal(matched.intent, '请 检查')
})
