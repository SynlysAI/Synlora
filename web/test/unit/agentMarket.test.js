import assert from 'node:assert/strict'
import test from 'node:test'

import {
  categoryLabel,
  capabilityCounts,
  buildManifestFromForm,
  manifestToForm,
  manifestEquals
} from '../../src/utils/agentMarket.js'

test('categoryLabel 回落到通用', () => {
  assert.equal(categoryLabel('research'), '研究')
  assert.equal(categoryLabel('unknown'), '通用')
})

test('capabilityCounts 只列非零项，只读预置只给「只读」', () => {
  assert.deepEqual(
    capabilityCounts({ tools: [{ slug: 'a' }], skills: [], subagents: [{ slug: 'x' }], knowledges: 2 }),
    [
      { key: 'tools', label: '工具', value: 1 },
      { key: 'subagents', label: '子智能体', value: 1 },
      { key: 'knowledges', label: '知识库', value: 2 }
    ]
  )
  assert.deepEqual(capabilityCounts({ readonly: true, tools: [{ slug: 'plane_x' }] }), [
    { key: 'readonly', label: '只读', value: null }
  ])
  assert.deepEqual(capabilityCounts(null), [])
})

test('manifestToForm → buildManifestFromForm 往返一致（含定时参数与提示）', () => {
  const manifest = {
    schema: 'synlora-agent-manifest.v1',
    surfaces: ['chat', 'schedule'],
    task: { roles: [], requires_tools: ['research.read'], result_kind: 'report' },
    schedule: {
      scope: 'workspace',
      default: { every: 'weekly', at: '08:00', timezone: 'Asia/Shanghai', weekday: 1 },
      params_schema: {
        type: 'object',
        properties: { lookback_days: { type: 'integer', minimum: 1, default: 7, title: '回看天数' } },
        required: ['lookback_days'],
        additionalProperties: false
      }
    },
    entry_hints: [{ page_kinds: ['research_chain'], label: '巡检本课题的进度风险' }]
  }
  const form = manifestToForm(manifest, { superadmin: true })
  assert.equal(form.schedule, true)
  assert.equal(form.scheduleForm.every, 'weekly')
  assert.deepEqual(form.scheduleForm.params, [{ name: 'lookback_days', title: '回看天数', type: 'integer', default: 7, required: true }])
  const rebuilt = buildManifestFromForm(form)
  // minimum 是 schema 约束，表单不保留；其余字段一致
  assert.equal(rebuilt.surfaces.join(','), 'chat,schedule')
  assert.equal(rebuilt.schedule.default.weekday, 1)
  assert.equal(rebuilt.schedule.params_schema.properties.lookback_days.type, 'integer')
  assert.equal(rebuilt.schedule.params_schema.properties.lookback_days.default, 7)
  assert.deepEqual(rebuilt.schedule.params_schema.required, ['lookback_days'])
  assert.deepEqual(rebuilt.entry_hints, manifest.entry_hints)
})

test('关闭定时入口后不输出 task / schedule', () => {
  const form = manifestToForm({ surfaces: ['chat', 'schedule'], task: {}, schedule: { default: { every: 'daily', at: '09:00' } } }, { superadmin: true })
  form.schedule = false
  const rebuilt = buildManifestFromForm(form)
  assert.deepEqual(rebuilt.surfaces, ['chat'])
  assert.equal('schedule' in rebuilt, false)
  assert.equal('task' in rebuilt, false)
})

test('非 superadmin 看不到定时入口；空提示被丢弃', () => {
  const form = manifestToForm({ surfaces: ['schedule'], task: {}, schedule: { default: { every: 'daily', at: '08:00' } } }, { superadmin: false })
  assert.equal(form.schedule, false)
  form.hints.push({ page_kinds: ['research_chain'], label: '   ' })
  form.hints.push({ page_kinds: [], label: '有文案但没页面' })
  const rebuilt = buildManifestFromForm(form)
  assert.equal('entry_hints' in rebuilt, false)
})

test('manifestEquals 忽略键顺序', () => {
  assert.equal(manifestEquals({ a: 1, b: { c: 2, d: 3 } }, { b: { d: 3, c: 2 }, a: 1 }), true)
  assert.equal(manifestEquals({ a: 1 }, { a: 2 }), false)
  assert.equal(manifestEquals(null, null), true)
})
