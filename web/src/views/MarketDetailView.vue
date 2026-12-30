<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Modal, message } from 'ant-design-vue'
import { ArrowLeft, Bot, Copy, Loader2, Power, Sparkles } from '@lucide/vue'

import { marketApi } from '@/apis/market_api'
import { useBotsStore } from '@/stores/bots'

const route = useRoute()
const router = useRouter()
const botsStore = useBotsStore()

const listing = ref(null)
const loading = ref(true)
const loadError = ref('')
const using = ref(false)
const actionError = ref('')

const typeLabel = computed(() => (listing.value?.asset_type === 'bot' ? '常驻 Bot' : '智能体'))
const primaryLabel = computed(() =>
  listing.value?.asset_type === 'bot' ? '启用 Bot' : '复制并编辑'
)
const botAutomationNotice = computed(() => {
  if (listing.value?.automation_state === 'approved') return '该官方作品的自动化已获批准。'
  if (listing.value?.automation_state === 'requires_approval') return '如启用自动化，仍需按规则获得批准。'
  return ''
})
const primaryNotice = computed(() => {
  if (listing.value?.asset_type !== 'bot') {
    return '会创建一个归你所有的独立副本，可以继续调整后再分享。原作者后续更新不会改动这份副本。'
  }
  return `会创建一个归你所有的个人实例；如该 Bot 需要 Plane 且你已绑定唯一工作区，会接入该工作区。新实例没有原作者的会话、事项、记忆或运行记录。${botAutomationNotice.value}`
})
const backTarget = computed(() => {
  const from = String(route.query.from || '')
  return from.startsWith('/market') ? from : '/market'
})
const requirementText = computed(() => {
  const count = Number(listing.value?.resource_count || 0)
  if (count > 0) return `使用时需要访问 ${count} 类工作区资源；权限不足时会在操作处明确阻止。`
  return '使用时仍会检查你的账号和资源权限；登录凭证与个人模型不会被分享。'
})

const formatDate = (value) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: 'long',
    day: 'numeric'
  }).format(date)
}

const load = async () => {
  loading.value = true
  loadError.value = ''
  try {
    const response = await marketApi.getListing(String(route.params.listing_id || ''))
    listing.value = response.listing
  } catch (error) {
    loadError.value =
      error?.response?.status === 404
        ? '这件作品不存在，或你已无权查看。'
        : error?.response?.data?.message || error?.message || '作品加载失败'
  } finally {
    loading.value = false
  }
}

const useListing = async () => {
  if (!listing.value || using.value) return
  using.value = true
  actionError.value = ''
  try {
    const response = await marketApi.useListing(listing.value.id)
    if (response.asset_type === 'bot') {
      // 侧栏只读 store；新建实例后必须先刷新列表，刷新失败不阻塞进入 Bot 详情。
      await botsStore.loadInstances({ force: true }).catch(() => undefined)
    }
    await router.push(
      response.agent_slug
        ? {
            path: '/agent-manage',
            query: { tab: 'agents', edit_agent: response.agent_slug }
          }
        : response.path
    )
  } catch (error) {
    actionError.value =
      error?.response?.data?.message || error?.message || '暂时无法使用，请稍后重试'
  } finally {
    using.value = false
  }
}

const editSharing = () => {
  void router.push({
    path: '/market',
    query: {
      share: '1',
      source: listing.value.source_slug,
      preset_type: listing.value.asset_type
    }
  })
}

const unpublish = () => {
  Modal.confirm({
    title: '取消分享这件作品？',
    content: '取消后，同事不能再发现或使用它；已经创建的独立副本和 Bot 实例不会被收回。',
    okText: '取消分享',
    cancelText: '保留',
    okButtonProps: { danger: true },
    onOk: async () => {
      try {
        await marketApi.unpublishListing(listing.value.id)
        message.success('已取消分享')
        await router.push('/market?mine=1')
      } catch (error) {
        message.error(error?.response?.data?.message || '取消分享失败')
        throw error
      }
    }
  })
}

onMounted(load)
watch(
  () => route.params.listing_id,
  () => {
    if (route.name === 'MarketDetail') void load()
  }
)
</script>

