import assert from 'node:assert/strict'
import test from 'node:test'

import { createRenderer, h, nextTick, ref } from 'vue'
import { createServer } from 'vite'
import { compileScript, parse } from 'vue/compiler-sfc'
import { readFileSync } from 'node:fs'

const makeNode = (type) => {
  const node = { type, children: [], props: {}, style: {}, parent: null, text: '', value: '' }
  node.focus = () => {
    node.focused = true
  }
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

test('已关闭事项深链自动展开分组与运行过程', async () => {
  const source = readFileSync(
    new URL('../../src/components/bots/BotItemsPanel.vue', import.meta.url),
    'utf8'
  )
  const { descriptor } = parse(source)
  const component = compileScript(descriptor, {
    id: 'bot-items-deep-link-test',
    inlineTemplate: true
  }).content.replace('@/apis/bot_api', 'virtual:bot-api-mock')
  const decisionSource = readFileSync(
    new URL('../../src/components/bots/BotDecisionCard.vue', import.meta.url),
    'utf8'
  )
  const decisionComponent = compileScript(parse(decisionSource).descriptor, {
    id: 'bot-decision-card-test',
    inlineTemplate: true
  }).content
  const timelineSource = readFileSync(
    new URL('../../src/components/bots/BotTimeline.vue', import.meta.url),
    'utf8'
  )
  const timelineComponent = compileScript(parse(timelineSource).descriptor, {
    id: 'bot-timeline-test',
    inlineTemplate: true
  }).content
  const artifactListComponent = `
    import { h } from 'vue'
    export default {
      props: { artifacts: { type: Array, default: () => [] } },
      setup(props) {
        return () =>
          props.artifacts?.length
            ? h('div', { class: 'artifact-list-stub' }, props.artifacts.map((item) => item.title).join(','))
            : null
      }
    }
  `
  const executionDetailsComponent = `
    import { h } from 'vue'
    export default {
      props: { detail: { type: Object, default: null } },
      setup(props) {
        return () =>
          props.detail
            ? h('div', { class: 'execution-details-stub' }, props.detail.run?.status_label || '等待执行')
            : null
      }
    }
  `
  const notificationResolutionComponent = `
    import { h } from 'vue'
    export default {
      props: { resolution: { type: Object, default: null }, title: { type: String, default: '' } },
      setup(props) {
        return () =>
          props.resolution
            ? h('div', { class: 'notification-resolution-stub' }, props.title)
            : null
      }
    }
  `
  const server = await createServer({
    server: { middlewareMode: true, hmr: false },
    appType: 'custom',
    plugins: [
      {
        name: 'bot-items-deep-link-api-mock',
        enforce: 'pre',
        resolveId(id) {
          if (
            id === 'virtual:bot-api-mock' ||
            id === '@/apis/bot_api' ||
            id.endsWith('/src/apis/bot_api.js')
          ) {
            return '\0virtual:bot-api-mock'
          }
        },
        load(id) {
          if (id === '\0virtual:bot-api-mock') return 'export const botApi = {}'
        }
      },
      {
        name: 'bot-items-deep-link-test',
        enforce: 'pre',
        resolveId(id) {
          if (id === 'virtual:bot-decision-card-test') return `\0${id}`
          if (id === 'virtual:bot-timeline-test') return `\0${id}`
          if (id === 'virtual:bot-artifact-list-test') return `\0${id}`
          if (id === 'virtual:bot-execution-details-test') return `\0${id}`
          if (id === 'virtual:bot-notification-resolution-test') return `\0${id}`
          if (
            id === '@/components/bots/BotDecisionCard.vue' ||
            id.endsWith('/src/components/bots/BotDecisionCard.vue')
          ) {
            return '\0virtual:bot-decision-card-test'
          }
          if (
            id === '@/components/bots/BotTimeline.vue' ||
            id.endsWith('/src/components/bots/BotTimeline.vue')
          ) {
            return '\0virtual:bot-timeline-test'
          }
          if (
            id === '@/components/bots/BotArtifactList.vue' ||
            id.endsWith('/src/components/bots/BotArtifactList.vue')
          ) {
            return '\0virtual:bot-artifact-list-test'
          }
          if (
            id === '@/components/bots/BotExecutionDetails.vue' ||
            id.endsWith('/src/components/bots/BotExecutionDetails.vue')
          ) {
            return '\0virtual:bot-execution-details-test'
          }
          if (
            id === '@/components/bots/BotNotificationResolution.vue' ||
            id.endsWith('/src/components/bots/BotNotificationResolution.vue')
          ) {
            return '\0virtual:bot-notification-resolution-test'
          }
        },
        load(id) {
          if (id === '\0virtual:bot-decision-card-test') return decisionComponent
          if (id === '\0virtual:bot-timeline-test') return timelineComponent
          if (id === '\0virtual:bot-artifact-list-test') return artifactListComponent
          if (id === '\0virtual:bot-execution-details-test') return executionDetailsComponent
          if (id === '\0virtual:bot-notification-resolution-test') {
            return notificationResolutionComponent
          }
        }
      },
      {
        name: 'bot-items-deep-link-test-sfc',
        resolveId(id) {
          if (id === 'virtual:bot-items-deep-link-test') return `\0${id}`
        },
        load(id) {
          if (id === '\0virtual:bot-items-deep-link-test') return component
        }
      }
    ]
  })

  let app
  try {
    const { default: BotItemsPanel } = await server.ssrLoadModule(
      'virtual:bot-items-deep-link-test'
    )
    const { botApi } = await server.ssrLoadModule('virtual:bot-api-mock')
    const item = {
      item_id: 'item-closed',
      title: '已完成的巡检',
      status: 'CLOSED',
      closed_reason: 'completed',
      source: 'DISPATCH',
      summary: '合成巡检结果',
      created_at: '2026-12-27T00:00:00Z',
      updated_at: '2026-12-27T00:01:00Z',
      run: { run_id: 'run-1' },
      decision: null
    }
    const noRunItem = {
      ...item,
      item_id: 'item-no-run',
      title: '无运行的关闭事项',
      run: null
    }
    botApi.listItems = async () => ({ items: [item, noRunItem] })
    botApi.getItem = async () => item
    botApi.itemEvents = async () => ({
      events: [{ type: 'item.closed', payload: { closed_reason: 'completed' } }]
    })
    botApi.getItemExecutionDetail = async () => ({
      item_id: 'item-closed',
      run: { run_id: 'run-1', status_label: '已完成' },
      attempts: []
    })
    botApi.getItemNotificationSettings = async () => ({
      available: false,
      reason: '通知目录暂时不可用。',
      current: { recipients: null, escalation: null }
    })

    const host = makeNode('root')
    const panelRef = ref(null)
    app = renderer.createApp(() =>
      h(BotItemsPanel, {
        ref: panelRef,
        instance: { instance_id: 'bot-1' },
        canManage: true,
        focusItemId: 'item-closed'
      })
    )
    app.mount(host)
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()

    const closedToggle = find(
      host,
      (node) => node.type === 'button' && textContent(node).includes('已关闭')
    )
    assert.equal(String(closedToggle.props['aria-expanded']), 'true')
    const article = find(
      host,
      (node) => node.type === 'article' && textContent(node).includes('已完成的巡检')
    )
    assert.ok(article)
    const runToggle = find(
      article,
      (node) => node.type === 'button' && textContent(node) === '收起过程'
    )
    assert.equal(String(runToggle.props['aria-expanded']), 'true')
    assert.match(textContent(article), /item\.closed/)
    await panelRef.value.reload()
    await nextTick()
    const runToggleAfterReload = find(
      host,
      (node) => node.type === 'article' && textContent(node).includes('已完成的巡检')
    )
    assert.equal(
      String(
        find(
          runToggleAfterReload,
          (node) => node.type === 'button' && textContent(node) === '收起过程'
        ).props['aria-expanded']
      ),
      'true'
    )
    app.unmount()
    const focusItemId = ref('')
    const reactiveHost = makeNode('root')
    app = renderer.createApp({
      setup: () => () =>
        h(BotItemsPanel, {
          instance: { instance_id: 'bot-1' },
          canManage: true,
          focusItemId: focusItemId.value
        })
    })
    app.mount(reactiveHost)
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()
    assert.equal(
      String(
        find(reactiveHost, (node) => node.type === 'button' && textContent(node).includes('已关闭'))
          .props['aria-expanded']
      ),
      'false'
    )
    assert.equal(
      find(
        reactiveHost,
        (node) => node.type === 'article' && textContent(node).includes('已完成的巡检')
      ),
      undefined
    )
    focusItemId.value = 'item-closed'
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()
    const focusedArticle = find(
      reactiveHost,
      (node) => node.type === 'article' && textContent(node).includes('已完成的巡检')
    )
    assert.ok(focusedArticle)
    assert.equal(
      String(
        find(focusedArticle, (node) => node.type === 'button' && textContent(node) === '收起过程')
          .props['aria-expanded']
      ),
      'true'
    )
    focusItemId.value = 'item-no-run'
    await nextTick()
    const noRunArticle = find(
      reactiveHost,
      (node) => node.type === 'article' && textContent(node).includes('无运行的关闭事项')
    )
    assert.ok(noRunArticle)
    assert.equal(
      find(
        noRunArticle,
        (node) => node.type === 'button' && ['收起过程', '运行过程'].includes(textContent(node))
      ),
      undefined
    )
    assert.equal(
      find(noRunArticle, (node) => node.props.class === 'run-detail'),
      undefined
    )
    app.unmount()
    const openItem = {
      ...item,
      item_id: 'item-open',
      title: '待处理的巡检',
      status: 'NEEDS_YOU',
      closed_reason: null,
      run: { run_id: 'run-open' },
      decision: {
        kind: 'approval',
        tool: { name: 'execute' },
        expires_at: new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString()
      }
    }
    botApi.listItems = async () => ({ items: [openItem] })
    botApi.getItem = async () => openItem
    botApi.itemEvents = async () => ({ events: [] })
    let answerCalls = 0
    botApi.answer = async () => {
      answerCalls += 1
      return {
        ...openItem,
        status: 'CLOSED',
        closed_reason: 'cancelled'
      }
    }
    const closeHost = makeNode('root')
    app = renderer.createApp({
      setup: () => () =>
        h(BotItemsPanel, {
          instance: { instance_id: 'bot-1' },
          canManage: true,
          focusItemId: 'item-open'
        })
    })
    app.mount(closeHost)
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()
    assert.equal(
      find(closeHost, (node) => node.type === 'button' && textContent(node).includes('已关闭')),
      undefined
    )
    const openArticle = find(
      closeHost,
      (node) => node.type === 'article' && textContent(node).includes('待处理的巡检')
    )
    assert.ok(openArticle)
    const rejectButton = find(
      openArticle,
      (node) => node.type === 'button' && textContent(node).includes('拒绝')
    )
    rejectButton.props.onClick()
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()
    assert.equal(answerCalls, 1)
    assert.ok(
      find(
        closeHost,
        (node) => node.type === 'article' && textContent(node).includes('待处理的巡检')
      )
    )
    const closedToggleAfterAnswer = find(
      closeHost,
      (node) => node.type === 'button' && textContent(node).includes('已关闭')
    )
    assert.ok(closedToggleAfterAnswer)
    assert.equal(String(closedToggleAfterAnswer.props['aria-expanded']), 'true')

    app.unmount()
    const questionItem = {
      ...openItem,
      item_id: 'item-question',
      title: '补充实验说明',
      decision: {
        kind: 'question',
        expires_at: openItem.decision.expires_at,
        questions: [
          {
            question_id: 'free-text',
            question: '还有哪些需要补充？',
            multi_select: false,
            allow_other: true,
            options: []
          }
        ]
      }
    }
    botApi.listItems = async () => ({ items: [questionItem] })
    botApi.getItem = async () => questionItem
    botApi.itemEvents = async () => ({ events: [] })
    const questionHost = makeNode('root')
    app = renderer.createApp(() =>
      h(BotItemsPanel, {
        instance: { instance_id: 'bot-1' },
        canManage: true
      })
    )
    app.mount(questionHost)
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()
    const freeTextInput = find(
      questionHost,
      (node) => node.type === 'input' && node.props.placeholder === '其他（可选）'
    )
    assert.ok(freeTextInput, '无预设选项的问题也应渲染可填写的补充输入框')

    app.unmount()
    const blockedItem = {
      ...questionItem,
      item_id: 'item-blocked',
      decision: {
        kind: 'question',
        expires_at: questionItem.decision.expires_at,
        can_answer: false,
        blocked_reason: 'not_requester'
      }
    }
    botApi.listItems = async () => ({ items: [blockedItem] })
    const blockedHost = makeNode('root')
    app = renderer.createApp(() =>
      h(BotItemsPanel, {
        instance: { instance_id: 'bot-1' },
        canManage: true
      })
    )
    app.mount(blockedHost)
    await nextTick()
    await new Promise((resolve) => setTimeout(resolve, 0))
    await nextTick()
    assert.match(textContent(blockedHost), /只允许发起本次运行的用户处理/)
    assert.ok(
      find(
        blockedHost,
        (node) => node.type === 'h2' && textContent(node).includes('等待发起人处理')
      )
    )
    assert.equal(
      find(
        blockedHost,
        (node) => node.type === 'button' && textContent(node).includes('提交回答')
      ),
      undefined
    )
  } finally {
    app?.unmount()
    await server.close()
  }
})
