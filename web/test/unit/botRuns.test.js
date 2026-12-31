import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  botAutomationBoundary,
  botAutomationBoundaryNote,
  botAutomationNeedsPlane,
  botRunErrorView,
  botRunFacts,
  botRunItemView,
  botRunResultView,
  botUsesPlane,
  canRerunBotRun,
  isInvalidBotLookAround
} from '../../src/utils/botRuns.js'

test('运行页只对可重跑的终态显示重跑', () => {
  assert.equal(canRerunBotRun(null), false)
  assert.equal(canRerunBotRun({ status: 'pending' }), false)
  assert.equal(canRerunBotRun({ status: 'running' }), false)
  assert.equal(canRerunBotRun({ status: 'interrupted' }), false)
  assert.equal(canRerunBotRun({ status: 'failed' }), true)
  assert.equal(canRerunBotRun({ status: 'cancelled' }), true)
  assert.equal(canRerunBotRun({ status: 'completed', kind: 'dispatch' }), true)
  assert.equal(canRerunBotRun({ status: 'completed', kind: 'look_around' }), false)
  assert.equal(canRerunBotRun({ status: 'failed', kind: 'look_around' }), true)
})

test('未接入 Plane 的空巡检显示为无效，有范围且无变化才显示无变化', () => {
  const planeInstance = {
    bot: { capabilities: { roles: ['research.topic_patrol'] } }
  }
  const invalid = {
    kind: 'look_around',
    status: 'completed',
    result: { findings: [] }
  }
  assert.equal(isInvalidBotLookAround(invalid, planeInstance), true)
  assert.deepEqual(botRunResultView(invalid, planeInstance), {
    label: '巡检无效',
    text: '未接入 Plane 工作区，本次没有有效检查范围。',
    tone: 'warning'
  })

  const unchanged = {
    ...invalid,
    plane_workspace_id: 'workspace-1'
  }
  assert.equal(isInvalidBotLookAround(unchanged, planeInstance), false)
  assert.deepEqual(botRunResultView(unchanged, planeInstance), {
    label: '无变化',
    text: '本次回看窗口内没有发生变化的科研链。',
    tone: 'neutral'
  })

  const genericInstance = { bot: { capabilities: { roles: [] } } }
  assert.equal(isInvalidBotLookAround(invalid, genericInstance), false)
  assert.deepEqual(botRunResultView(invalid, genericInstance), {
    label: '无变化',
    text: '本次巡检没有发现需要处理的内容。',
    tone: 'neutral'
  })

  const boundPlaneInstance = {
    ...planeInstance,
    plane_workspace: { workspace_id: 'workspace-1' }
  }
  assert.equal(isInvalidBotLookAround(invalid, boundPlaneInstance), true)
})

test('未绑定的内置角色暂停 Plane 型自动化，但记忆整理仍可用', () => {
  const instance = {
    bot: { capabilities: { roles: ['research.topic_patrol'] } }
  }
  assert.equal(botAutomationNeedsPlane(instance, { kind: 'LOOK_AROUND' }), true)
  assert.equal(botAutomationNeedsPlane(instance, { kind: 'SCHEDULE' }), true)
  assert.equal(botAutomationNeedsPlane(instance, { kind: 'MEMORY_UPKEEP' }), false)
  assert.equal(
    botAutomationNeedsPlane(
      { ...instance, plane_workspace: { workspace_id: 'workspace-1' } },
      { kind: 'LOOK_AROUND' }
    ),
    false
  )
})

test('自动化阻塞原因来自真实实例状态与开关，不把暂停误报为已启用', () => {
  const base = {
    status: 'ACTIVE',
    automation_state: 'approved',
    memory_enabled: true,
    memory_upkeep_enabled: true,
    look_around_enabled: false,
    plane_workspace: { workspace_id: 'workspace-1' },
    bot: { capabilities: { roles: ['research.topic_patrol'] } }
  }
  assert.equal(botAutomationBoundary(base, { kind: 'SCHEDULE' }), '')
  assert.equal(
    botAutomationBoundary(base, { kind: 'LOOK_AROUND' }),
    '未开启四处看看'
  )
  assert.equal(
    botAutomationBoundary({ ...base, memory_upkeep_enabled: false }, { kind: 'MEMORY_UPKEEP' }),
    '未开启夜间记忆整理'
  )
  assert.equal(
    botAutomationBoundary({ ...base, memory_enabled: false }, { kind: 'MEMORY_UPKEEP' }),
    '未开启实例记忆'
  )
  assert.equal(
    botAutomationBoundary({ ...base, automation_state: 'pending_approval' }, { kind: 'SCHEDULE' }),
    '无值守尚未获批准'
  )
  assert.equal(
    botAutomationBoundary({ ...base, status: 'PAUSED' }, { kind: 'SCHEDULE' }),
    '实例当前不可运行'
  )
  assert.equal(
    botAutomationBoundary({ ...base, plane_workspace: null }, { kind: 'SCHEDULE' }),
    '等待接入 Plane'
  )
  assert.match(botAutomationBoundaryNote('MEMORY_UPKEEP'), /确认前不影响当前记忆/)
  assert.match(botAutomationBoundaryNote('LOOK_AROUND'), /只产出带依据的发现/)
})

