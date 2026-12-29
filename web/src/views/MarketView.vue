<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Bot, Loader2, Plus, Search, Sparkles } from '@lucide/vue'

import { marketApi } from '@/apis/market_api'
import MarketShareDialog from '@/components/market/MarketShareDialog.vue'

const route = useRoute()
const router = useRouter()

const listings = ref([])
const loading = ref(false)
const loadError = ref('')
const keyword = ref(String(route.query.q || ''))
const shareOpen = ref(route.query.share === '1')
const presetSource = ref(String(route.query.source || ''))
const presetType = ref(String(route.query.preset_type || ''))
let searchTimer = null
let requestSequence = 0

const assetType = computed(() => {
  const value = String(route.query.type || '')
  return ['agent', 'bot'].includes(value) ? value : ''
})
const mine = computed(() => route.query.mine === '1')
const hasFilters = computed(() => Boolean(keyword.value.trim() || assetType.value))
const browsePath = computed(() => {
  const query = { ...route.query }
  delete query.share
  delete query.source
  delete query.preset_type
  return router.resolve({ path: route.path, query }).fullPath
})

const updateQuery = (patch) => {
  const next = { ...route.query, ...patch }
  Object.keys(next).forEach((key) => {
    if (next[key] === '' || next[key] === false || next[key] === undefined || next[key] === null) {
      delete next[key]
    } else {
      next[key] = String(next[key])
    }
  })
  if (!next.mine) delete next.mine
  void router.replace({ query: next })
}

const setType = (value) => updateQuery({ type: value })
const setMine = (value) => {
  const next = { ...route.query }
  if (value) next.mine = '1'
  else delete next.mine
  void router.replace({ query: next })
}
const clearFilters = () => {
  keyword.value = ''
  const next = { ...route.query }
  delete next.q
  delete next.type
  void router.replace({ query: next })
}

const loadListings = async () => {
  const sequence = ++requestSequence
  loading.value = true
  loadError.value = ''
  try {
    const response = await marketApi.listListings({
      q: keyword.value.trim(),
      asset_type: assetType.value,
      mine: mine.value
    })
    if (sequence !== requestSequence) return
    listings.value = response.listings || []
  } catch (error) {
    if (sequence !== requestSequence) return
    loadError.value = error?.response?.data?.message || error?.message || '市场加载失败'
  } finally {
    if (sequence === requestSequence) loading.value = false
  }
}

const openShare = () => {
  presetSource.value = ''
  presetType.value = ''
  shareOpen.value = true
}

const closeShare = (open) => {
  shareOpen.value = open
  if (!open && route.query.share) {
    const next = { ...route.query }
    delete next.share
    delete next.source
    delete next.preset_type
    void router.replace({ query: next })
  }
}

const published = (listing) => {
  shareOpen.value = false
  void router.push({ path: `/market/${listing.id}`, query: { from: browsePath.value } })
}

const cardTypeLabel = (item) => (item.asset_type === 'bot' ? '常驻 Bot' : '智能体')
const formatDate = (value) => {
  if (!value) return ''
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? ''
    : new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric' }).format(date)
}

watch(
  () => [route.query.q, route.query.type, route.query.mine],
  () => {
    const incoming = String(route.query.q || '')
    if (incoming !== keyword.value) keyword.value = incoming
    void loadListings()
  }
)

watch(keyword, (value) => {
  if (value === String(route.query.q || '')) return
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => updateQuery({ q: value.trim() }), 260)
})

watch(
  () => [route.query.share, route.query.source, route.query.preset_type],
  () => {
    if (route.query.share === '1') {
      presetSource.value = String(route.query.source || '')
      presetType.value = String(route.query.preset_type || '')
      shareOpen.value = true
    } else shareOpen.value = false
  }
)

onMounted(loadListings)
onBeforeUnmount(() => clearTimeout(searchTimer))
</script>

