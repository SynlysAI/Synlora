<template>
  <main class="bots-view">
    <WorkspaceBotManagementList v-if="!instanceId && route.query.scope === 'manageable'" />
    <BotOverview v-else-if="!instanceId" />
    <div v-else-if="instancesLoading && !instance" class="page-state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在加载 Bot…
    </div>
    <div v-else-if="instancesError && !instance" class="page-state page-state--error" role="alert">
      <span>{{ instancesError }}</span>
      <button type="button" class="btn" @click="reloadInstances">重试</button>
    </div>
    <div v-else-if="instancesLoaded && !instance" class="page-empty">
      <h2>Bot 不存在或不可见</h2>
      <p>实例可能已停用，或已不在你的可问范围内。</p>
      <RouterLink to="/bot-templates" class="btn">从模板库重新启用</RouterLink>
    </div>

    <div v-else-if="instance" class="bot-page">
      <header class="bot-header">
        <div class="bot-header-row">
          <div class="bot-identity">
            <BotAvatar :avatar="instance.display?.avatar" :name="botName(instance)" :size="40" />
            <div class="identity-copy">
              <div class="identity-title">
                <h1>{{ botName(instance) }}</h1>
                <span class="meta-badge">{{ visibilityLabel(instance) }}</span>
                <span class="meta-badge" :class="`meta-badge--${automationTone(instance)}`">
                  {{ automationLabel(instance) }}
                </span>
              </div>
              <p v-show="!isPhone || mobileDetailsOpen" class="purpose-text">
                {{ purposeText || '职责尚未填写，仍可按当前授权派发。' }}
              </p>
              <p
                v-if="purposePending"
                v-show="!isPhone || mobileDetailsOpen"
                class="purpose-pending"
              >
                职责由名称回填，可能不够准确。
                <RouterLink
                  v-if="instance.can_manage"
                  :to="`/bots/${instance.instance_id}/settings/profile`"
                >
                  补充职责
                </RouterLink>
                <span v-else>由启用者补充，不影响派发。</span>
              </p>
              <p class="header-meta">
                <span
                  class="status-dot"
                  :class="`status-dot--${statusTone(instance)}`"
                  aria-hidden="true"
                ></span>
                <span>{{ botStatusLabel(instance) }}</span>
                <span aria-hidden="true">·</span>
                <span>{{ botLastActivityLabel(instance) }}</span>
                <span v-if="profileSyncWarning" class="sync-inline"
                  >· {{ profileSyncWarning }}</span
                >
              </p>
            </div>
          </div>
          <div class="header-actions">
            <button
              type="button"
              class="icon-btn"
              :aria-label="refreshing ? '正在刷新' : '刷新 Bot'"
              :disabled="refreshing"
              @click="refresh()"
            >
              <RefreshCw :size="15" :class="{ spinning: refreshing }" />
            </button>
            <button
              ref="workspaceToggleRef"
              type="button"
              class="btn workspace-toggle"
              :aria-expanded="inspectorOpen"
              aria-controls="bot-inspector"
              @click="toggleInspector"
            >
              <PanelRight :size="15" aria-hidden="true" />
              工作区
              <span v-if="needsYouCount" class="header-count">{{ needsYouCount }}</span>
            </button>
            <RouterLink :to="overviewHref" class="btn overview-back">总览</RouterLink>
            <button
              type="button"
              class="btn mobile-details-toggle"
              :aria-expanded="mobileDetailsOpen"
              @click="mobileDetailsOpen = !mobileDetailsOpen"
            >
              <ChevronDown
                :size="14"
                aria-hidden="true"
                :class="{ rotated: mobileDetailsOpen }"
              />
              职责与约定
            </button>
            <a-dropdown placement="bottomRight">
              <button type="button" class="icon-btn mobile-more-actions" aria-label="更多操作">
                <MoreHorizontal :size="18" aria-hidden="true" />
              </button>
              <template #overlay>
                <a-menu>
                  <a-menu-item key="overview" @click="router.push(overviewHref)">Bot 总览</a-menu-item>
                  <a-menu-item key="manage" @click="router.push('/agent-manage?tab=bots')">
                    返回智能体
                  </a-menu-item>
                  <a-menu-item key="chat" @click="router.push('/agent')">回主对话</a-menu-item>
                </a-menu>
              </template>
            </a-dropdown>
            <RouterLink to="/agent-manage?tab=bots" class="btn btn-ghost">返回智能体</RouterLink>
            <RouterLink to="/agent" class="btn btn-ghost">回主对话</RouterLink>
          </div>
        </div>
        <BotWorkAgreement v-show="!isPhone || mobileDetailsOpen" :instance="instance" />
      </header>

      <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
        {{ notice.text }}
      </p>

      <div v-if="botIsArchived(instance)" class="notice notice--warning" role="status">
        <span>该 Bot 已移除，历史、运行与记忆仍保留；再次启用会复用原实例。</span>
        <RouterLink to="/bot-templates" class="btn">到模板库重新启用</RouterLink>
      </div>

      <div
        v-if="
          instance &&
          !botIsArchived(instance) &&
          botUsesPlane(instance) &&
          !instance.plane_workspace &&
          planeAccountLinked
        "
        class="notice notice--warning"
        role="status"
      >
        <span>该 Bot 未接入 Plane 工作区，派发时无法使用 Plane 数据与工具。</span>
        <button v-if="canAttachWorkspace" type="button" class="btn" @click="openAttach">
          接入工作区
        </button>
      </div>

      <div class="bot-body">
        <BotChatPanel
          ref="chatRef"
          :instance="instance"
          @changed="onChatChanged"
          @open-item="openItem"
        />

        <aside
          id="bot-inspector"
          ref="inspectorRef"
          class="bot-inspector"
          :class="{ 'is-open': inspectorOpen }"
          aria-label="Bot 工作区"
          :role="!isDesktop && inspectorOpen ? 'dialog' : 'complementary'"
          :aria-modal="!isDesktop && inspectorOpen ? 'true' : undefined"
          @keydown="handleInspectorKeydown"
        >
          <header class="inspector-head">
            <div>
              <h2>工作区</h2>
              <p>处理待办、自动任务和运行记录</p>
            </div>
            <button
              type="button"
              class="icon-btn inspector-close"
              aria-label="收起工作区"
              @click="closeInspector({ restoreFocus: true })"
            >
              <X :size="16" />
            </button>
          </header>

          <nav class="inspector-tabs" aria-label="Bot 功能区">
            <button
              v-for="panel in panels"
              :key="panel.id"
              type="button"
              class="inspector-tab"
              :class="{ active: activePanel === panel.id }"
              :aria-current="activePanel === panel.id ? 'page' : undefined"
              @click="selectPanel(panel.id)"
            >
              <component :is="panel.icon" :size="14" aria-hidden="true" />
              {{ panel.label }}
              <span v-if="panel.id === 'items' && activeItemsCount" class="tab-count">
                {{ activeItemsCount }}
              </span>
            </button>
          </nav>

          <div class="inspector-content">
            <div v-if="activePanel === 'items'" class="panel-scroll">
              <BotItemsPanel
                ref="itemsRef"
                :instance="instance"
                :can-manage="instance.can_manage === true"
                :focus-item-id="focusedItemId"
                @changed="onPanelChanged"
              />
            </div>
            <div v-else-if="activePanel === 'automations'" class="panel-scroll">
              <BotAutomationsPanel
                ref="automationsRef"
                :instance="instance"
                :can-manage="instance.can_manage === true"
                @changed="onPanelChanged"
                @open-items="selectPanel('items')"
              />
            </div>
            <div v-else-if="activePanel === 'memory'" class="panel-scroll">
              <BotMemoryPanel
                ref="memoryRef"
                :instance="instance"
                :can-manage="instance.can_manage === true"
                @changed="onPanelChanged"
              />
            </div>
            <div v-else class="panel-scroll">
              <BotRunsPanel
                ref="runsRef"
                :instance="instance"
                :can-manage="instance.can_manage === true"
                @changed="onPanelChanged"
                @open-item="openItem"
              />
            </div>
          </div>

          <footer class="inspector-foot">
            <RouterLink
              :to="`/bots/${instance.instance_id}/settings/profile`"
              class="settings-link"
            >
              <Settings :size="15" aria-hidden="true" />
              <span>
                <strong>Bot 设置</strong>
                <small>{{ accessSummary }}</small>
              </span>
              <ChevronRight :size="15" aria-hidden="true" />
            </RouterLink>
          </footer>
        </aside>
        <button
          v-if="inspectorOpen"
          type="button"
          class="inspector-backdrop"
          aria-label="关闭工作区"
          @click="closeInspector({ restoreFocus: true })"
        ></button>
      </div>

      <a-modal
        v-if="attachState"
        :open="true"
        title="接入 Plane 工作区"
        :footer="null"
        :width="480"
        @cancel="attachState = null"
      >
        <div class="attach-body">
          <p class="muted small">
            接入后该 Bot 会出现在 Plane 助手里，并可使用当前工作区的数据与工具。
          </p>
          <p v-if="attachState.loading" class="muted small" role="status">
            正在读取可接入的工作区…
          </p>
          <p v-else-if="!botsStore.planeWorkspaces.length" class="muted small">
            当前账号没有可接入的 Plane 工作区。
          </p>
          <label class="field">
            <span class="field-label">工作区</span>
            <select v-model="attachState.workspaceId" class="select">
              <option
                v-for="item in botsStore.planeWorkspaces"
                :key="item.workspace_id"
                :value="item.workspace_id"
              >
                {{ item.workspace_name || item.workspace_slug }}
              </option>
            </select>
          </label>
          <p v-if="attachState.error" class="notice notice--error" role="alert">
            {{ attachState.error }}
          </p>
          <div class="attach-actions">
            <button type="button" class="btn" @click="attachState = null">取消</button>
            <button
              type="button"
              class="btn btn-primary"
              :disabled="attachState.saving || !attachState.workspaceId"
              @click="confirmAttach"
            >
              {{ attachState.saving ? '正在接入…' : '确认接入' }}
            </button>
          </div>
        </div>
      </a-modal>
    </div>
  </main>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import {
  BookOpen,
  CalendarClock,
  ChevronDown,
  ChevronRight,
  ListChecks,
  Loader2,
  MoreHorizontal,
  PanelRight,
  RefreshCw,
  Settings,
  Workflow,
  X
} from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotAutomationsPanel from '@/components/bots/BotAutomationsPanel.vue'
import BotChatPanel from '@/components/bots/BotChatPanel.vue'
import BotItemsPanel from '@/components/bots/BotItemsPanel.vue'
import BotMemoryPanel from '@/components/bots/BotMemoryPanel.vue'
import BotOverview from '@/components/bots/BotOverview.vue'
import WorkspaceBotManagementList from '@/components/bots/WorkspaceBotManagementList.vue'
import BotRunsPanel from '@/components/bots/BotRunsPanel.vue'
import BotWorkAgreement from '@/components/bots/BotWorkAgreement.vue'
import { useResponsiveLayout } from '@/composables/useResponsiveLayout'
import { useVisiblePolling } from '@/composables/useVisiblePolling'
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'
import { useUserStore } from '@/stores/user'
import { botUsesPlane } from '@/utils/botRuns'
import {
  clearOverviewReturn,
  overviewTabFromQuery,
  readOverviewReturn
} from '@/utils/botOverview'
import {
  botApprovalLabel,
  botIsArchived,
  botLastActivityLabel,
  botPurpose,
  botPurposePending,
  botStatusLabel
} from '@/utils/botPresentation'

