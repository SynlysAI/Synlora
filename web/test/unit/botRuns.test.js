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
  assert.equal(canRerunBotRun({ status: 'failed', kind: 'memory_upkeep' }), false)
})

test('未接入 Plane 的空巡检显示为无效，有范围且无变化才显示无变化', () => {
  const planeInstance = {
    bot: { capabilities: { roles: ['research.topic_patrol'] } }
  }
  const planeProjection = {
    identity: { has_plane_capabilities: true, requires_plane_workspace: true }
  }
  const invalid = {
    kind: 'look_around',
    status: 'completed',
    result: { findings: [] }
  }
  assert.equal(isInvalidBotLookAround(invalid, planeInstance, planeProjection), true)
  assert.deepEqual(botRunResultView(invalid, planeInstance, planeProjection), {
    label: '巡检无效',
    text: '未接入 Plane 工作区，本次没有有效检查范围。',
    tone: 'warning'
  })

  const unchanged = {
    ...invalid,
    plane_workspace_id: 'workspace-1'
  }
  assert.equal(isInvalidBotLookAround(unchanged, planeInstance, planeProjection), false)
  assert.deepEqual(botRunResultView(unchanged, planeInstance, planeProjection), {
    label: '无变化',
    text: '本次回看窗口内没有发生变化的科研链。',
    tone: 'neutral'
  })

  const genericInstance = { bot: { capabilities: { roles: [] } } }
  assert.equal(isInvalidBotLookAround(invalid, genericInstance, null), false)
  assert.deepEqual(botRunResultView(invalid, genericInstance, null), {
    label: '无变化',
    text: '本次巡检没有发现需要处理的内容。',
    tone: 'neutral'
  })

  const boundPlaneInstance = {
    ...planeInstance,
    plane_workspace: { workspace_id: 'workspace-1' }
  }
  assert.equal(isInvalidBotLookAround(invalid, boundPlaneInstance, planeProjection), true)
})

test('未绑定的 Plane 能力投影暂停自动化', () => {
  const instance = {
    bot: { capabilities: { roles: ['research.topic_patrol'] } }
  }
  const projection = { identity: { requires_plane_workspace: true } }
  assert.equal(botAutomationNeedsPlane(instance, projection), true)
  assert.equal(
    botAutomationNeedsPlane(
      { ...instance, plane_workspace: { workspace_id: 'workspace-1' } },
      projection
    ),
    false
  )
})

test('自动化阻塞原因来自服务端投影与存量开关，不把暂停误报为已启用', () => {
  const base = {
    memory_enabled: true,
    memory_upkeep_enabled: true,
    look_around_enabled: false,
    bot: { capabilities: { roles: ['research.topic_patrol'] } }
  }
  const ready = { automation: { run_block: { available: true, reason: '' } } }
  assert.equal(botAutomationBoundary(base, { kind: 'SCHEDULE' }, ready), '')
  assert.equal(
    botAutomationBoundary(base, { kind: 'LOOK_AROUND' }, ready),
    '未开启四处看看'
  )
  assert.equal(
    botAutomationBoundary(
      base,
      { kind: 'SCHEDULE' },
      { automation: { run_block: { available: false, reason: '无值守尚未获批准' } } }
    ),
    '无值守尚未获批准'
  )
  assert.equal(
    botAutomationBoundary(
      base,
      { kind: 'SCHEDULE' },
      { automation: { run_block: { available: false, reason: '实例当前不可运行' } } }
    ),
    '实例当前不可运行'
  )
  assert.equal(
    botAutomationBoundary(
      base,
      { kind: 'SCHEDULE' },
      { automation: { run_block: { available: false, reason: '等待接入 Plane' } } }
    ),
    '等待接入 Plane'
  )
  assert.match(botAutomationBoundaryNote('LOOK_AROUND'), /只产出带依据的发现/)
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

test('运行结果只有未确认产物路径时保留警告', () => {
  const view = botRunResultView({
    status: 'completed',
    result: {
      artifact: {
        kind: 'PROJECT_FILE',
        path: 'outputs/legacy.md'
      }
    }
  })
  assert.deepEqual(view.unverifiedPaths, ['outputs/legacy.md'])
  assert.equal(view.artifacts, undefined)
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

test('运行结果中的结构化项目路径只进入未确认警告', () => {
  const view = botRunResultView({
    status: 'completed',
    result: {
      artifact: {
        kind: 'PROJECT_FILE',
        path: 'docs/legacy.md'
      }
    }
  })
  assert.deepEqual(view.artifacts || [], [])
  assert.deepEqual(view.unverifiedPaths, ['docs/legacy.md'])
})
