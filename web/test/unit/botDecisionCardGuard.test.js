import assert from 'node:assert/strict'
import { mock, test } from 'node:test'
import { readFileSync } from 'node:fs'

import { createRenderer, h, nextTick, ref } from 'vue'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'

const makeNode = (type) => {
  const node = { type, children: [], props: {}, style: {}, parent: null, text: '', value: '' }
  node.focus = () => {}
  node.addEventListener = () => {}
  return node
}

const renderer = createRenderer({
  createElement: makeNode,
  createText(text) {
    return { ...makeNode('text'), text }
  },
  createComment(text) {
    return { ...makeNode('comment'), text }
  },
  insert(child, parent, anchor = null) {
    child.parent = parent
    const index = anchor ? parent.children.indexOf(anchor) : -1
    if (index < 0) parent.children.push(child)
    else parent.children.splice(index, 0, child)
  },
  remove(child) {
    const index = child.parent?.children.indexOf(child) ?? -1
    if (index >= 0) child.parent.children.splice(index, 1)
  },
  setText(node, text) {
    node.text = text
  },
  setElementText(node, text) {
    node.text = text
    node.children = []
  },
  parentNode: (node) => node.parent,
  nextSibling: (node) => node.parent?.children[node.parent.children.indexOf(node) + 1] || null,
  patchProp(node, key, _oldValue, value) {
    node.props[key] = value
  }
})

const find = (node, predicate) => {
  if (predicate(node)) return node
  for (const child of node.children || []) {
    const match = find(child, predicate)
    if (match) return match
  }
  return undefined
}

const findAll = (node, predicate, matches = []) => {
  if (predicate(node)) matches.push(node)
  for (const child of node.children || []) findAll(child, predicate, matches)
  return matches
}

const textContent = (node) =>
  [node.text, ...(node.children || []).map((child) => textContent(child))].join('')

const findButton = (host, text) =>
  find(host, (node) => node.type === 'button' && textContent(node).includes(text))

const loadDecisionCard = async () => {
  const source = readFileSync(
    new URL('../../src/components/bots/BotDecisionCard.vue', import.meta.url),
    'utf8'
  )
  const compiled = compileScript(parse(source).descriptor, {
    id: 'bot-decision-card-guard-test',
    inlineTemplate: true
  }).content
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'bot-decision-card-guard-test',
        resolveId(id) {
          if (id === 'virtual:bot-decision-card-guard-test') return `\0${id}`
        },
        load(id) {
          if (id === '\0virtual:bot-decision-card-guard-test') return compiled
        }
      }
    ]
  })
  const { default: BotDecisionCard } = await server.ssrLoadModule(
    'virtual:bot-decision-card-guard-test'
  )
  return { BotDecisionCard, server }
}

const approvalItem = (expiresAt) => ({
  item_id: 'item-expiring',
  status: 'NEEDS_YOU',
  decision: {
    kind: 'approval',
    can_answer: true,
    run_id: 'run-1',
    created_at: '2026-12-30T10:00:00Z',
    expires_at: expiresAt,
    tool: { name: 'execute', args_preview: '写入实验记录' }
  }
})

const questionItem = ({ runId, createdAt, expiresAt }) => ({
  item_id: 'item-round',
  status: 'NEEDS_YOU',
  decision: {
    kind: 'question',
    can_answer: true,
    run_id: runId,
    created_at: createdAt,
    expires_at: expiresAt,
    questions: [
      {
        question_id: 'q-pick',
        question: '选一个',
        multi_select: false,
        allow_other: false,
        options: [
          { key: 'a', label: '甲' },
          { key: 'b', label: '乙' }
        ]
      },
      {
        question_id: 'q-skip',
        question: '可跳过',
        multi_select: false,
        allow_other: false,
        options: [{ key: 'c', label: '丙' }]
      }
    ]
  }
})

