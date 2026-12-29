<template>
  <main class="templates-view">
    <div class="templates-shell">
      <header class="templates-header">
        <div>
          <p class="eyebrow">常驻 Bot</p>
          <h1>模板库</h1>
          <p class="lead">
            Bot 常驻在侧栏，有自己的事项、自动化与记忆。启用是引用，不复制；模板详情不展示提示词。
          </p>
        </div>
        <span class="header-links">
          <RouterLink to="/agent-manage?tab=bots" class="back-link">返回智能体</RouterLink>
          <RouterLink to="/agent" class="back-link">回主对话</RouterLink>
        </span>
      </header>

      <div class="toolbar">
        <label class="search">
          <Search :size="14" aria-hidden="true" />
          <span class="sr-only">搜索模板</span>
          <input v-model="keyword" type="search" placeholder="搜索名称或职责" />
        </label>
        <span class="muted">共 {{ visibleTemplates.length }} 个模板</span>
      </div>

      <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
        {{ notice.text }}
      </p>

      <div v-if="loading" class="state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在读取模板…
      </div>
      <div v-else-if="loadError" class="state state--error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" @click="load">重试</button>
      </div>
      <div v-else-if="!visibleTemplates.length" class="empty">
        <Search :size="24" aria-hidden="true" />
        <h2>{{ keyword ? '没有匹配的模板' : '暂无可用模板' }}</h2>
        <p>可以回主对话一句话创建一个自建 Bot。</p>
      </div>
      <div v-else class="grid">
        <article v-for="template in visibleTemplates" :key="template.slug" class="card">
          <div class="card-head">
            <BotAvatar :avatar="template.bot?.avatar" :name="template.name" :size="40" />
            <div class="card-title-wrap">
              <div class="card-title-row">
                <h2>{{ template.name }}</h2>
                <span v-if="botPurposePending({ bot: template.bot })" class="pending-chip"
                  >职责待补充</span
                >
              </div>
              <p>{{ template.description || template.bot?.purpose }}</p>
            </div>
          </div>
          <p class="capability">{{ capabilityLine(template) }}</p>
          <div class="chips">
            <span class="chip">{{ originLabel(template) }}</span>
            <span v-if="botTemplateVersion(template)" class="chip">
              v{{ botTemplateVersion(template) }}
            </span>
            <span class="chip" :class="`chip--${automationTone(template)}`">
              {{ automationLabel(template) }}
            </span>
            <span v-if="installedLabel(template)" class="chip chip--accent">
              {{ installedLabel(template) }}
            </span>
          </div>
          <div class="card-foot">
            <button type="button" class="btn btn-ghost" @click="detailTemplate = template">
              详情
            </button>
            <span class="spacer"></span>
            <RouterLink
              v-if="personalInstance(template)"
              :to="`/bots/${personalInstance(template).instance_id}`"
              class="btn"
            >
              查看实例
            </RouterLink>
            <button
              v-else
              type="button"
              class="btn btn-primary"
              @click="openCreate(template, 'personal')"
            >
              启用
            </button>
          </div>
        </article>
      </div>

      <section v-if="archivedInstances.length" class="archived-section" aria-label="已移除的 Bot">
        <button
          type="button"
          class="archived-toggle"
          :aria-expanded="showArchived"
          @click="showArchived = !showArchived"
        >
          <span>已移除的 Bot（{{ archivedInstances.length }}）</span>
          <span>{{ showArchived ? '收起' : '查看' }}</span>
        </button>
        <ul v-if="showArchived" class="archived-list">
          <li v-for="instance in archivedInstances" :key="instance.instance_id">
            <BotAvatar
              :avatar="instance.display?.avatar"
              :name="instanceName(instance)"
              :size="28"
            />
            <span class="archived-copy">
              <strong>{{ instanceName(instance) }}</strong>
              <small>
                {{ visibilityOf(instance) }} · 移除于
                {{ formatBotTimestamp(instance.archived_at) || '较早时间' }}
              </small>
            </span>
            <RouterLink :to="`/bots/${instance.instance_id}/settings/lifecycle`" class="btn">
              查看
            </RouterLink>
            <button
              type="button"
              class="btn btn-primary"
              :disabled="reactivatingId === instance.instance_id"
              @click="reactivateArchived(instance)"
            >
              重新启用
            </button>
          </li>
        </ul>
      </section>
    </div>

    <a-drawer
      v-if="detailTemplate"
      :open="true"
      title="模板详情"
      placement="right"
      :width="420"
      @close="detailTemplate = null"
    >
      <div class="drawer-head">
        <BotAvatar :avatar="detailTemplate.bot?.avatar" :name="detailTemplate.name" :size="56" />
        <div class="card-title-wrap">
          <div class="card-title-row">
            <h2>{{ detailTemplate.name }}</h2>
            <span v-if="botPurposePending({ bot: detailTemplate.bot })" class="pending-chip">
              职责待补充
            </span>
          </div>
          <p class="muted">
            {{ originLabel(detailTemplate) }}
            <template v-if="botTemplateVersion(detailTemplate)">
              · v{{ botTemplateVersion(detailTemplate) }}
            </template>
          </p>
        </div>
      </div>
      <section>
        <h3>职责</h3>
        <p>{{ detailTemplate.description || botPurpose({ bot: detailTemplate.bot }) }}</p>
        <p v-if="botPurposePending({ bot: detailTemplate.bot })" class="pending-note">
          当前职责由名称回填，启用后可由启用者补充。
        </p>
      </section>
      <section>
        <h3>能力</h3>
        <dl class="kv">
          <dt>工具档位</dt>
          <dd>{{ toolTiers(detailTemplate).join('、') || '无' }}</dd>
          <dt>能力摘要</dt>
          <dd>{{ capabilityLine(detailTemplate) }}</dd>
          <dt>默认自动化</dt>
          <dd>{{ automationLabel(detailTemplate) }}</dd>
          <dt>可以这样交给它</dt>
          <dd>
            <template v-if="templateHints(detailTemplate).length">
              <span v-for="hint in templateHints(detailTemplate)" :key="hint" class="hint-row">
                {{ hint }}
              </span>
            </template>
            <template v-else>交给它一件具体的事</template>
          </dd>
        </dl>
      </section>
      <section>
        <h3>模板规则</h3>
        <dl class="kv">
          <template v-for="item in botTemplatePolicy(detailTemplate)" :key="item.label">
            <dt>{{ item.label }}</dt>
            <dd>{{ item.value }}</dd>
          </template>
        </dl>
      </section>
      <p class="drawer-note">
        <Lock :size="13" aria-hidden="true" />
        详情不展示提示词与工具参数全文。
      </p>
      <div class="drawer-foot">
        <RouterLink
          v-if="personalInstance(detailTemplate)"
          :to="`/bots/${personalInstance(detailTemplate).instance_id}`"
          class="btn"
        >
          查看个人实例
        </RouterLink>
        <button
          v-else
          type="button"
          class="btn btn-primary"
          @click="openCreate(detailTemplate, 'personal')"
        >
          个人启用
        </button>
        <RouterLink
          v-if="teamInstance(detailTemplate)"
          :to="`/bots/${teamInstance(detailTemplate).instance_id}`"
          class="btn"
        >
          查看团队实例
        </RouterLink>
        <button v-else type="button" class="btn" @click="openCreate(detailTemplate, 'team')">
          团队启用
        </button>
      </div>
    </a-drawer>

    <BotCreateDialog
      :open="createOpen"
      :initial-template="createTemplate"
      :initial-visibility="createVisibility"
      @close="createOpen = false"
      @created="handleTemplateCreated"
    />
  </main>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Loader2, Lock, Search } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotCreateDialog from '@/components/bots/BotCreateDialog.vue'
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'
import {
  formatBotTimestamp,
  botPurpose,
  botPurposePending,
  botTemplatePolicy,
  botTemplateVersion
} from '@/utils/botPresentation'

