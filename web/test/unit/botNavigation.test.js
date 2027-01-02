import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

import {
  botManageQuery,
  botPanelFromQuery,
  botSettingsHref,
  botWorkbenchLinks,
  loadBotSettingsInstance,
  loadBotSettingsProjection,
  shouldRetryBotSettingsReadOnly,
  workspaceBotCreateHref
} from '../../src/utils/botNavigation.js'

const readSource = (path) => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8')

const sidebar = readSource('components/BotSidebarSection.vue')
const detail = readSource('views/BotsView.vue')
const overview = readSource('components/bots/BotOverview.vue')
const management = readSource('components/bots/BotListPanel.vue')
const layout = readSource('layouts/AppLayout.vue')
const createDialog = readSource('components/bots/BotCreateDialog.vue')
const workspaceManagement = readSource('components/bots/WorkspaceBotManagementList.vue')
const settings = readSource('views/BotSettingsView.vue')
const agentManagement = readSource('components/model-management/AgentManagePanel.vue')

test('Bot 侧栏只负责进入总览和具体实例', () => {
  assert.match(sidebar, /<RouterLink to="\/bots" class="bot-sidebar-title">常驻 Bot<\/RouterLink>/)
  assert.match(sidebar, /aria-controls="bot-sidebar-content"/)
  assert.doesNotMatch(sidebar, /bot-sidebar-create|bot-sidebar-refresh/)
})

test('归档恢复入口仍归属于智能体导航区域', () => {
  assert.match(layout, /activePaths: \['\/agent-manage', '\/bots'\]/)
})

test('归档路由不会被实例路由吞掉，兼容路径重定向到新入口', async () => {
  const routerSource = readSource('router/index.js')
  assert.match(routerSource, /path: '\/bots\/archived'[\s\S]*name: 'BotArchived'/)
  assert.match(routerSource, /path: '\/bot-templates',\s*redirect: '\/bots\/archived'/)

  const { createMemoryHistory, createRouter } = await import('vue-router')
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/bots/:instance_id?', name: 'Bots', component: { template: '<div />' } },
      { path: '/bots/archived', name: 'BotArchived', component: { template: '<div />' } },
      { path: '/bot-templates', redirect: '/bots/archived' }
    ]
  })
  assert.equal(router.resolve('/bots/archived').name, 'BotArchived')
  assert.equal(router.resolve('/bots/bot-1').name, 'Bots')
  await router.push('/bot-templates')
  assert.equal(router.currentRoute.value.path, '/bots/archived')
})

test('Bot 总览和管理页共用新建流程，并保留单一恢复入口', () => {
  assert.match(overview, /const CREATE_HREF = '\/agent-manage\?tab=bots&create=1'/)
  assert.doesNotMatch(overview, /一句话创建|\/bots\/archived|\/bot-templates/)
  assert.doesNotMatch(management, /从模板创建/)
  assert.equal((management.match(/to="\/bots\/archived"/g) || []).length, 1)
  assert.match(management, /已移除的 Bot/)
  assert.equal((management.match(/to="\/agent-manage\?tab=bots&create=1"/g) || []).length, 1)
  assert.match(createDialog, /to="\/market\?type=bot"/)
  assert.match(createDialog, /查看常驻 Bot 市场/)
})

test('Bot 详情使用共享主入口，并显式保留刷新与设置操作', () => {
  assert.doesNotMatch(detail, /返回智能体|回主对话|Bot 总览|overview-back/)
  assert.match(detail, /<BotWorkbenchNav/)
  assert.match(detail, /刷新 Bot/)
  assert.match(detail, /Bot 设置/)
  assert.match(detail, /运行技术详情/)
  assert.doesNotMatch(detail, /id="bot-inspector"|inspector-tabs|automation_state !== 'none'/)
})

test('旧 panel 深链归一到五个主入口，运行保留为技术详情', () => {
  assert.equal(botPanelFromQuery('items'), 'tasks')
  assert.equal(botPanelFromQuery('automations'), 'automations')
  assert.equal(botPanelFromQuery('memory'), 'memory')
  assert.equal(botPanelFromQuery('runs'), 'conversation')
  assert.equal(botPanelFromQuery('unknown'), 'conversation')
})

test('共享入口链接保留总览页签与工作区管理上下文', () => {
  const links = botWorkbenchLinks(
    { instance_id: 'bot-1', visibility: 'workspace' },
    {
      navigation: [
        { id: 'conversation', label: '对话', available: true },
        { id: 'tasks', label: '任务', available: true },
        { id: 'automations', label: '自动化', available: false },
        { id: 'memory', label: '记忆与资料', available: true },
        { id: 'settings', label: '设置', available: true }
      ],
      settings: { default_module: 'availability' }
    },
    { tab: 'active' }
  )
  assert.equal(links.find((entry) => entry.id === 'tasks').href.query.panel, 'items')
  assert.equal(links.find((entry) => entry.id === 'tasks').href.query.tab, 'active')
  assert.deepEqual(links.find((entry) => entry.id === 'settings').href, {
    path: '/bots/bot-1/settings/availability',
    query: { manage: '1', tab: 'active' }
  })
})

test('工作区入口携带显式管理上下文，非工作区实例不携带', () => {
  assert.deepEqual(botManageQuery({ visibility: 'workspace', can_manage: true }), { manage: '1' })
  assert.deepEqual(botManageQuery({ visibility: 'workspace', can_manage: false }), { manage: '1' })
  assert.deepEqual(botManageQuery({ visibility: 'personal', can_manage: true }), {})
  assert.deepEqual(botManageQuery({ visibility: 'team', can_manage: true }), {})
  assert.deepEqual(botManageQuery(null), {})
})

