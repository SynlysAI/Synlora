import assert from 'node:assert/strict'
import test from 'node:test'
import {
  applyScheduleAt,
  applyScheduleTimes,
  eventFilterFieldsFor,
  normalizeTimes,
  parseCommaList
} from '../../src/components/bots/botAutomationDraft.js'

test('自动化草稿可解析逗号列表并按最早时点归一', () => {
  assert.deepEqual(parseCommaList(' 08:00, 12:00 ,, 16:00 '), ['08:00', '12:00', '16:00'])
  assert.deepEqual(normalizeTimes(['20:00', '12:00', '12:00'], '08:00'), [
    '08:00',
    '12:00',
    '20:00'
  ])
})

test('修改主时间不会把输入重置为更早时点，清空多次触发恢复空数组', () => {
  const schedule = {
    every: 'workdays',
    at: '08:00',
    timezone: 'Asia/Shanghai',
    times: ['08:00', '12:00', '16:00', '20:00']
  }
  const later = applyScheduleAt(schedule, '13:00')
  assert.equal(later.at, '13:00')
  assert.deepEqual(later.times, ['13:00', '16:00', '20:00'])

  const empty = applyScheduleTimes(later, '')
  assert.equal(empty.at, '13:00')
  assert.deepEqual(empty.times, [])

  const added = applyScheduleTimes(empty, '09:00, 17:30')
  assert.equal(added.at, '09:00')
  assert.deepEqual(added.times, ['09:00', '13:00', '17:30'])
})

test('只展示事件 payload 实际携带的过滤字段', () => {
  const eventKeys = [
    { key: 'research_chain.task_updated', filters: ['chain_ids', 'project_ids', 'statuses'] },
    { key: 'reagent.alert_created', filters: ['project_ids', 'statuses', 'severity'] }
  ]
  const fields = [
    { key: 'chain_ids' },
    { key: 'project_ids' },
    { key: 'statuses' },
    { key: 'severity' }
  ]
  assert.deepEqual(
    eventFilterFieldsFor('research_chain.task_updated', eventKeys, fields).map((field) => field.key),
    ['chain_ids', 'project_ids', 'statuses']
  )
  assert.deepEqual(
    eventFilterFieldsFor('reagent.alert_created', eventKeys, fields).map((field) => field.key),
    ['project_ids', 'statuses', 'severity']
  )
})
