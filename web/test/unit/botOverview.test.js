import assert from 'node:assert/strict'
import test from 'node:test'

import {
  clearOverviewReturn,
  overviewBotStatus,
  overviewCountsFromInstances,
  overviewItemMetaLabel,
  overviewItemSummary,
  overviewStatusForTab,
  overviewTabFromQuery,
  overviewTeamSummary,
  readOverviewReturn,
  rememberOverviewReturn
} from '../../src/utils/botOverview.js'

test('总览页签与地址参数双向映射，未知值回退到需要你处理', () => {
  assert.equal(overviewTabFromQuery('active'), 'active')
  assert.equal(overviewTabFromQuery('IN_PROGRESS'), 'active')
  assert.equal(overviewTabFromQuery('needs'), 'needs')
  assert.equal(overviewTabFromQuery('NEEDS_YOU'), 'needs')
  assert.equal(overviewTabFromQuery('other'), 'needs')
  assert.equal(overviewStatusForTab('needs'), 'NEEDS_YOU')
  assert.equal(overviewStatusForTab('active'), 'IN_PROGRESS')
})

test('总览事项摘要优先展示决策内容', () => {
  assert.equal(
    overviewItemSummary({
      status: 'NEEDS_YOU',
      decision: {
        kind: 'question',
        questions: [{ question: '是否升级为预警？' }]
      }
    }),
    '需要你回答：是否升级为预警？'
  )
  assert.equal(
    overviewItemSummary({
      status: 'NEEDS_YOU',
      decision: {
        kind: 'approval',
        tool: { name: 'plane_add_comment', resource: 'issue=1' }
      }
    }),
    '需要你批准：plane_add_comment · issue=1'
  )
  assert.equal(
    overviewItemSummary({
      status: 'NEEDS_YOU',
      decision: { kind: 'proposal', proposal: { summary: '补一条实验记录' } }
    }),
    '需要你确认提案：补一条实验记录'
  )
  assert.equal(
    overviewItemSummary({ status: 'IN_PROGRESS', summary: '正在核对证据', title: '巡检' }),
    '正在核对证据'
  )
})

test('总览元信息包含 Bot、来源、发起人和更新时间', () => {
  const label = overviewItemMetaLabel(
    {
      source: 'DISPATCH',
      requester: { label: '李同学' },
      created_at: '2026-12-27T10:00:00Z',
      updated_at: '2026-12-27T10:05:00Z'
    },
    { display: { name: '课题巡检' } },
    Date.parse('2026-12-27T12:00:00Z')
  )
  assert.match(label, /^课题巡检 · 派发 · 李同学 · 更新于 /)
})

test('只有可派发实例参与总览计数，队伍摘要优先显示待你处理', () => {
  const counts = overviewCountsFromInstances([
    { status: 'ACTIVE', counts: { needs_you: 2, in_progress: 1 } },
    { status: 'PAUSED', counts: { needs_you: 8, in_progress: 4 } },
    { status: 'ACTIVE', counts: { needs_you: 0, in_progress: 3, suggested: 2 } },
    {
      status: 'ACTIVE',
      archived_at: '2026-12-28T01:00:00Z',
      counts: { needs_you: 9, in_progress: 9 }
    }
  ])
  assert.deepEqual(counts, { needs_you: 2, in_progress: 4 })
  assert.deepEqual(overviewTeamSummary({ counts: { needs_you: 1, in_progress: 3 } }), {
    text: '1 项待你处理',
    tone: 'warning'
  })
  assert.deepEqual(overviewTeamSummary({ counts: { suggested: 2, planned: 1 } }), {
    text: '2 条历史发现 · 1 条计划',
    tone: 'muted'
  })
  assert.deepEqual(overviewBotStatus({ status: 'PENDING_BINDING' }), {
    label: '等待接入',
    tone: 'warning'
  })
  assert.deepEqual(
    overviewBotStatus({ status: 'INVALID', invalid_reason: 'binding_revoked' }),
    { label: '接入失败', tone: 'danger' }
  )
})

test('返回总览保留页签、滚动位置和触发项', () => {
  const values = new Map()
  const previous = globalThis.sessionStorage
  globalThis.sessionStorage = {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key)
  }
  try {
    rememberOverviewReturn({ tab: 'active', itemId: 'item-1', scrollTop: 188 })
    assert.deepEqual(readOverviewReturn(), { tab: 'active', itemId: 'item-1', scrollTop: 188 })
    clearOverviewReturn()
    assert.equal(readOverviewReturn(), null)
  } finally {
    if (previous === undefined) delete globalThis.sessionStorage
    else globalThis.sessionStorage = previous
  }
})