<template>
  <main class="market-view">
    <div class="market-shell">
      <header class="market-header">
        <div>
          <p class="eyebrow">工作区作品</p>
          <h1>市场</h1>
          <p class="lead">
            发现同事做好的智能体和常驻 Bot。复制后归你所有，原作品更新不会改动你的副本。
          </p>
        </div>
        <button type="button" class="primary-button" @click="openShare">
          <Plus :size="15" aria-hidden="true" />
          分享作品
        </button>
      </header>

      <div class="market-toolbar">
        <div class="view-switch" role="tablist" aria-label="市场范围">
          <button
            type="button"
            role="tab"
            :aria-selected="!mine"
            :class="{ active: !mine }"
            @click="setMine(false)"
          >
            发现
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="mine"
            :class="{ active: mine }"
            @click="setMine(true)"
          >
            我的分享
          </button>
        </div>

        <div class="type-switch" role="radiogroup" aria-label="作品类型">
          <button
            v-for="option in [
              { value: '', label: '全部' },
              { value: 'agent', label: '智能体' },
              { value: 'bot', label: '常驻 Bot' }
            ]"
            :key="option.value"
            type="button"
            role="radio"
            :aria-checked="assetType === option.value"
            :class="{ active: assetType === option.value }"
            @click="setType(option.value)"
          >
            {{ option.label }}
          </button>
        </div>

        <label class="search">
          <Search :size="15" aria-hidden="true" />
          <span class="sr-only">搜索市场</span>
          <input v-model="keyword" type="search" placeholder="搜索名称或职责" />
        </label>
      </div>

      <div v-if="loading && !listings.length" class="state" role="status">
        <Loader2 :size="16" class="spinning" aria-hidden="true" />
        正在读取市场…
      </div>
      <div v-else-if="loadError && !listings.length" class="state state--error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" class="text-button" @click="loadListings">重试</button>
      </div>
      <section v-else-if="!listings.length" class="empty">
        <component :is="mine ? Plus : Search" :size="24" aria-hidden="true" />
        <h2>{{ mine ? '还没有分享作品' : hasFilters ? '没有匹配的作品' : '市场还是空的' }}</h2>
        <p v-if="mine">把已经跑通的智能体或 Bot 分享给同事，他们可以复制后继续完善。</p>
        <p v-else-if="hasFilters">换一个名称或清除筛选条件再看看。</p>
        <p v-else>分享第一件作品，让同事不必从空白开始。</p>
        <button v-if="hasFilters" type="button" class="secondary-button" @click="clearFilters">
          清除筛选
        </button>
      </section>
      <template v-else>
        <p v-if="loading" class="inline-state" role="status">
          <Loader2 :size="14" class="spinning" aria-hidden="true" />
          正在刷新…
        </p>
        <p v-else-if="loadError" class="inline-state inline-state--error" role="alert">
          {{ loadError }}
          <button type="button" class="text-button" @click="loadListings">重试</button>
        </p>
        <div class="grid">
          <RouterLink
            v-for="item in listings"
            :key="item.id"
            :to="{ path: `/market/${item.id}`, query: { from: browsePath } }"
            class="card"
          >
            <div class="card-top">
              <span class="asset-mark" aria-hidden="true">
                <Bot v-if="item.asset_type === 'bot'" :size="18" />
                <Sparkles v-else :size="18" />
              </span>
              <span class="type-label">{{ cardTypeLabel(item) }}</span>
              <span v-if="item.official" class="official-label">官方</span>
              <span v-if="item.status === 'unpublished'" class="status-label">已取消分享</span>
            </div>
            <div class="card-copy">
              <h2>{{ item.title }}</h2>
              <p>{{ item.description }}</p>
            </div>
            <p v-if="item.capabilities?.length" class="capability-line">
              {{ item.capabilities.slice(0, 2).join(' · ') }}
            </p>
            <div class="card-foot">
              <span>{{ item.official ? 'Synlora' : item.author.name }}</span>
              <span aria-hidden="true">·</span>
              <span>v{{ item.version }}</span>
              <span class="spacer"></span>
              <span>{{ formatDate(item.updated_at) }}</span>
            </div>
          </RouterLink>
        </div>
      </template>
    </div>

    <MarketShareDialog
      :open="shareOpen"
      :preset-source="presetSource"
      :preset-type="presetType"
      @update:open="closeShare"
      @published="published"
    />
  </main>
</template>

<style scoped>
.market-view {
  min-height: 100%;
  background: var(--gray-0);
  color: var(--gray-1000);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  clip-path: inset(50%);
}

.market-shell {
  width: min(1120px, calc(100% - 40px));
  margin: 0 auto;
  padding: 36px 0 72px;
}

.market-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 24px;
  margin-bottom: 28px;
}

.eyebrow {
  margin: 0 0 8px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  letter-spacing: 0.1em;
}

.market-header h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 600;
  line-height: 1.3;
}

.lead {
  max-width: 640px;
  margin: 14px 0 0;
  color: var(--color-text-secondary);
  font-size: 14px;
  line-height: 1.75;
}

