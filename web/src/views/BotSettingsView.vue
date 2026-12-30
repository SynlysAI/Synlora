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
        <RouterLink :to="`/bots/${instance.instance_id}`" class="btn">
          <MessageSquare :size="15" aria-hidden="true" />
          返回对话
        </RouterLink>
      </header>

      <div class="settings-layout">
        <aside class="settings-nav" aria-label="设置模块">
          <RouterLink
            v-for="module in visibleModules"
            :key="module.id"
            :to="{
              path: `/bots/${instance.instance_id}/settings/${module.id}`,
              query: manageContext ? { manage: '1' } : {}
            }"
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
        </aside>

        <section class="settings-content">
          <header class="module-head">
            <h2>{{ activeModule.label }}</h2>
            <span>{{ activeModule.description }}</span>
          </header>
          <BotWorkspaceBindingPanel
            v-if="activeSection === 'workspace'"
            :instance="instance"
            @updated="onUpdated"
          />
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
  ListChecks,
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
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'
import { botDisplayName } from '@/utils/bot_mentions'
import { botIsArchived } from '@/utils/botPresentation'
import { loadBotSettingsInstance } from '@/utils/botNavigation'

const modules = [
  {
    id: 'profile',
    label: '基本资料',
    description: '名称、头像与职责',
    icon: CircleUserRound
  },
  {
    id: 'access',
    label: '使用权限',
    description: '审批方式与可见范围',
    icon: ShieldCheck
  },
  {
    id: 'workspace',
    label: '工作区',
    description: '绑定、谁能问与上下架',
    icon: Building2
  },
  {
    id: 'automation',
    label: '自动化与记忆',
    description: '无人值守和实例记忆',
    icon: CalendarClock
  },
  {
    id: 'limits',
    label: '运行限额',
    description: '并发与每日上限',
    icon: ListChecks
  },
  {
    id: 'notifications',
    label: '通知与升级',
    description: '收件人、升级与频率',
    icon: MessageSquare
  },
  {
    id: 'advanced',
    label: '高级运行',
    description: '模型、步数与上下文限额',
    icon: SlidersHorizontal
  },
  {
    id: 'lifecycle',
    label: '实例管理',
    description: '暂停、恢复与移除',
    icon: Power
  }
]

const route = useRoute()
const router = useRouter()
const botsStore = useBotsStore()
const { hasLoaded } = storeToRefs(botsStore)

const instance = ref(null)
const loading = ref(false)
const loadError = ref('')
const instanceId = computed(() => String(route.params.instance_id || ''))
const manageContext = computed(() => String(route.query.manage || '') === '1')
const visibleModules = computed(() =>
  modules.filter((module) => {
    const current = instance.value
    if (current?.visibility === 'workspace' && current?.can_manage !== true) {
      return module.id === 'workspace'
    }
    if (module.id === 'workspace') {
      return current?.visibility === 'workspace'
    }
    if (module.id === 'lifecycle') return current?.visibility !== 'workspace'
    return true
  })
)
const activeSection = computed(() => {
  const value = String(route.params.section || 'profile')
  return visibleModules.value.some((module) => module.id === value)
    ? value
    : visibleModules.value[0]?.id || 'profile'
})
const activeModule = computed(
  () =>
    visibleModules.value.find((module) => module.id === activeSection.value) ||
    visibleModules.value[0]
)
const botName = computed(() => botDisplayName(instance.value))

const refresh = async () => {
  if (!instanceId.value) {
    instance.value = null
    return
  }
  instance.value = null
  loading.value = true
  loadError.value = ''
  try {
    instance.value = await loadBotSettingsInstance({
      instanceId: instanceId.value,
      manageContext: manageContext.value,
      getInstance: (id, params) => botApi.getInstance(id, params),
      removeManageContext: () =>
        router.replace({ query: { ...route.query, manage: undefined } })
    })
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
  const index = botsStore.instances.findIndex((entry) => entry.instance_id === updated.instance_id)
  if (index >= 0) botsStore.instances.splice(index, 1, updated)
}

const onArchived = (updated) => {
  const index = botsStore.instances.findIndex((entry) => entry.instance_id === updated.instance_id)
  if (index >= 0) botsStore.instances.splice(index, 1)
  void router.push('/bots')
}

watch(
  () => route.params.instance_id,
  async () => {
    instance.value = null
    if (!hasLoaded.value) {
      await botsStore.loadInstances().catch(() => undefined)
    }
    const cached = botsStore.getInstance(instanceId.value)
    if (cached) instance.value = cached
    await refresh()
  }
)

onMounted(async () => {
  if (!hasLoaded.value) {
    await botsStore.loadInstances().catch(() => undefined)
  }
  const cached = botsStore.getInstance(instanceId.value)
  if (cached) instance.value = cached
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
    padding: 9px 14px;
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
    gap: 2px;
    width: 100%;
    max-width: 100%;
    margin: 0;
    padding: 0 0 8px;
    overflow-x: auto;
    border-bottom: 1px solid var(--gray-150);
  }

  .nav-item {
    flex: 0 0 auto;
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
