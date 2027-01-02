<template>
  <main class="bot-settings-view">
    <div v-if="loading && !instance" class="page-state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取 Bot…
    </div>
    <div v-else-if="loadError" class="page-state page-state--error" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="btn" @click="refresh">重试</button>
    </div>
    <div v-else-if="!instance" class="page-empty">
      <h1>Bot 不存在或不可见</h1>
      <p>实例可能已停用，或已不在你的可问范围内。</p>
      <RouterLink to="/bots" class="btn">返回 Bot</RouterLink>
    </div>

    <div v-else class="settings-page">
      <header class="settings-header">
        <div class="header-identity">
          <BotAvatar :avatar="instance.display?.avatar" :name="botName" :size="34" />
          <div>
            <p>Bot 设置</p>
            <h1>{{ botName }}</h1>
          </div>
        </div>
        <div class="settings-header-actions">
          <button type="button" class="btn" :disabled="loading" @click="refresh">
            刷新 Bot
          </button>
          <BotWorkbenchNav :entries="workbenchLinks" active="settings" />
        </div>
      </header>

      <div class="settings-layout">
        <aside class="settings-nav" aria-label="设置模块">
          <RouterLink
            v-for="module in visibleModules"
            :key="module.id"
            :to="moduleHref(module.id)"
            class="nav-item"
            :class="{ active: activeSection === module.id }"
            :aria-current="activeSection === module.id ? 'page' : undefined"
          >
            <component :is="module.icon" :size="15" aria-hidden="true" />
            <span>
              <strong>{{ module.label }}</strong>
              <small>{{ module.description }}</small>
            </span>
          </RouterLink>
          <section v-if="unavailableModules.length" class="unavailable-modules" aria-label="不适用模块">
            <strong>不适用模块</strong>
            <p v-for="module in unavailableModules" :key="module.id">
              {{ module.label }}：{{ module.reason }}
            </p>
          </section>
        </aside>

        <section class="settings-content">
          <header class="module-head">
            <h2>{{ activeModule.label }}</h2>
            <span>{{ activeModule.description }}</span>
          </header>
          <p v-if="projectionWarning" class="projection-warning" role="status">
            {{ projectionWarning }}
          </p>
          <template v-if="activeSection === 'availability'">
            <BotSettingsPanel
              :instance="instance"
              :projection="projection"
              :can-manage="instance.can_manage === true && !botIsArchived(instance)"
              section="availability"
              @updated="onUpdated"
            />
            <BotWorkspaceBindingPanel
              v-if="projection?.settings?.availability?.workspace_binding?.available"
              :instance="instance"
              @updated="onUpdated"
            />
          </template>
          <BotLifecyclePanel
            v-else-if="activeSection === 'lifecycle'"
            :instance="instance"
            :can-manage="instance.can_manage === true"
            @updated="onUpdated"
            @archived="onArchived"
          />
          <BotSettingsPanel
            v-else
            :instance="instance"
            :projection="projection"
            :can-manage="instance.can_manage === true && !botIsArchived(instance)"
            :section="activeSection"
            @updated="onUpdated"
          />
        </section>
      </div>
    </div>
  </main>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import {
  Building2,
  CalendarClock,
  CircleUserRound,
  Loader2,
  MessageSquare,
  Power,
  ShieldCheck,
  SlidersHorizontal
} from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotLifecyclePanel from '@/components/bots/BotLifecyclePanel.vue'
import BotSettingsPanel from '@/components/bots/BotSettingsPanel.vue'
import BotWorkspaceBindingPanel from '@/components/bots/BotWorkspaceBindingPanel.vue'
import BotWorkbenchNav from '@/components/bots/BotWorkbenchNav.vue'
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'
import { botDisplayName } from '@/utils/bot_mentions'
import { botIsArchived } from '@/utils/botPresentation'
import {
  botSettingsHref,
  botWorkbenchLinks,
  loadBotSettingsInstance,
  loadBotSettingsProjection
} from '@/utils/botNavigation'

const MODULE_ICONS = {
  profile: CircleUserRound,
  availability: ShieldCheck,
  capabilities: Building2,
  automation: CalendarClock,
  notifications: MessageSquare,
  advanced: SlidersHorizontal,
  lifecycle: Power
}
const SECTION_ALIASES = {
  access: 'availability',
  workspace: 'availability',
  limits: 'automation'
}

