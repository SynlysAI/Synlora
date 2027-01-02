import { createApp, h } from 'vue'
import { createPinia } from 'pinia'
import { createMemoryHistory, createRouter } from 'vue-router'
import Antd from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
import '@/assets/css/main.css'
import BotsView from '@/views/BotsView.vue'
import { botApi } from '@/apis/bot_api'
import { workbenchProjection } from './botWorkbenchProjection.js'

const params = new URLSearchParams(window.location.search)
const scenario = params.get('scenario') || 'normal'
const emptyTab = params.get('empty') || ''
const initialTab = params.get('tab') === 'active' ? 'active' : 'needs'
const theme = params.get('theme') === 'dark' ? 'dark' : 'light'
document.documentElement.dataset.theme = theme
if (theme === 'dark') document.documentElement.classList.add('dark')

const now = '2026-12-27T10:05:00+08:00'
const clone = (value) => JSON.parse(JSON.stringify(value))

const makeBot = (id, name, key, purpose, counts, status = 'ACTIVE', extra = {}) => ({
  instance_id: id,
  bot_slug: id,
  visibility: 'team',
  status,
  can_manage: true,
  display: { name, avatar: { kind: 'builtin', key } },
  counts,
  approval_mode: 'default',
  memory_enabled: true,
  automation_state: 'approved',
  last_activity_at: now,
  bot: {
    purpose,
    approval: 'default',
    capabilities: {
      roles: ['research.topic_patrol'],
      requires_tools: ['research.read'],
      result_kind: 'findings'
    }
  },
  ...extra
})

const bots =
  scenario === 'no-bots'
    ? []
    : [
        makeBot(
          'bot-1',
          '课题巡检',
          'patrol-owl',
          '定时巡检回看窗口内有事件的研究链，输出带证据的进度风险。',
          {
            needs_you: scenario === 'empty' && emptyTab === 'needs' ? 0 : 21,
            in_progress: scenario === 'empty' && emptyTab === 'active' ? 0 : 2,
            suggested: 0,
            planned: 0
          }
        ),
        makeBot(
          'bot-2',
          '科研链审查',
          'review-fox',
          '在阶段评审前检查材料是否齐全，只给出审查意见与提案。',
          {
            needs_you: scenario === 'empty' ? 0 : 1,
            in_progress: scenario === 'empty' ? 0 : 0,
            suggested: 2,
            planned: 0
          }
        ),
        makeBot(
          'bot-3',
          '试剂预警',
          'data-octopus',
          '检查临期与低库存试剂，整理成可核对的预警建议。',
          { needs_you: 0, in_progress: 0, suggested: 0, planned: 0 },
          'PAUSED'
        )
      ]

const needsItems = Array.from(
  { length: scenario === 'empty' ? 0 : 21 },
  (_item, index) => ({
    item_id: `item-needs-${index + 1}`,
    instance_id: index % 3 === 0 ? 'bot-2' : 'bot-1',
    status: 'NEEDS_YOU',
    source: index % 4 === 0 ? 'SCHEDULE' : 'DISPATCH',
    title: `阶段 S${index + 1} 出现需要确认的风险`,
    summary: 'Bot 已对比研究链阶段与任务记录，需要你确认下一步如何处理。',
    intent: '检查阶段风险',
    done_means: '每条风险都附研究链或任务证据',
    requester: { kind: 'user', uid: 'u-1', label: '李同学' },
    decision: {
      kind: index % 2 === 0 ? 'approval' : 'question',
      tool: { name: 'plane_add_comment', args_preview: 'issue=2f3a9c7e' },
      questions: [{ question: '是否升级为预警并通知导师？' }],
      expires_at: '2030-01-01T00:00:00Z'
    },
    created_at: now,
    updated_at: new Date(Date.UTC(2026, 11, 27, 2, 0, 0) - index * 60000).toISOString()
  })
)