const route = useRoute()
const router = useRouter()
const botsStore = useBotsStore()
const userStore = useUserStore()
const { isPhone } = useResponsiveLayout()
const {
  isLoading: instancesLoading,
  hasLoaded: instancesLoaded,
  error: instancesError,
  planeAccountLinked
} = storeToRefs(botsStore)

const allPanels = [
  { id: 'items', label: '事项', icon: ListChecks },
  { id: 'automations', label: '自动化', icon: CalendarClock },
  { id: 'memory', label: '记忆', icon: BookOpen },
  { id: 'runs', label: '运行', icon: Workflow }
]

const instanceId = computed(() => String(route.params.instance_id || ''))
const storeInstance = computed(() =>
  instanceId.value ? botsStore.getInstance(instanceId.value) : null
)
const instance = ref(null)
const canAttachWorkspace = computed(() => {
  const current = instance.value
  return Boolean(
    current &&
    botUsesPlane(current) &&
    !current.plane_workspace &&
    current.visibility !== 'workspace' &&
    !botIsArchived(current) &&
    current.status !== 'INVALID' &&
    String(current.owner_uid || '') === String(userStore.uid || '')
  )
})
const refreshing = ref(false)
const notice = ref(null)
const profileSyncWarning = ref('')
const activePanel = ref('items')
const attachState = ref(null)
const focusedItemId = ref('')
const mobileDetailsOpen = ref(false)
const chatRef = ref(null)
const itemsRef = ref(null)
const desktopQuery = typeof window !== 'undefined' ? window.matchMedia('(min-width: 1120px)') : null
const isDesktop = ref(desktopQuery?.matches ?? true)
const inspectorOpen = ref(desktopQuery?.matches ?? false)
const inspectorRef = ref(null)
const workspaceToggleRef = ref(null)
let loadVersion = 0

