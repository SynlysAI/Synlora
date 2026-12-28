<template>
  <div ref="scrollRef" class="overview-scroll">
    <div class="overview-page">
      <header class="overview-header">
        <div class="overview-heading">
          <p class="eyebrow">常驻 Bot / 总览</p>
          <h1>需要你决定的事，<br />和正在负责的工作。</h1>
          <p class="lead">
            每位 Bot 都有自己的职责与事项。没有绑定 Plane，也能在这里完成协作。
          </p>
        </div>
        <div class="overview-header-actions">
          <RouterLink
            v-if="planeAccountLinked"
            :to="{ path: '/bots', query: { scope: 'manageable' } }"
            class="btn"
          >
            管理工作区 Bot
          </RouterLink>
          <template v-if="instances.length">
            <RouterLink to="/bot-templates" class="btn">模板库</RouterLink>
            <RouterLink :to="createHref" class="btn btn-primary">一句话创建</RouterLink>
          </template>
        </div>
      </header>

      <div v-if="instancesLoading && !instances.length" class="state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在读取常驻 Bot…
      </div>
      <div v-else-if="instancesError && !instances.length" class="state state--error" role="alert">
        <span>{{ instancesError }}</span>
        <button type="button" class="btn" @click="reloadAll">重试</button>
      </div>
      <div v-else-if="!instances.length" class="empty empty--page">
        <BotAvatar :avatar="emptyAvatar" name="常驻 Bot" :size="48" />
        <h2>还没有常驻 Bot。</h2>
        <p>从模板启用一位有明确职责的同事，或用一句话创建自己的 Bot。</p>
        <div class="empty-actions">
          <RouterLink to="/bot-templates" class="btn btn-primary">从模板库启用</RouterLink>
          <RouterLink :to="createHref" class="btn">用一句话创建</RouterLink>
        </div>
      </div>

      <template v-else>
        <div class="overview-tabs" role="tablist" aria-label="Bot 总览">
          <button
            v-for="tab in OVERVIEW_TABS"
            :id="`overview-tab-${tab.id}`"
            :key="tab.id"
            type="button"
            role="tab"
            class="overview-tab"
            :class="{ active: activeTab === tab.id }"
            :aria-selected="activeTab === tab.id"
            :aria-controls="`overview-panel-${tab.id}`"
            @click="selectTab(tab.id)"
          >
            {{ tab.label }}
            <span class="tab-count">{{ countFor(tab.status) }}</span>
          </button>
        </div>

        <div class="overview-layout">
          <section
            :id="`overview-panel-${activeTab}`"
            class="overview-panel"
            role="tabpanel"
            :aria-labelledby="`overview-tab-${activeTab}`"
          >
            <header class="overview-panel-header">
              <h2>{{ currentTab.label }}</h2>
              <span class="panel-sync">{{ syncLabel }}</span>
              <button
                type="button"
                class="icon-btn"
                aria-label="刷新总览事项"
                :disabled="itemsLoading"
                @click="reloadItems()"
              >
                <RefreshCw :size="14" :class="{ spinning: itemsLoading }" />
              </button>
            </header>

            <div v-if="syncWarning && items.length" class="sync-warning" role="status">
              <span>{{ syncWarning }}</span>
              <button type="button" class="text-btn" @click="reloadItems({ quiet: true })">
                重试
              </button>
            </div>
            <div v-if="itemsError && items.length" class="sync-warning" role="alert">
              <span>{{ itemsError }}</span>
              <button type="button" class="text-btn" @click="reloadItems()">重试</button>
            </div>

            <div v-if="itemsLoading && !items.length" class="state state--panel" role="status">
              <Loader2 :size="16" class="spinning" />
              正在读取事项…
            </div>
            <div
              v-else-if="itemsError && !items.length"
              class="state state--panel state--error"
              role="alert"
            >
              <span>{{ itemsError }}</span>
              <button type="button" class="btn" @click="reloadItems()">重试</button>
            </div>
            <div v-else-if="!items.length" class="empty empty--panel">
              <BotAvatar
                :avatar="emptyItemBot?.display?.avatar"
                :name="emptyItemBot ? botName(emptyItemBot) : 'Bot'"
                :size="48"
              />
              <h2>{{ emptyTitle }}</h2>
              <p>{{ emptyCopy }}</p>
              <button v-if="nextCursor" type="button" class="btn" :disabled="loadingMore" @click="loadMore">
                <Loader2 v-if="loadingMore" :size="13" class="spinning" />
                {{ loadingMore ? '正在查找…' : '继续查找' }}
              </button>
              <template v-else-if="activeTab === 'needs'">
                <button v-if="activeBots.length" type="button" class="btn" @click="focusTeam">
                  查看常驻 Bot 队伍
                </button>
                <RouterLink v-else to="/bot-templates" class="btn">从模板库启用</RouterLink>
              </template>
              <template v-else-if="activeBots.length">
                <p class="empty-guide">从队伍里选一位，先交代一件能说清结果的事。</p>
                <div class="quick-bots">
                  <RouterLink
                    v-for="(bot, index) in activeBots.slice(0, 3)"
                    :key="bot.instance_id"
                    :to="botLink(bot)"
                    class="btn"
                    :class="{ 'btn-primary': index === 0 }"
                  >
                    交给{{ botName(bot) }}
                  </RouterLink>
                </div>
              </template>
              <RouterLink v-else to="/bot-templates" class="btn">查看模板库</RouterLink>
            </div>
            <div v-else class="overview-list">
              <RouterLink
                v-for="item in items"
                :key="item.item_id"
                :to="itemLink(item)"
                class="overview-item"
                :data-overview-item-id="item.item_id"
                @click="handleOpenItem(item)"
              >
                <BotAvatar
                  :avatar="instanceFor(item)?.display?.avatar"
                  :name="botName(instanceFor(item))"
                  :size="32"
                />
                <span class="overview-item-copy">
                  <span class="overview-item-title">{{ item.title }}</span>
                  <span class="overview-item-summary">{{ overviewItemSummary(item) }}</span>
                  <span class="overview-item-meta">
                    {{ overviewItemMetaLabel(item, instanceFor(item)) }}
                  </span>
                </span>
                <span class="status-badge" :class="`status-badge--${itemStatusTone(item)}`">
                  {{ itemStatusLabel(item) }}
                </span>
                <ChevronRight :size="14" class="overview-chevron" aria-hidden="true" />
              </RouterLink>
            </div>

            <footer v-if="nextCursor && items.length" class="overview-panel-footer">
              <button
                type="button"
                class="btn"
                :disabled="loadingMore"
                @click="loadMore"
              >
                <Loader2 v-if="loadingMore" :size="13" class="spinning" />
                {{ loadingMore ? '正在加载…' : '加载更多' }}
              </button>
            </footer>
          </section>

          <section
            id="bot-overview-team"
            ref="teamRef"
            class="overview-panel team-panel"
            aria-label="常驻 Bot 队伍"
            tabindex="-1"
          >
            <header class="overview-panel-header">
              <h2>常驻 Bot 队伍</h2>
              <RouterLink to="/agent-manage?tab=bots" class="panel-link">管理队伍</RouterLink>
            </header>
            <div class="team-meta">
              <span class="meta-chip">{{ sortedInstances.length }} 位可见</span>
              <span class="muted">按待处理与最近活动排序</span>
            </div>
            <div v-if="instancesError" class="sync-warning" role="status">
              <span>队伍更新暂时中断，已显示的内容仍可查看。</span>
              <button type="button" class="text-btn" @click="reloadAll">重试</button>
            </div>
            <div class="team-grid">
              <article
                v-for="bot in sortedInstances"
                :key="bot.instance_id"
                class="team-card"
              >
                <RouterLink :to="botLink(bot)" class="team-identity">
                  <BotAvatar :avatar="bot.display?.avatar" :name="botName(bot)" :size="32" />
                  <span class="team-copy">
                    <span class="team-name-row">
                      <strong>{{ botName(bot) }}</strong>
                      <span class="meta-chip">{{ botVisibilityLabel(bot) }}</span>
                    </span>
                    <span class="team-purpose">
                      {{ botPurpose(bot) || '职责待补充，仍可按当前授权派发。' }}
                    </span>
                  </span>
                </RouterLink>
                <div class="team-state">
                  <span
                    class="status-badge"
                    :class="`status-badge--${overviewBotStatus(bot).tone}`"
                  >
                    {{ overviewBotStatus(bot).label }}
                  </span>
                  <span
                    class="team-summary"
                    :class="`team-summary--${overviewTeamSummary(bot).tone}`"
                  >
                    {{ overviewTeamSummary(bot).text }}
                  </span>
                  <span class="team-activity">{{ botLastActivityLabel(bot) }}</span>
                </div>
                <p v-if="botPurposePending(bot)" class="team-pending">职责待补充，不影响派发。</p>
                <footer class="team-card-footer">
                  <span class="team-capability">{{ botCapabilityLabel(bot) }}</span>
                  <RouterLink :to="botLink(bot)" class="team-action">
                    {{ bot.status === 'ACTIVE' ? '交给它' : '查看配置' }}
                  </RouterLink>
                </footer>
              </article>
            </div>
          </section>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import { ChevronRight, Loader2, RefreshCw } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import { botApi } from '@/apis/bot_api'
