import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { createRenderer, h, nextTick, ref } from 'vue'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'

globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} }
globalThis.document = {
  documentElement: { classList: { add() {}, remove() {} } },
  getElementsByTagName: () => [],
  visibilityState: 'visible'
}
globalThis.window = { addEventListener() {}, removeEventListener() {} }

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

const textContent = (node) =>
  [node.text, ...(node.children || []).map((child) => textContent(child))].join('')

const findButton = (host, text) =>
  find(host, (node) => node.type === 'button' && textContent(node).includes(text))

const loadTool = async () => {
  const source = readFileSync(
    new URL('../../src/components/ToolCallingResult/tools/BotItemTool.vue', import.meta.url),
    'utf8'
  )
  const decisionSource = readFileSync(
    new URL('../../src/components/bots/BotDecisionCard.vue', import.meta.url),
    'utf8'
  )
  const decisionComponent = compileScript(parse(decisionSource).descriptor, {
    id: 'bot-item-tool-decision-card',
    inlineTemplate: true
  }).content
  const toolRegistryPath = fileURLToPath(
    new URL('../../src/components/ToolCallingResult/toolRegistry.js', import.meta.url)
  )
  const compiled = compileScript(parse(source).descriptor, {
    id: 'bot-item-tool-test',
    inlineTemplate: true
  }).content.replace(/'\.\.\/toolRegistry'/g, JSON.stringify(toolRegistryPath))
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    optimizeDeps: { noDiscovery: true, include: [] },
    plugins: [
      {
        name: 'bot-item-tool-api-mock',
        enforce: 'pre',
        resolveId(id) {
          if (
            id === 'virtual:bot-api-mock' ||
            id === '@/apis/bot_api' ||
            /(^|\/)apis\/bot_api(\.js)?(\?.*)?$/.test(id)
          ) {
            return '\0virtual:bot-api-mock'
          }
        },
        load(id) {
          if (id === '\0virtual:bot-api-mock') return 'export const botApi = {}'
        }
      },
      {
        name: 'bot-item-tool-test',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-item-tool-test') return `\0${id}`
          if (
            id === '@/components/bots/BotDecisionCard.vue' ||
            id.endsWith('/src/components/bots/BotDecisionCard.vue')
          ) {
            return '\0virtual:bot-item-tool-decision-card'
          }
        },
        load(id) {
          if (id === '\0virtual:bot-item-tool-test') return compiled
          if (id === '\0virtual:bot-item-tool-decision-card') return decisionComponent
        }
      }
    ]
  })
  const { default: BotItemTool } = await server.ssrLoadModule('virtual:bot-item-tool-test')
  const { botApi } = await server.ssrLoadModule('virtual:bot-api-mock')
  return { BotItemTool, botApi, server }
}

const mountTool = (BotItemTool, toolCall, sharedItems = null) => {
  const host = makeNode('root')
  const app = renderer.createApp(() => h(BotItemTool, { toolCall }))
  if (sharedItems) {
    app.provide('botDecisionItems', sharedItems)
    app.provide('botDecisionSession', () => 'thread-1')
    app.provide('writeBotDecisionItem', (value) => {
      if (!value?.item_id) return
      const next = new Map(sharedItems.value)
      next.set(String(value.item_id), value)
      sharedItems.value = next
    })
  }
  app.component('RouterLink', {
    props: { to: { type: [String, Object], default: '' } },
    setup: (props) => () => h('a', { href: String(props.to || '') }, '查看事项')
  })
  app.mount(host)
  return { app, host }
}

const toolCallWith = (result) => ({
  name: 'bot_await',
  tool_call_result: { content: JSON.stringify(result) }
})

test('待你处理的事项在轮次内展示决策卡，回答后按真实状态收敛', async () => {
  const { BotItemTool, botApi, server } = await loadTool()
  let app
  try {
    const calls = []
    botApi.answer = async (itemId, payload) => {
      calls.push([itemId, payload])
      return {
        item_id: itemId,
        instance_id: 'inst-1',
        status: 'CLOSED',
        closed_reason: 'completed',
        decision: null
      }
    }
    const sharedItems = ref(new Map())
    const { app: mounted, host } = mountTool(
      BotItemTool,
      toolCallWith({
        status: 'ok',
        item_id: 'item-1',
        instance_id: 'inst-1',
        item_status: 'NEEDS_YOU',
        decision: {
          kind: 'approval',
          can_answer: true,
          expires_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
          tool: { name: 'execute', args_preview: '写入实验记录' }
        }
      }),
      sharedItems
    )
    app = mounted
    await nextTick()

    const allow = findButton(host, '允许')
    assert.ok(allow, '应展示决策卡')
    assert.match(textContent(host), /待你处理/)

    allow.props.onClick()
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()

    assert.deepEqual(calls, [['item-1', { approved: true }]])
    assert.equal(findButton(host, '允许'), undefined, '回答后不再展示决策卡')
    assert.match(textContent(host), /已完成/)
    assert.equal(sharedItems.value.get('item-1')?.status, 'CLOSED', '回答结果写回共享状态')
  } finally {
    app?.unmount()
    await server.close()
  }
})

