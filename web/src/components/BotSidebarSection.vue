<template>
  <section class="bot-sidebar-section" aria-label="常驻 Bot">
    <header class="bot-sidebar-header">
      <button
        type="button"
        class="bot-sidebar-toggle"
        :aria-expanded="expanded"
        aria-controls="bot-sidebar-content"
        @click="expanded = !expanded"
      >
        <span>常驻 Bot</span>
        <ChevronDown
          :size="13"
          class="bot-sidebar-chevron"
          :class="{ collapsed: !expanded }"
          aria-hidden="true"
        />
      </button>
      <span class="bot-sidebar-header-actions">
        <RouterLink
          to="/agent?prefill=%E5%B8%AE%E6%88%91%E5%88%9B%E5%BB%BA%E4%B8%80%E4%B8%AA%E5%B8%B8%E9%A9%BB%20Bot%EF%BC%9A"
          class="bot-sidebar-create"
          aria-label="新建 Bot"
          title="新建 Bot"
        >
          <Plus :size="13" aria-hidden="true" />
        </RouterLink>
        <button
          type="button"
          class="bot-sidebar-refresh"
          aria-label="刷新常驻 Bot"
          :disabled="isLoading"
          @click="refresh"
        >
          <RefreshCw :size="13" :class="{ spinning: isLoading }" />
        </button>
      </span>
    </header>
    <CollapseTransition>
      <div v-if="expanded" id="bot-sidebar-content" class="bot-sidebar-content">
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
            :title="botPurpose(instance) || botName(instance)"
            class="bot-sidebar-item"
            :class="{
              active: route.params.instance_id === instance.instance_id,
              'has-error': needsAttention(instance)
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
      </div>
    </CollapseTransition>
  </section>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute } from 'vue-router'
import { ChevronDown, Loader2, Plus, RefreshCw } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import CollapseTransition from '@/components/common/CollapseTransition.vue'
import { useBotsStore } from '@/stores/bots'
import {
  botIsArchived,
  botPurpose,
  botStatusDetail,
  sortBotInstances
} from '@/utils/botPresentation'
import { botUsesPlane } from '@/utils/botRuns'

const route = useRoute()
const botsStore = useBotsStore()
const { instances, isLoading, error, planeAccountLinked } = storeToRefs(botsStore)
const expanded = ref(true)

const sortedInstances = computed(() => sortBotInstances(instances.value))

const botName = (instance) => instance.display?.name || instance.bot_slug || 'Bot'
const needsYou = (instance) => Number(instance.counts?.needs_you || 0)
const needsAttention = (instance) =>
  instance.status === 'INVALID' || Boolean(instance.binding_error || botIsArchived(instance))
const botMeta = (instance) => {
  if (needsAttention(instance)) return botStatusDetail(instance)
  if (instance.status === 'PENDING_BINDING') return '等待接入'
  if (instance.status === 'PAUSED') return '已暂停'
  if (botUsesPlane(instance) && !instance.plane_workspace && planeAccountLinked.value)
    return '未接入 Plane'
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

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.bot-sidebar-section {
  margin: 4px 8px 8px;
  padding-top: 8px;
  border-top: 1px solid var(--gray-200);
}

.bot-sidebar-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 6px 4px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  font-weight: 500;
}

.bot-sidebar-toggle {
  display: inline-flex;
  min-height: 24px;
  align-items: center;
  gap: 4px;
  padding: 2px 0;
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  font: inherit;
}

.bot-sidebar-toggle:hover {
  color: var(--color-text-secondary);
}

.bot-sidebar-toggle:focus-visible {
  border-radius: 4px;
  outline: 2px solid var(--main-300);
  outline-offset: 2px;
}

.bot-sidebar-chevron {
  opacity: 0.75;
  transition:
    opacity 0.15s ease,
    transform 0.2s ease;
}

.bot-sidebar-toggle:hover .bot-sidebar-chevron,
.bot-sidebar-toggle:focus-visible .bot-sidebar-chevron {
  opacity: 1;
}

.bot-sidebar-chevron.collapsed {
  transform: rotate(-90deg);
}

.bot-sidebar-create,
.bot-sidebar-refresh {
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

.bot-sidebar-create:hover,
.bot-sidebar-refresh:hover {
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

.bot-sidebar-item.has-error .bot-sidebar-meta {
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

.spinning {
  animation: bot-spin 0.9s linear infinite;
}

@keyframes bot-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .bot-sidebar-chevron {
    transition-duration: 0.01ms !important;
  }
}

@media @phone-layout {
  .bot-sidebar-toggle,
  .bot-sidebar-create,
  .bot-sidebar-refresh {
    min-width: @touch-target;
    min-height: @touch-target;
    justify-content: center;
  }

  .bot-sidebar-toggle {
    justify-content: flex-start;
  }

  .bot-sidebar-item {
    min-height: 52px;
  }
}
</style>
