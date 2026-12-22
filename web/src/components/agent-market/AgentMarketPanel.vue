<script setup>
/**
 * 智体市场：已上架智能体的浏览、搜索、安装，与管理员的待审列表。
 * 安装是复制到我名下；申请上架在「我的」页签的卡片菜单里。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { useRouter } from 'vue-router'
import { Download, Clock, Upload, ArrowLeft } from '@lucide/vue'
import { agentApi } from '@/apis/agent_api'
import { useUserStore } from '@/stores/user'
import PageShoulder from '@/components/shared/PageShoulder.vue'
import ExtensionCardGrid from '@/components/extensions/ExtensionCardGrid.vue'
import FallbackAvatar from '@/components/common/FallbackAvatar.vue'
import AgentCardCapabilitySummary from './AgentCardCapabilitySummary.vue'
import { MARKET_CATEGORIES, categoryLabel } from '@/utils/agentMarket'

const props = defineProps({
  /** 初始视图：market 浏览，review 管理员待审。 */
  initialView: { type: String, default: 'market' }
})
const emit = defineEmits(['stats'])

const router = useRouter()
const userStore = useUserStore()
const view = ref(props.initialView)
const loading = ref(false)
const error = ref('')
const items = ref([])
const pending = ref([])
const category = ref('all')
const query = ref('')
const onlySchedulable = ref(false)
const drawer = ref(null)
const installed = ref({})

const isAdmin = computed(() => userStore.isAdmin)
const counts = computed(() => {
  const result = { all: items.value.length }
  for (const item of items.value) result[item.category] = (result[item.category] || 0) + 1
  return result
})
/** 分类筛选里只列出有智能体的分类；当前选中的分类即使清零也保留，避免选中项消失。 */
const visibleCategories = computed(() =>
  [{ key: 'all', label: '全部' }, ...MARKET_CATEGORIES].filter(
    (cat) => cat.key === 'all' || cat.key === category.value || counts.value[cat.key]
  )
)
const filtered = computed(() =>
  items.value.filter((item) => {
    if (category.value !== 'all' && item.category !== category.value) return false
    if (onlySchedulable.value && !item.manifest?.surfaces?.includes('schedule')) return false
    return true
  })
)
const isInstalled = (item) => Boolean(installed.value[item.slug])
const clearFilters = () => {
  query.value = ''
  category.value = 'all'
  onlySchedulable.value = false
}

/** 读市场与待审列表；普通成员不读待审。 */
const load = async () => {
  loading.value = true
  error.value = ''
  try {
    const params = {}
    if (query.value.trim()) params.q = query.value.trim()
    const [market, pendingResult] = await Promise.all([
      agentApi.getMarketAgents(params),
      isAdmin.value
        ? agentApi.getMarketPending().catch(() => ({ items: [] }))
        : Promise.resolve({ items: [] })
    ])
    items.value = market.items || []
    installed.value = Object.fromEntries(
      items.value.filter((item) => item.installed).map((item) => [item.slug, item.installed_slug])
    )
    pending.value = pendingResult.items || []
    emit('stats', { total: items.value.length, pending: pending.value.length })
  } catch (err) {
    error.value = err.message || '加载市场失败'
  } finally {
    loading.value = false
  }
}

const rejecting = ref(null)
const rejectReason = ref('')

const review = (item, approve) => {
  if (!approve) {
    rejecting.value = item
    rejectReason.value = ''
    return
  }
  Modal.confirm({
    title: `通过「${item.name}」的上架申请`,
    content: '通过后共享范围会改为全局可见，所有用户都能在市场里安装它。',
    okText: '通过并上架',
    cancelText: '取消',
    async onOk() {
      try {
        await agentApi.approveMarketReview(item.slug)
        message.success('已上架')
        await load()
      } catch (err) {
        message.error(err.message || '操作失败')
      }
    }
  })
}

