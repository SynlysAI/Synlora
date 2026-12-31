import assert from 'node:assert/strict'
import test from 'node:test'
import {
  buildWeeklyReportDispatch,
  isWeeklyReportBot,
  resetWeeklyReportDispatch,
  weeklyReportDispatchDefaults
} from '../../src/utils/weeklyReportDispatch.js'

test('周报 Bot 的 Dock 动作默认保存草稿并允许显式提交', () => {
  assert.equal(
    isWeeklyReportBot({ bot: { capabilities: { roles: ['research.weekly_report'] } } }),
    true
  )
  assert.equal(
    isWeeklyReportBot({ bot: { capabilities: { roles: ['research.topic_patrol'] } } }),
    false
  )
  assert.deepEqual(buildWeeklyReportDispatch(weeklyReportDispatchDefaults()), {
    params: { action: 'save_draft' },
    error: ''
  })
  assert.deepEqual(buildWeeklyReportDispatch({ action: 'submit' }), {
    params: { action: 'submit' },
    error: ''
  })
})

test('周期纠正要求确定来源与目标，作废只要求来源', () => {
  assert.match(
    buildWeeklyReportDispatch({ action: 'change_period', source_period_key: '2026-W52' }).error,
    /目标周期/
  )
  assert.deepEqual(
    buildWeeklyReportDispatch({
      action: 'change_period',
      source_period_key: '2026-w52',
      target_period_key: '2026-w51',
      reason: '误选周期'
    }),
    {
      params: {
        action: 'change_period',
        source_period_key: '2026-W52',
        target_period_key: '2026-W51',
        reason_code: 'WRONG_PERIOD',
        reason: '误选周期'
      },
      error: ''
    }
  )
  assert.deepEqual(buildWeeklyReportDispatch({ action: 'void', source_period_key: '2026-W52' }), {
    params: {
      action: 'void',
      source_period_key: '2026-W52',
      reason_code: 'OTHER'
    },
    error: ''
  })
  assert.match(
    buildWeeklyReportDispatch({
      action: 'change_period',
      source_period_key: '2026-W52',
      target_period_key: '2026-W52'
    }).error,
    /不能与来源周期相同/
  )
})

test('发送成功后清空周期输入但保留当前动作', () => {
  const state = {
    action: 'void',
    source_period_key: '2026-W52',
    target_period_key: '',
    reason: '重复'
  }
  resetWeeklyReportDispatch(state)
  assert.deepEqual(state, {
    action: 'void',
    source_period_key: '',
    target_period_key: '',
    reason: ''
  })
})