test('只有声明 Plane 角色或工具档位的 Bot 才需要接入工作区', () => {
  assert.equal(botUsesPlane({ bot: { capabilities: { roles: [], requires_tools: [] } } }), false)
  assert.equal(botUsesPlane({ bot: { capabilities: { roles: [], requires_tools: ['research.read'] } } }), true)
  assert.equal(
    botUsesPlane({ bot: { capabilities: { roles: ['research.topic_patrol'], requires_tools: ['research.read'] } } }),
    true
  )
})

test('运行详情用事项时间线所需的最小视图，未知运行状态不臆测', () => {
  assert.equal(botRunItemView(null), null)
  const view = botRunItemView({
    run_id: 'run-1',
    thread_id: 'thread-1',
    item_id: 'item-1',
    status: 'running',
    result: { summary: '已完成巡检' }
  })
  assert.equal(view.item_id, 'item-1')
  assert.equal(view.status, 'IN_PROGRESS')
  assert.deepEqual(view.run, { run_id: 'run-1' })
  assert.deepEqual(view.result, { summary: '已完成巡检' })
  assert.equal(botRunItemView({ status: 'pending' }).status, 'PLANNED')
  assert.equal(botRunItemView({ status: 'interrupted' }).status, 'NEEDS_YOU')
  assert.equal(botRunItemView({ status: 'completed' }).status, 'CLOSED')
  assert.equal(botRunItemView({ status: 'failed' }).status, 'CLOSED')
  assert.equal(botRunItemView({ status: 'cancelled' }).status, 'CLOSED')
  assert.equal(botRunItemView({ status: 'unknown' }).status, '')
  assert.equal(
    botRunItemView({ status: 'failed', error: { code: 'run_failed' } }).error_code,
    'run_failed'
  )
})

test('运行失败先给后端说明，再给稳定错误码', () => {
  assert.equal(botRunErrorView(null), null)
  assert.equal(botRunErrorView({ status: 'completed' }), null)
  assert.equal(botRunErrorView({ error: 'boom' }), null)
  assert.deepEqual(botRunErrorView({ error: { code: 'run_failed', message: '模型调用失败' } }), {
    message: '模型调用失败',
    code: 'run_failed'
  })
  assert.deepEqual(botRunErrorView({ error: { code: 'run_failed', message: '  ' } }), {
    message: '本次运行没有完成',
    code: 'run_failed'
  })
  assert.deepEqual(botRunErrorView({ error: {} }), { message: '本次运行没有完成', code: '' })
})

test('运行标识只保留有值的原始运行事实', () => {
  assert.deepEqual(botRunFacts(null), [])
  assert.deepEqual(botRunFacts({}), [])
  assert.deepEqual(
    botRunFacts({ run_id: 'run-1', thread_id: 'thread-1', status: 'failed', item_id: 'item-1' }),
    [
      { label: '运行 ID', value: 'run-1' },
      { label: '线程 ID', value: 'thread-1' },
      { label: '运行状态', value: 'failed' },
      { label: '事项 ID', value: 'item-1' }
    ]
  )
  assert.deepEqual(botRunFacts({ run_id: 'run-1' }), [{ label: '运行 ID', value: 'run-1' }])
})

test('运行结果不会把对象字符串化或回显机器信封', () => {
  assert.equal(
    botRunResultView({ kind: 'dispatch', status: 'completed', result: { foo: 'bar' } }),
    null
  )
  assert.equal(
    botRunResultView({
      kind: 'dispatch',
      status: 'completed',
      result: { envelope: { schema: 'plane-agent-result.v1' } }
    }),
    null
  )
  const view = botRunResultView({
    kind: 'dispatch',
    status: 'completed',
    result: {
      summary: JSON.stringify({
        schema: 'plane-agent-result.v1',
        answer: '已完成巡检。'
      })
    }
  })
  assert.deepEqual(view, { label: '结果摘要', text: '已完成巡检。', tone: 'neutral' })
})

test('运行结果中的未确认 outputs 路径与事项列表使用同一规则', () => {
  const view = botRunResultView({
    kind: 'dispatch',
    status: 'completed',
    result: { summary: '已写入outputs/run.md。' }
  })
  assert.equal(view.text, '已写入outputs/run.md。')
  assert.deepEqual(view.unverifiedPaths, ['outputs/run.md'])
})
