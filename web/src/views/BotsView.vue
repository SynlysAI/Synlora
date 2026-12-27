<template>
  <main class="bots-view">
    <div class="bots-shell">
      <header class="bots-page-header">
        <div class="header-copy">
          <p class="eyebrow">常驻 Bot</p>
          <div v-if="instance" class="identity">
            <BotAvatar :avatar="instance.display?.avatar" :name="botName(instance)" :size="40" />
            <div class="identity-copy">
              <h1>{{ botName(instance) }}</h1>
              <p class="purpose">{{ instance.bot?.purpose || '常驻处理事项的 Bot' }}</p>
              <div class="chips">
                <span class="chip">{{ visibilityLabel(instance) }}</span>
                <span class="chip" :class="statusTone(instance)">{{ statusLabel(instance) }}</span>
                <span class="chip" :class="automationTone(instance)">
                  {{ automationLabel(instance) }}
                </span>
              </div>
            </div>
          </div>
          <h1 v-else>事项与运行</h1>
        </div>
        <div class="header-actions">
          <button
            v-if="instance"
            type="button"
            class="btn"
            :disabled="refreshing"
            @click="refresh"
          >
            <RefreshCw :size="14" :class="{ spinning: refreshing }" />
            刷新
          </button>
          <RouterLink to="/agent" class="btn btn-ghost">回主对话</RouterLink>
        </div>
      </header>

      <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
        {{ notice.text }}
      </p>

      <div v-if="instancesLoading && !instance" class="state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在加载 Bot…
      </div>
      <div v-else-if="instancesError && !instance" class="state state--error" role="alert">
        <span>{{ instancesError }}</span>
        <button type="button" class="btn" @click="reloadInstances">重试</button>
      </div>
      <div v-else-if="!instanceId" class="empty">
        <h2>选择一个常驻 Bot</h2>
        <p>从左侧 Bot 区进入，查看待处理事项、派发任务和运行过程。</p>
        <RouterLink to="/bot-templates" class="btn btn-primary">打开模板库</RouterLink>
      </div>
      <div v-else-if="instancesLoaded && !instance" class="empty">
        <h2>Bot 不存在或不可见</h2>
        <p>实例可能已停用，或已不在你的可问范围内。</p>
        <RouterLink to="/bot-templates" class="btn">从模板库重新启用</RouterLink>
      </div>
      <template v-else-if="instance">
        <section class="dispatch-section" aria-label="交给它一件事">
          <form class="dispatch-form" @submit.prevent="dispatch">
            <div class="dispatch-fields">
              <label for="bot-dispatch-intent" class="sr-only">交给它一件事</label>
              <textarea
                id="bot-dispatch-intent"
                v-model="intent"
                rows="2"
                placeholder="交给它一件事…"
                :disabled="instance.status !== 'ACTIVE' || dispatching"
              />
              <label for="bot-dispatch-done-means" class="sr-only">完成标准（可选）</label>
              <textarea
                id="bot-dispatch-done-means"
                v-model="doneMeans"
                rows="1"
                maxlength="2000"
                placeholder="完成标准（可选）"
                :disabled="instance.status !== 'ACTIVE' || dispatching"
              />
            </div>
            <button
              type="submit"
              class="btn btn-primary"
              :disabled="!intent.trim() || instance.status !== 'ACTIVE' || dispatching"
            >
              <Loader2 v-if="dispatching" :size="14" class="spinning" />
              <Send v-else :size="14" />
              派发
            </button>
          </form>
          <p v-if="instance.status !== 'ACTIVE'" class="status-note">
            {{
              instance.invalid_reason ||
              (instance.status === 'PENDING_BINDING' ? '等待接入 Plane' : '实例当前已暂停')
            }}
          </p>
        </section>

        <div class="tabs" role="tablist" aria-label="Bot 首页">
          <button
            v-for="tab in tabs"
            :key="tab.id"
            type="button"
            role="tab"
            class="tab"
            :class="{ active: activeTab === tab.id }"
            :aria-selected="activeTab === tab.id"
            @click="selectTab(tab.id)"
          >
            <component :is="tab.icon" :size="14" aria-hidden="true" />
            {{ tab.label }}
            <span v-if="tab.id === 'items' && itemsCount" class="tab-count">{{ itemsCount }}</span>
          </button>
        </div>

        <section v-if="activeTab === 'items'" role="tabpanel" aria-label="事项">
          <BotItemsPanel
            ref="itemsRef"
            :instance="instance"
            :can-manage="instance.can_manage === true"
            :focus-item-id="String(route.query.item || '')"
            @changed="onPanelChanged"
          />
        </section>
        <section v-else-if="activeTab === 'automations'" role="tabpanel" aria-label="自动化">
          <BotAutomationsPanel
            ref="automationsRef"
            :instance="instance"
            :can-manage="instance.can_manage === true"
            @changed="onPanelChanged"
            @open-items="selectTab('items')"
          />
        </section>
        <section v-else-if="activeTab === 'memory'" role="tabpanel" aria-label="记忆">
          <BotMemoryPanel
            ref="memoryRef"
            :instance="instance"
            :can-manage="instance.can_manage === true"
            @changed="onPanelChanged"
          />
        </section>
        <section v-else-if="activeTab === 'runs'" role="tabpanel" aria-label="运行">
          <BotRunsPanel
            ref="runsRef"
            :instance="instance"
            :can-manage="instance.can_manage === true"
            @changed="onPanelChanged"
            @open-item="openItem"
          />
        </section>
        <section v-else role="tabpanel" aria-label="设置">
          <BotSettingsPanel
            ref="settingsRef"
            :instance="instance"
            :can-manage="instance.can_manage === true"
            @updated="onInstanceUpdated"
          />
        </section>
      </template>
    </div>
  </main>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import {
  BookOpen,
  CalendarClock,
  ListChecks,
  Loader2,
  RefreshCw,
  Send,
  Settings,
  Workflow
} from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotItemsPanel from '@/components/bots/BotItemsPanel.vue'
import BotAutomationsPanel from '@/components/bots/BotAutomationsPanel.vue'
import BotMemoryPanel from '@/components/bots/BotMemoryPanel.vue'
import BotRunsPanel from '@/components/bots/BotRunsPanel.vue'
import BotSettingsPanel from '@/components/bots/BotSettingsPanel.vue'
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'

