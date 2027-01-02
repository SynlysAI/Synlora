import assert from 'node:assert/strict'
import test from 'node:test'

import {
  botApprovalLabel,
  botDispatchReceipt,
  botEntryHints,
  botIsArchived,
  botStatusDetail,
  botStatusLabel,
  botTemplatePolicy,
  botTemplateVersion,
  botWorkAgreement,
  buildBotEvidence,
  buildBotTimeline,
  buildTechnicalDetails,
  formatBotTimestamp,
  itemMetaLabel,
  itemStatusLabel,
  sortBotInstances
} from '../../src/utils/botPresentation.js'

const instance = {
  instance_id: 'bot-1',
  bot_slug: 'plane-weekly-report',
  visibility: 'workspace',
  status: 'ACTIVE',
  plane_workspace: { ask_scope: 'users', ask_user_ids: ['u-1', 'u-2'] },
  memory_enabled: true,
  automation_state: 'pending_approval',
  bot: {
    purpose: '生成周报草稿',
    approval: 'always_trust',
    capabilities: {
      roles: ['research.weekly_report'],
      requires_tools: ['research.read']
    },
    entry_hints: [
      { page_kinds: ['research_chain'], label: '巡检本课题的进度风险' },
      { page_kinds: [], label: '检查材料缺口' },
      { page_kinds: ['research_chain'], label: '找出需要导师关注的阶段' }
    ]
  }
}

test('非发起人的待决策事项不显示为待我处理', () => {
  assert.equal(
    itemStatusLabel({ status: 'NEEDS_YOU', decision: { can_answer: false } }),
    '等待发起人处理'
  )
  assert.equal(
    itemStatusLabel({ status: 'NEEDS_YOU', decision: { can_answer: true } }),
    '待你处理'
  )
})

test('工作约定只呈现真实字段，普通确认与强制规则分开', () => {
  const projection = {
    identity: { capability_items: [{ key: 'research.read', label: '科研只读' }] },
    automation: {
      badge: { label: '自动化待批准' },
      summary: { description: '自动化尚未获得批准。' }
    },
    settings: {
      capabilities: {
        confirmation: {
          ordinary: { label: '完全允许' }
        }
      }
    }
  }
  assert.equal(botApprovalLabel(instance, projection), '完全允许')
  const agreement = Object.fromEntries(
    botWorkAgreement(instance, projection).map((item) => [item.label, item.value])
  )
  assert.equal(agreement['谁能问'], '指定 2 位成员')
  assert.equal(agreement['审批'], '完全允许')
  assert.equal(agreement['能力'], '科研只读')
  assert.equal(agreement['自动化'], '自动化待批准')
  assert.equal(agreement['记忆'], '已开启 · 修订需审阅')
})

test('审批名称统一为关键审批与完全允许', () => {
  assert.equal(botApprovalLabel({ approval_mode: 'default' }), '关键审批')
  assert.equal(botApprovalLabel({ approval_mode: 'always_trust' }), '完全允许')
})

test('入口建议按当前页面优先、通用建议其次，最后回退首条', () => {
  assert.deepEqual(botEntryHints(instance, 'research_chain'), [
    '巡检本课题的进度风险',
    '找出需要导师关注的阶段'
  ])
  assert.deepEqual(botEntryHints(instance, 'research_project'), [
    '检查材料缺口',
    '巡检本课题的进度风险'
  ])
  assert.deepEqual(botEntryHints(instance, 'unknown', 1), ['检查材料缺口'])
})

test('队伍排序优先待你处理，再按最近活动并以名称兜底', () => {
  const sorted = sortBotInstances([
    {
      instance_id: 'a',
      display: { name: '乙' },
      status: 'ACTIVE',
      counts: {},
      last_activity_at: '2026-12-27T10:00:00Z'
    },
    {
      instance_id: 'b',
      display: { name: '甲' },
      status: 'ACTIVE',
      counts: {},
      last_activity_at: '2026-12-27T10:00:00Z'
    },
    {
      instance_id: 'c',
      display: { name: '丙' },
      status: 'ACTIVE',
      counts: { needs_you: 1 },
      last_activity_at: '2026-12-26T10:00:00Z'
    }
  ])
  assert.deepEqual(
    sorted.map((item) => item.instance_id),
    ['c', 'b', 'a']
  )
})

