import assert from 'node:assert/strict'
import test from 'node:test'

import {
  proposalActionable,
  proposalConfirmationPayload,
  proposalDiffLines,
  proposalNeedsConfirmation,
  proposalResultText,
  proposalStatusLabel,
  proposalUnverifiedPaths
} from '../../src/utils/botProposal.js'

const proposal = {
  proposal_id: '11111111-1111-4111-8111-111111111111',
  proposal_version: 1,
  status: 'PROPOSED',
  action_key: 'report.submit',
  capability: { capability_id: 'plane.report.submit', version: '1' },
  target: { kind: 'periodic_report' },
  delivery: { kind: 'DOMAIN_OBJECT' },
  diff: {
    summary: '提交本人周报',
    changes: [{ field: 'status', before: 'DRAFT', after: 'SUBMITTED' }],
    effects: { reversible: false }
  },
  risk: 'high',
  reversible: false,
  required_confirmation_rules: ['plane.report.submit.confirmation.v1'],
  confirmation_digest: 'a'.repeat(64),
  expires_at: '2099-01-01T00:00:00Z'
}

test('提案差异与状态文案保持通用，不依赖 Bot 名称', () => {
  assert.equal(proposalStatusLabel('COMMITTED'), '已完成')
  assert.deepEqual(proposalDiffLines(proposal), [
    '提交本人周报',
    'status：DRAFT → SUBMITTED',
    'reversible：false'
  ])
  assert.equal(proposalResultText({ status: 'ACCEPTED' }), '等待执行，系统会自动继续。')
  assert.equal(
    proposalResultText({ status: 'COMMITTED', result: { status: 'SUBMITTED', artifact: { path: 'a.md' } } }),
    '结果：SUBMITTED'
  )
  assert.deepEqual(
    proposalUnverifiedPaths({ result: { summary: '详见 outputs/report.md' } }),
    ['outputs/report.md']
  )
  assert.deepEqual(
    proposalUnverifiedPaths({
      result: { artifact: { kind: 'PROJECT_FILE', path: './outputs/legacy.md' } }
    }),
    ['outputs/legacy.md']
  )
})

test('强制规则必须随提案确认一起提交，完全允许不能替代确认', () => {
  assert.equal(proposalNeedsConfirmation(proposal), true)
  assert.deepEqual(proposalConfirmationPayload(proposal), {
    proposal_version: 1,
    confirmation_digest: 'a'.repeat(64),
    confirmed_rules: ['plane.report.submit.confirmation.v1']
  })
  assert.equal(
    proposalNeedsConfirmation({
      ...proposal,
      required_confirmation_rules: []
    }),
    false
  )
  assert.deepEqual(
    proposalConfirmationPayload({
      ...proposal,
      required_confirmation_rules: []
    }),
    {
      proposal_version: 1,
      confirmation_digest: 'a'.repeat(64)
    }
  )
})

test('只有当前发起者、未过期且仍待确认的提案可以执行', () => {
  const now = Date.parse('2026-12-31T00:00:00Z')
  assert.equal(proposalActionable(proposal, now), true)
  assert.equal(proposalActionable({ ...proposal, can_accept: false }, now), false)
  assert.equal(proposalActionable({ ...proposal, status: 'ACCEPTED' }, now), false)
  assert.equal(
    proposalActionable({ ...proposal, expires_at: '2020-01-01T00:00:00Z' }, now),
    false
  )
})
