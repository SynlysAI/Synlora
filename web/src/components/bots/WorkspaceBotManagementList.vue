<template>
  <div class="workspace-management">
    <header class="management-header">
      <div>
        <p class="eyebrow">工作区 Bot</p>
        <h1>可管理的 Bot</h1>
        <p class="lead">
          实时管理员视角。这里显示全部工作区
          Bot，包括已暂停、下架中、已下架，以及不在你提问名单里的实例。
        </p>
      </div>
      <div class="header-actions">
        <RouterLink to="/bots" class="btn">返回可问列表</RouterLink>
        <RouterLink v-if="createHref" :to="createHref" class="btn btn-primary">
          从模板创建
        </RouterLink>
      </div>
    </header>

    <div v-if="workspacesLoading" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取可管理工作区…
    </div>
    <div v-else-if="workspacesError" class="state state--error" role="alert">
      <span>{{ workspacesError }}</span>
      <button type="button" class="text-btn" @click="loadWorkspaces(true)">重试</button>
    </div>
    <div v-else-if="!workspaces.length" class="empty" role="status">
      <h2>当前没有可管理的 Plane 工作区</h2>
      <p>需要成为至少一个工作区的实时管理员，并完成 Plane 账号关联。</p>
    </div>
    <template v-else>
      <div class="toolbar">
        <label class="field">
          <span>工作区</span>
          <select v-model="selectedWorkspaceId">
            <option
              v-for="workspace in workspaces"
              :key="workspace.workspace_id"
              :value="workspace.workspace_id"
            >
              {{ workspace.workspace_name || workspace.workspace_slug }}
            </option>
          </select>
        </label>
        <span class="muted">{{ view?.workspace?.workspace_slug || '' }}</span>
        <button type="button" class="btn" :disabled="viewLoading" @click="loadView">
          <RefreshCw :size="14" :class="{ spinning: viewLoading }" />
          刷新
        </button>
      </div>

      <p v-if="viewError" class="notice notice--error" role="alert">
        {{ viewError }}
        <button type="button" class="text-btn" @click="loadView">重试</button>
      </p>
      <p v-else-if="!view?.workspace?.feature_enabled" class="notice notice--warning" role="status">
        当前工作区未开启 Bot 使用的科研能力；暂停与下架仍可执行，恢复与上架不会生效。
      </p>

      <div v-if="viewLoading && !view" class="state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在读取工作区 Bot…
      </div>
      <div v-else-if="!bots.length" class="empty" role="status">
        <h2>这个工作区还没有 Bot</h2>
        <p>可以从模板创建独立工作区实例；个人或团队实例不会被改写。</p>
        <RouterLink v-if="createHref" :to="createHref" class="btn btn-primary">
          从模板创建
        </RouterLink>
      </div>
      <div v-else class="bot-list">
        <article v-for="bot in bots" :key="bot.instance_id" class="bot-card">
          <div class="bot-identity">
            <BotAvatar
              :avatar="bot.display?.avatar"
              :name="botDisplayName(bot)"
              :size="36"
            />
            <div class="bot-copy">
              <div class="bot-title">
                <h2>{{ botDisplayName(bot) }}</h2>
                <span class="status-badge" :class="`status-badge--${statusTone(bot)}`">
                  {{ statusText(bot) }}
                </span>
              </div>
              <p>{{ scopeText(bot) }}</p>
              <p class="bot-meta">
                工作区：{{ view?.workspace?.workspace_name || '' }} · 绑定版本
                {{ bot.binding?.revision ?? 0 }}
                <template v-if="bot.operation"> · {{ operationText(bot) }}</template>
              </p>
            </div>
          </div>
          <div class="bot-actions">
            <RouterLink
              v-if="bot.status !== 'MISSING'"
              :to="`/bots/${bot.instance_id}/settings/workspace?manage=1`"
              class="btn"
            >
              设置
            </RouterLink>
            <span v-else class="inline-warning">实例缺失</span>
          </div>
        </article>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Loader2, RefreshCw } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import { botApi } from '@/apis/bot_api'
import { botDisplayName } from '@/utils/bot_mentions'
import { workspaceBotCreateHref } from '@/utils/botNavigation'

const route = useRoute()
const router = useRouter()

const workspaces = ref([])
const workspacesLoading = ref(false)
const workspacesError = ref('')
const view = ref(null)
const viewLoading = ref(false)
const viewError = ref('')
const selectedWorkspaceId = ref('')
const createHref = computed(() => workspaceBotCreateHref(selectedWorkspaceId.value))

const bots = computed(() => {
  const list = view.value?.bots || []
  return [...list].sort((left, right) => {
    const leftActive = Number(left.effective_status === 'active')
    const rightActive = Number(right.effective_status === 'active')
    if (rightActive !== leftActive) return rightActive - leftActive
    return String(right.binding?.updated_at || right.updated_at || '').localeCompare(
      String(left.binding?.updated_at || left.updated_at || '')
    )
  })
})