test('派发回执区分计划、待处理与起跑失败，失败时保留草稿', () => {
  assert.equal(
    botDispatchReceipt({ status: 'PLANNED' }, '课题巡检').message,
    '已交给 课题巡检，已加入计划，等待开始。'
  )
  assert.equal(botDispatchReceipt({ status: 'NEEDS_YOU' }, '课题巡检').tone, 'warning')
  const failed = botDispatchReceipt(
    { status: 'CLOSED', start_failed: true, error_code: 'chat_model_not_found' },
    '课题巡检'
  )
  assert.equal(failed.keepDraft, true)
  assert.match(failed.message, /运行未能启动：chat_model_not_found/)
})

test('事项时间线合并连续同阶段进度并默认保留最近 12 条', () => {
  const events = [
    { seq: 1, type: 'item.created', payload: { done_means: '列出三条风险' } },
    { seq: 2, type: 'item.status_changed', payload: { to: 'IN_PROGRESS' } },
    { seq: 3, type: 'run.started', payload: {} },
    ...Array.from({ length: 15 }, (_item, index) => ({
      seq: 4 + index,
      type: 'item.progress',
      payload: { phase: 'tool', text: `调用工具 search-${index}` }
    })),
    ...Array.from({ length: 15 }, (_item, index) => ({
      seq: 19 + index,
      type: 'item.progress',
      payload: { phase: index % 2 === 0 ? 'read' : 'plan', text: `步骤 ${index + 1}` }
    })),
    {
      seq: 40,
      type: 'item.result',
      payload: { result: { envelope: { summary: '共发现 3 条风险' } }, evidence_refs: ['a', 'b'] }
    }
  ]
  const timeline = buildBotTimeline(events, { summary: '忽略旧摘要' })
  const progress = timeline.entries.find((entry) => entry.type === 'item.progress')
  assert.equal(progress.repeat, 15)
  assert.match(progress.detail, /search-14/)
  assert.equal(
    timeline.entries.some((entry) => entry.type === 'item.status_changed'),
    false
  )
  assert.equal(timeline.visibleEntries.length, 12)
  assert.ok(timeline.hiddenCount > 0)
  const result = timeline.entries.find((entry) => entry.type === 'item.result')
  assert.match(result.detail, /共发现 3 条风险（附 2 项证据）/)
  assert.equal(
    timeline.entries.some((entry) => entry.label === 'item.progress'),
    false
  )
})

test('技术详情保留运行与证据并脱敏提示词、Token 和工具参数', () => {
  const item = {
    item_id: 'item-1',
    status: 'CLOSED',
    closed_reason: 'completed',
    run: { run_id: 'run-1' },
    evidence_refs: ['task:1'],
    result: { envelope: { summary: '完成' } }
  }
  const details = buildTechnicalDetails(item, [
    {
      seq: 1,
      type: 'item.progress',
      payload: {
        phase: 'tool',
        text: '读取课题',
        prompt: '隐藏提示词',
        token: 'secret',
        cookie: 'session-cookie',
        private_key: 'secret-key',
        tool_args: { secret: true },
        args_preview: '只读预览'
      }
    }
  ])
  assert.equal(details.run_id, 'run-1')
  assert.deepEqual(details.evidence_refs, ['task:1'])
  assert.equal(details.events[0].payload.text, '读取课题')
  assert.equal(details.events[0].payload.args_preview, '只读预览')
  assert.equal('prompt' in details.events[0].payload, false)
  assert.equal('token' in details.events[0].payload, false)
  assert.equal('cookie' in details.events[0].payload, false)
  assert.equal('private_key' in details.events[0].payload, false)
  assert.equal('tool_args' in details.events[0].payload, false)
})