<template>
  <main class="market-detail">
    <div class="detail-shell">
      <RouterLink :to="backTarget" class="back-link">
        <ArrowLeft :size="15" aria-hidden="true" />
        返回市场
      </RouterLink>

      <div v-if="loading" class="state" role="status">
        <Loader2 :size="16" class="spinning" aria-hidden="true" />
        正在读取作品…
      </div>
      <div v-else-if="loadError" class="state state--error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" class="text-button" @click="load">重试</button>
      </div>

      <template v-else-if="listing">
        <header class="detail-header">
          <div class="title-block">
            <div class="type-row">
              <span class="asset-mark" aria-hidden="true">
                <Bot v-if="listing.asset_type === 'bot'" :size="18" />
                <Sparkles v-else :size="18" />
              </span>
              <span>{{ typeLabel }}</span>
              <span v-if="listing.official">官方作品</span>
              <span v-if="listing.status === 'unpublished'">已取消分享</span>
            </div>
            <h1>{{ listing.title }}</h1>
            <p class="description">{{ listing.description }}</p>
            <div class="byline">
              <span>{{ listing.official ? 'Synlora' : listing.author.name }}</span>
              <span aria-hidden="true">·</span>
              <span>版本 {{ listing.version }}</span>
              <span aria-hidden="true">·</span>
              <span>更新于 {{ formatDate(listing.updated_at) }}</span>
            </div>
          </div>

          <div class="primary-panel">
            <button
              type="button"
              class="primary-button"
              :disabled="using || listing.status !== 'active'"
              @click="useListing"
            >
              <Loader2 v-if="using" :size="15" class="spinning" aria-hidden="true" />
              <Power v-else-if="listing.asset_type === 'bot'" :size="15" aria-hidden="true" />
              <Copy v-else :size="15" aria-hidden="true" />
              {{ primaryLabel }}
            </button>
            <p v-if="actionError" class="action-error" role="alert">{{ actionError }}</p>
            <p v-else-if="listing.status !== 'active'" class="action-note">
              这件作品已停止分享，不能创建新副本。
            </p>
            <p v-else class="action-note">使用当前固定版本，不会跟随原作者后续修改。</p>
          </div>
        </header>

        <div class="detail-grid">
          <article class="primary-content">
            <section v-if="listing.example_prompt">
              <h2>可以这样用</h2>
              <blockquote>{{ listing.example_prompt }}</blockquote>
            </section>

            <section>
              <h2>它能做什么</h2>
              <p>{{ listing.capabilities?.join('、') || '围绕说明中的职责提供帮助。' }}</p>
            </section>

            <section>
              <h2>使用时会发生什么</h2>
              <p>{{ primaryNotice }}</p>
            </section>
          </article>

          <aside class="side-facts">
            <div>
              <h3>可见范围</h3>
              <p>{{ listing.audience.label }}</p>
            </div>
            <div>
              <h3>使用要求</h3>
              <p>{{ requirementText }}</p>
            </div>
            <div>
              <h3>不会随作品复制</h3>
              <p>会话、事项、运行、记忆、登录凭证和私人模型。</p>
            </div>
          </aside>
        </div>

        <footer v-if="listing.can_manage" class="manage-bar">
          <div>
            <strong>这是你的分享</strong>
            <span>更新元数据或明确发布新版本。</span>
          </div>
          <button type="button" class="secondary-button" @click="editSharing">更新分享</button>
          <button
            v-if="listing.status === 'active'"
            type="button"
            class="danger-button"
            @click="unpublish"
          >
            取消分享
          </button>
        </footer>
      </template>
    </div>
  </main>
</template>

<style scoped>
.market-detail {
  min-height: 100%;
  background: var(--gray-0);
  color: var(--gray-1000);
}

.detail-shell {
  width: min(980px, calc(100% - 40px));
  margin: 0 auto;
  padding: 28px 0 72px;
}

.back-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--color-text-secondary);
  font-size: 13px;
  text-decoration: none;
}

.back-link:hover {
  color: var(--gray-1000);
}

.detail-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 240px;
  gap: 42px;
  margin-top: 36px;
  padding-bottom: 34px;
  border-bottom: 1px solid var(--gray-200);
}

.type-row {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--color-text-tertiary);
  font-size: 12px;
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

.title-block h1 {
  max-width: 720px;
  margin: 18px 0 0;
  font-size: 24px;
  font-weight: 600;
  line-height: 1.3;
}

.description {
  max-width: 680px;
  margin: 18px 0 0;
  color: var(--gray-700);
  font-size: 16px;
  line-height: 1.75;
}

.byline {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
  margin-top: 20px;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.primary-panel {
  align-self: end;
  display: grid;
  gap: 10px;
}

.primary-button,
.secondary-button,
.danger-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  border-radius: 8px;
  cursor: pointer;
  font: inherit;
  padding: 10px 16px;
}

.primary-button {
  border: 1px solid var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.primary-button:hover:not(:disabled) {
  border-color: var(--main-600);
  background: var(--main-600);
}

.primary-button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.action-note,
.action-error {
  margin: 0;
  font-size: 11px;
  line-height: 1.55;
}

.action-note {
  color: var(--color-text-tertiary);
}

.action-error {
  color: var(--color-error-700);
}

.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 260px;
  gap: 56px;
  padding: 34px 0;
}

.primary-content {
  display: grid;
  gap: 30px;
}

.primary-content h2,
.side-facts h3 {
  margin: 0 0 10px;
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.primary-content p,
.side-facts p {
  margin: 0;
  color: var(--gray-700);
  font-size: 14px;
  line-height: 1.75;
}

.primary-content blockquote {
  margin: 0;
  border-left: 2px solid var(--gray-400);
  font-size: 15px;
  line-height: 1.75;
  padding: 4px 0 4px 18px;
}

.side-facts {
  display: grid;
  align-content: start;
  gap: 24px;
  border-left: 1px solid var(--gray-200);
  padding-left: 28px;
}

.side-facts p {
  font-size: 13px;
}

.manage-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  border-top: 1px solid var(--gray-200);
  padding-top: 22px;
}

.manage-bar div {
  display: grid;
  flex: 1;
  gap: 3px;
}

.manage-bar strong {
  font-size: 13px;
}

.manage-bar span {
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.secondary-button {
  border: 1px solid var(--gray-300);
  background: var(--gray-0);
  color: var(--gray-800);
  padding: 8px 14px;
}

.danger-button {
  border: 1px solid var(--color-error-100);
  background: transparent;
  color: var(--color-error-700);
  padding: 8px 14px;
}

.state {
  display: flex;
  min-height: 320px;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--color-text-secondary);
  font-size: 13px;
}

.state--error {
  color: var(--color-error-700);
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

@media (max-width: 760px) {
  .detail-shell {
    width: min(100% - 28px, 980px);
  }

  .detail-header,
  .detail-grid {
    grid-template-columns: 1fr;
    gap: 26px;
  }

  .primary-panel {
    align-self: start;
  }

  .side-facts {
    border-top: 1px solid var(--gray-200);
    border-left: 0;
    padding-top: 24px;
    padding-left: 0;
  }

  .manage-bar {
    align-items: stretch;
    flex-wrap: wrap;
  }

  .manage-bar div {
    flex-basis: 100%;
  }
}
</style>