/** 退回必须写原因；申请者在卡片徽标上看得到。 */
const confirmReject = async () => {
  const reason = rejectReason.value.trim()
  if (!reason) {
    message.warning('请填写退回原因')
    return
  }
  try {
    await agentApi.rejectMarketReview(rejecting.value.slug, reason)
    message.success('已退回')
    rejecting.value = null
    await load()
  } catch (err) {
    message.error(err.message || '操作失败')
  }
}

const install = async (item) => {
  try {
    const result = await agentApi.installMarketAgent(item.slug)
    installed.value = { ...installed.value, [item.slug]: result.agent?.slug || item.slug }
    message.success(`已安装「${item.name}」，在「我的」里可以修改`)
    await load()
  } catch (err) {
    message.error(err.message || '安装失败')
  }
}

/** 已安装的用副本对话（可改配置），未安装的用源。 */
const openChat = (item) => {
  router.push({ name: 'AgentComp', query: { agent_id: installed.value[item.slug] || item.slug } })
}

const schedulable = (item) => item.manifest?.surfaces?.includes('schedule')

defineExpose({ loading, load, openReview: () => (view.value = 'review') })

onMounted(load)
watch(isAdmin, load)
</script>

<template>
  <div class="agent-market-panel">
    <template v-if="view === 'market'">
      <a-alert
        v-if="isAdmin && pending.length"
        class="market-review-banner"
        type="warning"
        show-icon
        :message="`待审核 ${pending.length} 个智能体申请上架`"
      >
        <template #action>
          <a-button size="small" type="text" @click="view = 'review'">查看</a-button>
        </template>
      </a-alert>

      <PageShoulder v-model:search="query" search-placeholder="搜索智能体名称、描述或分类">
        <template #filters>
          <div class="market-chips" role="group" aria-label="分类">
            <button
              v-for="cat in visibleCategories"
              :key="cat.key"
              type="button"
              class="market-chip"
              :class="{ active: category === cat.key }"
              :aria-pressed="category === cat.key"
              @click="category = cat.key"
            >
              {{ cat.label }}<span class="market-chip-count">{{ counts[cat.key] || 0 }}</span>
            </button>
          </div>
          <button
            type="button"
            class="market-chip market-chip-toggle"
            :class="{ active: onlySchedulable }"
            :aria-pressed="onlySchedulable"
            @click="onlySchedulable = !onlySchedulable"
          >
            <Clock :size="13" />仅可定时
          </button>
        </template>
        <template #actions>
          <a-button @click="emit('switch', 'agents')"><Upload :size="14" />我的智能体</a-button>
        </template>
      </PageShoulder>

      <a-alert v-if="error" class="market-error" type="error" show-icon :message="error">
        <template #action><a-button size="small" @click="load">重试</a-button></template>
      </a-alert>

      <ExtensionCardGrid v-if="filtered.length" :min-width="320">
        <article
          v-for="item in filtered"
          :key="item.slug"
          class="market-card"
          :class="{ 'is-pending': item.status === 'pending' }"
          @click="drawer = item"
        >
          <header class="market-card-head">
            <FallbackAvatar
              :src="item.icon"
              :name="item.name"
              :seed="item.slug"
              kind="agent"
              :size="40"
              shape="rounded"
              :alt="`${item.name}图标`"
            />
            <div class="market-card-title">
              <span class="market-card-name">
                {{ item.name }}
                <span
                  v-if="schedulable(item)"
                  class="market-badge"
                  :title="'可在 Plane Dock 设定时'"
                >
                  <Clock :size="11" />可定时
                </span>
              </span>
              <span class="market-card-slug">{{ item.slug }}</span>
            </div>
            <span
              class="market-badge"
              :class="item.origin === 'preset' ? 'is-preset' : 'is-community'"
            >
              {{ item.origin === 'preset' ? '官方' : '社区' }}
            </span>
          </header>
          <p class="market-card-desc" :title="item.description">
            {{ item.description || '暂无描述' }}
          </p>
          <AgentCardCapabilitySummary :summary="item.capability_summary" />
          <footer class="market-card-foot">
            <div class="market-card-actions" @click.stop>
              <a-button v-if="isInstalled(item)" size="small" @click="openChat(item)"
                >去对话</a-button
              >
              <a-button v-else size="small" type="primary" @click="install(item)">
                <Download :size="13" />安装
              </a-button>
            </div>
          </footer>
        </article>
      </ExtensionCardGrid>

      <div v-else-if="!loading" class="market-empty">
        <a-empty :image="false">
          <template #description>
            <div class="market-empty-text">
              <p class="market-empty-title">
                {{
                  query || category !== 'all' || onlySchedulable
                    ? `没有匹配「${query || categoryLabel(category)}」的智能体`
                    : '市场还没有智能体'
                }}
              </p>
              <p class="market-empty-desc">
                {{
                  query || category !== 'all' || onlySchedulable
                    ? '换个关键词，或清除筛选条件。'
                    : '在「我的」里创建一个智能体，再申请上架，让整个团队都能用。'
                }}
              </p>
            </div>
          </template>
          <a-button @click="clearFilters">清除筛选</a-button>
        </a-empty>
      </div>
    </template>

    <template v-else>
      <PageShoulder search-placeholder="搜索待审核...">
        <template #search>
          <h2 class="market-review-title">
            待审核 <span class="market-review-count">{{ pending.length }} 个</span>
          </h2>
        </template>
        <template #actions>
          <a-button @click="view = 'market'"><ArrowLeft :size="14" />返回市场</a-button>
        </template>
      </PageShoulder>
      <div class="market-review-list">
        <div v-for="item in pending" :key="item.slug" class="market-review-row">
          <FallbackAvatar
            :src="item.icon"
            :name="item.name"
            :seed="item.slug"
            kind="agent"
            :size="32"
            shape="rounded"
            alt=""
          />
          <div class="market-review-main">
            <b>{{ item.name }}</b>
            <span
              >{{ item.category ? categoryLabel(item.category) : '通用' }} · 工具
              {{ item.capability_summary?.tools?.length || 0 }} · 技能
              {{ item.capability_summary?.skills?.length || 0
              }}<template v-if="item.capability_summary?.subagents?.length">
                · 子智能体 {{ item.capability_summary.subagents.length }}</template
              ></span
            >
            <span class="market-review-desc">{{ item.description || '暂无描述' }}</span>
          </div>
          <div class="market-review-actions" @click.stop>
            <a-button size="small" @click="drawer = item">查看</a-button>
            <a-button size="small" type="primary" @click="review(item, true)">通过</a-button>
            <a-button size="small" danger @click="review(item, false)">拒绝</a-button>
          </div>
        </div>
        <div v-if="!pending.length && !loading" class="market-empty market-empty--small">
          <a-empty :image="false">
            <template #description>
              <div class="market-empty-text">
                <p class="market-empty-title">没有待审核的申请</p>
                <p class="market-empty-desc">新的申请会出现在这里。</p>
              </div>
            </template>
          </a-empty>
        </div>
      </div>
    </template>

    <a-modal
      :open="Boolean(rejecting)"
      title="退回上架申请"
      ok-text="退回"
      :ok-button-props="{ danger: true }"
      cancel-text="取消"
      @ok="confirmReject"
      @cancel="rejecting = null"
    >
      <p class="market-reject-lead">
        退回后「{{ rejecting?.name }}」回到未上架状态，申请者会在卡片上看到这段原因。
      </p>
      <a-textarea
        v-model:value="rejectReason"
        :rows="3"
        :maxlength="500"
        show-count
        placeholder="说明哪里不符合要求，以及怎么改"
      />
    </a-modal>

    <a-drawer
      :open="Boolean(drawer)"
      :width="480"
      placement="right"
      :closable="false"
      class="market-drawer"
      @close="drawer = null"
    >
      <template v-if="drawer" #title>
        <div class="market-drawer-title">
          <FallbackAvatar
            :src="drawer.icon"
            :name="drawer.name"
            :seed="drawer.slug"
            kind="agent"
            :size="32"
            shape="rounded"
            alt=""
          />
          <div>
            <div class="market-drawer-name">{{ drawer.name }}</div>
            <div class="market-drawer-slug">{{ drawer.slug }}</div>
          </div>
        </div>
      </template>
      <template v-if="drawer">
        <section class="market-drawer-section">
          <h3>简介</h3>
          <p>{{ drawer.description || '暂无描述' }}</p>
        </section>
        <section class="market-drawer-section">
          <h3>能力</h3>
          <p v-if="drawer.capability_summary?.readonly" class="market-cap-line">
            只读 · Plane 注入工具
          </p>
          <p
            v-else-if="
              drawer.capability_summary?.tools?.length || drawer.capability_summary?.skills?.length
            "
            class="market-cap-line"
          >
            {{
              [
                ...(drawer.capability_summary?.tools || []),
                ...(drawer.capability_summary?.skills || [])
              ]
                .map((item) => item.name)
                .join(' · ')
            }}
            <template v-if="drawer.capability_summary?.knowledges">
              · 知识库 × {{ drawer.capability_summary.knowledges }}</template
            >
          </p>
          <p v-else class="market-cap-line is-muted">无配置工具</p>
        </section>
        <section v-if="drawer.capability_summary?.subagents?.length" class="market-drawer-section">
          <h3>可派发的子智能体</h3>
          <div class="market-sub-list">
            <div
              v-for="sub in drawer.capability_summary.subagents"
              :key="sub.slug"
              class="market-sub-item"
            >
              <FallbackAvatar
                :src="sub.icon"
                default-src=""
                :name="sub.name"
                :seed="sub.slug"
                kind="agent"
                :size="24"
                shape="rounded"
                alt=""
              />
              <div>
                <b>{{ sub.name }}</b>
                <span>{{ sub.description }}</span>
              </div>
            </div>
          </div>
        </section>
        <section class="market-drawer-section">
          <h3>信息</h3>
          <dl class="market-kv">
            <dt>分类</dt>
            <dd>{{ categoryLabel(drawer.category) }}</dd>
            <dt>来源</dt>
            <dd>{{ drawer.origin === 'preset' ? '官方（Synlora 预置）' : '社区' }}</dd>
            <dt>安装</dt>
            <dd>{{ drawer.installs || 0 }} 次</dd>
          </dl>
        </section>
      </template>
      <template v-if="drawer" #footer>
        <div class="market-drawer-foot">
          <span class="market-drawer-hint">
            {{
              isInstalled(drawer)
                ? '已安装到「我的」，可直接对话。'
                : '安装会在「我的」里创建一份副本，你可以自由修改，不影响原智能体。'
            }}
          </span>
          <a-button v-if="isInstalled(drawer)" type="primary" @click="openChat(drawer)"
            >去对话</a-button
          >
          <a-button v-else type="primary" @click="install(drawer)"
            ><Download :size="14" />安装</a-button
          >
        </div>
      </template>
    </a-drawer>
  </div>