test('跨年时间补充年份，避免与当年日期混淆', () => {
  assert.equal(
    formatBotTimestamp(
      '2025-12-31T10:05:00+08:00',
      Date.parse('2026-01-01T10:10:00+08:00')
    ),
    '2025年12月31日 10:05'
  )
})

test('事项元信息展示来源、发起人和更新时间', () => {
  const label = itemMetaLabel({
    source: 'DISPATCH',
    requester: { label: '李同学' },
    created_at: '2026-12-27T10:00:00Z',
    updated_at: '2026-12-27T10:05:00Z'
  })
  assert.match(label, /^派发 · 李同学 · 更新于 /)
})

test('模板治理信息只展示版本与运行边界，不暴露内部批准标记', () => {
  const template = {
    origin: 'preset',
    automation_state: 'pending_approval',
    bot: {
      purpose: '生成周报草稿',
      memory: { enabled: true },
      template: { is_template: true, version: '2.1.0' },
      unattended_approved: true
    }
  }
  assert.equal(botTemplateVersion(template), '2.1.0')
  const policy = Object.fromEntries(botTemplatePolicy(template).map((item) => [item.label, item.value]))
  assert.equal(policy['启用方式'], '创建独立实例，不复制或改写模板定义')
  assert.equal(policy['无人值守'], '未获批；启用后也不提供自动化入口')
  assert.equal(policy['记忆'], '默认开启；整理修订需人工确认后生效')
  assert.equal(JSON.stringify(policy).includes('unattended_approved'), false)
})

test('证据引用转为可读标签并去重，完整引用留给技术详情', () => {
  const evidence = buildBotEvidence(
    [
      'chain_stage:8c1e5d2a-1234',
      'task:2f3a9c7e',
      'chain_stage:8c1e5d2a-1234',
      'Issue:abcdef123456',
      'https://plane.example/research/chains/chain-1',
      'custom:opaque-id',
      'naked-id',
      ''
    ],
    { limit: 4 }
  )
  assert.equal(evidence.total, 6)
  assert.equal(evidence.hiddenCount, 2)
  assert.deepEqual(
    evidence.items.map((item) => [item.label, item.shortId]),
    [
      ['科研链阶段', '8c1e5d2a-12…'],
      ['科研任务', '2f3a9c7e'],
      ['工作项', 'abcdef123456'],
      ['链接引用', 'plane.example/chain-1']
    ]
  )
  assert.equal(evidence.items[0].ref, 'chain_stage:8c1e5d2a-1234')
})

test('记忆整理事件先显示待审，确认后才显示已生效', () => {
  const timeline = buildBotTimeline([
    {
      seq: 1,
      type: 'memory.updated',
      payload: { revision: 3, author_kind: 'upkeep', pending: true },
      created_at: '2026-12-27T10:00:00Z'
    },
    {
      seq: 2,
      type: 'memory.reviewed',
      payload: { revision: 3 },
      created_at: '2026-12-27T10:05:00Z'
    },
    {
      seq: 3,
      type: 'memory.reviewed',
      payload: { revision: 4, accepted: false },
      created_at: '2026-12-27T10:10:00Z'
    }
  ])
  assert.equal(timeline.entries[0].label, '记忆整理 v3 待审')
  assert.equal(timeline.entries[0].detail, '确认前不会改变当前生效记忆')
  assert.equal(timeline.entries[0].tone, 'warning')
  assert.equal(timeline.entries[1].label, '记忆整理 v3 已生效')
  assert.equal(timeline.entries[1].tone, 'success')
  assert.equal(timeline.entries[2].label, '记忆整理 v4 已退回')
  assert.equal(timeline.entries[2].detail, '当前生效记忆保持不变')
  assert.equal(timeline.entries[2].tone, 'muted')
})