test('Bot 设置地址复用工作区显式管理上下文', () => {
  assert.deepEqual(
    botSettingsHref('bot-1', { visibility: 'workspace', can_manage: false }, 'workspace'),
    { path: '/bots/bot-1/settings/workspace', query: { manage: '1' } }
  )
  assert.deepEqual(
    botSettingsHref('bot-1', { visibility: 'personal', can_manage: true }, 'profile'),
    { path: '/bots/bot-1/settings/profile', query: {} }
  )
})

test('只有显式管理上下文收到 403 才回退只读', () => {
  assert.equal(shouldRetryBotSettingsReadOnly({ status: 403 }, true), true)
  assert.equal(shouldRetryBotSettingsReadOnly({ response: { status: 403 } }, true), true)
  assert.equal(shouldRetryBotSettingsReadOnly({ status: 404 }, true), false)
  assert.equal(shouldRetryBotSettingsReadOnly({ status: 403 }, false), false)
  assert.equal(shouldRetryBotSettingsReadOnly(null, true), false)
})

test('设置读取只在显式管理 403 后移除查询并重读只读', async () => {
  const calls = []
  let removals = 0
  const readOnly = { instance_id: 'bot-1', visibility: 'workspace', can_manage: false }
  const result = await loadBotSettingsInstance({
    instanceId: 'bot-1',
    manageContext: true,
    getInstance: async (instanceId, params) => {
      calls.push([instanceId, params])
      if (calls.length === 1) throw { response: { status: 403 } }
      return readOnly
    },
    removeManageContext: async () => {
      removals += 1
    }
  })
  assert.equal(result, readOnly)
  assert.deepEqual(calls, [
    ['bot-1', { manage: true }],
    ['bot-1', undefined]
  ])
  assert.equal(removals, 1)
})

test('设置读取的非 403 失败与无管理上下文失败都不回退', async () => {
  let removals = 0
  await assert.rejects(
    loadBotSettingsInstance({
      instanceId: 'bot-1',
      manageContext: true,
      getInstance: async () => {
        throw { status: 503 }
      },
      removeManageContext: async () => {
        removals += 1
      }
    }),
    (failure) => failure.status === 503
  )
  assert.equal(removals, 0)

  let reads = 0
  await assert.rejects(
    loadBotSettingsInstance({
      instanceId: 'bot-1',
      manageContext: false,
      getInstance: async () => {
        reads += 1
        throw { status: 403 }
      },
      removeManageContext: async () => {
        removals += 1
      }
    }),
    (failure) => failure.status === 403
  )
  assert.equal(reads, 1)
  assert.equal(removals, 0)
})

test('设置投影读取只在显式管理 403 后回退只读', async () => {
  const calls = []
  let removals = 0
  const result = await loadBotSettingsProjection({
    instanceId: 'bot-1',
    manageContext: true,
    getProjection: async (instanceId, params) => {
      calls.push([instanceId, params])
      if (calls.length === 1) throw { response: { status: 403 } }
      return { projections: [{ instance_id: 'bot-1', can_manage: false }] }
    },
    removeManageContext: async () => {
      removals += 1
    }
  })
  assert.equal(result.can_manage, false)
  assert.deepEqual(calls, [
    ['bot-1', { manage: true }],
    ['bot-1', { manage: false }]
  ])
  assert.equal(removals, 1)
})

test('设置页使用共享读取流程，缓存实例不能遮蔽加载失败', () => {
  assert.match(settings, /loadBotSettingsInstance\(/)
  assert.match(settings, /instance\.value = null\n\s{2}loading\.value = true/)
  assert.match(settings, /v-else-if="loadError"/)
  assert.doesNotMatch(settings, /loadError && !instance/)
})

test('工作区创建入口只在选定工作区后生成', () => {
  assert.equal(workspaceBotCreateHref(''), null)
  assert.equal(workspaceBotCreateHref('   '), null)
  assert.equal(workspaceBotCreateHref(null), null)
  assert.deepEqual(workspaceBotCreateHref('workspace-1'), {
    path: '/agent-manage',
    query: {
      tab: 'bots',
      create: '1',
      source: 'template',
      workspace_id: 'workspace-1'
    }
  })
})

test('工作区创建与生命周期入口复用管理流程并保留实时管理上下文', () => {
  assert.doesNotMatch(workspaceManagement, /\/market\?type=bot/)
  assert.equal((workspaceManagement.match(/:to="createHref"/g) || []).length, 2)
  assert.equal((workspaceManagement.match(/v-if="createHref"/g) || []).length, 2)
  assert.match(createDialog, /initialSourceMode/)
  assert.match(createDialog, /initialWorkspaceId/)
  assert.match(
    createDialog,
    /@media @phone-layout \{[\s\S]*\.template-library-link[\s\S]*min-height: @touch-target/
  )
  assert.match(management, /botSettingsHref\(/)
  assert.match(management, /instance\.can_share === true/)
  assert.match(management, /instance\.visibility === 'workspace' \? 'workspace' : 'lifecycle'/)
  assert.match(management, /role="group"/)
  assert.match(management, /@keydown\.enter\.self\.prevent/)
  assert.match(
    management,
    /const cardStatus[\s\S]*if \(botIsArchived\(instance\)\)[\s\S]*if \(instance\.status === 'INVALID'\)/
  )
  assert.match(
    workspaceManagement,
    /@media @phone-layout \{[\s\S]*\.header-actions \.btn,[\s\S]*min-height: @touch-target/
  )
  assert.match(agentManagement, /v-if="agent\.can_share === true"/)
})