import { useVisiblePolling } from '@/composables/useVisiblePolling'
import { useBotsStore } from '@/stores/bots'
import {
  botCapabilityLabel,
  botLastActivityLabel,
  botPurpose,
  botPurposePending,
  botVisibilityLabel,
  itemStatusLabel,
  itemStatusTone,
  sortBotInstances
} from '@/utils/botPresentation'
import {
  OVERVIEW_TABS,
  clearOverviewReturn,
  overviewBotStatus,
  overviewCountsFromInstances,
  overviewItemMetaLabel,
  overviewItemSummary,
  overviewStatusForTab,
  overviewTabFromQuery,
  overviewTeamSummary,
  readOverviewReturn,
  rememberOverviewReturn
} from '@/utils/botOverview'

const CREATE_HREF =
  '/agent?prefill=%E5%B8%AE%E6%88%91%E5%88%9B%E5%BB%BA%E4%B8%80%E4%B8%AA%E5%B8%B8%E9%A9%BB%20Bot%EF%BC%9A'
const createHref = CREATE_HREF

const route = useRoute()
const router = useRouter()
const botsStore = useBotsStore()
const {
  instances,
  isLoading: instancesLoading,
  hasLoaded: instancesLoaded,
  error: instancesError,
  planeAccountLinked
} = storeToRefs(botsStore)

