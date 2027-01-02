import assert from 'node:assert/strict'
import test from 'node:test'

import {
  botChatComposerState,
  botChatFindings,
  botChatMessage,
  botChatShouldPoll,
  botItemUnverifiedPaths,
  botReadableItemSummary,
  botUnverifiedOutputPaths
} from '../../src/utils/botChat.js'

test('完成轮次把报告正文作为可渲染正文，短摘要作为结论行', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '已生成本周周报草稿。',
    result: {
      envelope: {
        summary: '忽略旧摘要',
        report: { markdown: '## 本周完成\n\n- 完成对照实验' }
      }
    }
  })
  assert.equal(message.body, '## 本周完成\n\n- 完成对照实验')
  assert.equal(message.conclusion, '已生成本周周报草稿。')
  assert.equal(message.text, '')
  assert.equal(message.tone, 'success')
})

test('没有报告正文时把摘要按 markdown 渲染，不再重复成纯文本', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '## 巡检结论\n\n| 链 | 状态 |\n| --- | --- |\n| 链 A | 正常 |'
  })
  assert.equal(message.text, '')
  assert.equal(message.conclusion, '')
  assert.match(message.body, /\| 链 A \| 正常 \|/)
})

test('摘要过长或与正文相同时不显示结论行', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: 'x'.repeat(200),
    result: { envelope: { report: { markdown: '## 正文' } } }
  })
  assert.equal(message.conclusion, '')
  assert.equal(message.body, '## 正文')

  const same = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '## 正文',
    result: { envelope: { report: { markdown: '## 正文' } } }
  })
  assert.equal(same.conclusion, '')
})

test('发现归一为标题、描述、分类与依据，不暴露置信度', () => {
  const item = {
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '巡检完成。',
    result: {
      envelope: {
        findings: [
          {
            title: '中期报告材料即将逾期',
            description: '阶段 S2 要求 3 项，已就绪 2 项。',
            category: 'overdue_submission',
            confidence: 0.82,
            evidence_refs: ['stage:2f3a9c7e']
          },
          { title: '未知分类', category: 'mystery', confidence: 0.1, evidence_refs: [] },
          { description: '没有标题的发现被丢弃' }
        ]
      }
    }
  }
  const findings = botChatFindings(item)
  assert.equal(findings.length, 2)
  assert.equal(findings[0].title, '中期报告材料即将逾期')
  assert.equal(findings[0].categoryLabel, '逾期未交')
  assert.equal(findings[0].evidence.items[0].label, '科研链阶段')
  assert.equal(findings[1].categoryLabel, '')
  assert.equal('confidence' in findings[0], false)

  const message = botChatMessage(item)
  assert.equal(message.findings.length, 2)
  assert.equal(message.evidence, null)
})

test('四处看看完成轮次显示为发现而不是可执行建议', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    source: 'LOOK_AROUND',
    summary: '发现一项风险。',
    result: {
      kind: 'finding',
      envelope: {
        findings: [
          {
            title: '阶段材料缺失',
            description: 'S2 阶段缺少对照材料。',
            evidence_refs: ['stage:2f3a9c7e']
          }
        ]
      }
    }
  })
  assert.equal(message.label, '发现')
  assert.equal(message.tone, 'muted')
  assert.equal(message.findings.length, 1)
})

test('结果信封即使写在摘要文本里也不直接暴露机器 JSON', () => {
  const envelope = {
    schema: 'plane-agent-result.v1',
    run_id: 'bot:example',
    status: 'completed',
    answer: '已完成文件摘要，并给出可读操作步骤。'
  }
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: JSON.stringify(envelope)
  })
  assert.equal(message.body, envelope.answer)
  assert.equal(message.text, '')
  assert.doesNotMatch(message.body, /plane-agent-result/)
})

test('报告正文里的机器 JSON 也不能进入回答正文', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '已完成。',
    result: {
      envelope: {
        schema: 'plane-agent-result.v1',
        report: {
          markdown: JSON.stringify({
            schema: 'plane-agent-result.v1',
            secret: 'internal-json'
          })
        }
      }
    }
  })
  assert.equal(message.body, '已完成。')
  assert.equal(message.text, '')
  assert.doesNotMatch(JSON.stringify(message), /internal-json/)
})

test('事项列表摘要不直接展示机器 JSON', () => {
  const summary = botReadableItemSummary({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: JSON.stringify({
      schema: 'plane-agent-result.v1',
      answer: '已完成文件摘要。'
    })
  })
  assert.equal(summary, '已完成文件摘要。')
})

test('未经文件服务确认的相对交付路径标记为未确认', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '交付文件已输出到 `outputs/指南.md`，请查收。'
  })
  assert.deepEqual(message.unverifiedPaths, ['outputs/指南.md'])
  assert.deepEqual(botUnverifiedOutputPaths('见 outputs/a.md 和 outputs/b.md'), [
    'outputs/a.md',
    'outputs/b.md'
  ])
})

test('只有相对路径的结果对象也进入未确认警告', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '已生成结果。',
    result: {
      artifact: {
        kind: 'PROJECT_FILE',
        path: 'outputs/legacy.md'
      }
    }
  })
  assert.deepEqual(message.artifacts, [])
  assert.deepEqual(message.unverifiedPaths, ['outputs/legacy.md'])
})

