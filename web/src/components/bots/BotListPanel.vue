<template>
  <section class="bot-list-panel">
    <header class="bot-list-header">
      <div>
        <h2>常驻 Bot</h2>
        <p>长期执行任务，保留事项、运行与记忆。</p>
      </div>
      <div class="bot-list-actions">
        <button
          v-if="scopeApprovalEntryVisible"
          type="button"
          class="btn"
          @click="scopeApprovalsOpen = true"
        >
          <ShieldCheck :size="14" aria-hidden="true" />
          范围审批
          <span
            class="bot-list-count"
            :class="{ 'bot-list-count--pending': scopeApprovalCount > 0 }"
          >
            {{ scopeApprovalCount }}
          </span>
        </button>
        <button
          v-if="scopeApprovalEntryVisible"
          type="button"
          class="btn"
          @click="openGovernance()"
        >
          <Settings2 :size="14" aria-hidden="true" />
          实例治理
        </button>
        <p v-else-if="scopeApprovalReadError" class="bot-list-approval-error" role="status">
          <span>{{ scopeApprovalReadError }}</span>
          <button type="button" class="text-btn" @click="refreshScopeApprovals">重试</button>
        </p>
        <RouterLink v-if="!createOpen" to="/bots/archived" class="bot-list-recovery">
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
        :title="botDisplayName(instance)"
        :subtitle="botVisibilityLabel(instance)"
        :description="botCardDescription(instance)"
        :status="cardStatus(instance)"
        class="bot-card"
        role="group"
        tabindex="0"
        :aria-label="`打开 ${botDisplayName(instance)}`"
        @click="openBot(instance)"
        @keydown.enter.self.prevent="openBot(instance)"
        @keydown.space.self.prevent="openBot(instance)"
      >
        <template #icon>
          <BotAvatar :avatar="instance.display?.avatar" :name="botDisplayName(instance)" :size="40" />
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

    <BotScopeApprovalsPanel
      :open="scopeApprovalsOpen"
      @close="closeScopeApprovals"
      @decided="refreshScopeApprovals"
      @govern="governFromApproval"
    />

    <BotGovernancePanel
      :open="governanceOpen"
      :instance-id="governanceInstanceId"
      @close="governanceOpen = false"
      @changed="onGovernanceChanged"
    />
  </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import {
  Loader2,
  Plus,
  Share2,
  Settings2,
  ShieldCheck,
  SlidersHorizontal
} from '@lucide/vue'
import { botApi } from '@/apis/bot_api'
import BotAvatar from '@/components/BotAvatar.vue'
import BotCreateDialog from '@/components/bots/BotCreateDialog.vue'
import BotGovernancePanel from '@/components/bots/BotGovernancePanel.vue'
import BotScopeApprovalsPanel from '@/components/bots/BotScopeApprovalsPanel.vue'
import ExtensionCardGrid from '@/components/extensions/ExtensionCardGrid.vue'
import InfoCard from '@/components/shared/InfoCard.vue'
import { useBotsStore } from '@/stores/bots'
import { botSettingsHref } from '@/utils/botNavigation'
import { botDisplayName } from '@/utils/bot_mentions'
import {
  botCapabilityLabel,
  botIsArchived,
  botStatusDetail,
  botStatusLabel,
  botVisibilityLabel,
  sortBotInstances
} from '@/utils/botPresentation'

const router = useRouter()
const route = useRoute()
const botsStore = useBotsStore()
const { instances, isLoading, error, planeAccountLinked } = storeToRefs(botsStore)
const createOpen = ref(false)
const scopeApprovalsOpen = ref(false)
const governanceOpen = ref(false)
const governanceInstanceId = ref('')
const scopeApprovalEntryVisible = ref(false)
const scopeApprovalCount = ref(0)
const scopeApprovalReadError = ref('')
const initialDraftId = computed(() =>
  typeof route.query.draft_id === 'string' ? route.query.draft_id : ''
)
const initialSourceMode = computed(() => {
  const value = String(route.query.source || '')
  return ['template', 'agent', 'dedicated'].includes(value) ? value : ''
})
const initialWorkspaceId = computed(() => String(route.query.workspace_id || ''))

const sortedInstances = computed(() => sortBotInstances(instances.value))
const projectionFor = (instance) => botsStore.getProjection(instance?.instance_id)

const needsYou = (instance) => Number(instance.counts?.needs_you || 0)
const botMeta = (instance) => {
  if (botIsArchived(instance) || instance.status === 'INVALID' || instance.binding_error) {
    return botStatusDetail(instance)
  }
  if (instance.status === 'PENDING_BINDING') return '等待接入 Plane'
  if (instance.status === 'PAUSED') return '已暂停'
  if (
    projectionFor(instance)?.identity?.has_plane_capabilities === true &&
    !instance.plane_workspace &&
    planeAccountLinked.value
  ) {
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
  const labels = botCapabilityLabel(projectionFor(instance))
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

/**
 * 用一次真实读取确认能否看到待裁决申请：成功才显示入口与条数；越权（403）隐藏入口，
 * 其他失败显式提示暂时无法读取并提供重试，授权仍由后端最终执行。
 */
const refreshScopeApprovals = async () => {
  try {
    const response = await botApi.listScopeApprovals('', 200)
    scopeApprovalCount.value = Array.isArray(response?.approvals)
      ? response.approvals.length
      : 0
    scopeApprovalEntryVisible.value = true
    scopeApprovalReadError.value = ''
  } catch (failure) {
    const status = failure?.response?.status ?? failure?.status
    const code = failure?.response?.data?.detail?.code || ''
    const forbidden = status === 403 || code === 'bot_forbidden'
    scopeApprovalEntryVisible.value = false
    scopeApprovalCount.value = 0
    scopeApprovalReadError.value = forbidden ? '' : '范围审批暂时无法读取'
  }
}

const closeScopeApprovals = () => {
  scopeApprovalsOpen.value = false
  refreshScopeApprovals()
}

const openGovernance = (instanceId = '') => {
  governanceInstanceId.value = String(instanceId || '')
  governanceOpen.value = true
}

const governFromApproval = (instanceId) => {
  scopeApprovalsOpen.value = false
  openGovernance(instanceId)
}

const onGovernanceChanged = () => {
  refresh()
  refreshScopeApprovals()
}

onMounted(() => {
  botsStore.loadInstances().catch(() => undefined)
  refreshScopeApprovals()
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

.bot-list-count {
  min-width: 16px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--gray-150);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 16px;
  text-align: center;
}

.bot-list-count--pending {
  background: var(--color-warning-500);
  color: var(--gray-0);
}

.bot-list-approval-error {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.text-btn {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 11px;
  cursor: pointer;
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
