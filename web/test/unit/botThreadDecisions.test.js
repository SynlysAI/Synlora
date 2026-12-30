import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import {
  botDecisionBlockText,
  collectBotItemIds,
  isBlockingBotDecision,
  isPendingBotDecision,
  selectBlockingBotDecisions,
  selectPendingBotDecisions
} from '../../src/utils/botThreadDecisions.js'

const toolCall = (name, result) => ({
  name,
  tool_call_result: { content: JSON.stringify(result) }
})

test('只从 Bot 派发与查询工具结果里收集事项标识，并按首次出现去重', () => {
  const messages = [
    { type: 'human', content: '派发一下' },
    {
      type: 'ai',
      tool_calls: [
        toolCall('bot_start', { status: 'ok', item_id: 'item-1', instance_id: 'inst-1' }),
        toolCall('bash', { status: 'ok', item_id: 'item-ignored' })
      ]
    },
    {
      type: 'ai',
      tool_calls: [
        toolCall('bot_await', { status: 'ok', item_id: 'item-1' }),
        toolCall('bot_status', { status: 'ok', item_id: 'item-2' }),
        toolCall('bot_start', { status: 'error', code: 'bot_forbidden' }),
        toolCall('bot_draft', { status: 'ok', item_id: 'item-draft' })
      ]
    }
  ]

  assert.deepEqual(collectBotItemIds(messages), ['item-1', 'item-2'])
  assert.deepEqual(collectBotItemIds([]), [])
  assert.deepEqual(collectBotItemIds(null), [])
  assert.deepEqual(collectBotItemIds([{ type: 'ai' }]), [])
  assert.deepEqual(collectBotItemIds([{ type: 'ai', tool_calls: [{ name: 'bot_start' }] }]), [])
})

test('只有待你处理且当前用户可回答的事项才算待处理决定', () => {
  const answerable = {
    item_id: 'item-1',
    status: 'NEEDS_YOU',
    decision: { kind: 'approval', can_answer: true }
  }
  assert.equal(isPendingBotDecision(answerable), true)
  assert.equal(
    isPendingBotDecision({ ...answerable, decision: { kind: 'approval', can_answer: false } }),
    false
  )
  assert.equal(isPendingBotDecision({ ...answerable, decision: null }), false)
  assert.equal(isPendingBotDecision({ ...answerable, status: 'IN_PROGRESS' }), false)
  assert.equal(isPendingBotDecision(null), false)
  assert.deepEqual(selectPendingBotDecisions([answerable, { item_id: 'item-2' }]), [answerable])
  assert.deepEqual(selectPendingBotDecisions(null), [])
})

test('阻塞提示只在有待处理决定时出现', () => {
  assert.equal(botDecisionBlockText(0), '')
  assert.match(botDecisionBlockText(2), /2 项决定/)
})

test('已过期的决定仍展示但不再阻塞发送', () => {
  const now = Date.parse('2026-12-30T10:00:00Z')
  const item = {
    item_id: 'item-1',
    status: 'NEEDS_YOU',
    decision: { kind: 'approval', can_answer: true, expires_at: '2026-12-30T11:00:00Z' }
  }
  const expired = {
    ...item,
    item_id: 'item-2',
    decision: { ...item.decision, expires_at: '2026-12-30T09:00:00Z' }
  }

  assert.equal(isBlockingBotDecision(item, now), true)
  assert.equal(isBlockingBotDecision(expired, now), false)
  assert.deepEqual(selectBlockingBotDecisions([item, expired], now), [item])
  assert.deepEqual(selectPendingBotDecisions([item, expired]), [item, expired])
})

test('主对话无法回答的决定种类不阻塞发送', () => {
  const now = Date.parse('2026-12-30T10:00:00Z')
  const proposal = {
    item_id: 'item-proposal',
    status: 'NEEDS_YOU',
    decision: {
      kind: 'proposal',
      can_answer: true,
      expires_at: '2026-12-30T11:00:00Z',
      proposal: { operation_id: 'op-1', action: 'submit', summary: '提交周报', href: '/reports' }
    }
  }
  assert.equal(isPendingBotDecision(proposal), true)
  assert.equal(isBlockingBotDecision(proposal, now), false)
  assert.deepEqual(selectBlockingBotDecisions([proposal], now), [])
})

test('主对话在有待处理决定时展示决策面板并阻塞发送', () => {
  const source = readFileSync(
    new URL('../../src/components/AgentChatComponent.vue', import.meta.url),
    'utf8'
  )
  assert.match(source, /v-if="pendingBotDecisions\.length \|\| unconfirmedBotItemIds\.length"/)
  assert.match(source, /v-if="blockingBotDecisions\.length"/)
  assert.match(source, /unconfirmedBotItemIds\.length.*状态未确认/)
  assert.match(source, /@answer="answerBotDecision\(item, \$event\)"/)
  assert.match(source, /provide\('botDecisionItems', botDecisionItems\)/)
  assert.match(source, /provide\('botDecisionSession'/)
  assert.match(source, /provide\('writeBotDecisionItem', writeBotDecisionItem\)/)
  assert.match(
    source,
    /const isSendButtonDisabled = computed\(\(\) => \{[\s\S]*hasPendingBotDecisions\.value && Boolean\(String\(userInput\.value \|\| ''\)\.trim\(\)\)/
  )
  assert.match(source, /if \(hasPendingBotDecisions\.value && hasNewInput\) \{[\s\S]*先处理 Bot 的决定/)
  assert.match(source, /if \(hasPendingBotDecisions\.value\) \{[\s\S]*先处理 Bot 的决定/)
  const panelIndex = source.indexOf('class="bot-decision-panel"')
  const dockIndex = source.indexOf('ref="messageInputDockRef"')
  assert.ok(panelIndex > 0 && dockIndex > panelIndex, '决策面板应位于输入区之前')
})
