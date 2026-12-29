<template>
  <section class="bot-list-panel">
    <header class="bot-list-header">
      <div>
        <h2>常驻 Bot</h2>
        <p>长期驻留、可派发与自动化的助手；由对话智能体提供能力。</p>
      </div>
      <div class="bot-list-actions">
        <RouterLink to="/bot-templates" class="btn">
          <Search :size="14" aria-hidden="true" />
          模板库
        </RouterLink>
        <RouterLink
          to="/agent?prefill=%E5%B8%AE%E6%88%91%E5%88%9B%E5%BB%BA%E4%B8%80%E4%B8%AA%E5%B8%B8%E9%A9%BB%20Bot%EF%BC%9A"
          class="btn btn-primary"
        >
          <Plus :size="14" aria-hidden="true" />
          新建 Bot
        </RouterLink>
      </div>
    </header>

    <p v-if="isLoading && !instances.length" class="bot-list-state" role="status">
      <Loader2 :size="14" class="spinning" />
      正在加载…
    </p>
    <button
      v-else-if="error && !instances.length"
      type="button"
      class="bot-list-state"
      @click="refresh"
    >
      Bot 不可用 · 重试
    </button>
    <p v-else-if="!instances.length" class="bot-list-state">
      还没有常驻 Bot。从模板库启用，或用一句话新建。
    </p>
    <ul v-else class="bot-list" aria-label="常驻 Bot 列表">
      <li v-for="instance in sortedInstances" :key="instance.instance_id">
        <RouterLink :to="`/bots/${instance.instance_id}`" class="bot-list-item">
          <BotAvatar :avatar="instance.display?.avatar" :name="botName(instance)" :size="28" />
          <span class="bot-list-copy">
            <span class="bot-list-name">{{ botName(instance) }}</span>
            <span class="bot-list-meta">{{ botMeta(instance) }}</span>
          </span>
          <span class="bot-list-chips">
            <span v-if="needsYou(instance)" class="bot-list-badge">
              {{ needsYou(instance) > 99 ? '99+' : needsYou(instance) }}
            </span>
            <span class="bot-list-chip">{{ visibilityLabel(instance) }}</span>
            <span class="bot-list-chip" :class="`bot-list-chip--${statusTone(instance)}`">
              {{ botStatusLabel(instance) }}
            </span>
          </span>
        </RouterLink>
      </li>
    </ul>
  </section>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { storeToRefs } from 'pinia'
import { Loader2, Plus, Search } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import { useBotsStore } from '@/stores/bots'
import { botUsesPlane } from '@/utils/botRuns'
import {
  botIsArchived,
  botStatusDetail,
  botStatusLabel
} from '@/utils/botPresentation'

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
const visibilityLabel = (instance) => {
  if (instance.visibility === 'workspace') return '工作区'
  if (instance.visibility === 'team') return '团队'
  return '个人'
}
const statusTone = (instance) => {
  if (botIsArchived(instance)) return 'muted'
  if (instance.status === 'ACTIVE') return 'active'
  if (instance.status === 'INVALID') return 'danger'
  return 'warning'
}
const botMeta = (instance) => {
  if (botIsArchived(instance) || instance.status === 'INVALID' || instance.binding_error) {
    return botStatusDetail(instance)
  }
  if (instance.status === 'PENDING_BINDING') return '等待接入 Plane'
  if (instance.status === 'PAUSED') return '已暂停'
  if (botUsesPlane(instance) && !instance.plane_workspace && planeAccountLinked.value) {
    return '未接入 Plane 工作区'
  }
  const counts = instance.counts || {}
  if (needsYou(instance)) return `${needsYou(instance)} 待你处理`
  if (counts.in_progress) return `${counts.in_progress} 进行中`
  return instance.bot?.purpose || '暂无事项'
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

.bot-list-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.bot-list-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.bot-list-header h2 {
  margin: 0;
  font-size: 16px;
}

.bot-list-header p {
  margin: 4px 0 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.bot-list-actions {
  display: flex;
  gap: 8px;
}

.bot-list-state {
  margin: 0;
  padding: 24px;
  border: 1px dashed var(--gray-200);
  border-radius: 8px;
  color: var(--color-text-tertiary);
  font-size: 12px;
  text-align: center;
  background: transparent;
}

.bot-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.bot-list-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  color: inherit;
  background: var(--gray-0);
}

.bot-list-item:hover {
  border-color: var(--gray-300);
  background: var(--gray-25);
}

.bot-list-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
}

.bot-list-name {
  overflow: hidden;
  font-size: 13px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bot-list-meta {
  overflow: hidden;
  color: var(--color-text-tertiary);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bot-list-chips {
  display: flex;
  align-items: center;
  gap: 6px;
}

.bot-list-badge {
  min-width: 18px;
  padding: 1px 5px;
  border-radius: 999px;
  background: var(--color-primary-500);
  color: #fff;
  font-size: 10px;
  text-align: center;
}

.bot-list-chip {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
}

.bot-list-chip--active {
  background: var(--color-primary-50);
  color: var(--color-primary-700);
}

.bot-list-chip--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.bot-list-chip--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

@media @phone-layout {
  .bot-list-header {
    align-items: stretch;
    flex-direction: column;
    gap: 8px;
  }

  .bot-list-header > div:first-child p {
    display: none;
  }

  .bot-list-actions {
    width: 100%;
    gap: 8px;
  }

  .bot-list-actions .btn {
    flex: 1;
    min-height: @touch-target;
    justify-content: center;
    white-space: nowrap;
  }

  .bot-list-item {
    min-height: 56px;
  }

  .bot-list-name,
  .bot-list-meta {
    white-space: normal;
    overflow-wrap: anywhere;
  }

  .bot-card-grid {
    grid-template-columns: minmax(0, 1fr) !important;
    gap: 10px;
    padding: 10px 12px 16px;
  }

  .bot-card {
    min-height: 0;
  }

  .bot-card :deep(.info-card-header) {
    align-items: flex-start;
  }

  .bot-card :deep(.info-card-name) {
    white-space: normal;
    overflow-wrap: anywhere;
  }

  .bot-card :deep(.info-card-desc) {
    line-height: 1.55;
  }

  .bot-card :deep(.info-card-tags) {
    margin-top: 0;
  }

  .bot-card :deep(.card-more-action-trigger) {
    width: @touch-target;
    min-width: @touch-target;
    height: @touch-target;
  }
}
</style>