const overviewHref = computed(() => {
  const tab = route.query.tab
    ? overviewTabFromQuery(route.query.tab)
    : readOverviewReturn()?.tab || 'needs'
  return { path: '/bots', query: { tab } }
})

const panels = computed(() =>
  allPanels.filter(
    (panel) => panel.id !== 'automations' || instance.value?.automation_state !== 'none'
  )
)

const botName = (bot) => bot?.display?.name || bot?.bot_slug || 'Bot'
const purposeText = computed(() => botPurpose(instance.value || {}))
const purposePending = computed(() => botPurposePending(instance.value || {}))
const visibilityLabel = (bot) => {
  if (bot.visibility === 'workspace') return '工作区'
  if (bot.visibility === 'team') return '团队'
  return '个人'
}
const statusTone = (bot) => {
  if (botIsArchived(bot)) return 'muted'
  if (bot.status === 'ACTIVE') return 'active'
  if (bot.status === 'INVALID') return 'danger'
  return 'warning'
}
const automationLabel = (bot) => {
  if (bot.automation_state === 'approved') return '可自动化'
  if (bot.automation_state === 'pending_approval') return '自动化未批准'
  if (bot.automation_state === 'blocked') return '自动化不可用'
  return '仅派发'
}
const automationTone = (bot) => {
  if (bot.automation_state === 'approved') return 'accent'
  if (bot.automation_state === 'pending_approval' || bot.automation_state === 'blocked') {
    return 'warning'
  }
  return 'muted'
}
const needsYouCount = computed(() => Number(instance.value?.counts?.needs_you || 0))
const activeItemsCount = computed(() => {
  const counts = instance.value?.counts || {}
  return (
    Number(counts.needs_you || 0) +
    Number(counts.in_progress || 0) +
    Number(counts.suggested || 0) +
    Number(counts.planned || 0)
  )
})
const accessSummary = computed(() => {
  if (!instance.value) return ''
  const visibility = visibilityLabel(instance.value)
  return `${visibility} · ${automationLabel(instance.value)} · ${botApprovalLabel(instance.value)}`
})

