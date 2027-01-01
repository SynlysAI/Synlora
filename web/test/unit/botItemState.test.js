import assert from 'node:assert/strict'
import test from 'node:test'

import {
  botItemStatusDisplay,
  canRerunBotItem,
  decisionExpiryDelay,
  decisionFingerprint,
  groupBotItems,
  isDecisionExpired
} from '../../src/utils/botItemState.js'

test('决策过期按传入时间判定，缺过期时间不过期', () => {
  const decision = { expires_at: '2026-12-30T10:00:00Z' }
  const before = Date.parse('2026-12-30T09:59:59Z')
  const at = Date.parse('2026-12-30T10:00:00Z')

  assert.equal(isDecisionExpired(decision, before), false)
  assert.equal(isDecisionExpired(decision, at), true)
  assert.equal(isDecisionExpired({ expires_at: '' }, at), false)
  assert.equal(isDecisionExpired(null, at), false)
})

test('到期定时器延迟可判定，超长等待被截断', () => {
  const now = Date.parse('2026-12-30T10:00:00Z')
  assert.equal(decisionExpiryDelay({ expires_at: '2026-12-30T10:00:30Z' }, now), 30000)
  assert.equal(decisionExpiryDelay({ expires_at: '2026-12-30T09:59:00Z' }, now), 0)
  assert.equal(decisionExpiryDelay({ expires_at: 'not-a-date' }, now), null)
  assert.equal(decisionExpiryDelay({ expires_at: '2099-01-01T00:00:00Z' }, now), 2 ** 31 - 1)
})

test('同一事项换一轮决策时指纹必须变化', () => {
  const base = {
    item_id: 'item-1',
    decision: {
      kind: 'question',
      run_id: 'run-1',
      created_at: '2026-12-30T10:00:00Z',
      expires_at: '2026-12-30T11:00:00Z',
      questions: [{ question_id: 'q1' }]
    }
  }
  const sameRound = JSON.parse(JSON.stringify(base))
  const nextRound = JSON.parse(JSON.stringify(base))
  nextRound.decision.questions = [{ question_id: 'q2' }]
  const renewed = JSON.parse(JSON.stringify(base))
  renewed.decision.expires_at = '2026-12-30T12:00:00Z'
  const rerun = JSON.parse(JSON.stringify(base))
  rerun.decision.run_id = 'run-2'
  rerun.decision.created_at = '2026-12-30T10:30:00Z'

  assert.equal(decisionFingerprint(base), decisionFingerprint(sameRound))
  assert.notEqual(decisionFingerprint(base), decisionFingerprint(nextRound))
  assert.notEqual(decisionFingerprint(base), decisionFingerprint(renewed))
  assert.notEqual(decisionFingerprint(base), decisionFingerprint(rerun))
  assert.notEqual(decisionFingerprint(base), decisionFingerprint({ item_id: 'item-2' }))
})

test('未知状态的事项归入其他分组，不被静默丢弃', () => {
  const items = [
    { item_id: 'a', status: 'NEEDS_YOU' },
    { item_id: 'b', status: 'WAITING_REVIEW' },
    { item_id: 'c', status: 'CLOSED' },
    { item_id: 'd', status: '' }
  ]
  const groups = groupBotItems(items)

  assert.deepEqual(
    groups.map((group) => group.status),
    ['NEEDS_YOU', 'OTHER', 'CLOSED']
  )
  const other = groups.find((group) => group.status === 'OTHER')
  assert.equal(other.label, '其他')
  assert.deepEqual(
    other.items.map((item) => item.item_id),
    ['b', 'd']
  )
  assert.deepEqual(groupBotItems([]), [])
  assert.deepEqual(groupBotItems(null), [])
})

test('未知状态不暴露内部枚举，已知状态沿用既有文案', () => {
  assert.equal(botItemStatusDisplay({ status: 'WAITING_REVIEW' }), '待确认状态')
  assert.equal(botItemStatusDisplay({ status: '' }), '待确认状态')
  assert.equal(
    botItemStatusDisplay({ status: 'WAITING_REVIEW', start_failed: true }),
    '运行未能启动'
  )
  assert.equal(botItemStatusDisplay({ status: 'NEEDS_YOU' }), '待你处理')
  assert.equal(
    botItemStatusDisplay({ status: 'NEEDS_YOU', decision: { can_answer: false } }),
    '等待发起人处理'
  )
  assert.equal(botItemStatusDisplay({ status: 'CLOSED', start_failed: true }), '运行未能启动')
})

test('只有失败或过期的已关闭事项可以重新发起，记忆维护事项除外', () => {
  const failed = { status: 'CLOSED', closed_reason: 'failed', source: 'DISPATCH' }
  assert.equal(canRerunBotItem(failed), true)
  assert.equal(canRerunBotItem({ ...failed, closed_reason: 'expired' }), true)
  assert.equal(canRerunBotItem({ ...failed, closed_reason: 'completed' }), false)
  assert.equal(canRerunBotItem({ ...failed, status: 'IN_PROGRESS' }), false)
  assert.equal(canRerunBotItem({ ...failed, source: 'MEMORY_UPKEEP' }), false)
  assert.equal(canRerunBotItem(null), false)
})