const activeTab = ref(overviewTabFromQuery(route.query.tab))
const items = ref([])
const nextCursor = ref(null)
const itemsLoading = ref(false)
const loadingMore = ref(false)
const itemsError = ref('')
const syncWarning = ref('')
const pagesLoaded = ref(0)
const scrollRef = ref(null)
const teamRef = ref(null)
let requestVersion = 0
let pendingRestore = null
let loadingInstancesHere = false

const sortedInstances = computed(() => sortBotInstances(instances.value))
const activeBots = computed(() => sortedInstances.value.filter((bot) => bot.status === 'ACTIVE'))
const instanceMap = computed(
  () => new Map(instances.value.map((instance) => [instance.instance_id, instance]))
)
const counts = computed(() => overviewCountsFromInstances(instances.value))
const currentTab = computed(
  () => OVERVIEW_TABS.find((tab) => tab.id === activeTab.value) || OVERVIEW_TABS[0]
)
const emptyAvatar = computed(
  () => activeBots.value[0]?.display?.avatar || instances.value[0]?.display?.avatar || {}
)
const emptyItemBot = computed(() => activeBots.value[0] || instances.value[0] || null)
const emptyTitle = computed(() => {
  if (nextCursor.value) return '前几页暂无可显示的事项。'
  return activeTab.value === 'needs' ? '现在没有需要你决定的事。' : '没有正在处理的事项。'
})
const emptyCopy = computed(() => {
  if (nextCursor.value) return '后面还有记录，可以继续查找；找到后会直接显示在这里。'
  return activeTab.value === 'needs'
    ? '需要回答、审批或提案确认时，Bot 会把具体选择带到这里。'
    : '交给 Bot 的事项开始运行后，会在这里显示最新进度。'
})
const syncLabel = computed(() => {
  if (syncWarning.value || itemsError.value) return '更新暂时中断'
  if (itemsLoading.value) return '正在刷新'
  return '每 15 秒静默刷新'
})

const botName = (bot) => bot?.display?.name || bot?.bot_slug || 'Bot'
const instanceFor = (item) => instanceMap.value.get(String(item?.instance_id || '')) || null
const botLink = (bot) => ({ path: `/bots/${bot.instance_id}`, query: { tab: activeTab.value } })
const itemLink = (item) => ({
  path: `/bots/${item.instance_id}`,
  query: { panel: 'items', item: item.item_id, tab: activeTab.value }
})
const countFor = (status) =>
  status === 'IN_PROGRESS' ? counts.value.in_progress : counts.value.needs_you

