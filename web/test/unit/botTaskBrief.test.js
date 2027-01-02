import assert from 'node:assert/strict'
import test from 'node:test'

import {
  taskBriefCollaboration,
  taskBriefDefaults,
  taskBriefLoadedIntent,
  taskBriefResolvePayload,
  taskBriefSummary
} from '../../src/utils/botTaskBrief.js'

const form = {
  selection: {
    scope: { relation_modes: ['responsible'], object_ids: ['chain-1'] },
    target: {
      provider: 'plane',
      kind: 'periodic_report',
      object_id: 'report-1',
      version: 'report-v1'
    },
    delivery: { kind: 'DOMAIN_OBJECT' },
    declared_capabilities: [{ capability_id: 'plane.report.save_draft', version: '1' }],
    params: { lookback_days: 7 }
  },
  time_window: {
    fields: [
      { key: 'lookback_days', type: 'integer', default: 14 },
      { key: 'grace_days', type: 'integer', default: 2 }
    ]
  }
}

test('表单默认值保留服务端选择并只补声明默认参数', () => {
  const draft = taskBriefDefaults(form)
  assert.deepEqual(draft.scope, {
    relation_modes: ['responsible'],
    object_ids: ['chain-1']
  })
  assert.equal(draft.target.object_id, 'report-1')
  assert.deepEqual(draft.params, { lookback_days: 7, grace_days: 2 })
  assert.deepEqual(draft.declared_capabilities, [
    { capability_id: 'plane.report.save_draft', version: '1' }
  ])
})

test('目录加载只回填未编辑的意图，不覆盖迟到响应前的输入', async () => {
  const editor = { intent: '', briefCollaborationDirty: false }
  let release
  const delayedResponse = new Promise((resolve) => {
    release = resolve
  })
  const lateIntent = delayedResponse.then((response) =>
    taskBriefLoadedIntent(editor, response.intent)
  )
  editor.intent = '用户新输入'
  editor.briefCollaborationDirty = true
  release({ intent: '已保存意图' })
  assert.equal(await lateIntent, '用户新输入')
  assert.equal(
    taskBriefLoadedIntent({ intent: '', briefCollaborationDirty: false }, '已保存意图'),
    '已保存意图'
  )
})

test('预览请求只包含白名单字段，不带未解析的交付引用泄漏', () => {
  const payload = taskBriefResolvePayload(taskBriefDefaults(form))
  assert.deepEqual(payload.scope, {
    relation_modes: ['responsible'],
    object_ids: ['chain-1']
  })
  assert.equal(payload.target.provider, 'plane')
  assert.deepEqual(payload.delivery, { kind: 'DOMAIN_OBJECT' })
  assert.deepEqual(payload.params, { lookback_days: 7, grace_days: 2 })
  assert.equal('input_schema' in payload, false)
})

test('提交协作请求采用服务端已解析的目标与交付引用', () => {
  const draft = taskBriefDefaults(form)
  const preview = {
    selection: {
      scope: { relation_modes: ['responsible'] },
      declared_capabilities: [{ capability_id: 'plane.report.save_draft', version: '1' }]
    },
    target: {
      selected: {
        provider: 'plane',
        kind: 'periodic_report',
        object_id: 'report-1',
        version: 'report-v2',
        label: '年度报告'
      }
    },
    delivery: {
      resolved: {
        delivery: {
          provider: 'plane',
          kind: 'DOMAIN_OBJECT',
          object_id: 'report-1',
          version: 'report-v2'
        }
      }
    }
  }
  assert.deepEqual(taskBriefCollaboration(preview, draft, { intent: ' 生成摘要 ' }), {
    intent: '生成摘要',
    scope: { relation_modes: ['responsible'] },
    target: {
      provider: 'plane',
      kind: 'periodic_report',
      object_id: 'report-1',
      version: 'report-v2'
    },
    delivery: {
      provider: 'plane',
      kind: 'DOMAIN_OBJECT',
      object_id: 'report-1',
      version: 'report-v2'
    },
    declared_capabilities: [{ capability_id: 'plane.report.save_draft', version: '1' }]
  })
})

test('确认摘要只使用服务端标签与已解析引用', () => {
  const preview = {
    scope: {
      options: [{ key: 'responsible', label: '我负责' }],
      resolved: { available: true, object_count: 3 }
    },
    selection: { scope: { relation_modes: ['responsible'] } },
    target: { selected: { label: '年度报告' } },
    delivery: {
      kinds: [{ kind: 'DOMAIN_OBJECT', label: '已有业务对象' }],
      resolved: {
        available: true,
        delivery: { kind: 'DOMAIN_OBJECT' }
      }
    },
    write_policy: {
      items: [{ selected: true, title: '保存报告草稿' }]
    }
  }
  assert.equal(
    taskBriefSummary(preview, taskBriefDefaults(form), { intent: '生成摘要' }),
    '要交付：生成摘要；看哪些对象：我负责；目标：年度报告；结果去哪里：已有业务对象；写入边界：保存报告草稿'
  )
})