const reloadInstances = () =>
  botsStore
    .loadInstances({ force: true })
    .then(() => refresh())
    .catch(() => undefined)

const openAttach = async () => {
  attachState.value = { open: true, workspaceId: '', saving: false, loading: true, error: '' }
  try {
    const workspaces = await botsStore.loadPlaneWorkspaces()
    if (attachState.value) attachState.value.workspaceId = workspaces[0]?.workspace_id || ''
  } catch {
    if (attachState.value) attachState.value.error = '无法读取可接入的工作区'
  } finally {
    if (attachState.value) attachState.value.loading = false
  }
}

const confirmAttach = async () => {
  const state = attachState.value
  if (!state || state.saving) return
  state.saving = true
  state.error = ''
  try {
    const updated = await botApi.attachWorkspace(instanceId.value, state.workspaceId)
    instance.value = updated
    attachState.value = null
    await refresh()
    notice.value = { kind: 'success', text: '正在接入工作区…' }
  } catch (failure) {
    state.error =
      failure?.response?.data?.detail?.message ||
      failure?.response?.data?.message ||
      failure?.message ||
      '接入失败，请稍后重试'
  } finally {
    state.saving = false
  }
}

const refresh = async ({ quiet = false } = {}) => {
  if (!instanceId.value) {
    instance.value = null
    return
  }
  const version = ++loadVersion
  if (!quiet) {
    refreshing.value = true
    notice.value = null
  }
  try {
    const fresh = await botApi.getInstance(instanceId.value)
    if (version !== loadVersion) return
    instance.value = fresh
    profileSyncWarning.value = ''
    const index = botsStore.instances.findIndex((item) => item.instance_id === fresh.instance_id)
    if (index >= 0) botsStore.instances.splice(index, 1, fresh)
  } catch (failure) {
    if (version !== loadVersion) return
    const status = failure?.status ?? failure?.response?.status
    if (status === 404) {
      instance.value = null
    } else if (quiet) {
      profileSyncWarning.value = 'Bot 信息更新暂时中断'
    } else {
      notice.value = {
        kind: 'error',
        text:
          failure?.response?.data?.detail?.message || failure?.message || '刷新 Bot 失败，请重试'
      }
    }
  } finally {
    if (version === loadVersion) refreshing.value = false
  }
}

