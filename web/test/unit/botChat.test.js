import assert from 'node:assert/strict'
import test from 'node:test'

import { botChatComposerState, botChatMessage, botChatShouldPoll } from '../../src/utils/botChat.js'

test('聊天回复优先使用结果摘要并保留独立报告正文', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '已生成本周周报草稿。',
    result: {
      envelope: {
        summary: '忽略旧摘要',
        report: { markdown: '## 本周完成\n\n- 完成对照实验' }
      }
    }
  })
  assert.equal(message.text, '已生成本周周报草稿。')
  assert.match(message.detail, /完成对照实验/)
  assert.equal(message.tone, 'success')
})

test('运行中的轮次阻止下一条消息越过上下文', () => {
  assert.deepEqual(botChatComposerState([{ status: 'IN_PROGRESS' }]), {
    disabled: true,
    reason: '上一条消息仍在处理中，完成后可以继续。'
  })
  assert.equal(botChatComposerState([{ status: 'CLOSED' }]).disabled, false)
  assert.equal(botChatShouldPoll([{ status: 'IN_PROGRESS' }]), true)
  assert.equal(botChatShouldPoll([{ status: 'NEEDS_YOU' }]), false)
})

test('失败轮次把关闭说明保留为用户可见回复', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'failed',
    summary: '运行失败',
    close_note: 'Plane 授权不可用'
  })
  assert.equal(message.text, '运行失败\n\nPlane 授权不可用')
  assert.equal(message.tone, 'danger')
})

test('未能启动的轮次直接展示稳定错误码，不伪装成普通失败', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'failed',
    start_failed: true,
    error_code: 'chat_model_not_found',
    summary: '运行创建失败'
  })
  assert.equal(message.label, '未能启动')
  assert.equal(message.tone, 'danger')
  assert.match(message.text, /运行未能启动：chat_model_not_found/)
  assert.match(message.text, /已有输入和材料未改动/)
})