const dedupeItems = (list) => {
  const seen = new Set()
  return list.filter((item) => {
    if (!item?.item_id || seen.has(item.item_id)) return false
    seen.add(item.item_id)
    return true
  })
}

const fetchPageBatch = async (startCursor, maxPages, stopWhenNonEmpty) => {
  const status = overviewStatusForTab(activeTab.value)
  let cursor = startCursor || ''
  let next = null
  let pages = 0
  const collected = []
  while (pages < maxPages) {
    const response = await botApi.listOverviewItems({ status, limit: 20, cursor })
    pages += 1
    const batch = Array.isArray(response?.items) ? response.items : []
    collected.push(...batch)
    next = response?.next_cursor || null
    if (!next) break
    if (stopWhenNonEmpty && collected.length) break
    cursor = next
  }
  return { items: dedupeItems(collected), nextCursor: next, pages }
}

const findOverviewItem = (itemId) => {
  const root = scrollRef.value
  if (!root || !itemId) return null
  return (
    Array.from(root.querySelectorAll('[data-overview-item-id]')).find(
      (element) => element.getAttribute('data-overview-item-id') === itemId
    ) || null
  )
}

const restoreReturnMemory = async () => {
  if (!pendingRestore) return
  const target = pendingRestore
  pendingRestore = null
  await nextTick()
  if (scrollRef.value) scrollRef.value.scrollTop = target.scrollTop
  if (target.itemId) {
    const element = findOverviewItem(target.itemId)
    element?.focus?.({ preventScroll: true })
  }
  clearOverviewReturn()
}

const loadItems = async ({ quiet = false } = {}) => {
  if (!instances.value.length) {
    items.value = []
    nextCursor.value = null
    pagesLoaded.value = 0
    itemsError.value = ''
    syncWarning.value = ''
    return
  }
  const version = ++requestVersion
  if (!quiet) {
    itemsLoading.value = true
    itemsError.value = ''
    syncWarning.value = ''
  }
  try {
    const batch = quiet
      ? await fetchPageBatch('', Math.max(1, pagesLoaded.value), false)
      : await fetchPageBatch('', 3, true)
    if (version !== requestVersion) return
    items.value = batch.items
    nextCursor.value = batch.nextCursor
    pagesLoaded.value = batch.pages
    itemsError.value = ''
    syncWarning.value = ''
    if (!quiet) await restoreReturnMemory()
  } catch (failure) {
    if (version !== requestVersion) return
    const message =
      failure?.response?.data?.detail?.message ||
      failure?.response?.data?.message ||
      failure?.message ||
      '跨 Bot 动态暂时没有更新'
    if (quiet && items.value.length) {
      syncWarning.value = '跨 Bot 动态暂时没有更新，已有事项不会被清空。'
    } else {
      itemsError.value = message
    }
  } finally {
    if (version === requestVersion) itemsLoading.value = false
  }
}

const loadMore = async () => {
  if (!nextCursor.value || loadingMore.value) return
  loadingMore.value = true
  itemsError.value = ''
  syncWarning.value = ''
  const version = requestVersion
  try {
    const batch = await fetchPageBatch(nextCursor.value, 3, true)
    if (version !== requestVersion) return
    items.value = dedupeItems([...items.value, ...batch.items])
    nextCursor.value = batch.nextCursor
    pagesLoaded.value += batch.pages
  } catch (failure) {
    if (version !== requestVersion) return
    itemsError.value =
      failure?.response?.data?.detail?.message ||
      failure?.response?.data?.message ||
      failure?.message ||
      '加载更多失败，请重试'
  } finally {
    loadingMore.value = false
  }
}

const reloadItems = ({ quiet = false } = {}) => loadItems({ quiet })

const reloadAll = async () => {
  await botsStore.loadInstances({ force: true }).catch(() => undefined)
  if (instances.value.length) {
    await loadItems()
  } else {
    items.value = []
    nextCursor.value = null
    pagesLoaded.value = 0
    clearOverviewReturn()
  }
}

const selectTab = (tabId) => {
  if (activeTab.value === tabId) return
  activeTab.value = tabId
  pendingRestore = null
  items.value = []
  nextCursor.value = null
  itemsError.value = ''
  syncWarning.value = ''
  pagesLoaded.value = 0
  if (scrollRef.value) scrollRef.value.scrollTop = 0
  if (route.query.tab !== tabId) {
    void router.replace({ query: { ...route.query, tab: tabId } })
  }
  void loadItems()
}