</template>

<style lang="less" scoped>
.agent-market-panel {
  height: 100%;
  min-height: 0;
}

.market-review-banner {
  margin: 12px var(--page-padding) 0;
}

.market-chips {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.market-chip {
  display: inline-flex;
  height: 26px;
  align-items: center;
  gap: 4px;
  padding: 0 10px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--gray-700);
  font-size: 12px;
  font-weight: 500;

  &:hover {
    border-color: var(--main-500);
    color: var(--main-700);
  }

  &.active {
    border-color: var(--main-200);
    background: var(--main-50);
    color: var(--main-700);
  }
}

.market-chip-count {
  margin-left: 2px;
  color: var(--gray-500);
  font-weight: 400;
}

.market-chip-toggle svg {
  color: var(--gray-500);
}

.market-error {
  margin: 12px var(--page-padding) 0;
}

.market-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-0);
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    background-color 0.2s ease;

  &:hover {
    border-color: var(--gray-300);
    background: var(--gray-25);
  }
}

.market-card-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.market-card-title {
  display: flex;
  flex: 1 1 auto;
  min-width: 0;
  flex-direction: column;
  gap: 2px;
}

.market-card-name {
  display: flex;
  overflow: hidden;
  align-items: center;
  gap: 6px;
  color: var(--gray-900);
  font-size: 14px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-card-slug {
  overflow: hidden;
  color: var(--gray-600);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-badge {
  display: inline-flex;
  height: 18px;
  flex: 0 0 auto;
  align-items: center;
  gap: 3px;
  padding: 0 6px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
  white-space: nowrap;
}

.market-badge.is-published,
.market-badge.is-community {
  background: var(--gray-100);
  color: var(--gray-600);
}

.market-badge.is-pending {
  background: var(--color-warning-50);
  color: var(--color-warning-900);
}

.market-badge.is-preset {
  background: var(--main-50);
  color: var(--main-700);
}

.market-card-desc {
  display: -webkit-box;
  overflow: hidden;
  margin: 0;
  color: var(--gray-700);
  font-size: 13px;
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.market-card-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: auto;
  padding-top: 4px;
}

.market-card-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.market-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 96px 20px;
  text-align: center;

  &--small {
    padding: 48px 20px;
  }
}

.market-empty-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.market-empty-title {
  margin: 0;
  color: var(--gray-900);
  font-size: 14px;
  font-weight: 500;
}

.market-empty-desc {
  margin: 0;
  color: var(--gray-500);
  font-size: 13px;
}

.market-review-title {
  margin: 0;
  color: var(--gray-1000);
  font-size: 14px;
  font-weight: 600;
}

.market-review-count {
  margin-left: 6px;
  color: var(--gray-500);
  font-size: 12px;
  font-weight: 400;
}

.market-review-list {
  padding: 4px var(--page-padding) 24px;
}

.market-review-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--gray-150);
}