const STATUS_LABELS = {
  active: '可提问',
  paused: '已暂停',
  publishing: '上架中',
  awaiting_activation: '等待激活',
  activating: '激活中',
  binding_pending: '等待 Plane 生效',
  binding_missing: '未建立绑定',
  instance_missing: '实例缺失',
  revoked: '已下架',
  revoking: '下架中',
  unpublish_pending: '下架进行中',
  unpublish_incomplete: '已禁止新运行，下架未完成',
  workspace_disabled: '工作区能力未开启',
  synlora_paused: '实例已暂停',
  pause_incomplete: '暂停未完成',
  unavailable: '不可用'
}
const statusText = (bot) => STATUS_LABELS[bot.effective_status] || bot.status || '状态未知'
const statusTone = (bot) => {
  if (bot.effective_status === 'active') return 'active'
  if (
    [
      'unpublish_incomplete',
      'revoking',
      'instance_missing',
      'binding_missing',
      'unavailable'
    ].includes(bot.effective_status)
  )
    return 'danger'
  return 'warning'
}
const scopeText = (bot) => {
  const binding = bot.binding
  if (!binding) return '尚未建立 Plane 绑定。'
  return binding.ask_scope === 'users'
    ? `指定成员（${binding.ask_user_ids?.length || 0} 人）`
    : '全部可提问成员'
}
const operationText = (bot) => {
  const action = bot.operation?.action
  if (action === 'publish') return '上架待继续'
  if (action === 'unpublish') return '下架待继续'
  if (action === 'set_scope') return '范围修改待继续'
  return ''
}
const errorText = (failure, fallback) =>
  failure?.response?.data?.detail?.message ||
  failure?.response?.data?.message ||
  failure?.message ||
  fallback

const loadView = async () => {
  if (!selectedWorkspaceId.value) return
  viewLoading.value = true
  viewError.value = ''
  try {
    view.value = await botApi.getWorkspaceManagement(selectedWorkspaceId.value)
    await router.replace({
      path: '/bots',
      query: { ...route.query, scope: 'manageable', workspace: selectedWorkspaceId.value }
    })
  } catch (failure) {
    viewError.value = errorText(failure, '无法读取工作区 Bot 管理视图')
  } finally {
    viewLoading.value = false
  }
}

const loadWorkspaces = async (force = false) => {
  if (!force && workspaces.value.length) return
  workspacesLoading.value = true
  workspacesError.value = ''
  try {
    const response = await botApi.listManageableWorkspaces()
    workspaces.value = Array.isArray(response?.workspaces) ? response.workspaces : []
    const requested = String(route.query.workspace || '')
    selectedWorkspaceId.value = workspaces.value.some((item) => item.workspace_id === requested)
      ? requested
      : workspaces.value[0]?.workspace_id || ''
    if (selectedWorkspaceId.value) await loadView()
  } catch (failure) {
    workspaces.value = []
    workspacesError.value = errorText(failure, '无法读取可管理工作区')
  } finally {
    workspacesLoading.value = false
  }
}

watch(selectedWorkspaceId, () => {
  if (selectedWorkspaceId.value) void loadView()
})

onMounted(() => {
  void loadWorkspaces()
})
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.workspace-management {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-height: 100%;
  padding: 24px;
  background: var(--gray-0);
}

.management-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.eyebrow {
  margin: 0 0 3px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.management-header h1 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}

.lead {
  max-width: 720px;
  margin: 5px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.header-actions {
  display: flex;
  flex: 0 0 auto;
  gap: 8px;
}

.toolbar {
  display: flex;
  align-items: flex-end;
  gap: 10px;
}

.field {
  display: flex;
  min-width: 220px;
  flex-direction: column;
  gap: 4px;
  color: var(--color-text-secondary);
  font-size: 11px;
}

.field select {
  min-height: 32px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.state {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 20px 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.state--error {
  justify-content: space-between;
  color: var(--color-error-700);
}

.empty {
  padding: 36px 16px;
  border: 1px dashed var(--gray-200);
  border-radius: 10px;
  text-align: center;
}

.empty h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.empty p {
  margin: 6px 0 14px;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.notice {
  margin: 0;
  padding: 9px 11px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.5;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.notice--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.bot-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.bot-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 12px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-0);
}

.bot-identity {
  display: flex;
  min-width: 0;
  gap: 10px;
}

.bot-copy {
  min-width: 0;
}

.bot-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.bot-title h2 {
  margin: 0;
  overflow: hidden;
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bot-copy p {
  margin: 3px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.bot-meta {
  color: var(--color-text-tertiary) !important;
  font-size: 10px !important;
}

.bot-actions {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
}

.status-badge {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
}

.status-badge--active {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.status-badge--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.status-badge--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.btn {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 0 10px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 11px;
  text-decoration: none;
  cursor: pointer;
}

.btn-primary {
  border-color: var(--main-500);
  background: var(--main-500);
  color: #fff;
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.inline-warning {
  color: var(--color-warning-700);
  font-size: 10px;
}

.muted {
  margin-bottom: 8px;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.text-btn {
  border: 0;
  background: transparent;
  color: var(--main-600);
  cursor: pointer;
  font-size: 11px;
  text-decoration: underline;
}

@media @phone-layout {
  .management-header {
    flex-direction: column;
  }

  .header-actions .btn,
  .empty .btn {
    min-height: @touch-target;
  }

  .toolbar {
    flex-wrap: wrap;
  }

  .bot-card {
    flex-direction: column;
  }
}
</style>