const activeItems =
  scenario === 'empty'
    ? []
    : [
        {
          item_id: 'item-active-1',
          instance_id: 'bot-1',
          status: 'IN_PROGRESS',
          source: 'DISPATCH',
          title: '巡检本课题的进度风险',
          summary: '正在对比研究链阶段与任务记录，完成后会把发现写进事项。',
          intent: '巡检本课题的进度风险',
          done_means: '每条风险都附研究链或任务证据',
          requester: { kind: 'user', uid: 'u-1', label: '李同学' },
          run: { run_id: 'run-active', thread_id: 'thread-active', status: 'running' },
          created_at: now,
          updated_at: now
        },
        {
          item_id: 'item-active-2',
          instance_id: 'bot-2',
          status: 'IN_PROGRESS',
          source: 'SCHEDULE',
          title: '每日巡检：回看 7 天内有事件的链',
          summary: '今天的巡检已开始，目前没有需要人工处理的阻塞。',
          intent: '每日巡检',
          requester: { kind: 'user', uid: 'u-1', label: '系统' },
          run: { run_id: 'run-active-2', thread_id: 'thread-active-2', status: 'running' },
          created_at: now,
          updated_at: now
        }
      ]

const state = {
  bots,
  needsItems,
  activeItems,
  failOverview: scenario === 'error',
  failOverviewOnce: false,
  overviewCalls: 0,
  filteredCalls: 0,
  router: null
}

const pageOf = (all, cursor) => {
  const start = cursor ? Number(String(cursor).replace('cursor-', '')) : 0
  const pageSize = 20
  const page = all.slice(start, start + pageSize)
  const next = start + pageSize < all.length ? `cursor-${start + pageSize}` : null
  return { items: clone(page), next_cursor: next }
}

botApi.listInstances = async () => ({
  instances: clone(state.bots),
  projections: state.bots.map((bot) => workbenchProjection(bot)),
  plane_account_linked: true
})
botApi.getInstance = async (instanceId) => {
  const found = state.bots.find((bot) => bot.instance_id === instanceId)
  if (!found) throw { message: 'Bot 不存在' }
  return clone(found)
}
botApi.getWorkbenchProjection = async (instanceId) => {
  const found = state.bots.find((bot) => bot.instance_id === instanceId)
  if (!found) throw { message: 'Bot 不存在' }
  return { projections: [workbenchProjection(found)] }
}
botApi.listOverviewItems = async ({ status, cursor } = {}) => {
  state.overviewCalls += 1
  if (state.failOverview) throw { message: '跨 Bot 动态暂时不可用' }
  if (state.failOverviewOnce) {
    state.failOverviewOnce = false
    throw { message: '跨 Bot 动态暂时不可用' }
  }
  if (scenario === 'filtered-empty' && status !== 'IN_PROGRESS') {
    state.filteredCalls += 1
    return {
      items: [],
      next_cursor: state.filteredCalls <= 6 ? `cursor-filtered-${state.filteredCalls}` : null
    }
  }
  return pageOf(status === 'IN_PROGRESS' ? state.activeItems : state.needsItems, cursor)
}
botApi.listItems = async () => ({
  items: clone([...state.needsItems.slice(0, 2), ...state.activeItems])
})
botApi.listChat = async () => ({ items: clone(state.activeItems) })
botApi.getItem = async (itemId) => {
  const found = [...state.needsItems, ...state.activeItems].find(
    (item) => item.item_id === itemId
  )
  if (!found) throw { message: '事项不存在' }
  return clone(found)
}
botApi.itemEvents = async () => ({ events: [] })
botApi.listAutomations = async () => ({ automations: [] })
botApi.listRuns = async () => ({ runs: [], next_cursor: null })
botApi.getMemory = async () => ({ instance_id: 'bot-1', content: '', revision: 1, revisions: [] })

const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/bots', component: BotsView },
    { path: '/bots/:instance_id', component: BotsView },
    { path: '/bots/archived', component: { template: '<div data-testid="bot-archived">已移除的 Bot</div>' } },
    {
      path: '/agent-manage',
      component: { template: '<div data-testid="agent-manage">智能体管理</div>' }
    },
    { path: '/agent', component: { template: '<div data-testid="agent">主对话</div>' } },
    { path: '/:pathMatch(.*)*', component: { template: '<div>other</div>' } }
  ]
})
state.router = router
await router.push(`/bots?tab=${initialTab}`)
await router.isReady()

window.__botFixture = state

const app = createApp({
  render: () => h('div', { class: 'fixture-root' }, [h(BotsView)])
})
app.use(createPinia())
app.use(router)
app.use(Antd)
app.mount('#app')