useVisiblePolling(() => refresh({ quiet: true }), {
  intervalMs: 15000,
  enabled: () => Boolean(instanceId.value)
})

const selectPanel = (panelId) => {
  activePanel.value = panelId
  if (panelId !== 'items') focusedItemId.value = ''
}

const focusInspector = () => {
  void nextTick(() => {
    const root = inspectorRef.value
    const target =
      root?.querySelector('.inspector-tab.active') || root?.querySelector('.inspector-close')
    target?.focus()
  })
}

const openInspector = () => {
  inspectorOpen.value = true
  if (!isDesktop.value) focusInspector()
}

const closeInspector = ({ restoreFocus = false } = {}) => {
  inspectorOpen.value = false
  if (restoreFocus && !isDesktop.value) {
    void nextTick(() => workspaceToggleRef.value?.focus())
  }
}

const toggleInspector = () => {
  if (inspectorOpen.value) closeInspector()
  else openInspector()
}

const handleInspectorKeydown = (event) => {
  if (isDesktop.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    closeInspector({ restoreFocus: true })
    return
  }
  if (event.key !== 'Tab') return
  const focusable = Array.from(
    inspectorRef.value?.querySelectorAll(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    ) || []
  ).filter((element) => element.offsetParent !== null)
  if (!focusable.length) return
  const first = focusable[0]
  const last = focusable[focusable.length - 1]
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault()
    first.focus()
  }
}

const openItem = (itemId) => {
  focusedItemId.value = String(itemId || '')
  activePanel.value = 'items'
  openInspector()
  itemsRef.value?.reload?.()
}

const onChatChanged = () => {
  void refresh()
  itemsRef.value?.reload?.()
}

const onPanelChanged = () => {
  void refresh()
  void chatRef.value?.reload?.()
}

const syncPanelFromRoute = () => {
  const panel = String(route.query.panel || '')
  if (panels.value.some((entry) => entry.id === panel)) {
    activePanel.value = panel
    inspectorOpen.value = true
  }
  const itemId = String(route.query.item || '')
  if (itemId) {
    focusedItemId.value = itemId
    activePanel.value = 'items'
    inspectorOpen.value = true
  } else {
    focusedItemId.value = ''
  }
}

const handleDesktopChange = (event) => {
  isDesktop.value = event.matches
  inspectorOpen.value = event.matches
}

watch(
  () => route.params.instance_id,
  async () => {
    inspectorOpen.value = desktopQuery?.matches ?? false
    activePanel.value = 'items'
    focusedItemId.value = ''
    mobileDetailsOpen.value = false
    profileSyncWarning.value = ''
    if (!instanceId.value) {
      instance.value = null
      return
    }
    if (!botsStore.hasLoaded) {
      await botsStore.loadInstances().catch(() => undefined)
    }
    if (!route.query.item) clearOverviewReturn()
    instance.value = storeInstance.value || null
    syncPanelFromRoute()
    await refresh()
  }
)

watch(() => route.query, syncPanelFromRoute)

watch(panels, (available) => {
  if (!available.some((panel) => panel.id === activePanel.value)) activePanel.value = 'items'
})

onMounted(async () => {
  desktopQuery?.addEventListener('change', handleDesktopChange)
  if (!instanceId.value) return
  if (!botsStore.hasLoaded) {
    await botsStore.loadInstances().catch(() => undefined)
  }
  if (!route.query.item) clearOverviewReturn()
  instance.value = storeInstance.value || null
  syncPanelFromRoute()
  await refresh()
})

onUnmounted(() => {
  desktopQuery?.removeEventListener('change', handleDesktopChange)
})
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.bots-view {
  height: 100%;
  min-height: 0;
  overflow: hidden;
  background: var(--gray-0);
  color: var(--color-text);
}

.bot-page {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
}