test('未过期的决策点击后发出回答', async () => {
  const { BotDecisionCard, server } = await loadDecisionCard()
  let app
  try {
    const answers = []
    const host = makeNode('root')
    app = renderer.createApp(() =>
      h(BotDecisionCard, {
        item: approvalItem(new Date(Date.now() + 60 * 60 * 1000).toISOString()),
        onAnswer: (payload) => answers.push(payload)
      })
    )
    app.mount(host)
    await nextTick()

    const allow = findButton(host, '允许')
    assert.ok(allow, '未过期时应可提交')
    allow.props.onClick()
    await nextTick()
    assert.deepEqual(answers, [{ approved: true }])
  } finally {
    app?.unmount()
    await server.close()
  }
})

test('决策已过期但到期定时器未触发时，提交不再发出', async () => {
  const { BotDecisionCard, server } = await loadDecisionCard()
  let app
  try {
    const answers = []
    mock.timers.enable({ apis: ['setTimeout', 'Date'], now: Date.parse('2026-12-30T10:00:00Z') })
    const base = Date.now()
    const itemRef = ref(approvalItem(new Date(base + 60 * 60 * 1000).toISOString()))
    const host = makeNode('root')
    app = renderer.createApp(() =>
      h(BotDecisionCard, {
        item: itemRef.value,
        onAnswer: (payload) => answers.push(payload)
      })
    )
    app.mount(host)
    await nextTick()

    const allow = findButton(host, '允许')
    assert.ok(allow, '未过期时应可提交')
    const staleClick = allow.props.onClick

    itemRef.value = approvalItem(new Date(base + 200).toISOString())
    await nextTick()

    mock.timers.setTime(base + 400)
    await nextTick()
    staleClick()
    await nextTick()
    assert.deepEqual(answers, [], '真实时间已过期时不得再提交')

    mock.timers.tick(1000)
    await nextTick()
    assert.match(textContent(host), /决策已过期/)
    assert.equal(findButton(host, '允许'), undefined)
  } finally {
    app?.unmount()
    mock.timers.reset()
    await server.close()
  }
})

test('同一事项换一轮决策时清空上一轮的答案与跳过状态', async () => {
  const { BotDecisionCard, server } = await loadDecisionCard()
  let app
  try {
    const answers = []
    const now = Date.now()
    const itemRef = ref(
      questionItem({
        runId: 'run-round-1',
        createdAt: '2026-12-30T10:00:00Z',
        expiresAt: new Date(now + 60 * 60 * 1000).toISOString()
      })
    )
    const host = makeNode('root')
    app = renderer.createApp(() =>
      h(BotDecisionCard, {
        item: itemRef.value,
        onAnswer: (payload) => answers.push(payload)
      })
    )
    app.mount(host)
    await nextTick()

    const firstOption = find(host, (node) => node.type === 'input' && node.props.type === 'radio')
    firstOption.props.onChange({ target: { checked: true } })
    await nextTick()
    const skipButtons = findAll(
      host,
      (node) => node.type === 'button' && textContent(node).includes('跳过')
    )
    assert.equal(skipButtons.length, 2, '每个问题各有一个跳过入口')
    skipButtons[1].props.onClick()
    await nextTick()
    assert.equal(findButton(host, '提交回答').props.disabled, false)
    assert.ok(findButton(host, '取消跳过'))

    itemRef.value = questionItem({
      runId: 'run-round-2',
      createdAt: '2026-12-30T11:00:00Z',
      expiresAt: new Date(now + 2 * 60 * 60 * 1000).toISOString()
    })
    await nextTick()
    await nextTick()

    assert.equal(findButton(host, '提交回答').props.disabled, true, '上一轮答案不得沿用')
    assert.equal(findButton(host, '取消跳过'), undefined, '上一轮跳过状态不得沿用')
    const optionAfter = find(host, (node) => node.type === 'input' && node.props.type === 'radio')
    assert.equal(optionAfter.props.checked, false)
    assert.deepEqual(answers, [])
  } finally {
    app?.unmount()
    await server.close()
  }
})