test('没有发现时用事项依据兜底', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '已完成。',
    evidence_refs: ['task:2f3a9c7e']
  })
  assert.equal(message.evidence.total, 1)
  assert.equal(message.evidence.items[0].label, '科研任务')
})

test('运行中的轮次阻止下一条消息越过上下文', () => {
  assert.deepEqual(botChatComposerState([{ status: 'IN_PROGRESS' }]), {
    disabled: true,
    reason: '上一条消息仍在处理中，完成后可以继续。'
  })
  assert.equal(botChatComposerState([{ status: 'CLOSED' }]).disabled, false)
  assert.equal(botChatShouldPoll([{ status: 'IN_PROGRESS' }]), true)
  assert.equal(botChatShouldPoll([{ status: 'NEEDS_YOU' }]), false)
})

test('待回答轮次只给纯文本提示，不渲染正文', () => {
  const message = botChatMessage({ status: 'NEEDS_YOU', summary: '需要你确认是否升级预警' })
  assert.equal(message.text, '需要你确认是否升级预警')
  assert.equal(message.body, '')
  assert.equal(message.tone, 'attention')
})

test('失败轮次把关闭说明保留为用户可见回复', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'failed',
    summary: '运行失败',
    close_note: 'Plane 授权不可用'
  })
  assert.equal(message.text, '运行失败\n\nPlane 授权不可用')
  assert.equal(message.body, '')
  assert.equal(message.tone, 'danger')
})

test('未能启动的轮次直接展示稳定错误码，不伪装成普通失败', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'failed',
    start_failed: true,
    error_code: 'chat_model_not_found',
    summary: '运行创建失败'
  })
  assert.equal(message.label, '未能启动')
  assert.equal(message.tone, 'danger')
  assert.match(message.text, /运行未能启动：chat_model_not_found/)
  assert.match(message.text, /已有输入和材料未改动/)
  assert.equal(message.body, '')
})

test('带围栏或前缀的信封仍按正文展示，空信封不回显 JSON', () => {
  const answer = '已完成文件摘要。'
  const fenced = `结果如下：\n\`\`\`json\n${JSON.stringify({
    schema: 'plane-agent-result.v1',
    answer
  })}\n\`\`\``
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: fenced
  })
  assert.equal(message.body, answer)
  assert.doesNotMatch(message.body, /plane-agent-result/)

  const empty = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: `\`\`\`json\n${JSON.stringify({
      schema: 'plane-agent-result.v1',
      findings: []
    })}\n\`\`\``
  })
  assert.equal(empty.body, '')
  assert.doesNotMatch(empty.text, /plane-agent-result/)
  const summary = botReadableItemSummary({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: `前缀 ${JSON.stringify({ schema: 'plane-agent-result.v1' })}`
  })
  assert.doesNotMatch(summary, /plane-agent-result/)
})

test('只有 kind=finding 的历史摘要也能识别为发现', () => {
  const item = {
    source: 'LOOK_AROUND',
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '',
    result: { kind: 'finding' }
  }
  assert.equal(botReadableItemSummary(item), '已生成只读发现。')
  assert.equal(botChatMessage(item).label, '发现')
})

test('事件自动化产生的只读发现显示为发现', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    source: 'EVENT',
    summary: '发现一项风险。',
    result: {
      kind: 'finding',
      envelope: {
        findings: [
          {
            title: '阶段逾期',
            description: 'S2 阶段已超过计划完成时间。',
            evidence_refs: ['stage:2f3a9c7e']
          }
        ]
      }
    }
  })
  assert.equal(message.label, '发现')
})

test('中文相邻与句末标点下的 outputs 路径完整标记，并合并摘要与正文', () => {
  assert.deepEqual(botUnverifiedOutputPaths('已写入outputs/a.md，路径：outputs/b.md。'), [
    'outputs/a.md',
    'outputs/b.md'
  ])
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '说明见 outputs/summary.md',
    result: { envelope: { report: { markdown: '正文见 outputs/report.md。' } } }
  })
  assert.deepEqual(message.unverifiedPaths, ['outputs/summary.md', 'outputs/report.md'])
  assert.deepEqual(
    botItemUnverifiedPaths({
      summary: JSON.stringify({
        schema: 'plane-agent-result.v1',
        summary: '见 outputs/item.md'
      })
    }),
    ['outputs/item.md']
  )
})

test('结构化相对路径在对话入口规范为未确认警告且不生成产物', () => {
  const message = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '',
    result: {
      artifact: {
        kind: 'PROJECT_FILE',
        path: './outputs/legacy.md'
      }
    }
  })
  assert.deepEqual(message.artifacts, [])
  assert.deepEqual(message.unverifiedPaths, ['outputs/legacy.md'])

  const docsMessage = botChatMessage({
    status: 'CLOSED',
    closed_reason: 'completed',
    summary: '',
    result: {
      artifact: {
        kind: 'PROJECT_FILE',
        path: 'docs/legacy.md'
      }
    }
  })
  assert.deepEqual(docsMessage.unverifiedPaths, ['docs/legacy.md'])
  assert.deepEqual(
    botItemUnverifiedPaths({
      result: { artifact: { kind: 'PROJECT_FILE', path: './outputs/legacy.md' } }
    }),
    ['outputs/legacy.md']
  )
})