.bot-header {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
  min-height: 62px;
  padding: 12px 18px;
  border-bottom: 1px solid var(--gray-150);
  background: var(--gray-0);
}

.bot-header-row {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.bot-identity {
  display: flex;
  flex: 1;
  min-width: 0;
  align-items: flex-start;
  gap: 10px;
}

.identity-copy {
  flex: 1;
  min-width: 0;
}

.identity-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.identity-title h1 {
  margin: 0;
  color: var(--color-text);
  font-family: var(--font-editorial);
  font-size: 22px;
  font-weight: 500;
  letter-spacing: -0.01em;
  line-height: 1.35;
}

.meta-badge {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 17px;
  white-space: nowrap;
}

.meta-badge--accent {
  background: var(--main-50);
  color: var(--main-700);
}

.meta-badge--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.meta-badge--muted {
  background: var(--gray-100);
  color: var(--color-text-secondary);
}

.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--color-text-tertiary);
}

.status-dot--active {
  background: var(--color-success-500);
}

.status-dot--warning {
  background: var(--color-warning-500);
}

.status-dot--danger {
  background: var(--color-error-500);
}

.purpose-text {
  max-width: 760px;
  margin: 3px 0 0;
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.purpose-pending {
  margin: 3px 0 0;
  color: var(--color-warning-700);
  font-size: 10px;
  line-height: 1.5;
}

.purpose-pending a {
  margin-left: 4px;
  color: var(--main-color);
  text-decoration: none;
}

.purpose-pending a:hover {
  text-decoration: underline;
}

.header-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  margin: 5px 0 0;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.sync-inline {
  color: var(--color-warning-700);
}

.header-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.header-actions .mobile-details-toggle,
.header-actions .mobile-more-actions {
  display: none;
}

.mobile-details-toggle svg {
  transition: transform 0.16s ease;
}

.mobile-details-toggle svg.rotated {
  transform: rotate(180deg);
}

.icon-btn,
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 30px;
  padding: 0 10px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  text-decoration: none;
  cursor: pointer;
}

.icon-btn {
  width: 30px;
  padding: 0;
}

.icon-btn:hover,
.btn:hover {
  background: var(--gray-50);
}

.header-count {
  min-width: 16px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--color-warning-500);
  color: var(--gray-0);
  font-size: 9px;
  line-height: 16px;
}