.primary-button,
.secondary-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-radius: 8px;
  cursor: pointer;
  font: inherit;
  white-space: nowrap;
}

.primary-button {
  flex: 0 0 auto;
  border: 1px solid var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
  padding: 9px 16px;
}

.primary-button:hover {
  border-color: var(--main-600);
  background: var(--main-600);
}

.secondary-button {
  border: 1px solid var(--gray-300);
  background: var(--gray-0);
  color: var(--gray-800);
  padding: 8px 14px;
}

.market-toolbar {
  display: grid;
  grid-template-columns: auto auto minmax(220px, 1fr);
  align-items: center;
  gap: 16px;
  margin-bottom: 24px;
  padding: 12px 0;
  border-top: 1px solid var(--gray-200);
  border-bottom: 1px solid var(--gray-200);
}

.view-switch,
.type-switch {
  display: inline-flex;
  gap: 4px;
}

.view-switch button,
.type-switch button {
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--color-text-secondary);
  cursor: pointer;
  font: inherit;
  font-size: 13px;
  padding: 6px 10px;
}

.view-switch button.active {
  border-color: var(--gray-300);
  background: var(--gray-100);
  color: var(--gray-1000);
}

.type-switch button.active {
  background: var(--gray-900);
  color: var(--gray-0);
}

.search {
  display: flex;
  align-items: center;
  gap: 8px;
  justify-self: end;
  width: min(340px, 100%);
  border: 1px solid var(--gray-300);
  border-radius: 8px;
  padding: 0 10px;
  color: var(--color-text-tertiary);
}

.search input {
  min-width: 0;
  width: 100%;
  border: 0;
  background: transparent;
  color: var(--gray-1000);
  font: inherit;
  font-size: 13px;
  outline: none;
  padding: 8px 0;
}

.search:focus-within {
  outline: 2px solid var(--main-300);
  outline-offset: 1px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}

.card {
  display: grid;
  min-height: 238px;
  gap: 16px;
  border: 1px solid var(--gray-200);
  border-radius: 12px;
  background: var(--gray-0);
  color: inherit;
  padding: 18px;
  text-decoration: none;
  transition: border-color 0.16s ease;
}

.card:hover {
  border-color: var(--gray-500);
}

.card:focus-visible {
  outline: 2px solid var(--gray-700);
  outline-offset: 2px;
}

.card-top {
  display: flex;
  align-items: center;
  gap: 8px;
}

.asset-mark {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  background: var(--gray-100);
  color: var(--gray-800);
}

.type-label,
.official-label,
.status-label {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.official-label {
  color: var(--gray-700);
}

.status-label {
  margin-left: auto;
  color: var(--color-warning-900);
}

.card-copy {
  display: grid;
  align-content: start;
  gap: 8px;
}

.card-copy h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
}

.card-copy p {
  display: -webkit-box;
  overflow: hidden;
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.65;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.capability-line {
  align-self: end;
  margin: 0;
  color: var(--gray-700);
  font-size: 12px;
}

.card-foot {
  display: flex;
  align-items: center;
  gap: 6px;
  align-self: end;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.spacer {
  flex: 1;
}

.state,
.empty {
  display: flex;
  min-height: 300px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  border: 1px dashed var(--gray-300);
  border-radius: 12px;
  color: var(--color-text-secondary);
  text-align: center;
}

.state {
  flex-direction: row;
  font-size: 13px;
}

.state--error {
  color: var(--color-error-700);
}

.inline-state {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.inline-state--error {
  color: var(--color-error-700);
}

.empty h2 {
  margin: 2px 0 0;
  color: var(--gray-1000);
  font-size: 18px;
  font-weight: 600;
}

.empty p {
  max-width: 420px;
  margin: 0 0 6px;
  font-size: 13px;
  line-height: 1.65;
}

.text-button {
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  text-decoration: underline;
}

.spinning {
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 900px) {
  .market-toolbar {
    grid-template-columns: 1fr 1fr;
  }

  .search {
    grid-column: 1 / -1;
    justify-self: stretch;
    width: 100%;
  }

  .grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 620px) {
  .market-shell {
    width: min(100% - 28px, 1120px);
    padding-top: 24px;
  }

  .market-header {
    align-items: flex-start;
    flex-direction: column;
  }

  .market-toolbar {
    grid-template-columns: 1fr;
  }

  .view-switch,
  .type-switch {
    overflow-x: auto;
  }

  .grid {
    grid-template-columns: 1fr;
  }
}
</style>
