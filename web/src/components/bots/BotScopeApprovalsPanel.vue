<template>
  <a-modal
    v-if="open"
    :open="true"
    title="范围审批"
    :footer="null"
    :width="720"
    @cancel="emit('close')"
  >
    <div class="scope-approvals">
      <div v-if="loading && !approvals.length" class="state" role="status">
        <Loader2 :size="16" class="spinning" aria-hidden="true" />
        正在读取待裁决申请…
      </div>
      <div v-else-if="loadError" class="state state--error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" class="text-btn" @click="load">重试</button>
      </div>
      <p v-else-if="!approvals.length" class="state">没有待裁决的申请</p>
      <ul v-else class="approval-list">
        <li v-for="approval in approvals" :key="approval.approval_id" class="approval">
          <div class="approval-head">
            <h3>{{ approval.bot_slug }}</h3>
            <span class="approval-time">申请时间 {{ formatTime(approval.created_at) }}</span>
          </div>
          <dl class="kv">
            <dt>申请人</dt>
            <dd>{{ approval.requester_uid }}</dd>
            <dt>目标范围</dt>
            <dd>{{ scopeLabel(approval) }}</dd>
            <dt>申请理由</dt>
            <dd>{{ approval.reason || '（未填写）' }}</dd>
          </dl>
          <input
            v-model="notes[approval.approval_id]"
            class="note-input"
            type="text"
            maxlength="500"
            placeholder="备注（可选，不超过 500 字）"
            :aria-label="`裁决备注：${approval.bot_slug}`"
            :disabled="Boolean(busyId)"
          />
          <div class="approval-actions">
            <button
              type="button"
              class="primary-btn"
              :disabled="Boolean(busyId)"
              @click="decide(approval, true)"
            >
              <Loader2 v-if="busyId === approval.approval_id" :size="13" class="spinning" />
              批准
            </button>
            <button
              type="button"
              class="btn"
              :disabled="Boolean(busyId)"
              @click="decide(approval, false)"
            >
              驳回
            </button>
            <button
              type="button"
              class="btn"
              :disabled="Boolean(busyId)"
              @click="emit('govern', approval.instance_id)"
            >
              治理
            </button>
          </div>
          <p v-if="actionErrors[approval.approval_id]" class="inline-error" role="alert">
            {{ actionErrors[approval.approval_id] }}
          </p>
        </li>
      </ul>
    </div>
  </a-modal>
</template>

<script setup>
import { ref, watch } from 'vue'
import { Loader2 } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'
import { formatDateTime } from '@/utils/time'

const props = defineProps({
  open: { type: Boolean, default: false }
})
const emit = defineEmits(['close', 'decided', 'govern'])

const approvals = ref([])
const loading = ref(false)
const loadError = ref('')
const busyId = ref('')
const notes = ref({})
const actionErrors = ref({})
const unitNames = ref({})
const unitNameRequests = new Map()

/** 把后端 message 与稳定错误码拼成可展示文案；两者都缺时退回通用提示。 */
const failureText = (failure) => {
  const detail = failure?.response?.data?.detail
  const message = detail?.message || failure?.message || '操作失败，请重试'
  const code = detail?.code || detail?.error_code || ''
  return code ? `${message}（${code}）` : message
}

const formatTime = (value) => formatDateTime(value)

/**
 * 读取一个工作区的小组名并缓存；失败时清掉缓存以便下次重试，
 * 取不到名只回退显示原始 id，不阻塞申请列表。
 */
const ensureUnitNames = (workspaceId) => {
  const id = String(workspaceId || '')
  if (!id || unitNameRequests.has(id)) return
  const request = botApi.listScopeOptions(id).then(
    (response) => {
      const names = {}
      for (const unit of [...(response?.units || []), ...(response?.requestable_units || [])]) {
        const unitId = String(unit?.org_unit_id || '')
        if (unitId) names[unitId] = String(unit?.name || unitId)
      }
      unitNames.value = { ...unitNames.value, [id]: names }
    },
    () => {
      unitNameRequests.delete(id)
    }
  )
  unitNameRequests.set(id, request)
}

const unitName = (workspaceId, orgUnitId) => {
  const id = String(orgUnitId || '')
  return unitNames.value[String(workspaceId || '')]?.[id] || id
}

const scopeLabel = (approval) => {
  if (approval.requested_all_workspace) return '全员可见（整个工作区）'
  const ids = Array.isArray(approval.requested_org_unit_ids) ? approval.requested_org_unit_ids : []
  if (!ids.length) return '未指定小组'
  return ids.map((id) => unitName(approval.plane_workspace_id, id)).join('、')
}

/** 按服务端结果重读待裁决列表；小组名解析在后台进行，不阻塞渲染。 */
const load = async () => {
  loading.value = true
  loadError.value = ''
  approvals.value = []
  try {
    const response = await botApi.listScopeApprovals('', 200)
    approvals.value = Array.isArray(response?.approvals) ? response.approvals : []
    approvals.value.forEach((approval) => ensureUnitNames(approval.plane_workspace_id))
  } catch (failure) {
    loadError.value = failureText(failure)
  } finally {
    loading.value = false
  }
}

/** 裁决一条申请；成功后以服务端返回的列表为准刷新，不做本地乐观移除。 */
const decide = async (approval, approve) => {
  if (busyId.value) return
  if (approve && approval.requested_all_workspace) {
    // 全员可见批准后不可撤销，必须由审批人显式确认。
    const confirmed = globalThis.confirm?.(
      '批准后这个 Bot 将对整个工作区可见，且不可撤销。确认批准？'
    )
    if (confirmed !== true) return
  }
  const approvalId = approval.approval_id
  const note = String(notes.value[approvalId] || '').trim()
  busyId.value = approvalId
  actionErrors.value = { ...actionErrors.value, [approvalId]: '' }
  try {
    await botApi.decideScopeApproval(approval.instance_id, {
      approval_id: approvalId,
      approve,
      ...(note ? { note } : {})
    })
    notes.value = { ...notes.value, [approvalId]: '' }
    await load()
    emit('decided')
  } catch (failure) {
    actionErrors.value = { ...actionErrors.value, [approvalId]: failureText(failure) }
  } finally {
    busyId.value = ''
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) void load()
  },
  { immediate: true }
)
</script>

<style scoped>
.scope-approvals {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.state {
  display: flex;
  flex-direction: row;
  align-items: center;
  justify-content: center;
  gap: 8px;
  margin: 0;
  padding: 32px 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: center;
}

.state--error {
  color: var(--color-error-700);
}

.approval-list {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}

.approval {
  padding: 12px 0;
  border-top: 1px solid var(--gray-150);
}

.approval:first-child {
  border-top: 0;
}

.approval-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.approval-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
}

.approval-time {
  flex: 0 0 auto;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.kv {
  display: grid;
  grid-template-columns: 84px 1fr;
  gap: 6px 12px;
  margin: 8px 0 0;
  font-size: 12px;
}

.kv dt {
  color: var(--color-text-tertiary);
}

.kv dd {
  margin: 0;
  color: var(--color-text);
  overflow-wrap: anywhere;
}

.note-input {
  width: 100%;
  min-height: 32px;
  margin-top: 10px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.approval-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.btn,
.primary-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 28px;
  padding: 0 10px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  cursor: pointer;
}

.primary-btn {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn:disabled,
.primary-btn:disabled,
.note-input:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.text-btn {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 11px;
  cursor: pointer;
}

.inline-error {
  margin: 8px 0 0;
  color: var(--color-error-700);
  font-size: 12px;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