const handleOpenItem = (item) => {
  rememberOverviewReturn({
    tab: activeTab.value,
    itemId: item.item_id,
    scrollTop: scrollRef.value?.scrollTop || 0
  })
}

const focusTeam = () => {
  teamRef.value?.scrollIntoView?.({ block: 'start' })
  teamRef.value?.focus?.({ preventScroll: true })
}

useVisiblePolling(
  async () => {
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    await loadItems({ quiet: true })
  },
  { intervalMs: 15000, enabled: () => instances.value.length > 0 }
)

watch(
  () => route.query.tab,
  (value) => {
    if (!value) return
    const next = overviewTabFromQuery(value)
    if (next === activeTab.value) return
    activeTab.value = next
    pendingRestore = null
    items.value = []
    nextCursor.value = null
    pagesLoaded.value = 0
    itemsError.value = ''
    syncWarning.value = ''
    if (scrollRef.value) scrollRef.value.scrollTop = 0
    void loadItems()
  }
)

watch(
  () => instances.value.length,
  (length, previous) => {
    if (!length) {
      requestVersion += 1
      items.value = []
      nextCursor.value = null
      pagesLoaded.value = 0
      itemsError.value = ''
      syncWarning.value = ''
      return
    }
    if (!previous && !pagesLoaded.value && !itemsLoading.value && !loadingInstancesHere) {
      void loadItems()
    }
  }
)

onMounted(async () => {
  const stored = readOverviewReturn()
  if (!route.query.tab) {
    activeTab.value = stored?.tab || 'needs'
    void router.replace({ query: { ...route.query, tab: activeTab.value } })
  } else {
    activeTab.value = overviewTabFromQuery(route.query.tab)
  }
  pendingRestore = stored && stored.tab === activeTab.value ? stored : null
  if (!instancesLoaded.value && !instancesLoading.value) {
    loadingInstancesHere = true
    await botsStore.loadInstances().catch(() => undefined)
    loadingInstancesHere = false
  }
  if (!instancesLoading.value) {
    if (instances.value.length) {
      await loadItems()
    } else if (pendingRestore) {
      pendingRestore = null
      clearOverviewReturn()
    }
  }
})
</script>

<style scoped>
.overview-scroll {
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  background: var(--gray-0);
  color: var(--color-text);
}

.overview-page {
  max-width: 1180px;
  min-height: 100%;
  margin: 0 auto;
  padding: 24px 28px 42px;
}

.overview-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}

.overview-heading {
  min-width: 0;
}

.eyebrow {
  margin: 0 0 4px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  font-weight: 500;
}

.overview-heading h1 {
  margin: 0;
  font-family: var(--font-editorial);
  font-size: 26px;
  font-weight: 500;
  letter-spacing: -0.015em;
  line-height: 1.35;
}

.lead {
  max-width: 620px;
  margin: 6px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.overview-header-actions {
  display: flex;
  flex: 0 0 auto;
  flex-wrap: wrap;
  gap: 8px;
}

.btn,
.icon-btn {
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
  width: 28px;
  min-height: 26px;
  padding: 0;
  border-color: transparent;
  background: transparent;
  color: var(--color-text-secondary);
}

.btn:hover,
.icon-btn:hover {
  background: var(--gray-50);
}

.btn-primary {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn-primary:hover {
  background: var(--main-700);
}

.btn:disabled,
.icon-btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.overview-tabs {
  display: flex;
  gap: 4px;
  margin-bottom: 12px;
}

.overview-tab {
  display: inline-flex;
  min-height: 32px;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.overview-tab:hover {
  background: var(--gray-100);
  color: var(--color-text);
}

.overview-tab.active {
  border-color: var(--main-color);
  background: var(--main-50);
  color: var(--main-700);
  font-weight: 600;
}

.tab-count {
  min-width: 17px;
  padding: 0 4px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 17px;
  text-align: center;
}

.overview-tab.active .tab-count {
  background: var(--main-100, var(--gray-0));
  color: var(--main-700);
}

.overview-layout {
  display: grid;
  grid-template-columns: minmax(0, 7fr) minmax(280px, 5fr);
  gap: 18px;
  align-items: start;
}

.overview-panel {
  min-width: 0;
  overflow: hidden;
  border: 1px solid var(--gray-150);
  border-radius: 10px;
  background: var(--gray-0);
}

.overview-panel-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 11px 13px;
  border-bottom: 1px solid var(--gray-150);
}

.overview-panel-header h2 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}

.panel-sync {
  margin-left: auto;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.panel-link,
.team-action,
.text-btn {
  color: var(--main-color);
  font-size: 11px;
  text-decoration: none;
  background: transparent;
  border: 0;
  padding: 0;
  cursor: pointer;
}

.panel-link:hover,
.team-action:hover,
.text-btn:hover {
  text-decoration: underline;
}

.overview-panel-header .panel-link {
  margin-left: auto;
}

.sync-warning {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 10px 13px 0;
  padding: 7px 9px;
  border-radius: 7px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 11px;
}

.overview-list {
  display: flex;
  flex-direction: column;
}

.overview-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--gray-150);
  color: inherit;
  text-decoration: none;
}

