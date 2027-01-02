import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import test, { after, before } from 'node:test'
import { fileURLToPath } from 'node:url'

import { createSSRApp, h } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { createServer } from 'vite'

const readSource = (path) => readFileSync(new URL(`../../src/${path}`, import.meta.url), 'utf8')

let server
let WorkbenchNav

before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../..', import.meta.url)),
    server: { middlewareMode: true, hmr: false },
    appType: 'custom'
  })
  ;({ default: WorkbenchNav } = await server.ssrLoadModule(
    '/src/components/bots/BotWorkbenchNav.vue'
  ))
})

after(async () => {
  await server?.close()
})

test('共享导航只渲染服务端标记为可用的入口并保留文字', async () => {
  const entries = [
    { id: 'conversation', label: '对话', available: true, href: '/bots/bot-1' },
    {
      id: 'tasks',
      label: '任务',
      available: true,
      href: { path: '/bots/bot-1', query: { panel: 'items' } }
    },
    {
      id: 'automations',
      label: '自动化',
      available: false,
      reason_code: 'automation_not_declared',
      href: { path: '/bots/bot-1', query: { panel: 'automations' } }
    },
    { id: 'memory', label: '记忆与资料', available: true, href: '/bots/bot-1?panel=memory' },
    { id: 'settings', label: '设置', available: true, href: '/bots/bot-1/settings/profile' }
  ]
  const app = createSSRApp({
    render: () => h(WorkbenchNav, { entries, active: 'tasks' })
  })
  app.component('RouterLink', {
    props: ['to'],
    setup(props, { slots }) {
      return () =>
        h(
          'a',
          {
            href: typeof props.to === 'string' ? props.to : props.to.path
          },
          slots.default?.()
        )
    }
  })
  const html = await renderToString(app)
  assert.match(html, /对话/)
  assert.match(html, /任务/)
  assert.match(html, /记忆与资料/)
  assert.match(html, /设置/)
  assert.doesNotMatch(html, /自动化/)
  assert.doesNotMatch(html, /更多/)
  assert.match(html, /aria-current="page"[^>]*>任务/)
})

