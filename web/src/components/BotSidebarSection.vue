<template>
  <section class="bot-sidebar-section" aria-label="常驻 Bot">
    <header class="bot-sidebar-header">
      <span>常驻 Bot</span>
      <span class="bot-sidebar-header-actions">
        <RouterLink to="/agent-manage?tab=bots" class="bot-sidebar-manage">管理</RouterLink>
        <button type="button" aria-label="刷新常驻 Bot" :disabled="isLoading" @click="refresh">
          <RefreshCw :size="13" :class="{ spinning: isLoading }" />
        </button>
      </span>
    </header>
    <p v-if="isLoading && !instances.length" class="bot-sidebar-state" role="status">
      <Loader2 :size="13" class="spinning" />
      正在加载…
    </p>
    <button
      v-else-if="error && !instances.length"
      type="button"
      class="bot-sidebar-state bot-sidebar-retry"
      @click="refresh"
    >
      Bot 不可用 · 重试
    </button>
    <p v-else-if="!instances.length" class="bot-sidebar-state">暂无可用 Bot</p>
    <nav v-else class="bot-sidebar-list" aria-label="可问的常驻 Bot">
      <RouterLink
        v-for="instance in sortedInstances"
        :key="instance.instance_id"
        :to="`/bots/${instance.instance_id}`"
        class="bot-sidebar-item"
        :class="{
          active: route.params.instance_id === instance.instance_id,
          'is-invalid': instance.status === 'INVALID'
        }"
      >
        <BotAvatar :avatar="instance.display?.avatar" :name="botName(instance)" :size="26" />
        <span class="bot-sidebar-copy">
          <span class="bot-sidebar-name">{{ botName(instance) }}</span>
          <span class="bot-sidebar-meta">{{ botMeta(instance) }}</span>
        </span>
        <span
          v-if="needsYou(instance)"
          class="bot-sidebar-badge"
          :aria-label="`${needsYou(instance)} 项待你处理`"
        >
          {{ needsYou(instance) > 99 ? '99+' : needsYou(instance) }}
        </span>
      </RouterLink>
    </nav>
    <div class="bot-sidebar-actions">
      <RouterLink
        to="/bot-templates"
        class="bot-sidebar-action"
        :class="{ active: route.name === 'BotTemplates' }"
      >
        <Search :size="13" aria-hidden="true" />
        模板库
      </RouterLink>
      <RouterLink
        to="/agent?prefill=%E5%B8%AE%E6%88%91%E5%88%9B%E5%BB%BA%E4%B8%80%E4%B8%AA%E5%B8%B8%E9%A9%BB%20Bot%EF%BC%9A"
        class="bot-sidebar-action"
      >
        <Plus :size="13" aria-hidden="true" />
        新建 Bot
      </RouterLink>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute } from 'vue-router'
import { Loader2, Plus, RefreshCw, Search } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import { useBotsStore } from '@/stores/bots'
import { botUsesPlane } from '@/utils/botRuns'

const route = useRoute()
const botsStore = useBotsStore()
const { instances, isLoading, error, planeAccountLinked } = storeToRefs(botsStore)

const sortedInstances = computed(() =>
  [...instances.value].sort((left, right) => {
    const leftNeeds = Number(left.counts?.needs_you || 0)
    const rightNeeds = Number(right.counts?.needs_you || 0)
    if (rightNeeds !== leftNeeds) return rightNeeds - leftNeeds
    const leftActive = Number(left.status === 'ACTIVE')
    const rightActive = Number(right.status === 'ACTIVE')
    if (rightActive !== leftActive) return rightActive - leftActive
    return String(right.last_activity_at || right.updated_at || '').localeCompare(
      String(left.last_activity_at || left.updated_at || '')
    )
  })
)

const botName = (instance) => instance.display?.name || instance.bot_slug || 'Bot'
const needsYou = (instance) => Number(instance.counts?.needs_you || 0)
const botMeta = (instance) => {
  if (instance.status === 'PENDING_BINDING') return '等待接入'
  if (instance.status === 'INVALID') return '实例失效'
  if (instance.status === 'PAUSED') return '已暂停'
  if (botUsesPlane(instance) && !instance.plane_workspace && planeAccountLinked.value) return '未接入 Plane'
  const counts = instance.counts || {}
  if (needsYou(instance)) return `${needsYou(instance)} 待你处理`
  if (counts.in_progress) return `${counts.in_progress} 进行中`
  if (counts.suggested) return `${counts.suggested} 条建议`
  if (counts.planned) return `${counts.planned} 条计划`
  return '暂无事项'
}

const refresh = () => {
  botsStore.loadInstances({ force: true }).catch(() => undefined)
}

onMounted(() => {
  botsStore.loadInstances().catch(() => undefined)
})
</script>

<style scoped>
.bot-sidebar-section {
  margin: 4px 8px 8px;
  padding-top: 8px;
  border-top: 1px solid var(--gray-200);
}

.bot-sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 6px 4px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  font-weight: 500;
}

.bot-sidebar-header button {
  display: inline-flex;
  width: 24px;
  height: 24px;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}

.bot-sidebar-header-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.bot-sidebar-manage {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.bot-sidebar-manage:hover {
  color: var(--color-primary-500);
}

.bot-sidebar-header button:hover {
  background: var(--gray-100);
  color: var(--color-text-secondary);
}

.bot-sidebar-state {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 30px;
  margin: 0;
  padding: 0 7px;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.bot-sidebar-retry {
  width: 100%;
  border: 0;
  background: transparent;
  cursor: pointer;
  text-align: left;
}

.bot-sidebar-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.bot-sidebar-item {
  display: flex;
  min-height: 42px;
  align-items: center;
  gap: 8px;
  padding: 5px 6px;
  border-radius: 7px;
  color: var(--color-text-secondary);
  text-decoration: none;
}

.bot-sidebar-item:hover,
.bot-sidebar-item.active {
  background: var(--gray-100);
  color: var(--color-text);
}

.bot-sidebar-item.is-invalid {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.bot-sidebar-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 1px;
}

.bot-sidebar-name,
.bot-sidebar-meta {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bot-sidebar-name {
  color: inherit;
  font-size: 12px;
  font-weight: 500;
}

.bot-sidebar-meta {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.bot-sidebar-badge {
  min-width: 16px;
  padding: 0 4px;
  border-radius: 8px;
  background: var(--color-warning-500);
  color: var(--main-0);
  font-size: 9px;
  font-weight: 600;
  line-height: 16px;
  text-align: center;
}

.bot-sidebar-actions {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px solid var(--gray-100);
}

.bot-sidebar-action {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 7px;
  border-radius: 7px;
  color: var(--color-text-secondary);
  font-size: 11px;
  text-decoration: none;
}

.bot-sidebar-action:hover,
.bot-sidebar-action.active {
  background: var(--gray-100);
  color: var(--color-text);
}

.spinning {
  animation: bot-spin 0.9s linear infinite;
}

@keyframes bot-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