.btn-primary {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn-ghost {
  border-color: transparent;
  background: transparent;
  color: var(--color-text-secondary);
}

.btn-ghost:hover {
  background: var(--gray-100);
}

.btn:disabled,
.icon-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.notice {
  flex: 0 0 auto;
  margin: 0;
  padding: 7px 18px;
  border-bottom: 1px solid var(--gray-150);
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 11px;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.notice--warning {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.attach-body {
  display: grid;
  gap: 12px;
}

.attach-body .select {
  width: 100%;
  padding: 6px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--color-text-primary);
}

.attach-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.bot-body {
  position: relative;
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1;
}

.bot-inspector {
  display: none;
  width: 390px;
  flex: 0 0 390px;
  flex-direction: column;
  min-height: 0;
  border-left: 1px solid var(--gray-150);
  background: var(--gray-50);
}

.bot-inspector.is-open {
  display: flex;
}

.inspector-head {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 14px 8px;
}

.inspector-head h2 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}

.inspector-head p {
  margin: 3px 0 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.inspector-close {
  display: none;
  border-color: transparent;
  background: transparent;
}

.inspector-tabs {
  display: flex;
  flex: 0 0 auto;
  gap: 2px;
  padding: 0 10px 8px;
  overflow-x: auto;
  border-bottom: 1px solid var(--gray-150);
}

.inspector-tab {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
  padding: 6px 8px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.inspector-tab:hover {
  background: var(--gray-100);
  color: var(--color-text);
}

.inspector-tab.active {
  background: var(--main-30);
  color: var(--main-700);
  font-weight: 600;
}

.tab-count {
  min-width: 15px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--color-warning-500);
  color: var(--gray-0);
  font-size: 9px;
  line-height: 15px;
}

.inspector-content {
  min-height: 0;
  flex: 1;
}

.panel-scroll {
  height: 100%;
  padding: 12px 14px 20px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.inspector-foot {
  flex: 0 0 auto;
  padding: 8px 10px 10px;
  border-top: 1px solid var(--gray-150);
}

.settings-link {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 8px 9px;
  border-radius: 8px;
  color: var(--color-text);
  text-decoration: none;
}

.settings-link:hover {
  background: var(--gray-100);
}

.settings-link > span {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
}

.settings-link strong {
  font-size: 12px;
  font-weight: 500;
}

.settings-link small {
  margin-top: 2px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.inspector-backdrop {
  display: none;
}

.page-state,
.page-empty {
  display: flex;
  height: 100%;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 40px 20px;
  color: var(--color-text-secondary);
  font-size: 13px;
}

.page-state--error {
  color: var(--color-error-700);
}

.page-empty {
  flex-direction: column;
  text-align: center;
}

.page-empty h2 {
  margin: 0;
  color: var(--color-text);
  font-family: var(--font-editorial);
  font-size: 22px;
  font-weight: 500;
}

.page-empty p {
  max-width: 420px;
  margin: 0;
  font-size: 12px;
}

.empty-actions {
  display: flex;
  gap: 8px;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 1119px) {
  .bot-inspector {
    position: fixed;
    z-index: 80;
    top: 0;
    right: 0;
    bottom: 0;
    display: flex;
    width: min(420px, 94vw);
    max-width: none;
    visibility: hidden;
    transform: translateX(102%);
    border-left: 1px solid var(--gray-200);
    box-shadow: -12px 0 30px rgba(0, 0, 0, 0.12);
    pointer-events: none;
    transition:
      transform 0.2s ease,
      visibility 0s linear 0.2s;
  }

  .bot-inspector.is-open {
    visibility: visible;
    transform: translateX(0);
    pointer-events: auto;
    transition-delay: 0s;
  }

  .inspector-close {
    display: inline-flex;
  }

  .inspector-backdrop {
    position: fixed;
    z-index: 70;
    inset: 0;
    display: block;
    border: 0;
    background: rgba(0, 0, 0, 0.2);
  }
}

@media @phone-layout {
  .bot-inspector {
    width: 100vw;
    height: var(--app-viewport-height, 100dvh);
    bottom: auto;
    box-sizing: border-box;
    padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom)
      env(safe-area-inset-left);
    border-left: 0;
  }

  .inspector-head {
    padding: 8px 8px 6px 12px;
  }

  .inspector-head h2 {
    font-size: 15px;
  }

  .inspector-close {
    width: @touch-target;
    min-width: @touch-target;
    height: @touch-target;
  }

  .inspector-tabs {
    padding: 0 8px 6px;
    scrollbar-width: none;
  }

  .inspector-tabs::-webkit-scrollbar {
    display: none;
  }

  .inspector-tab {
    min-height: @touch-target;
    padding-right: 10px;
    padding-left: 10px;
    font-size: 12px;
  }

  .panel-scroll {
    padding: 10px 12px 16px;
  }

  .panel-scroll :deep(.btn),
  .panel-scroll :deep(.primary-btn),
  .panel-scroll :deep(.text-btn) {
    min-height: @touch-target;
  }

  .panel-scroll :deep(input),
  .panel-scroll :deep(textarea),
  .panel-scroll :deep(select) {
    min-height: @touch-target;
    font-size: 16px;
  }

  .inspector-foot {
    padding: 6px 8px 8px;
  }

  .settings-link {
    min-height: @touch-target;
  }

  .bot-header {
    min-height: 0;
    padding: 8px 12px;
  }

  .bot-header-row {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .bot-identity {
    width: 100%;
  }

  .identity-title h1 {
    font-size: 20px;
  }

  .header-actions {
    width: 100%;
    justify-content: flex-start;
  }

  .header-actions .btn-ghost,
  .header-actions .overview-back {
    display: none;
  }

  .header-actions .btn {
    min-height: @touch-target;
    padding-right: 12px;
    padding-left: 12px;
    white-space: nowrap;
  }

  .header-actions .icon-btn {
    width: @touch-target;
    min-width: @touch-target;
    height: @touch-target;
  }

  .header-actions .mobile-details-toggle {
    display: inline-flex;
  }

  .header-actions .mobile-more-actions {
    display: inline-flex;
  }

  .notice {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    padding: 8px 12px;
  }

  .notice .btn {
    min-height: @touch-target;
  }
}

@media (prefers-reduced-motion: reduce) {
  .bot-inspector {
    transition: none;
  }

  .spinning {
    animation: none;
  }
}
</style>