test('工具失败与缺事项都显式失败，不停在读取中', async () => {
  const { BotItemTool, server } = await loadTool()
  let app
  try {
    const failed = mountTool(
      BotItemTool,
      toolCallWith({ status: 'error', code: 'bot_run_not_found', message: '运行不存在' })
    )
    app = failed.app
    await nextTick()
    assert.match(textContent(failed.host), /读取 Bot 事项失败：运行不存在/)
    assert.equal(findButton(failed.host, '允许'), undefined)
    app.unmount()

    const missing = mountTool(BotItemTool, toolCallWith({ status: 'ok', run_id: 'run-1' }))
    app = missing.app
    await nextTick()
    assert.match(textContent(missing.host), /未返回 Bot 事项/)
    assert.doesNotMatch(textContent(missing.host), /正在读取 Bot 事项/)
  } finally {
    app?.unmount()
    await server.close()
  }
})

test('没有结果时显示读取中，结果无法解析或调用失败时显式失败', async () => {
  const { BotItemTool, server } = await loadTool()
  let app
  try {
    const pending = mountTool(BotItemTool, { name: 'bot_await' })
    app = pending.app
    await nextTick()
    assert.match(textContent(pending.host), /正在读取 Bot 事项/)
    app.unmount()

    const projected = mountTool(BotItemTool, { name: 'bot_await', status: 'pending' })
    app = projected.app
    await nextTick()
    assert.match(textContent(projected.host), /本次调用没有返回结果/)
    assert.doesNotMatch(textContent(projected.host), /正在读取 Bot 事项/)
    app.unmount()

    const unparsable = mountTool(BotItemTool, {
      name: 'bot_await',
      status: 'success',
      tool_call_result: { content: 'not-json' }
    })
    app = unparsable.app
    await nextTick()
    assert.match(textContent(unparsable.host), /Bot 事项结果无法解析/)
    app.unmount()

    const empty = mountTool(BotItemTool, {
      name: 'bot_await',
      status: 'success',
      tool_call_result: { content: '' }
    })
    app = empty.app
    await nextTick()
    assert.match(textContent(empty.host), /本次调用没有返回 Bot 事项/)
    app.unmount()

    const failed = mountTool(BotItemTool, {
      name: 'bot_await',
      status: 'error',
      error_message: '运行已取消'
    })
    app = failed.app
    await nextTick()
    assert.match(textContent(failed.host), /读取 Bot 事项失败：运行已取消/)
  } finally {
    app?.unmount()
    await server.close()
  }
})

test('只有状态的工具结果补读完整事项后展示决策卡', async () => {
  const { BotItemTool, botApi, server } = await loadTool()
  let app
  try {
    const calls = []
    botApi.getItem = async (itemId) => {
      calls.push(itemId)
      return {
        item_id: itemId,
        instance_id: 'inst-1',
        status: 'NEEDS_YOU',
        title: '补充实验说明',
        decision: {
          kind: 'question',
          can_answer: true,
          expires_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
          questions: [
            {
              question_id: 'q1',
              question: '选一个',
              multi_select: false,
              allow_other: false,
              options: [{ key: 'a', label: '甲' }]
            }
          ]
        }
      }
    }
    const { app: mounted, host } = mountTool(BotItemTool, {
      name: 'bot_status',
      status: 'success',
      tool_call_result: {
        content: JSON.stringify({
          status: 'ok',
          run_id: 'run-1',
          item_id: 'item-1',
          item_status: 'NEEDS_YOU'
        })
      }
    })
    app = mounted
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()

    assert.deepEqual(calls, ['item-1'])
    assert.ok(findButton(host, '提交回答'), '补读后应展示决策卡')
  } finally {
    app?.unmount()
    await server.close()
  }
})

test('线程级面板的事项优先于工具快照', async () => {
  const { BotItemTool, server } = await loadTool()
  let app
  try {
    const sharedItems = ref(
      new Map([
        [
          'item-1',
          {
            item_id: 'item-1',
            instance_id: 'inst-1',
            status: 'CLOSED',
            closed_reason: 'completed',
            decision: null
          }
        ]
      ])
    )
    const { app: mounted, host } = mountTool(
      BotItemTool,
      toolCallWith({
        status: 'ok',
        item_id: 'item-1',
        instance_id: 'inst-1',
        item_status: 'NEEDS_YOU',
        decision: {
          kind: 'approval',
          can_answer: true,
          expires_at: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
          tool: { name: 'execute' }
        }
      }),
      sharedItems
    )
    app = mounted
    await nextTick()

    assert.equal(findButton(host, '允许'), undefined, '共享状态已关闭时不再展示决策卡')
    assert.match(textContent(host), /已完成/)
  } finally {
    app?.unmount()
    await server.close()
  }
})
