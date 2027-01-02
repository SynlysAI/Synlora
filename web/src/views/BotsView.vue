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
      <RouterLink to="/market?type=bot" class="btn">到市场重新启用</RouterLink>
    </div>

    <div v-else-if="instance" class="bot-page">
      <header class="bot-header">
        <div class="bot-header-row">
          <div class="bot-identity">
            <BotAvatar :avatar="instance.display?.avatar" :name="botDisplayName(instance)" :size="40" />
            <div class="identity-copy">
              <div class="identity-title">
                <h1>{{ botDisplayName(instance) }}</h1>
                <span class="meta-badge">{{ botVisibilityLabel(instance) }}</span>
                <span class="meta-badge" :class="`meta-badge--${automationBadge.tone}`">
                  {{ automationBadge.label }}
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
                <RouterLink v-if="instance.can_manage" :to="settingsHref">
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
            <button type="button" class="btn" :disabled="refreshing" @click="refresh()">
              <RefreshCw :size="14" :class="{ spinning: refreshing }" aria-hidden="true" />
              刷新 Bot
            </button>
            <RouterLink :to="settingsHref" class="btn">
              <Settings :size="14" aria-hidden="true" />
              Bot 设置
            </RouterLink>
            <button
              type="button"
              class="btn mobile-details-toggle"
              :aria-expanded="mobileDetailsOpen"
              @click="mobileDetailsOpen = !mobileDetailsOpen"
            >
              <ChevronDown :size="14" aria-hidden="true" :class="{ rotated: mobileDetailsOpen }" />
              职责与约定
            </button>
          </div>
        </div>
        <BotWorkbenchNav :entries="workbenchLinks" :active="activePanel" />
        <BotWorkAgreement
          v-show="!isPhone || mobileDetailsOpen"
          :instance="instance"
          :projection="projection"
        />
      </header>

      <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
        {{ notice.text }}
      </p>

      <div v-if="botIsArchived(instance)" class="notice notice--warning" role="status">
        <span>该 Bot 已移除，历史、运行与记忆仍保留；再次启用会复用原实例。</span>
        <RouterLink to="/bots/archived" class="btn">查看已移除的 Bot</RouterLink>
      </div>

      <div
        v-if="
          instance &&
          !botIsArchived(instance) &&
          projection?.identity?.has_plane_capabilities === true &&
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

      <div v-if="projectionError && !projection" class="page-state page-state--error" role="alert">
        <span>{{ projectionError }}</span>
        <button type="button" class="btn" @click="refresh()">重试</button>
      </div>
      <div v-else-if="!projection" class="page-state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在读取 Bot 工作台…
      </div>
      <div v-else class="bot-body">
        <section v-if="activePanel === 'conversation'" class="bot-main-panel" aria-label="对话">
          <header class="panel-toolbar">
            <div>
              <h2>对话</h2>
              <p>交代任务、查看结果，并在需要时展开过程。</p>
            </div>
            <button ref="runsButtonRef" type="button" class="btn" @click="openRuns">
              运行技术详情
            </button>
          </header>
          <BotChatPanel
            ref="chatRef"
            :instance="instance"
            :dispatch-form="dispatchForm"
            @changed="onChatChanged"
            @open-item="openItem"
          />
        </section>

        <section v-else-if="activePanel === 'tasks'" class="bot-main-panel" aria-label="任务">
          <header class="panel-toolbar">
            <div>
              <h2>任务</h2>
              <p>持续跟踪需要完成或等待处理的工作。</p>
            </div>
            <button ref="runsButtonRef" type="button" class="btn" @click="openRuns">
              运行技术详情
            </button>
          </header>
          <div class="panel-scroll">
            <BotItemsPanel
              ref="itemsRef"
              :instance="instance"
              :can-manage="instance.can_manage === true"
              :can-read-notification="
                instance.can_manage === true ||
                String(instance.owner_uid || '') === String(userStore.uid || '')
              "
              :focus-item-id="focusedItemId"
              @changed="onPanelChanged"
            />
          </div>
        </section>

        <section v-else-if="activePanel === 'automations'" class="bot-main-panel" aria-label="自动化">
          <header class="panel-toolbar">
            <div>
              <h2>自动化</h2>
              <p>设置周期、事件和无人值守写入边界。</p>
            </div>
          </header>
          <div class="panel-scroll">
            <BotAutomationsPanel
              ref="automationsRef"
              :instance="instance"
              :projection="projection"
              :can-manage="instance.can_manage === true"
              @changed="onPanelChanged"
              @open-items="goToTasks"
            />
          </div>
        </section>

        <section v-else class="bot-main-panel" aria-label="记忆与资料">
          <header class="panel-toolbar">
            <div>
              <h2>记忆与资料</h2>
              <p>查看当前记忆、待审修订与夜间整理设置。</p>
            </div>
          </header>
          <div class="panel-scroll">
            <BotMemoryPanel
              ref="memoryRef"
              :instance="instance"
              :projection="projection"
              :can-manage="instance.can_manage === true && !botIsArchived(instance)"
              @updated="onMemoryUpdated"
              @changed="onPanelChanged"
            />
          </div>
        </section>
      </div>

      <template v-if="runsOpen">
        <button
          type="button"
          class="run-drawer-backdrop"
          aria-label="关闭运行技术详情"
          @click="closeRuns"
        ></button>
        <aside
          ref="runsDrawerRef"
          class="run-detail-drawer"
          role="dialog"
          aria-modal="true"
          aria-labelledby="run-detail-title"
          tabindex="-1"
          @keydown="handleRunDrawerKeydown"
        >
          <header class="run-drawer-head">
            <div>
              <h2 id="run-detail-title">运行技术详情</h2>
              <p>运行列表、单次运行与脱敏事件。</p>
            </div>
            <button
              ref="runsCloseRef"
              type="button"
              class="icon-btn"
              aria-label="关闭运行技术详情"
              @click="closeRuns"
            >
              <X :size="16" aria-hidden="true" />
            </button>
          </header>
          <div class="run-drawer-content">
            <BotRunsPanel
              :instance="instance"
              :projection="projection"
              :can-manage="instance.can_manage === true"
              @changed="onPanelChanged"
              @open-item="openItemFromRun"
            />
          </div>
        </aside>
      </template>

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
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import { ChevronDown, Loader2, RefreshCw, Settings, X } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotAutomationsPanel from '@/components/bots/BotAutomationsPanel.vue'
import BotChatPanel from '@/components/bots/BotChatPanel.vue'
import BotItemsPanel from '@/components/bots/BotItemsPanel.vue'
import BotMemoryPanel from '@/components/bots/BotMemoryPanel.vue'
import BotOverview from '@/components/bots/BotOverview.vue'
import WorkspaceBotManagementList from '@/components/bots/WorkspaceBotManagementList.vue'
import BotRunsPanel from '@/components/bots/BotRunsPanel.vue'
import BotWorkAgreement from '@/components/bots/BotWorkAgreement.vue'
import BotWorkbenchNav from '@/components/bots/BotWorkbenchNav.vue'
import { dispatchFormForProjection } from '@/components/bots/weeklyReportDispatchAdapter'
import { useResponsiveLayout } from '@/composables/useResponsiveLayout'
import { useVisiblePolling } from '@/composables/useVisiblePolling'
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'
import { useUserStore } from '@/stores/user'
import { clearOverviewReturn } from '@/utils/botOverview'
import {
  botPanelFromQuery,
  botSettingsHref,
  botWorkbenchLinks
} from '@/utils/botNavigation'
import { botDisplayName } from '@/utils/bot_mentions'
import {
  botIsArchived,
  botLastActivityLabel,
  botPurpose,
  botPurposePending,
  botStatusLabel,
  botVisibilityLabel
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

const instanceId = computed(() => String(route.params.instance_id || ''))
const storeInstance = computed(() =>
  instanceId.value ? botsStore.getInstance(instanceId.value) : null
)
const storeProjection = computed(() =>
  instanceId.value ? botsStore.getProjection(instanceId.value) : null
)
const instance = ref(null)
const projection = ref(null)
const projectionError = ref('')
const canAttachWorkspace = computed(() => {
  const current = instance.value
  return Boolean(
    current &&
    projection.value?.identity?.has_plane_capabilities === true &&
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
const activePanel = ref('conversation')
const attachState = ref(null)
const focusedItemId = ref('')
const mobileDetailsOpen = ref(false)
const chatRef = ref(null)
const itemsRef = ref(null)
const runsOpen = ref(false)
const runsReturnPanel = ref('conversation')
const runsDrawerRef = ref(null)
const runsCloseRef = ref(null)
const runsButtonRef = ref(null)
let loadVersion = 0

const returnTab = computed(() =>
  typeof route.query.tab === 'string' && route.query.tab ? route.query.tab : ''
)
const workbenchLinks = computed(() =>
  botWorkbenchLinks(instance.value || {}, projection.value, { tab: returnTab.value })
)
const dispatchForm = computed(() => dispatchFormForProjection(projection.value))
const purposeText = computed(() => botPurpose(instance.value || {}))
const purposePending = computed(() => botPurposePending(instance.value || {}))
const automationBadge = computed(
  () => projection.value?.automation?.badge || { label: '', tone: 'muted' }
)
const statusTone = (bot) => {
  if (botIsArchived(bot)) return 'muted'
  if (bot.status === 'ACTIVE') return 'active'
  if (bot.status === 'INVALID') return 'danger'
  return 'warning'
}
const settingsHref = computed(() => {
  const target = botSettingsHref(
    instanceId.value,
    instance.value,
    projection.value?.settings?.default_module || 'profile'
  )
  return {
    ...target,
    query: {
      ...target.query,
      ...(returnTab.value ? { tab: returnTab.value } : {})
    }
  }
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
    projection.value = null
    projectionError.value = ''
    return
  }
  const version = ++loadVersion
  if (!quiet) {
    refreshing.value = true
    notice.value = null
  }
  try {
    const [fresh, projectionResponse] = await Promise.all([
      botApi.getInstance(instanceId.value),
      botApi.getWorkbenchProjection(instanceId.value)
    ])
    const freshProjection = Array.isArray(projectionResponse?.projections)
      ? projectionResponse.projections[0]
      : null
    if (!freshProjection?.instance_id) throw new Error('Bot 工作台投影为空')
    if (version !== loadVersion) return
    instance.value = fresh
    projection.value = freshProjection
    projectionError.value = ''
    profileSyncWarning.value = ''
    botsStore.setInstance(fresh, freshProjection)
    syncPanelFromRoute()
  } catch (failure) {
    if (version !== loadVersion) return
    const status = failure?.status ?? failure?.response?.status
    if (status === 404) {
      instance.value = null
      projection.value = null
      projectionError.value = ''
    } else if (quiet) {
      profileSyncWarning.value = 'Bot 信息更新暂时中断'
    } else {
      const message =
        failure?.response?.data?.detail?.message || failure?.message || '刷新 Bot 失败，请重试'
      if (projection.value) {
        notice.value = { kind: 'error', text: message }
      } else {
        projectionError.value = message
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

const openRuns = () => {
  runsReturnPanel.value = activePanel.value === 'tasks' ? 'tasks' : 'conversation'
  runsOpen.value = true
  if (route.query.panel !== 'runs') {
    const query = { ...route.query, panel: 'runs' }
    delete query.item
    void router.replace({ query })
  }
  void nextTick(() => runsCloseRef.value?.focus())
}

const closeRuns = () => {
  runsOpen.value = false
  if (route.query.panel === 'runs') {
    const query = { ...route.query }
    if (runsReturnPanel.value === 'tasks') query.panel = 'items'
    else delete query.panel
    void router.replace({ query })
  }
  void nextTick(() => runsButtonRef.value?.focus())
}

const handleRunDrawerKeydown = (event) => {
  if (event.key === 'Escape') {
    event.preventDefault()
    closeRuns()
    return
  }
  if (event.key !== 'Tab') return
  const focusable = Array.from(
    runsDrawerRef.value?.querySelectorAll(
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
  activePanel.value = 'tasks'
  runsOpen.value = false
  const query = { ...route.query, panel: 'items' }
  if (itemId) query.item = String(itemId)
  else delete query.item
  void router.push({ query })
  itemsRef.value?.reload?.()
}

const openItemFromRun = (itemId) => {
  runsOpen.value = false
  openItem(itemId)
}

const goToTasks = () => {
  const query = { ...route.query, panel: 'items' }
  delete query.item
  void router.push({ query })
}

const onMemoryUpdated = (updated) => {
  if (!updated?.instance_id) return
  instance.value = updated
  botsStore.setInstance(updated)
  void refresh({ quiet: true })
}

const onChatChanged = () => {
  void refresh({ quiet: true })
  itemsRef.value?.reload?.()
}

const onPanelChanged = () => {
  void refresh({ quiet: true })
  void chatRef.value?.reload?.()
}

const syncPanelFromRoute = () => {
  const rawPanel = String(route.query.panel || '')
  const itemId = String(route.query.item || '')
  const isRunDetail = rawPanel === 'runs'
  runsOpen.value = isRunDetail
  if (isRunDetail) {
    activePanel.value = 'conversation'
    focusedItemId.value = ''
    void nextTick(() => runsCloseRef.value?.focus())
    return
  }
  if (itemId) {
    focusedItemId.value = itemId
    activePanel.value = 'tasks'
    return
  }
  focusedItemId.value = ''
  const next = botPanelFromQuery(rawPanel)
  const automationEntry = projection.value?.navigation?.find((entry) => entry.id === 'automations')
  activePanel.value =
    next === 'automations' && automationEntry?.available === false ? 'conversation' : next
}

watch(
  () => route.params.instance_id,
  async () => {
    runsOpen.value = false
    runsReturnPanel.value = 'conversation'
    activePanel.value = 'conversation'
    focusedItemId.value = ''
    mobileDetailsOpen.value = false
    profileSyncWarning.value = ''
    projectionError.value = ''
    if (!instanceId.value) {
      instance.value = null
      projection.value = null
      return
    }
    if (!botsStore.hasLoaded) {
      await botsStore.loadInstances().catch(() => undefined)
    }
    if (!route.query.item) clearOverviewReturn()
    instance.value = storeInstance.value || null
    projection.value = storeProjection.value || null
    syncPanelFromRoute()
    await refresh()
  }
)

watch(() => route.query, syncPanelFromRoute)

watch(projection, () => {
  syncPanelFromRoute()
  if (runsOpen.value) void nextTick(() => runsCloseRef.value?.focus())
})

onMounted(async () => {
  if (!instanceId.value) return
  if (!botsStore.hasLoaded) {
    await botsStore.loadInstances().catch(() => undefined)
  }
  if (!route.query.item) clearOverviewReturn()
  instance.value = storeInstance.value || null
  projection.value = storeProjection.value || null
  syncPanelFromRoute()
  await refresh()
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

.header-actions .mobile-details-toggle {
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

.icon-btn:focus-visible,
.btn:focus-visible {
  outline: 2px solid var(--main-color);
  outline-offset: 2px;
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

.bot-main-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  background: var(--gray-0);
}

.panel-toolbar {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 18px;
  border-bottom: 1px solid var(--gray-150);
  background: var(--gray-50);
}

.panel-toolbar h2 {
  margin: 0;
  color: var(--color-text);
  font-size: 14px;
  font-weight: 600;
}

.panel-toolbar p {
  margin: 3px 0 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.panel-scroll {
  min-height: 0;
  flex: 1;
  padding: 16px 18px 24px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.run-drawer-backdrop {
  position: fixed;
  z-index: 90;
  inset: 0;
  border: 0;
  background: rgba(0, 0, 0, 0.22);
}

.run-detail-drawer {
  position: fixed;
  z-index: 95;
  top: 0;
  right: 0;
  bottom: 0;
  display: flex;
  width: min(560px, 94vw);
  flex-direction: column;
  border-left: 1px solid var(--gray-200);
  background: var(--gray-0);
  box-shadow: -12px 0 30px rgba(0, 0, 0, 0.14);
}

.run-drawer-head {
  display: flex;
  flex: 0 0 auto;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 16px 12px;
  border-bottom: 1px solid var(--gray-150);
}

.run-drawer-head h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.run-drawer-head p {
  margin: 4px 0 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.run-drawer-content {
  min-height: 0;
  flex: 1;
  padding: 14px 16px 22px;
  overflow-y: auto;
  overscroll-behavior: contain;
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

@media @phone-layout {
  .run-detail-drawer {
    top: 0;
    right: 0;
    left: 0;
    width: 100vw;
    height: var(--app-viewport-height, 100dvh);
    bottom: auto;
    box-sizing: border-box;
    padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom)
      env(safe-area-inset-left);
    border-left: 0;
  }

  .run-drawer-head {
    padding: 8px 8px 6px 12px;
  }

  .run-drawer-head h2 {
    font-size: 15px;
  }

  .run-drawer-head .icon-btn {
    width: @touch-target;
    min-width: @touch-target;
    height: @touch-target;
  }

  .panel-toolbar {
    align-items: flex-start;
    padding: 8px 12px;
  }

  .run-drawer-content,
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
  .spinning {
    animation: none;
  }
}
</style>
