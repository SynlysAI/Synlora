<template>
  <section class="bot-list-panel">
    <header class="bot-list-header">
      <div>
        <h2>常驻 Bot</h2>
        <p>长期执行任务，保留事项、运行与记忆。</p>
      </div>
      <div class="bot-list-actions">
        <RouterLink v-if="!createOpen" to="/bot-templates" class="bot-list-recovery">
          已移除的 Bot
        </RouterLink>
        <RouterLink to="/agent-manage?tab=bots&create=1" class="btn btn-primary">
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
    <p v-else-if="!instances.length" class="bot-list-state">还没有常驻 Bot。从一个常用职责开始。</p>
    <ExtensionCardGrid v-else :min-width="300" class="bot-card-grid" aria-label="常驻 Bot 列表">
      <InfoCard
        v-for="instance in sortedInstances"
        :key="instance.instance_id"
        :title="botName(instance)"
        :subtitle="visibilityLabel(instance)"
        :description="botCardDescription(instance)"
        :status="cardStatus(instance)"
        class="bot-card"
        role="group"
        tabindex="0"
        :aria-label="`打开 ${botName(instance)}`"
        @click="openBot(instance)"
        @keydown.enter.self.prevent="openBot(instance)"
        @keydown.space.self.prevent="openBot(instance)"
      >
        <template #icon>
          <BotAvatar :avatar="instance.display?.avatar" :name="botName(instance)" :size="40" />
        </template>

        <template #card-more-action-corner>
          <a-menu>
            <a-menu-item key="settings" @click="openBotSettings(instance)">
              <Settings2 :size="14" aria-hidden="true" />
              Bot 设置
            </a-menu-item>
            <a-menu-item v-if="instance.can_share === true" key="share" @click="shareBot(instance)">
              <Share2 :size="14" aria-hidden="true" />
              分享到市场
            </a-menu-item>
            <a-menu-item key="lifecycle" @click="openBotLifecycle(instance)">
              <SlidersHorizontal :size="14" aria-hidden="true" />
              {{ instance.visibility === 'workspace' ? '工作区管理' : '实例管理' }}
            </a-menu-item>
          </a-menu>
        </template>

        <template #tags>
          <span v-for="tag in capabilityTags(instance)" :key="tag" class="card-tag tag-gray">
            {{ tag }}
          </span>
        </template>
      </InfoCard>
    </ExtensionCardGrid>

    <BotCreateDialog
      :open="createOpen"
      :initial-draft-id="initialDraftId"
      :initial-source-mode="initialSourceMode"
      :initial-workspace-id="initialWorkspaceId"
      @close="closeCreate"
      @created="handleCreated"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import { Loader2, Plus, Share2, Settings2, SlidersHorizontal } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotCreateDialog from '@/components/bots/BotCreateDialog.vue'
import ExtensionCardGrid from '@/components/extensions/ExtensionCardGrid.vue'
import InfoCard from '@/components/shared/InfoCard.vue'
import { useBotsStore } from '@/stores/bots'
import { botUsesPlane } from '@/utils/botRuns'
import { botSettingsHref } from '@/utils/botNavigation'
import {
  botCapabilityLabel,
  botIsArchived,
  botStatusDetail,
  botStatusLabel
} from '@/utils/botPresentation'

const router = useRouter()
const route = useRoute()
const botsStore = useBotsStore()
const { instances, isLoading, error, planeAccountLinked } = storeToRefs(botsStore)
const createOpen = ref(false)
const initialDraftId = computed(() =>
  typeof route.query.draft_id === 'string' ? route.query.draft_id : ''
)
const initialSourceMode = computed(() => {
  const value = String(route.query.source || '')
  return ['template', 'agent', 'dedicated'].includes(value) ? value : ''
})
const initialWorkspaceId = computed(() => String(route.query.workspace_id || ''))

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
const hasAttentionStatus = (instance) =>
  botIsArchived(instance) ||
  instance.status === 'INVALID' ||
  instance.status === 'PENDING_BINDING' ||
  Boolean(instance.binding_error)