const route = useRoute()
const router = useRouter()
const botsStore = useBotsStore()
const { hasLoaded } = storeToRefs(botsStore)

const instance = ref(null)
const projection = ref(null)
const loading = ref(false)
const loadError = ref('')
const projectionWarning = ref('')
const instanceId = computed(() => String(route.params.instance_id || ''))
const manageContext = computed(() => String(route.query.manage || '') === '1')
const returnTab = computed(() =>
  typeof route.query.tab === 'string' && route.query.tab ? route.query.tab : ''
)
const visibleModules = computed(() =>
  (Array.isArray(projection.value?.settings?.modules)
    ? projection.value.settings.modules
    : []
  )
    .filter((module) => module?.available === true)
    .map((module) => ({
      ...module,
      icon: MODULE_ICONS[module.id] || CircleUserRound
    }))
)
const unavailableModules = computed(() =>
  (Array.isArray(projection.value?.settings?.modules)
    ? projection.value.settings.modules
    : []
  ).filter((module) => module?.available === false)
)
const requestedSection = computed(() => {
  const raw = String(route.params.section || '')
  return SECTION_ALIASES[raw] || raw
})
const activeSection = computed(() => {
  if (visibleModules.value.some((module) => module.id === requestedSection.value)) {
    return requestedSection.value
  }
  const fallback = String(projection.value?.settings?.default_module || '')
  if (visibleModules.value.some((module) => module.id === fallback)) return fallback
  return visibleModules.value[0]?.id || 'profile'
})
const activeModule = computed(
  () =>
    visibleModules.value.find((module) => module.id === activeSection.value) ||
    visibleModules.value[0] || {
      id: 'profile',
      label: '基本资料',
      description: ''
    }
)
const botName = computed(() => botDisplayName(instance.value))
const workbenchLinks = computed(() =>
  botWorkbenchLinks(instance.value, projection.value, { tab: returnTab.value })
)

const removeManageContext = () =>
  router.replace({ query: { ...route.query, manage: undefined } })

const moduleHref = (moduleId) => {
  const target = botSettingsHref(instanceId.value, instance.value, moduleId)
  return {
    ...target,
    query: {
      ...target.query,
      ...(returnTab.value ? { tab: returnTab.value } : {})
    }
  }
}

const reloadProjection = async () => {
  try {
    const loaded = await loadBotSettingsProjection({
      instanceId: instanceId.value,
      manageContext: manageContext.value,
      getProjection: (id, params) => botApi.getWorkbenchProjection(id, params),
      removeManageContext
    })
    projection.value = loaded
    if (instance.value) botsStore.setProjection(loaded)
    projectionWarning.value = ''
  } catch {
    projectionWarning.value = '设置适用性暂时无法更新，当前页面保留上次结果。'
  }
}

const refresh = async () => {
  if (!instanceId.value) {
    instance.value = null
    projection.value = null
    return
  }
  instance.value = null
  loading.value = true
  loadError.value = ''
  projectionWarning.value = ''
  try {
    const [loadedInstance, loadedProjection] = await Promise.all([
      loadBotSettingsInstance({
        instanceId: instanceId.value,
        manageContext: manageContext.value,
        getInstance: (id, params) => botApi.getInstance(id, params),
        removeManageContext
      }),
      loadBotSettingsProjection({
        instanceId: instanceId.value,
        manageContext: manageContext.value,
        getProjection: (id, params) => botApi.getWorkbenchProjection(id, params),
        removeManageContext
      })
    ])
    instance.value = loadedInstance
    projection.value = loadedProjection
    botsStore.setInstance(loadedInstance, loadedProjection)
  } catch (failure) {
    loadError.value =
      failure?.response?.data?.detail?.message || failure?.message || '无法读取 Bot 设置'
  } finally {
    loading.value = false
  }
}

const onUpdated = (updated) => {
  if (!updated) return
  instance.value = updated
  botsStore.setInstance(updated)
  void reloadProjection()
}

const onArchived = (updated) => {
  if (updated?.instance_id) botsStore.removeInstance(updated.instance_id)
  void router.push('/bots')
}

watch(
  () => route.params.instance_id,
  async () => {
    instance.value = null
    projection.value = null
    if (!hasLoaded.value) {
      await botsStore.loadInstances().catch(() => undefined)
    }
    const cached = botsStore.getInstance(instanceId.value)
    if (cached) instance.value = cached
    const cachedProjection = botsStore.getProjection(instanceId.value)
    if (cachedProjection) projection.value = cachedProjection
    await refresh()
  }
)