const router = useRouter()
const botsStore = useBotsStore()

const templates = ref([])
const archivedInstances = ref([])
const showArchived = ref(false)
const reactivatingId = ref('')
const loading = ref(false)
const loadError = ref('')
const keyword = ref('')
const notice = ref(null)
const detailTemplate = ref(null)
const createOpen = ref(false)
const createTemplate = ref(null)
const createVisibility = ref('personal')

const filteredTemplates = computed(() => {
  const needle = keyword.value.trim().toLowerCase()
  if (!needle) return templates.value
  return templates.value.filter((template) =>
    `${template.name} ${template.description || ''} ${template.bot?.purpose || ''}`
      .toLowerCase()
      .includes(needle)
  )
})

const visibleTemplates = computed(() =>
  filteredTemplates.value.filter((template) => {
    if (template.origin !== 'custom' || !botsStore.hasLoaded) return true
    const archived = archivedInstances.value.some((instance) => instance.bot_slug === template.slug)
    return !archived || instancesFor(template).length > 0
  })
)

const originLabel = (template) => (template.origin === 'preset' ? '官方模板' : '自建模板')
const instanceName = (instance) => instance.display?.name || instance.bot_slug || 'Bot'
const visibilityOf = (instance) => {
  if (instance.visibility === 'workspace') return '工作区'
  if (instance.visibility === 'team') return '团队'
  return '个人'
}

const toolTiers = (template) =>
  Array.isArray(template.bot?.capabilities?.requires_tools)
    ? template.bot.capabilities.requires_tools
    : []