test('提案事件以通用时间线展示确认、执行与失效', () => {
  const timeline = buildBotTimeline([
    {
      seq: 1,
      type: 'item.proposal',
      created_at: '2026-12-31T08:00:00Z',
      payload: {
        action_key: 'report.submit',
        diff: { summary: '提交本人周报' }
      }
    },
    {
      seq: 2,
      type: 'item.proposal.accepted',
      created_at: '2026-12-31T08:01:00Z',
      payload: {}
    },
    {
      seq: 3,
      type: 'item.proposal.executed',
      created_at: '2026-12-31T08:02:00Z',
      payload: {}
    }
  ])

  assert.deepEqual(
    timeline.entries.map((entry) => entry.label),
    ['已生成操作提案', '已接受操作提案', '操作提案已执行']
  )
  assert.equal(timeline.entries[0].detail, 'report.submit · 提交本人周报')
  assert.equal(timeline.entries[2].tone, 'success')
})

test('无人值守自动执行的提案不显示为用户确认', () => {
  const timeline = buildBotTimeline([
    {
      seq: 1,
      type: 'item.proposal',
      created_at: '2027-01-01T08:00:00Z',
      payload: {
        action_key: 'report.save_draft',
        diff: { summary: '保存周报草稿' },
        auto_execute: true
      }
    },
    {
      seq: 2,
      type: 'item.proposal.accepted',
      created_at: '2027-01-01T08:00:01Z',
      payload: { auto_execute: true }
    }
  ])

  assert.equal(timeline.entries[0].detail, 'report.save_draft · 保存周报草稿 · 已获无人值守批准，将自动执行')
  assert.equal(timeline.entries[1].label, '操作提案已自动进入执行')
  assert.equal(timeline.entries[1].detail, '按平台管理员批准执行，无需用户确认')
})

test('生命周期状态区分归档、旧绑定失败与可重试接入', () => {
  const archived = {
    status: 'PAUSED',
    archived_at: '2026-12-28T01:00:00Z'
  }
  assert.equal(botIsArchived(archived), true)
  assert.equal(botStatusLabel(archived), '已移除')
  assert.match(botStatusDetail(archived), /历史与记忆/)

  const legacyInvalid = { status: 'INVALID', invalid_reason: 'binding_revoked' }
  assert.equal(botStatusLabel(legacyInvalid), '接入失败')
  assert.equal(botStatusDetail(legacyInvalid), 'Plane 接入未完成')

  const retryable = { status: 'PENDING_BINDING', binding_error: 'binding_failed' }
  assert.equal(botStatusLabel(retryable), '等待重试')
  assert.equal(botStatusDetail(retryable), '上次接入失败，可以重新接入')
})

test('发现展示只读取结果，不依赖旧事项来源', () => {
  const legacy = {
    status: 'CLOSED',
    closed_reason: 'completed',
    result: { kind: 'finding' }
  }
  assert.equal(itemStatusLabel(legacy), '发现')
  assert.equal(
    itemStatusLabel({
      ...legacy,
      result: { envelope: { findings: [{ title: '阶段材料缺失' }] } }
    }),
    '发现'
  )
  assert.equal(
    itemStatusLabel({
      ...legacy,
      source: 'CUSTOM_SOURCE',
      result: { envelope: { findings: [{ title: '阶段材料缺失' }] } }
    }),
    '发现'
  )
})

test('事件自动化产生的只读发现同样显示为发现', () => {
  const discovery = {
    source: 'EVENT',
    status: 'CLOSED',
    closed_reason: 'completed',
    result: { kind: 'finding', envelope: { findings: [{ title: '阶段逾期' }] } }
  }
  assert.equal(itemStatusLabel(discovery), '发现')
  assert.equal(itemStatusLabel({ ...discovery, result: { envelope: { findings: [] } } }), '已完成')
})