const botCardDescription = (instance) => {
  const purpose = String(instance.bot?.purpose || '').trim()
  if (hasAttentionStatus(instance)) {
    const detail = botStatusDetail(instance)
    return purpose ? `${detail} · ${purpose}` : detail
  }
  return purpose || botMeta(instance)
}
const cardStatus = (instance) => {
  if (botIsArchived(instance)) {
    return { label: botStatusLabel(instance), level: 'info', showDot: false }
  }
  if (instance.status === 'INVALID') {
    return { label: botStatusLabel(instance), level: 'error', showDot: false }
  }
  if (instance.binding_error) {
    return { label: botStatusLabel(instance), level: 'warning', showDot: false }
  }
  if (needsYou(instance)) {
    return {
      label: `${needsYou(instance) > 99 ? '99+' : needsYou(instance)} 待处理`,
      level: 'warning',
      showDot: false
    }
  }
  return {
    label: botStatusLabel(instance),
    level: instance.status === 'ACTIVE' ? 'success' : 'warning',
    showDot: false
  }
}
const capabilityTags = (instance) => {
  const labels = botCapabilityLabel(instance)
    .split('·')
    .map((item) => item.trim())
    .filter(Boolean)
  return labels.slice(0, 2)
}
const openBot = (instance) => router.push(`/bots/${instance.instance_id}`)
const openBotSettings = (instance) =>
  router.push(botSettingsHref(instance.instance_id, instance, 'profile'))
const openBotLifecycle = (instance) =>
  router.push(
    botSettingsHref(
      instance.instance_id,
      instance,
      instance.visibility === 'workspace' ? 'workspace' : 'lifecycle'
    )
  )
const shareBot = (instance) =>
  router.push({
    path: '/market',
    query: { share: '1', source: instance.bot_slug, preset_type: 'bot' }
  })
const closeCreate = () => {
  createOpen.value = false
  if (route.query.create) {
    router
      .replace({
        query: {
          ...route.query,
          create: undefined,
          draft_id: undefined,
          source: undefined,
          workspace_id: undefined
        }
      })
      .catch(() => undefined)
  }
}
const handleCreated = async (instance) => {
  createOpen.value = false
  await botsStore.loadInstances({ force: true }).catch(() => undefined)
  if (instance?.instance_id) {
    await router.push(
      instance.visibility === 'workspace'
        ? `/bots/${instance.instance_id}/settings/workspace?manage=1`
        : `/bots/${instance.instance_id}`
    )
  }
}

const refresh = () => {
  botsStore.loadInstances({ force: true }).catch(() => undefined)
}

onMounted(() => {
  botsStore.loadInstances().catch(() => undefined)
})

watch(
  () => route.query.create,
  (value) => {
    createOpen.value = value === '1'
  },
  { immediate: true }
)
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.bot-list-panel {
  display: flex;
  flex-direction: column;
}

.bot-list-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 16px var(--page-padding) 0;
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
  align-items: center;
  gap: 8px;
}

.bot-list-recovery {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-decoration: none;
}

.bot-list-recovery:hover,
.bot-list-recovery:focus-visible {
  color: var(--main-color);
  text-decoration: underline;
}

.bot-list-actions .btn {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  color: var(--gray-1000);
  background: var(--gray-0);
  font-size: 12px;
  text-decoration: none;
}

.bot-list-actions .btn:hover {
  border-color: var(--gray-300);
  background: var(--gray-25);
}

.bot-list-actions .btn-primary {
  border-color: var(--main-color);
  color: var(--gray-0);
  background: var(--main-color);
}

.bot-list-actions .btn-primary:hover {
  border-color: var(--main-600);
  background: var(--main-600);
}

.bot-list-state {
  margin: 16px var(--page-padding) 0;
  padding: 48px 24px;
  color: var(--color-text-tertiary);
  font-size: 13px;
  text-align: center;
  background: transparent;
}

.bot-card {
  min-height: 190px;
}

.bot-card:focus-visible {
  outline: 2px solid var(--main-300);
  outline-offset: 2px;
}

.bot-card :deep(.info-card-tags) {
  justify-content: flex-start;
  margin-top: auto;
}

@media @phone-layout {
  .bot-list-header {
    align-items: stretch;
    flex-direction: column;
    gap: 8px;
    padding-top: 10px;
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

  .bot-list-recovery {
    min-height: @touch-target;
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