const capabilityLine = (template) => {
  const summary = template.capability_summary || {}
  const parts = []
  const tools = Array.isArray(summary.tools) ? summary.tools.length : 0
  const skills = Array.isArray(summary.skills) ? summary.skills.length : 0
  const subagents = Array.isArray(summary.subagents) ? summary.subagents.length : 0
  if (summary.readonly) parts.push('只读')
  if (tools) parts.push(`工具 ${tools}`)
  if (skills) parts.push(`技能 ${skills}`)
  if (subagents) parts.push(`子任务 ${subagents}`)
  if (summary.knowledges) parts.push(`知识库 ${summary.knowledges}`)
  const tiers = toolTiers(template)
  if (tiers.length) parts.push(`档位 ${tiers.join('、')}`)
  return parts.join(' · ') || '零内置能力'
}

const automationTone = (template) => {
  if (template.automation_state === 'approved') return 'accent'
  if (template.automation_state === 'pending_approval' || template.automation_state === 'blocked') {
    return 'warn'
  }
  return 'neutral'
}

const automationLabel = (template) => {
  if (template.automation_state === 'approved') return '可自动化'
  if (template.automation_state === 'pending_approval') return '自动化未批准'
  if (template.automation_state === 'blocked') return '自动化不可用'
  return '仅派发'
}

const templateHints = (template) => {
  const hints = Array.isArray(template.bot?.entry_hints) ? template.bot.entry_hints : []
  return hints
    .map((hint) => (typeof hint?.label === 'string' ? hint.label.trim() : ''))
    .filter(Boolean)
    .slice(0, 2)
}

const instancesFor = (template) =>
  botsStore.instances.filter((instance) => instance.bot_slug === template.slug)

const personalInstance = (template) =>
  instancesFor(template).find(
    (instance) => instance.visibility === 'personal' && instance.can_manage
  )

const teamInstance = (template) =>
  instancesFor(template).find((instance) => instance.visibility === 'team' && instance.can_manage)

const installedLabel = (template) => {
  const instances = instancesFor(template)
  if (!instances.length) return ''
  const layers = [...new Set(instances.map((instance) => instance.visibility))]
  const label = layers
    .map((layer) => ({ personal: '个人', team: '团队', workspace: '工作区' })[layer] || layer)
    .join('、')
  return `已启用 · ${label}`
}

const load = async () => {
  loading.value = true
  loadError.value = ''
  try {
    const templateResponse = await botApi.listTemplates()
    templates.value = Array.isArray(templateResponse?.templates) ? templateResponse.templates : []
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    const archivedResponse = await botApi
      .listInstances({ archived: 'only' })
      .catch(() => ({ instances: [] }))
    archivedInstances.value = Array.isArray(archivedResponse?.instances)
      ? archivedResponse.instances
      : []
  } catch (error) {
    loadError.value = error?.response?.data?.detail?.message || error?.message || '模板加载失败'
  } finally {
    loading.value = false
  }
}

const reactivateArchived = async (instance) => {
  if (reactivatingId.value) return
  reactivatingId.value = instance.instance_id
  notice.value = null
  try {
    const restored = await botApi.reactivateInstance(instance.instance_id, instance.revision)
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    archivedInstances.value = archivedInstances.value.filter(
      (entry) => entry.instance_id !== instance.instance_id
    )
    notice.value = { kind: 'success', text: '已恢复原实例，历史与记忆继续保留。' }
    if (restored?.instance_id) await router.push(`/bots/${restored.instance_id}`)
  } catch (error) {
    notice.value = {
      kind: 'error',
      text:
        error?.response?.data?.detail?.message ||
        error?.message ||
        '重新启用失败，请先在 Plane 完成账号关联后重试'
    }
  } finally {
    reactivatingId.value = ''
  }
}

const openCreate = (template, visibility = 'personal') => {
  detailTemplate.value = null
  notice.value = null
  createTemplate.value = template
  createVisibility.value = visibility
  createOpen.value = true
}

const handleTemplateCreated = async (instance) => {
  createOpen.value = false
  await botsStore.loadInstances({ force: true }).catch(() => undefined)
  if (instance?.instance_id) {
    const suffix = instance.visibility === 'workspace' ? '/settings/workspace?manage=1' : ''
    await router.push(`/bots/${instance.instance_id}${suffix}`)
  }
}

onMounted(() => {
  void load()
})
</script>

<style scoped>
.templates-view {
  min-height: 100%;
  background: var(--gray-0);
  color: var(--color-text);
}

.templates-shell {
  display: flex;
  max-width: 1080px;
  flex-direction: column;
  gap: 16px;
  margin: 0 auto;
  padding: 28px 24px 48px;
}

.templates-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.eyebrow {
  margin: 0 0 4px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  font-weight: 500;
}

