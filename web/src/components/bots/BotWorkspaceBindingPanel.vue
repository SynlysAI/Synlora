<template>
  <div class="workspace-binding-panel">
    <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
      {{ notice.text }}
    </p>

    <div v-if="loading" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取工作区绑定…
    </div>
    <div v-else-if="loadError" class="state state--error" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="text-btn" @click="load">重试</button>
    </div>
    <template v-else-if="view">
      <section class="summary">
        <div class="summary-copy">
          <p class="eyebrow">工作区绑定</p>
          <h3>{{ workspaceName }}</h3>
          <p>
            {{ workspaceSlug }} ·
            <span :class="`admin-state admin-state--${isLiveAdmin ? 'ok' : 'warning'}`">
              {{ isLiveAdmin ? '当前为实时工作区管理员' : '当前不是实时工作区管理员' }}
            </span>
          </p>
        </div>
        <span class="state-chip" :class="`state-chip--${statusTone}`">
          {{ statusLabel }}
        </span>
      </section>

      <section class="section">
        <div class="section-head">
          <h3>提问范围</h3>
          <p>谁能问以 Plane 工作区绑定为准；只有实时工作区管理员可以修改。</p>
        </div>
        <div class="scope-grid">
          <label class="scope-option" :class="{ 'is-disabled': !canEditScope }">
            <input v-model="scopeMode" type="radio" value="members" :disabled="!canEditScope" />
            <span>
              <strong>全部可提问成员</strong>
              <small>工作区当前有效成员都可以提问。</small>
            </span>
          </label>
          <label class="scope-option" :class="{ 'is-disabled': !canEditScope }">
            <input v-model="scopeMode" type="radio" value="users" :disabled="!canEditScope" />
            <span>
              <strong>指定成员</strong>
              <small>只对名单中的有效成员开放。</small>
            </span>
          </label>
        </div>
        <template v-if="scopeMode === 'users'">
          <input
            v-model="memberQuery"
            type="search"
            class="member-search"
            placeholder="搜索成员"
            :disabled="!canEditScope"
          />
          <div class="member-list">
            <label v-for="member in filteredMembers" :key="member.id" class="member-option">
              <input
                v-model="selectedUserIds"
                type="checkbox"
                :value="member.id"
                :disabled="!canEditScope"
              />
              <span>{{ member.display_name || member.email || member.username }}</span>
            </label>
            <p v-if="!filteredMembers.length" class="muted small">没有匹配的有效成员。</p>
          </div>
        </template>
        <p
          v-if="scopeMode === 'users' && !selectedUserIds.length"
          class="inline-warning"
          role="status"
        >
          指定成员模式至少选择一位成员。
        </p>
        <div class="actions">
          <button
            v-if="canSubmitScope"
            type="button"
            class="btn btn-primary"
            :disabled="actionBusy || (scopeMode === 'users' && !selectedUserIds.length)"
            @click="saveScope"
          >
            <Loader2 v-if="actionBusy === 'set_scope'" :size="14" class="spinning" />
            {{ bot?.operation?.action === 'set_scope' ? '继续保存提问范围' : '保存提问范围' }}
          </button>
        </div>
      </section>

      <section class="section">
        <div class="section-head">
          <h3>工作区访问</h3>
          <p>暂停、恢复和下架会先改变 Plane 访问状态，再协调 Synlora 运行状态。</p>
        </div>
        <p v-if="bot?.operation" class="inline-warning" role="status">
          <template v-if="isLiveAdmin">
            有一项{{ operationLabel }}未完成，可在这里继续处理；重试会复用同一操作编号。
          </template>
          <template v-else>
            有一项{{ operationLabel }}未完成，需要当前实时工作区管理员继续处理。
          </template>
        </p>
        <div class="actions">
          <button
            v-if="allowedActions.includes('publish')"
            type="button"
            class="btn"
            :disabled="Boolean(actionBusy)"
            @click="runPublish"
          >
            <Loader2 v-if="actionBusy === 'publish'" :size="14" class="spinning" />
            {{ publishLabel }}
          </button>
          <button
            v-if="allowedActions.includes('pause')"
            type="button"
            class="btn"
            :disabled="Boolean(actionBusy)"
            @click="runAction('pause')"
          >
            <Loader2 v-if="actionBusy === 'pause'" :size="14" class="spinning" />
            {{
              bot?.operation?.action === 'pause' || effectiveStatus === 'pause_incomplete'
                ? '继续暂停'
                : '暂停'
            }}
          </button>
          <button
            v-if="allowedActions.includes('resume')"
            type="button"
            class="btn"
            :disabled="Boolean(actionBusy)"
            @click="runAction('resume')"
          >
            <Loader2 v-if="actionBusy === 'resume'" :size="14" class="spinning" />
            {{
              bot?.operation?.action === 'resume' || effectiveStatus === 'synlora_paused'
                ? '继续恢复'
                : '恢复'
            }}
          </button>
          <button
            v-if="allowedActions.includes('unpublish')"
            type="button"
            class="btn btn-danger"
            :disabled="Boolean(actionBusy)"
            @click="unpublish"
          >
            <Loader2 v-if="actionBusy === 'unpublish'" :size="14" class="spinning" />
            {{
              bot?.operation?.action === 'unpublish' || effectiveStatus === 'unpublish_incomplete'
                ? '继续下架'
                : '下架'
            }}
          </button>
        </div>
        <p v-if="actionError" class="inline-error" role="alert">{{ actionError }}</p>
      </section>

      <p class="boundary">
        下架只停止新运行并撤销工作区访问，历史事项、运行、记忆与审计保留；已开始的一次性任务可在原授权内结束。
      </p>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { Loader2 } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'