onMounted(async () => {
  if (!hasLoaded.value) {
    await botsStore.loadInstances().catch(() => undefined)
  }
  const cached = botsStore.getInstance(instanceId.value)
  if (cached) instance.value = cached
  const cachedProjection = botsStore.getProjection(instanceId.value)
  if (cachedProjection) projection.value = cachedProjection
  await refresh()
})
</script>

<style scoped>
.bot-settings-view {
  min-height: 100%;
  background: var(--gray-0);
  color: var(--color-text);
}

.settings-page {
  min-height: 100%;
}

.settings-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 62px;
  padding: 10px 22px;
  border-bottom: 1px solid var(--gray-150);
  background: var(--gray-0);
}

.settings-header-actions {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
}

.header-identity {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 10px;
}

.header-identity p {
  margin: 0 0 1px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.header-identity h1 {
  margin: 0;
  overflow: hidden;
  font-size: 15px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.settings-layout {
  display: grid;
  grid-template-columns: 220px minmax(0, 760px);
  justify-content: center;
  gap: 36px;
  padding: 28px 24px 56px;
}

.settings-nav {
  display: flex;
  align-self: start;
  flex-direction: column;
  gap: 2px;
  position: sticky;
  top: 24px;
}

.nav-item {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  padding: 8px 10px;
  border-radius: 7px;
  color: var(--color-text-secondary);
  text-decoration: none;
}

.nav-item:hover {
  background: var(--gray-50);
  color: var(--color-text);
}

.nav-item:focus-visible {
  outline: 2px solid var(--main-color);
  outline-offset: 1px;
}

.nav-item.active {
  background: var(--main-30);
  color: var(--main-700);
}

.nav-item > svg {
  flex: 0 0 auto;
  margin-top: 1px;
}

.nav-item > span {
  display: flex;
  min-width: 0;
  flex-direction: column;
}

.nav-item strong {
  font-size: 12px;
  font-weight: 500;
}

.nav-item small {
  margin-top: 2px;
  color: var(--color-text-tertiary);
  font-size: 10px;
  line-height: 1.35;
}

.nav-item.active small {
  color: var(--main-700);
  opacity: 0.72;
}

.unavailable-modules {
  margin-top: 10px;
  padding: 10px;
  border: 1px dashed var(--gray-200);
  border-radius: 8px;
  color: var(--color-text-tertiary);
  font-size: 10px;
  line-height: 1.5;
}

.unavailable-modules strong {
  color: var(--color-text-secondary);
  font-size: 11px;
  font-weight: 500;
}

.unavailable-modules p {
  margin: 4px 0 0;
}

.settings-content {
  min-width: 0;
}

.module-head {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--gray-150);
}

.module-head h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}

.module-head span {
  display: block;
  margin-top: 5px;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.projection-warning {
  margin: 12px 0 0;
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 11px;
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

.btn:hover {
  background: var(--gray-50);
}

.btn:focus-visible {
  outline: 2px solid var(--main-color);
  outline-offset: 2px;
}

.page-state,
.page-empty {
  display: flex;
  min-height: 100%;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 44px 20px;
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

.page-empty h1 {
  margin: 0;
  color: var(--color-text);
  font-size: 16px;
}

.page-empty p {
  margin: 0;
  font-size: 12px;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 900px) {
  .settings-header {
    align-items: flex-start;
    flex-wrap: wrap;
    padding: 9px 14px;
  }

  .settings-header-actions {
    width: 100%;
    justify-content: flex-start;
  }

  .settings-layout {
    display: flex;
    flex-direction: column;
    gap: 20px;
    padding: 16px 14px 40px;
  }

  .settings-nav {
    position: static;
    align-self: stretch;
    flex-direction: row;
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 2px;
    width: 100%;
    max-width: 100%;
    margin: 0;
    padding: 0 0 8px;
    overflow-x: visible;
    border-bottom: 1px solid var(--gray-150);
  }

  .unavailable-modules {
    flex-basis: 100%;
    margin-top: 4px;
  }

  .nav-item {
    flex: 0 0 auto;
    align-self: flex-start;
    align-items: center;
    padding: 6px 9px;
  }

  .nav-item small {
    display: none;
  }
}

@media (prefers-reduced-motion: reduce) {
  .spinning {
    animation: none;
  }
}
</style>