const route = useRoute()
const router = useRouter()
const botsStore = useBotsStore()
const {
  isLoading: instancesLoading,
  hasLoaded: instancesLoaded,
  error: instancesError
} = storeToRefs(botsStore)

const instanceId = computed(() => String(route.params.instance_id || ''))
const storeInstance = computed(() =>
  instanceId.value ? botsStore.getInstance(instanceId.value) : null
)
const instance = ref(null)
const refreshing = ref(false)
const notice = ref(null)
const intent = ref('')
const doneMeans = ref('')
const dispatching = ref(false)
const activeTab = ref('items')
const itemsRef = ref(null)
const automationsRef = ref(null)
const memoryRef = ref(null)
const runsRef = ref(null)
const settingsRef = ref(null)
let loadVersion = 0

const tabs = [
  { id: 'items', label: '事项', icon: ListChecks },
  { id: 'automations', label: '自动化', icon: CalendarClock },
  { id: 'memory', label: '记忆', icon: BookOpen },
  { id: 'runs', label: '运行', icon: Workflow },
  { id: 'settings', label: '设置', icon: Settings }
]

const itemsCount = computed(() => {
  const counts = instance.value?.counts || {}
  return (
    Number(counts.needs_you || 0) +
    Number(counts.in_progress || 0) +
    Number(counts.suggested || 0) +
    Number(counts.planned || 0)
  )
})

const botName = (bot) => bot?.display?.name || bot?.bot_slug || 'Bot'
const visibilityLabel = (bot) => {
  if (bot.visibility === 'workspace') return '工作区'
  if (bot.visibility === 'team') return '团队'
  return '个人'
}
const statusLabel = (bot) =>
  ({
    ACTIVE: '可派发',
    PAUSED: '已暂停',
    INVALID: '实例失效',
    PENDING_BINDING: '等待接入'
  })[bot.status] || bot.status
const statusTone = (bot) => {
  if (bot.status === 'ACTIVE') return 'chip--accent'
  if (bot.status === 'PAUSED' || bot.status === 'PENDING_BINDING') return 'chip--warn'
  return 'chip--danger'
}
const automationLabel = (bot) => {
  if (bot.automation_state === 'approved') return '可自动化'
  if (bot.automation_state === 'pending_approval') return '自动化未批准'
  if (bot.automation_state === 'blocked') return '自动化不可用'
  return '仅派发'
}
const automationTone = (bot) => {
  if (bot.automation_state === 'approved') return 'chip--accent'
  if (bot.automation_state === 'pending_approval' || bot.automation_state === 'blocked') {
    return 'chip--warn'
  }
  return ''
}

const reloadInstances = () => {
  return botsStore
    .loadInstances({ force: true })
    .then(refresh)
    .catch(() => undefined)
}