.overview-item:last-child {
  border-bottom: 0;
}

.overview-item:hover {
  background: var(--gray-50);
}

.overview-item:focus-visible {
  outline: 2px solid var(--main-color);
  outline-offset: -2px;
}

.overview-item-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 3px;
}

.overview-item-title {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.overview-item-summary {
  display: -webkit-box;
  overflow: hidden;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.overview-item-meta {
  color: var(--color-text-tertiary);
  font-size: 10px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.overview-chevron {
  flex: 0 0 auto;
  margin-top: 4px;
  color: var(--color-text-tertiary);
}

.status-badge {
  flex: 0 0 auto;
  margin-top: 1px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 17px;
  white-space: nowrap;
}

.status-badge--active {
  background: var(--main-50);
  color: var(--main-700);
}

.status-badge--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.status-badge--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.status-badge--success {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.status-badge--muted {
  background: var(--gray-100);
  color: var(--color-text-secondary);
}

.overview-panel-footer {
  display: flex;
  justify-content: center;
  padding: 10px 13px;
  border-top: 1px solid var(--gray-150);
}

.team-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: 10px 13px 0;
  font-size: 10px;
}

.meta-chip {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 17px;
  white-space: nowrap;
}

.muted {
  color: var(--color-text-tertiary);
}

.team-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  padding: 10px 13px 13px;
}

.team-card {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-0);
}

.team-identity {
  display: flex;
  min-width: 0;
  align-items: flex-start;
  gap: 9px;
  color: inherit;
  text-decoration: none;
}

.team-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.team-name-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.team-name-row strong {
  font-size: 12px;
  font-weight: 600;
}

.team-purpose {
  display: -webkit-box;
  overflow: hidden;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.team-state {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.team-state .status-badge {
  margin-top: 0;
}

.team-summary {
  font-size: 10px;
  font-weight: 500;
}

.team-summary--warning {
  color: var(--color-warning-700);
}

.team-summary--active {
  color: var(--main-700);
}

.team-summary--muted,
.team-activity {
  color: var(--color-text-tertiary);
}

.team-activity {
  font-size: 10px;
}

.team-pending {
  margin: 0;
  color: var(--color-warning-700);
  font-size: 10px;
}

.team-card-footer {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.team-capability {
  min-width: 0;
  overflow: hidden;
  color: var(--color-text-tertiary);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.team-action {
  flex: 0 0 auto;
}

.state,
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: center;
}

.state {
  min-height: 240px;
}

.state--panel,
.empty--panel {
  min-height: 260px;
  padding: 30px 16px;
}

.state--error {
  color: var(--color-error-700);
}

.empty--page {
  min-height: 360px;
  padding: 40px 16px;
}

.empty h2 {
  margin: 2px 0 0;
  color: var(--color-text);
  font-family: var(--font-editorial);
  font-size: 20px;
  font-weight: 500;
  line-height: 1.4;
}

.empty p {
  max-width: 360px;
  margin: 0;
  line-height: 1.6;
}

.empty-guide {
  margin-top: 4px !important;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.empty-actions,
.quick-bots {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 1024px) {
  .overview-layout {
    grid-template-columns: minmax(0, 1fr);
  }

  .team-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 600px) {
  .overview-page {
    padding: 18px 14px 32px;
  }

  .overview-header {
    flex-direction: column;
  }

  .overview-heading h1 {
    font-size: 24px;
  }

  .overview-header-actions {
    width: 100%;
  }

  .overview-item {
    flex-wrap: wrap;
  }

  .overview-item-copy {
    flex-basis: calc(100% - 44px);
  }

  .overview-item .status-badge {
    margin-left: 42px;
  }

  .overview-chevron {
    display: none;
  }

  .team-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (prefers-reduced-motion: reduce) {
  .spinning {
    animation: none;
  }
}
</style>