const props = defineProps({
  instance: { type: Object, required: true }
})
const emit = defineEmits(['updated'])

const view = ref(null)
const loading = ref(false)
const loadError = ref('')
const notice = ref(null)
const actionBusy = ref('')
const actionError = ref('')
const scopeMode = ref('members')
const selectedUserIds = ref([])
const memberQuery = ref('')
const pendingAction = ref(null)

const workspaceId = computed(() => String(props.instance.plane_workspace?.workspace_id || ''))
const workspaceName = computed(() =>
  String(view.value?.workspace?.workspace_name || '当前 Plane 工作区')
)
const workspaceSlug = computed(() => String(view.value?.workspace?.workspace_slug || ''))
const bot = computed(() =>
  (view.value?.bots || []).find((item) => item.instance_id === props.instance.instance_id)
)
const binding = computed(() => bot.value?.binding || null)
const allowedActions = computed(() => bot.value?.allowed_actions || [])
const effectiveStatus = computed(() => bot.value?.effective_status || '')
const isLiveAdmin = computed(() => view.value?.can_manage === true)
const canSubmitScope = computed(
  () => isLiveAdmin.value && allowedActions.value.includes('set_scope')
)
const canEditScope = computed(() => canSubmitScope.value && !bot.value?.operation)
const pendingScopeRequest = computed(() =>
  bot.value?.operation?.action === 'set_scope' ? bot.value.operation.request || null : null
)
const filteredMembers = computed(() => {
  const needle = memberQuery.value.trim().toLowerCase()
  const members = view.value?.members || []
  if (!needle) return members
  return members.filter((member) =>
    `${member.display_name || ''} ${member.email || ''} ${member.username || ''}`
      .toLowerCase()
      .includes(needle)
  )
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
const statusLabel = computed(
  () => STATUS_LABELS[effectiveStatus.value] || bot.value?.status || '状态未知'
)
const statusTone = computed(() => {
  if (effectiveStatus.value === 'active') return 'active'
  if (
    [
      'unpublish_incomplete',
      'revoking',
      'instance_missing',
      'binding_missing',
      'unavailable'
    ].includes(effectiveStatus.value)
  )
    return 'danger'
  return 'warning'
})
const operationLabel = computed(() => {
  const action = bot.value?.operation?.action
  if (action === 'publish') return '上架'
  if (action === 'unpublish') return '下架'
  if (action === 'set_scope') return '提问范围修改'
  return '操作'
})
const publishLabel = computed(() => {
  if (bot.value?.operation?.action === 'publish') return '继续上架'
  if (effectiveStatus.value === 'revoked') return '重新上架'
  if (
    [
      'publishing',
      'binding_pending',
      'awaiting_activation',
      'activating',
      'binding_missing'
    ].includes(effectiveStatus.value)
  )
    return '继续上架'
  return '上架'
})

const errorText = (failure, fallback) =>
  failure?.response?.data?.detail?.message ||
  failure?.response?.data?.message ||
  failure?.message ||
  fallback

const operationFor = (action) =>
  bot.value?.operation?.action === action ? bot.value.operation : null
const newRequestId = (action) =>
  `bot-ws-${action}-${globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`}`
const requestIdFor = (action) => {
  const operation = operationFor(action)
  if (operation?.request_id) return operation.request_id
  if (pendingAction.value?.action === action) return pendingAction.value.request_id
  const request_id = newRequestId(action)
  pendingAction.value = { action, request_id }
  return request_id
}
const expectedRevisionFor = (action) => {
  const operation = operationFor(action)
  if (Number.isInteger(operation?.expected_revision)) return operation.expected_revision
  return Number(binding.value?.revision || 0)
}

const load = async () => {
  if (!workspaceId.value) {
    loadError.value = '该实例未绑定 Plane 工作区。'
    return
  }
  loading.value = true
  loadError.value = ''
  try {
    const response = await botApi.getWorkspaceManagement(
      workspaceId.value,
      props.instance.instance_id
    )
    view.value = response
    scopeMode.value =
      pendingScopeRequest.value?.ask_scope ||
      binding.value?.ask_scope ||
      props.instance.plane_workspace?.ask_scope ||
      'members'
    selectedUserIds.value = [
      ...(pendingScopeRequest.value?.ask_user_ids ||
        binding.value?.ask_user_ids ||
        props.instance.plane_workspace?.ask_user_ids ||
        [])
    ]
  } catch (failure) {
    loadError.value = errorText(failure, '无法读取工作区绑定')
  } finally {
    loading.value = false
  }
}

const runAction = async (action, payload = {}) => {
  if (actionBusy.value) return
  if (!isLiveAdmin.value) {
    actionError.value = '只有实时 Plane 工作区管理员可以修改工作区访问。'
    return
  }
  actionBusy.value = action
  actionError.value = ''
  const request_id = requestIdFor(action)
  try {
    const method = action === 'set_scope' ? 'updateWorkspaceScope' : `${action}WorkspaceBot`
    const result = await botApi[method](props.instance.instance_id, {
      request_id,
      expected_revision: expectedRevisionFor(action),
      ...payload
    })
    pendingAction.value = null
    notice.value = { kind: 'success', text: successText(action) }
    await load()
    if (result?.instance) emit('updated', result.instance)
  } catch (failure) {
    handleActionFailure(failure, action)
  } finally {
    actionBusy.value = ''
  }
}

const successText = (action) => {
  if (action === 'pause') return '已暂停；Plane 访问与 Synlora 新运行均已停止。'
  if (action === 'resume') return '已恢复；成员可继续按工作区授权提问。'
  if (action === 'unpublish') return '已下架；历史事项与运行记录保留。'
  return '工作区绑定已更新。'
}

const handleActionFailure = (failure, action) => {
  const code =
    failure?.response?.data?.code ||
    failure?.response?.data?.error_code ||
    failure?.response?.data?.detail?.code ||
    ''
  if (code === 'bot_binding_revision_conflict') {
    pendingAction.value = null
    actionError.value = '内容已变化，已刷新；请核对当前状态后重新确认。'
    void load()
    return
  }
  actionError.value = errorText(failure, '操作失败，请留在原地重试')
}

const runPublish = () => {
  if (actionBusy.value) return
  const askScope =
    binding.value?.ask_scope || props.instance.plane_workspace?.ask_scope || 'members'
  const askUserIds =
    binding.value?.ask_user_ids || props.instance.plane_workspace?.ask_user_ids || []
  const request_id = requestIdFor('publish')
  actionBusy.value = 'publish'
  actionError.value = ''
  botApi
    .publishWorkspaceBot(workspaceId.value, {
      request_id,
      expected_revision: expectedRevisionFor('publish'),
      instance_id: props.instance.instance_id,
      bot_slug: props.instance.bot_slug,
      visibility: 'workspace',
      ask_scope: askScope,
      ask_user_ids: askScope === 'users' ? [...askUserIds] : []
    })
    .then(async (result) => {
      pendingAction.value = null
      notice.value = { kind: 'success', text: '已重新上架；历史事项与运行记录继续保留。' }
      await load()
      if (result?.instance) emit('updated', result.instance)
    })
    .catch((failure) => handleActionFailure(failure, 'publish'))
    .finally(() => {
      actionBusy.value = ''
    })
}

const saveScope = async () => {
  if (scopeMode.value === 'users' && !selectedUserIds.value.length) {
    actionError.value = '指定成员模式至少选择一位成员。'
    return
  }
  await runAction('set_scope', {
    ask_scope: scopeMode.value,
    ask_user_ids: scopeMode.value === 'users' ? [...selectedUserIds.value] : []
  })
}

const unpublish = async () => {
  if (actionBusy.value) return
  if (!window.confirm('下架会立即停止新运行并撤销工作区访问，历史事项与运行记录保留。确定继续吗？'))
    return
  await runAction('unpublish')
}

onMounted(() => {
  void load()
})
</script>

<style scoped>
.workspace-binding-panel {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.notice {
  margin: 0;
  padding: 9px 11px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.55;
}

.notice--success {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.state {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 18px 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.state--error {
  justify-content: space-between;
  color: var(--color-error-700);
}

.summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--gray-150);
}

.eyebrow {
  margin: 0 0 3px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.summary h3,
.section h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.summary p:not(.eyebrow),
.section p {
  margin: 5px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.admin-state {
  font-weight: 500;
}

.admin-state--ok {
  color: var(--color-success-700);
}

.admin-state--warning {
  color: var(--color-warning-700);
}

.state-chip {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
}

.state-chip--active {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.state-chip--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.state-chip--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.section {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--gray-150);
}

.scope-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.scope-option {
  display: flex;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--gray-200);
  border-radius: 8px;
  background: var(--gray-0);
  cursor: pointer;
}

.scope-option.is-disabled {
  cursor: not-allowed;
  opacity: 0.7;
}

.scope-option span {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.scope-option strong {
  font-size: 12px;
  font-weight: 500;
}

.scope-option small {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.member-search {
  width: 100%;
  margin-top: 10px;
  padding: 7px 9px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.member-list {
  display: grid;
  max-height: 190px;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 4px 10px;
  margin-top: 8px;
  overflow-y: auto;
}

.member-option {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 3px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.btn {
  display: inline-flex;
  min-height: 32px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 12px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  cursor: pointer;
}

.btn:hover:not(:disabled) {
  border-color: var(--gray-300);
  background: var(--gray-25);
}

.btn-primary {
  border-color: var(--main-500);
  background: var(--main-500);
  color: #fff;
}

.btn-danger {
  border-color: var(--color-error-200);
  color: var(--color-error-700);
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.inline-warning,
.inline-error {
  margin: 10px 0 0;
  font-size: 11px;
  line-height: 1.5;
}

.inline-warning {
  color: var(--color-warning-700);
}

.inline-error {
  color: var(--color-error-700);
}

.boundary {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
  line-height: 1.6;
}

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 10px;
}

.text-btn {
  border: 0;
  background: transparent;
  color: var(--main-600);
  cursor: pointer;
  font-size: 11px;
  text-decoration: underline;
}

@media (max-width: 640px) {
  .scope-grid,
  .member-list {
    grid-template-columns: 1fr;
  }

  .summary {
    flex-direction: column;
  }
}
</style>