const refresh = async () => {
  if (!instanceId.value) {
    instance.value = null
    return
  }
  const version = ++loadVersion
  refreshing.value = true
  notice.value = null
  try {
    const fresh = await botApi.getInstance(instanceId.value)
    if (version !== loadVersion) return
    instance.value = fresh
    const index = botsStore.instances.findIndex(
      (item) => item.instance_id === fresh.instance_id
    )
    if (index >= 0) botsStore.instances.splice(index, 1, fresh)
  } catch (failure) {
    if (version !== loadVersion) return
    const status = failure?.status ?? failure?.response?.status
    if (status === 404) {
      instance.value = null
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

const selectTab = (tab) => {
  activeTab.value = tab
}

const openItem = async (itemId) => {
  if (itemId) await router.replace({ query: { ...route.query, item: itemId } })
  activeTab.value = 'items'
  await itemsRef.value?.reload?.()
}

const dispatch = async () => {
  const text = intent.value.trim()
  if (!text || !instance.value || dispatching.value) return
  if (instance.value.status !== 'ACTIVE') return
  dispatching.value = true
  notice.value = null
  try {
    const item = await botApi.dispatch(
      instance.value.instance_id,
      text,
      null,
      doneMeans.value.trim()
    )
    intent.value = ''
    doneMeans.value = ''
    activeTab.value = 'items'
    await refresh()
    await itemsRef.value?.reload?.()
    // refresh() 会清空 notice，因此起跑失败提示必须在刷新与事项重载之后再写。
    notice.value = item?.start_failed
      ? { kind: 'error', text: `事项已创建，但运行未能启动：${item.error_code || '未知错误'}` }
      : { kind: 'success', text: `已创建事项：${item?.title || text.slice(0, 40)}` }
    botsStore.refreshCounts().catch(() => undefined)
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text:
        failure?.response?.data?.detail?.message || failure?.message || '派发失败，请重试'
    }
  } finally {
    dispatching.value = false
  }
}

const onPanelChanged = () => {
  botsStore.refreshCounts().catch(() => undefined)
}

const onInstanceUpdated = async (updated) => {
  if (updated) instance.value = updated
  notice.value = { kind: 'success', text: '设置已保存。' }
  botsStore.refreshCounts().catch(() => undefined)
  await refresh()
}

watch(instanceId, () => {
  activeTab.value = 'items'
  notice.value = null
  instance.value = storeInstance.value || null
  void refresh()
})

watch(storeInstance, (value) => {
  if (value && !refreshing.value) instance.value = value
})

watch(
  () => route.query.tab,
  (tab) => {
    const next = String(tab || '')
    if (tabs.some((item) => item.id === next)) activeTab.value = next
  },
  { immediate: true }
)

onMounted(async () => {
  if (!botsStore.hasLoaded) await botsStore.loadInstances().catch(() => undefined)
  instance.value = storeInstance.value || null
  await refresh()
})
</script>

<style scoped>
.bots-view {
  min-height: 100%;
  background: var(--gray-0);
  color: var(--color-text);
}

.bots-shell {
  display: flex;
  max-width: 1040px;
  min-height: 100%;
  flex-direction: column;
  gap: 16px;
  margin: 0 auto;
  padding: 24px 20px 48px;
}

.bots-page-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.header-copy {
  min-width: 0;
  flex: 1;
}

.eyebrow {
  margin: 0 0 6px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  font-weight: 500;
}

.identity {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.identity-copy {
  min-width: 0;
}

.identity h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
}

.purpose {
  margin: 4px 0 8px;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.55;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  padding: 2px 7px;
  border: 1px solid var(--gray-150);
  border-radius: 999px;
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 18px;
}

.chip--accent {
  border-color: var(--main-200);
  background: var(--main-30);
  color: var(--main-700);
}

.chip--warn {
  border-color: var(--color-warning-100);
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.chip--danger {
  border-color: var(--color-error-100);
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.header-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 30px;
  padding: 0 11px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  text-decoration: none;
  cursor: pointer;
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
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

.state,
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 44px 16px;
  color: var(--color-text-secondary);
  font-size: 13px;
  text-align: center;
}

.state {
  flex-direction: row;
  justify-content: center;
}

.state--error {
  color: var(--color-error-700);
}

.empty h2 {
  margin: 0;
  font-size: 15px;
  color: var(--color-text);
}

.empty p {
  margin: 0;
  font-size: 12px;
}

.dispatch-section {
  padding: 12px;
  border: 1px solid var(--gray-150);
  border-radius: 10px;
  background: var(--gray-50);
}

.dispatch-form {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

.dispatch-fields {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.dispatch-fields textarea {
  flex: none;
  width: 100%;
}

.dispatch-form textarea {
  min-height: 44px;
  max-height: 120px;
  flex: 1;
  padding: 9px 10px;
  border: 1px solid var(--gray-200);
  border-radius: 8px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  resize: vertical;
}

.status-note {
  margin: 8px 0 0;
  color: var(--color-warning-700);
  font-size: 11px;
}

.tabs {
  display: flex;
  gap: 4px;
  padding-bottom: 6px;
  overflow-x: auto;
  border-bottom: 1px solid var(--gray-150);
  overscroll-behavior-x: contain;
}

.tab {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
  padding: 7px 11px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.tab:hover {
  background: var(--gray-100);
}

.tab.active {
  background: var(--main-30);
  color: var(--main-700);
  font-weight: 600;
}

.tab-count {
  min-width: 16px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--color-warning-500);
  color: var(--main-0);
  font-size: 9px;
  line-height: 16px;
  text-align: center;
}

.notice {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gray-50);
  font-size: 12px;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .bots-shell {
    padding: 16px 12px 36px;
  }

  .bots-page-header {
    flex-direction: column;
  }

  .header-actions {
    width: 100%;
    justify-content: flex-end;
  }

  .dispatch-form {
    align-items: stretch;
    flex-direction: column;
  }

  .dispatch-form .btn {
    align-self: flex-end;
  }
}
</style>