.market-review-main {
  display: flex;
  flex: 1 1 auto;
  min-width: 0;
  flex-direction: column;

  b {
    color: var(--gray-900);
    font-size: 13px;
    font-weight: 500;
  }

  span {
    color: var(--gray-600);
    font-size: 12px;
  }
}

.market-review-desc {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-review-actions {
  display: flex;
  flex: 0 0 auto;
  gap: 6px;
}

.market-drawer-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.market-drawer-name {
  color: var(--gray-1000);
  font-size: 15px;
  font-weight: 600;
}

.market-drawer-slug {
  color: var(--gray-500);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}

.market-drawer-section {
  & + & {
    margin-top: 18px;
    padding-top: 16px;
    border-top: 1px solid var(--gray-150);
  }

  h3 {
    margin: 0 0 8px;
    color: var(--gray-900);
    font-size: 13px;
    font-weight: 600;
  }

  p {
    margin: 0;
    color: var(--gray-700);
    font-size: 13px;
    line-height: 1.7;
  }
}

.market-cap-line {
  color: var(--gray-800);
  font-size: 13px;
  line-height: 1.7;
  overflow-wrap: anywhere;

  &.is-muted {
    color: var(--gray-500);
  }
}

.market-sub-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.market-sub-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;

  b {
    display: block;
    color: var(--gray-900);
    font-size: 13px;
    font-weight: 500;
  }

  span {
    color: var(--gray-600);
    font-size: 12px;
    line-height: 1.5;
  }
}

.market-kv {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 6px 12px;
  margin: 0;
  font-size: 12px;

  dt {
    color: var(--gray-500);
  }

  dd {
    margin: 0;
    color: var(--gray-800);
    overflow-wrap: anywhere;
  }
}

.market-drawer-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.market-drawer-hint {
  color: var(--gray-500);
  font-size: 12px;
}

.market-reject-lead {
  margin: 0 0 12px;
  color: var(--gray-700);
  font-size: 13px;
}
</style>
