import assert from 'node:assert/strict'
import test, { after, before } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'

let server
let TaskBriefFields
let ArtifactCard

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../..', import.meta.url)),
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  ;({ default: TaskBriefFields } = await server.ssrLoadModule(
    '/src/components/bots/BotTaskBriefFields.vue'
  ))
  ;({ default: ArtifactCard } = await server.ssrLoadModule(
    '/src/components/bots/BotArtifactCard.vue'
  ))
})

after(async () => {
  await server?.close()
})

test('任务简报表单按服务端五节渲染，并保留不可用原因', async () => {
  const form = {
    scope: {
      available: true,
      options: [
        { key: 'responsible', label: '我负责', description: '由我负责的对象。' },
        { key: 'mentor', label: '我指导', description: '当前有效指导关系。' }
      ],
      resolved: null
    },
    target: {
      available: false,
      reason_code: 'target_not_required',
      reason: '当前能力不要求目标。',
      groups: [],
      selected: null
    },
    delivery: {
      available: true,
      kinds: [
        {
          kind: 'DOMAIN_OBJECT',
          label: '已有业务对象',
          description: '交付到已解析的领域对象。',
          available: false,
          reason_code: 'target_required',
          reason: '领域对象交付需要先选择目标。',
          fields: []
        }
      ],
      resolved: null
    },
    time_window: {
      available: true,
      fields: [
        {
          key: 'lookback_days',
          label: '回看天数',
          description: '',
          type: 'integer',
          required: false,
          choices: [],
          minimum: 1,
          maximum: 30
        }
      ]
    },
    write_policy: {
      available: true,
      items: [
        {
          capability_id: 'plane.report.save_draft',
          version: '1',
          title: '保存报告草稿',
          description: '目录提供的说明。',
          action_key: 'report.save_draft',
          available: true,
          policy: { label: '接受提案后执行', reason: '仍需资源 Owner 授权。' },
          risk: 'medium',
          reversible: true,
          required_confirmation_rules: [],
          input_fields: [
            {
              key: 'body_markdown',
              label: '正文',
              type: 'string',
              required: true,
              choices: []
            }
          ]
        },
        {
          capability_id: 'plane.retired',
          version: '1',
          title: '已停用能力',
          description: '不应静默消失。',
          action_key: 'retired',
          available: false,
          reason_code: 'capability_unavailable',
          reason: '能力当前不可用。',
          policy: { label: '接受提案后执行' },
          risk: 'high',
          reversible: false,
          required_confirmation_rules: [],
          input_fields: []
        }
      ]
    }
  }
  const modelValue = {
    scope: { relation_modes: ['responsible'], object_ids: [] },
    target: null,
    delivery: null,
    declared_capabilities: [],
    params: { lookback_days: 7 }
  }
  const app = createSSRApp({
    render: () =>
      h(TaskBriefFields, {
        form,
        modelValue,
        preview: null
      })
  })
  const html = await renderToString(app)
  for (const label of [
    '范围',
    '目标',
    '交付',
    '时间窗与运行参数',
    '写入策略',
    '我负责',
    '当前能力不要求目标。',
    '领域对象交付需要先选择目标。',
    '回看天数',
    '保存报告草稿',
    '已停用能力',
    '能力当前不可用。'
  ]) {
    assert.match(html, new RegExp(label))
  }
  assert.match(html, /该能力需要的输入/)
  assert.doesNotMatch(html, /research\.weekly_report|chain_task|catalog_secret/)
})

test('产物卡只渲染真实可用动作并使用完整可访问名称', async () => {
  const app = createSSRApp({
    render: () =>
      h(ArtifactCard, {
        artifact: {
          key: 'plane:PROJECT_FILE:art-1@v1',
          title: 'report.md',
          kindLabel: '项目文件',
          project: '示例项目',
          location: 'docs/report.md',
          access: '项目成员',
          version: 'v1',
          updatedAt: '2027-01-02T00:00:00Z',
          availabilityLabel: '可访问',
          unavailableReason: '',
          openUrl: 'https://plane.example/files/art-1',
          downloadUrl: 'https://plane.example/files/art-1/download',
          reference: 'plane://artifacts/art-1'
        }
      })
  })
  const html = await renderToString(app)
  assert.match(html, /aria-label="打开项目文件：report\.md"/)
  assert.match(html, /aria-label="下载项目文件：report\.md"/)
  assert.match(html, /aria-label="复制项目文件引用：report\.md"/)
  assert.match(html, /rel="noopener noreferrer"/)
  assert.match(html, /示例项目/)
  assert.match(html, /docs\/report\.md/)
})

test('失效产物显示不可访问且不渲染打开和下载链接', async () => {
  const app = createSSRApp({
    render: () =>
      h(ArtifactCard, {
        artifact: {
          key: 'plane:PROJECT_FILE:old@v1',
          title: 'old.md',
          kindLabel: '项目文件',
          project: '',
          location: 'docs/old.md',
          access: '',
          version: 'v1',
          updatedAt: '',
          availabilityLabel: '已不可访问',
          unavailableReason: '文件已删除或权限已收回',
          openUrl: '',
          downloadUrl: '',
          reference: 'plane://artifacts/old'
        }
      })
  })
  const html = await renderToString(app)
  assert.match(html, /已不可访问/)
  assert.match(html, /文件已删除或权限已收回/)
  assert.doesNotMatch(html, /aria-label="打开/)
  assert.doesNotMatch(html, /aria-label="下载/)
  assert.match(html, /aria-label="复制项目文件引用：old\.md"/)
})
