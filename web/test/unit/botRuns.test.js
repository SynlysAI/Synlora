import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  botAutomationBoundary,
  botAutomationBoundaryNote,
  botAutomationNeedsPlane,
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
  assert.match(botAutomationBoundaryNote('LOOK_AROUND'), /只产出建议/)
})

test('只有声明 Plane 角色或工具档位的 Bot 才需要接入工作区', () => {
  assert.equal(botUsesPlane({ bot: { capabilities: { roles: [], requires_tools: [] } } }), false)
  assert.equal(botUsesPlane({ bot: { capabilities: { roles: [], requires_tools: ['research.read'] } } }), true)
  assert.equal(
    botUsesPlane({ bot: { capabilities: { roles: ['research.topic_patrol'], requires_tools: ['research.read'] } } }),
    true
  )
})
