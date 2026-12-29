<script setup>
import { computed, ref, watch } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'

import PageHeader from '@/components/shared/PageHeader.vue'
import AgentManagePanel from '@/components/model-management/AgentManagePanel.vue'
import ModelProviderManagePanel from '@/components/model-management/ModelProviderManagePanel.vue'
import ScheduledAgentsView from '@/views/ScheduledAgentsView.vue'
import BotListPanel from '@/components/bots/BotListPanel.vue'
import { useUserStore } from '@/stores/user'
import { useBotsStore } from '@/stores/bots'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const botsStore = useBotsStore()

const activeTab = ref('agents')
const agentPanelRef = ref(null)
const providerPanelRef = ref(null)
const schedulePanelRef = ref(null)

const modelManageTabs = computed(() => {
  return [
    { key: 'agents', label: '对话智能体' },
    { key: 'bots', label: '常驻 Bot' },
    { key: 'providers', label: '模型供应商' },
    { key: 'schedules', label: '定时任务 (beta)' }
  ]
})

const defaultTab = computed(() => 'agents')

const activePanel = computed(() => {
  if (activeTab.value === 'bots') return null
  if (activeTab.value === 'schedules') return schedulePanelRef.value
  if (activeTab.value === 'providers') return providerPanelRef.value
  return agentPanelRef.value
})

const activeLoading = computed(() =>
  activeTab.value === 'bots'
    ? botsStore.isLoading
    : activePanel.value?.loading || activePanel.value?.saving || false
)
const activeStats = computed(() =>
  activeTab.value === 'bots'
    ? { total: botsStore.instances.length }
    : activePanel.value?.stats || {}
)

const normalizeTab = (tab) => {
  if (tab === 'agents' || tab === 'bots' || tab === 'providers' || tab === 'schedules') return tab
  return defaultTab.value
}

watch(
  () => [route.query.tab, userStore.isAdmin],
  ([tab]) => {
    const nextTab = normalizeTab(tab)
    if (activeTab.value !== nextTab) activeTab.value = nextTab
  },
  { immediate: true }
)

function canChangeTab(nextTab) {
  if (activeTab.value !== 'schedules' || nextTab === 'schedules') return true
  return schedulePanelRef.value?.beforeLeave?.() ?? true
}

async function requestTabChange(item) {
  const nextTab = normalizeTab(item.key)
  if (nextTab === activeTab.value) return
  await router.replace({ query: { ...route.query, tab: nextTab } })
}

onBeforeRouteUpdate((to) => canChangeTab(normalizeTab(to.query.tab)))
</script>

<template>
  <div class="agent-manage-view">
    <PageHeader
      :active-key="activeTab"
      title="智能体管理"
      :tabs="modelManageTabs"
      :loading="activeLoading"
      :show-border="true"
      aria-label="智能体管理视图切换"
      @change="requestTabChange"
    >
      <template #info>
        <div v-if="activeTab === 'agents'" class="summary-strip">
          <span>{{ activeStats.total || 0 }} 个对话智能体</span>
          <span>{{ activeStats.manageable || 0 }} 个可管理</span>
        </div>
        <div v-else-if="activeTab === 'bots'" class="summary-strip">
          <span>{{ activeStats.total || 0 }} 个常驻 Bot</span>
          <span>由对话智能体提供能力</span>
        </div>
        <div v-else-if="activeTab === 'providers'" class="summary-strip">
          <span>{{ activeStats.enabled || 0 }} 个启用</span>
          <span v-if="activeStats.warning > 0" class="warning-count">
            {{ activeStats.warning }} 个凭证缺失
          </span>
          <span>{{ activeStats.models || 0 }} 个模型</span>
        </div>
      </template>
    </PageHeader>

    <p class="hub-note">
      对话智能体用于即时问答；常驻 Bot 由智能体提供能力，适合长期派发、自动化与记忆。
    </p>

    <div class="agent-manage-content">
      <div v-show="activeTab === 'agents'" class="tab-panel">
        <AgentManagePanel ref="agentPanelRef" />
      </div>
      <div v-if="activeTab === 'bots'" class="tab-panel">
        <BotListPanel />
      </div>
      <div v-if="activeTab === 'providers'" class="tab-panel">
        <ModelProviderManagePanel ref="providerPanelRef" />
      </div>
      <div v-if="activeTab === 'schedules'" class="tab-panel schedule-tab-panel">
        <ScheduledAgentsView ref="schedulePanelRef" />
      </div>
    </div>
  </div>
</template>

<style lang="less" scoped>
@import '@/assets/css/responsive.less';

.agent-manage-view {
  display: flex;
  flex-direction: column;
  min-height: 100%;
  background: var(--gray-0);
  color: var(--gray-1000);
}

.hub-note {
  margin: 0;
  padding: 8px 20px 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.agent-manage-content {
  flex: 1;
  min-height: 0;
  overflow: hidden;

  .tab-panel {
    height: 100%;
    min-height: 0;
    overflow-y: auto;
  }

  .schedule-tab-panel {
    overflow: hidden;
  }
}

.summary-strip {
  display: flex;
  gap: 8px;

  span {
    padding: 6px 10px;
    border: 1px solid var(--gray-100);
    border-radius: 7px;
    background: var(--gray-10);
    color: var(--gray-700);
    font-size: 12px;
    line-height: 18px;
  }

  .warning-count {
    background: var(--color-warning-50);
    border-color: var(--color-warning-100);
    color: var(--color-warning-700);
  }
}

@media @phone-layout {
  .agent-manage-view {
    height: 100%;
  }

  .hub-note {
    padding: 6px 12px 0;
    line-height: 1.45;
  }

  .summary-strip {
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 4px;

    span {
      padding: 3px 7px;
      font-size: 11px;
      line-height: 16px;
    }
  }
}
</style>