h1 {
  margin: 0;
  font-size: 26px;
  font-weight: 500;
  letter-spacing: -0.015em;
  line-height: 1.35;
}

.lead {
  max-width: 640px;
  margin: 8px 0 0;
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.back-link {
  flex: 0 0 auto;
  color: var(--main-color);
  font-size: 12px;
  text-decoration: none;
}

.header-links {
  display: flex;
  flex: 0 0 auto;
  gap: 12px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.search {
  display: flex;
  width: min(360px, 100%);
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  border: 1px solid var(--gray-200);
  border-radius: 8px;
  background: var(--gray-0);
  color: var(--color-text-tertiary);
}

.search input {
  width: 100%;
  height: 34px;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--color-text);
  font-size: 12px;
}

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 11px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 12px;
}

.archived-section {
  margin-top: 8px;
  border-top: 1px solid var(--gray-150);
}

.archived-toggle {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  padding: 14px 0 8px;
  border: 0;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.archived-toggle:hover {
  color: var(--color-text);
}

.archived-list {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}

.archived-list li {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--gray-150);
}

.archived-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.archived-copy strong {
  overflow: hidden;
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.archived-copy small {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--gray-150);
  border-radius: 12px;
  background: var(--gray-0);
}

.card-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.card-title-wrap {
  min-width: 0;
  flex: 1;
}

.card-title-wrap h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.card-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.pending-chip {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 10px;
  line-height: 17px;
  white-space: nowrap;
}

.drawer .pending-note {
  margin: 5px 0 0;
  color: var(--color-warning-700);
  font-size: 11px;
}

.hint-row {
  display: block;
  margin-bottom: 4px;
  padding: 4px 7px;
  border-radius: 6px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.45;
}

.card-title-wrap p {
  display: -webkit-box;
  overflow: hidden;
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.5;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.capability {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  padding: 2px 7px;
  border: 1px solid var(--gray-150);
  border-radius: 999px;
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 18px;
}

.chip--accent {
  border-color: var(--main-200);
  background: var(--main-30);
  color: var(--main-700);
}

.chip--warn {
  border-color: var(--color-warning-100);
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.card-foot,
.drawer-foot {
  display: flex;
  align-items: center;
  gap: 8px;
}

.spacer {
  flex: 1;
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 32px;
  padding: 0 12px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  text-decoration: none;
  cursor: pointer;
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.btn-primary {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn-ghost {
  border-color: transparent;
  background: transparent;
  color: var(--color-text-secondary);
}

.btn-ghost:hover {
  background: var(--gray-100);
}

.icon-btn {
  display: inline-flex;
  width: 28px;
  height: 28px;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-tertiary);
  cursor: pointer;
}

.icon-btn:hover {
  background: var(--gray-100);
  color: var(--color-text);
}

.state,
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 48px 16px;
  color: var(--color-text-secondary);
  font-size: 13px;
  text-align: center;
}

.state {
  flex-direction: row;
  justify-content: center;
}

.state--error {
  color: var(--color-error-700);
}

.state button {
  border: 0;
  background: transparent;
  color: var(--main-color);
  cursor: pointer;
}

.empty h2 {
  margin: 0;
  font-size: 15px;
}

.empty p {
  margin: 0;
  font-size: 12px;
}

.notice {
  margin: 0;
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--gray-50);
  font-size: 12px;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.drawer {
  position: fixed;
  top: 0;
  right: 0;
  z-index: 50;
  display: flex;
  width: min(420px, 100vw);
  height: 100%;
  flex-direction: column;
  gap: 16px;
  padding: 20px;
  overflow-y: auto;
  border-left: 1px solid var(--gray-150);
  background: var(--gray-0);
}

.drawer-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.drawer-head .card-title-wrap h2 {
  font-size: 21px;
  font-weight: 500;
  line-height: 1.35;
}

.drawer h3 {
  margin: 0 0 6px;
  font-size: 12px;
  font-weight: 600;
}

.drawer p {
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.kv {
  display: grid;
  grid-template-columns: 92px 1fr;
  gap: 6px 10px;
  margin: 0;
  font-size: 12px;
}

.kv dt {
  color: var(--color-text-tertiary);
}

.kv dd {
  margin: 0;
  color: var(--color-text);
  word-break: break-word;
}

.drawer-note {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gray-50);
}

.drawer-foot {
  margin-top: auto;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .templates-shell {
    padding: 20px 14px 36px;
  }

  .templates-header {
    flex-direction: column;
  }

  .toolbar {
    align-items: flex-start;
    flex-direction: column;
  }

  .archived-list li {
    flex-wrap: wrap;
  }

  .archived-copy {
    flex-basis: calc(100% - 40px);
  }
}
</style>