test('公共 Bot 组件不再复制角色前缀、工具档位映射或派发角色判断', () => {
  const commonFiles = [
    'views/BotsView.vue',
    'components/BotSidebarSection.vue',
    'components/bots/BotListPanel.vue',
    'components/bots/BotCreateDialog.vue',
    'components/bots/BotAutomationsPanel.vue',
    'components/bots/BotChatPanel.vue',
    'components/bots/BotArtifactCard.vue',
    'components/bots/BotArtifactList.vue',
    'components/bots/BotExecutionDetails.vue',
    'components/bots/BotMemoryPanel.vue',
    'components/bots/BotNotificationResolution.vue',
    'components/bots/BotNotificationSelector.vue',
    'components/bots/BotSettingsPanel.vue',
    'components/bots/BotTaskBriefFields.vue',
    'components/bots/BotWorkbenchNav.vue',
    'components/bots/BotRunsPanel.vue',
    'components/bots/BotWorkAgreement.vue',
    'utils/botRuns.js',
    'utils/botResultAdapter.js',
    'utils/botTaskBrief.js',
    'utils/botPresentation.js',
    'utils/botNavigation.js'
  ]
  for (const path of commonFiles) {
    const source = readSource(path)
    for (const pattern of [
      /research\.weekly_report/,
      /research\.topic_patrol/,
      /research\.experiment_watch/,
      /research_alert\./,
      /administrative\.gfz_patrol/,
      /PLANE_ROLE_PREFIXES/,
      /botUsesPlane/,
      /isWeeklyReportBot/,
      /ROLE_LABELS/,
      /TOOL_TIER_LABELS/
    ]) {
      assert.doesNotMatch(source, pattern, `${path} 仍包含 ${pattern}`)
    }
    if (!path.endsWith('BotAutomationsPanel.vue')) {
      assert.doesNotMatch(source, /reagent\./, `${path} 仍包含试剂角色/能力判断`)
    }
  }
  const automations = readSource('components/bots/BotAutomationsPanel.vue')
  assert.match(automations, /reagent\.alert_created/)
  assert.doesNotMatch(automations, /botAutomationNeedsPlane\(props\.instance\)/)

  const createDialog = readSource('components/bots/BotCreateDialog.vue')
  assert.match(createDialog, /toolTierOptions/)
  assert.match(createDialog, /templateResult\.value\?\.tool_tiers/)
  assert.match(createDialog, /if \(!toolTierOptions\.value\.length\)/)
  assert.match(createDialog, /工具档位目录尚未加载/)
  assert.doesNotMatch(createDialog, /const toolTiers = \[|'科研只读'|'工作区提案'|'科研提案'/)
})

test('工作台由投影驱动，不从实例状态或角色推导入口和设置模块', () => {
  const detail = readSource('views/BotsView.vue')
  assert.match(detail, /botPanelFromQuery/)
  assert.match(detail, /route\.query\.panel === 'runs'/)
  assert.match(detail, /runsOpen/)
  assert.match(detail, /runsReturnPanel/)
  assert.match(detail, /if \(runsReturnPanel\.value === 'tasks'\) query\.panel = 'items'/)
  assert.match(detail, /<BotRunsPanel/)
  assert.match(detail, /<BotWorkbenchNav/)
  assert.doesNotMatch(detail, /automation_state/)
  assert.doesNotMatch(detail, /inspector-tabs/)

  const settings = readSource('views/BotSettingsView.vue')
  assert.match(settings, /projection\.value\?\.settings\?\.modules/)
  assert.match(settings, /unavailableModules/)
  assert.match(settings, /<BotWorkbenchNav/)

  const automations = readSource('components/bots/BotAutomationsPanel.vue')
  assert.match(automations, /props\.projection\?\.automation\?\.create/)
  assert.doesNotMatch(automations, /instance\.automation_state/)
})

test('公共对话只使用通用任务简报表单，不再挂载领域专用派发表单', () => {
  const chat = readSource('components/bots/BotChatPanel.vue')
  assert.match(chat, /<BotTaskBriefFields/)
  assert.doesNotMatch(
    chat,
    /dispatchForm|dispatch_form|WeeklyReportDispatchFields|isWeeklyReportBot|research\.weekly_report/
  )
  for (const path of [
    'components/bots/weeklyReportDispatchAdapter.js',
    'components/bots/WeeklyReportDispatchFields.vue',
    'utils/weeklyReportDispatch.js'
  ]) {
    assert.equal(existsSync(new URL(`../../src/${path}`, import.meta.url)), false, `${path} 应已删除`)
  }
})

test('运行结果与重跑不按旧四处看看种类生成专用结论', () => {
  const runs = readSource('utils/botRuns.js')
  assert.doesNotMatch(
    runs,
    /isInvalidBotLookAround|巡检无效|本次回看窗口内|run\.kind === 'look_around'/
  )
  assert.match(runs, /\['failed', 'cancelled'\]\.includes\(run\.status\)/)
  assert.doesNotMatch(readSource('components/bots/BotRunsPanel.vue'), /isInvalidBotLookAround|run-status--invalid/)
})

test('记忆整理设置只存在于记忆与资料入口', () => {
  const settings = readSource('components/bots/BotSettingsPanel.vue')
  assert.doesNotMatch(settings, /memory_upkeep_enabled|memoryUpkeepEnabled|夜间记忆整理/)

  const memory = readSource('components/bots/BotMemoryPanel.vue')
  assert.equal((memory.match(/@change="setUpkeep\(\$event\)"/g) || []).length, 1)
  assert.match(memory, /instance\.memory_upkeep_enabled/)
  assert.match(memory, /memory_upkeep_enabled:\s*requested/)
  assert.match(memory, /<h3>整理设置<\/h3>/)
  assert.match(memory, /if \(!props\.canManage \|\| !upkeep\.value\.can_change/)
})

test('设置面板按目录渲染字段并分别展示普通确认与强制确认', () => {
  const settings = readSource('components/bots/BotSettingsPanel.vue')
  for (const field of [
    'capability.title',
    'capability.description',
    'capability.action_key',
    'capability.target_kinds',
    'capability.delivery_kinds',
    'capability.required_confirmation_rules',
    'capability.risk',
    'capability.reversible',
    'capability.unattended_policy',
    'capability.lifecycle'
  ]) {
    assert.match(settings, new RegExp(field.replaceAll('.', '\\.')))
  }
  assert.match(settings, /v-if="capability\.target_kinds\?\.length"/)
  assert.match(settings, /capability\.available \? '可用' : '不可用'/)
  assert.match(settings, /普通工具确认/)
  assert.match(settings, /必须确认的操作/)
  assert.match(settings, /default_target_not_persisted/)
})

test('任务简报与产物入口只消费服务端投影和结果适配器', () => {
  const fields = readSource('components/bots/BotTaskBriefFields.vue')
  assert.match(fields, /inspectedForm\.scope/)
  assert.match(fields, /inspectedForm\.target/)
  assert.match(fields, /inspectedForm\.delivery/)
  assert.match(fields, /inspectedForm\.time_window/)
  assert.match(fields, /inspectedForm\.write_policy/)
  assert.match(fields, /该能力需要的输入/)

  const chat = readSource('components/bots/BotChatPanel.vue')
  assert.match(chat, /BotTaskBriefFields/)
  assert.match(chat, /BotArtifactList/)
  assert.doesNotMatch(chat, /JSON\.parse\(/)

  const items = readSource('components/bots/BotItemsPanel.vue')
  assert.match(items, /botResultArtifacts/)
  assert.match(items, /BotArtifactList/)

  const runs = readSource('components/bots/BotRunsPanel.vue')
  assert.match(runs, /resultView\.artifacts/)
  assert.match(runs, /BotArtifactList/)

  const proposal = readSource('components/bots/BotProposalCard.vue')
  assert.match(proposal, /proposalArtifacts/)
  assert.match(proposal, /BotArtifactList/)
  assert.doesNotMatch(proposal, /JSON\.stringify/)

  const adapter = readSource('utils/botResultAdapter.js')
  assert.match(adapter, /botResultArtifacts/)
  assert.match(adapter, /javascript|http:|https:/)
})
