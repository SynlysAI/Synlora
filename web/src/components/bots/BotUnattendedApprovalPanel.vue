<template>
  <section class="unattended-approvals" aria-label="无人值守写入批准">
    <div class="section-head">
      <h3>无人值守写入批准</h3>
      <p>只有这里的批准能让自动化在无人值守下执行写入命令；其余命令只生成提案，等待用户确认。</p>
    </div>

    <div v-if="loading" class="state" role="status">
      <Loader2 :size="16" class="spinning" aria-hidden="true" />
      正在读取批准状态…
    </div>
    <div v-else-if="loadError" class="state state--error" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="text-btn" @click="load">重试</button>
    </div>
    <template v-else>
      <p v-if="!approvals.length" class="muted">还没有无人值守写入批准。</p>
      <ul v-else class="approval-list">
        <li v-for="approval in approvals" :key="approval.approval_id" class="approval">
          <div class="approval-head">
            <strong>{{ approval.capability_id }}@{{ approval.capability_version }}</strong>
            <span class="approval-status" :class="`approval-status--${approvalStatusTone(approval)}`">
              {{ approvalStatusLabel(approval) }}
            </span>
          </div>
          <ul v-if="approvalConstraintLines(approval).length" class="constraint-list">
            <li v-for="line in approvalConstraintLines(approval)" :key="line">{{ line }}</li>
          </ul>
          <p v-if="approval.revoke_reason" class="muted">撤销原因：{{ approval.revoke_reason }}</p>
          <button
            v-if="canManage && approvalIsActive(approval)"
            type="button"
            class="btn"
            :disabled="busy"
            @click="revoke(approval)"
          >
            {{ revokingId === approval.approval_id ? '撤销中…' : '撤销' }}
          </button>
        </li>
      </ul>

      <template v-if="canManage">
        <label v-if="hasActiveApproval" class="field">
          <span>撤销原因（可选）</span>
          <input
            type="text"
            maxlength="500"
            aria-label="撤销原因"
            :value="revokeReason"
            :disabled="busy"
            @input="revokeReason = $event.target.value"
          />
        </label>

        <form class="create-form" @submit.prevent="create">
          <h4>新增批准</h4>
          <p v-if="catalogError" class="inline-error" role="alert">{{ catalogError }}</p>
          <template v-else>
            <label class="field">
              <span>确切命令</span>
              <select
                aria-label="确切命令"
                :value="form.capabilityKey"
                :disabled="busy"
                @change="selectCapability($event.target.value)"
              >
                <option v-for="capability in capabilities" :key="capabilityKey(capability)" :value="capabilityKey(capability)">
                  {{ capability.title || capability.capability_id }}（{{ capabilityKey(capability) }}）
                </option>
              </select>
            </label>
            <fieldset class="field">
              <legend>范围关系（可选；留空表示不限制范围关系）</legend>
              <label v-for="mode in relationModes" :key="mode.value" class="check">
                <input
                  type="checkbox"
                  :aria-label="`范围关系：${mode.label}`"
                  :checked="form.scopeRelationModes.includes(mode.value)"
                  :disabled="busy"
                  @change="toggleValue('scopeRelationModes', mode.value, $event.target.checked)"
                />
                <span>{{ mode.label }}</span>
              </label>
            </fieldset>
            <fieldset class="field">
              <legend>目标类型</legend>
              <label v-for="kind in selectedCapability?.target_kinds || []" :key="kind" class="check">
                <input
                  type="checkbox"
                  :aria-label="`目标类型：${kind}`"
                  :checked="form.targetKinds.includes(kind)"
                  :disabled="busy"
                  @change="toggleValue('targetKinds', kind, $event.target.checked)"
                />
                <span>{{ kind }}</span>
              </label>
            </fieldset>
            <fieldset class="field">
              <legend>交付类型</legend>
              <label v-for="kind in selectedCapability?.delivery_kinds || []" :key="kind" class="check">
                <input
                  type="checkbox"
                  :aria-label="`交付类型：${kind}`"
                  :checked="form.deliveryKinds.includes(kind)"
                  :disabled="busy"
                  @change="toggleValue('deliveryKinds', kind, $event.target.checked)"
                />
                <span>{{ kind }}</span>
              </label>
            </fieldset>
            <label class="field">
              <span>目标对象 ID（可选，逗号分隔；留空表示该类型下的任意对象）</span>
              <input
                type="text"
                aria-label="目标对象 ID"
                :value="form.targetObjectIds"
                :disabled="busy"
                @input="form.targetObjectIds = $event.target.value"
              />
            </label>
            <label class="field">
              <span>交付对象 ID（可选，逗号分隔；留空表示该类型下的任意位置）</span>
              <input
                type="text"
                aria-label="交付对象 ID"
                :value="form.deliveryObjectIds"
                :disabled="busy"
                @input="form.deliveryObjectIds = $event.target.value"
              />
            </label>
            <button type="submit" class="primary-btn" :disabled="busy || !selectedCapability">
              {{ creating ? '批准中…' : '批准无人值守写入' }}
            </button>
          </template>
        </form>
      </template>
      <p v-else class="muted">批准由平台管理员处理；这里只显示当前状态。</p>

      <p v-if="notice" class="notice" :class="`notice--${notice.kind}`" role="status">{{ notice.text }}</p>
    </template>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { Loader2 } from '@lucide/vue'
import { botApi, requestId } from '@/apis/bot_api'
import {
  APPROVAL_RELATION_MODES,
  approvalConstraintLines,
  approvalIsActive,
  approvalStatusLabel,
  approvalStatusTone,
  approvableCapabilities,
  buildApprovalConstraints,
  capabilityKey
} from '@/utils/botUnattendedApproval'

const props = defineProps({
  instanceId: { type: String, default: '' }
})
const emit = defineEmits(['changed'])

const approvals = ref([])
const canManage = ref(false)
const capabilities = ref([])
const loading = ref(false)
const loadError = ref('')
const catalogError = ref('')
const busy = ref(false)
const creating = ref(false)
const revokingId = ref('')
const revokeReason = ref('')
const notice = ref(null)
const relationModes = APPROVAL_RELATION_MODES
const form = reactive({
  capabilityKey: '',
  scopeRelationModes: [],
  targetKinds: [],
  deliveryKinds: [],
  targetObjectIds: '',
  deliveryObjectIds: ''
})

// 每次读取与目标切换都推进代次：旧响应只在代次仍匹配时写回界面。
let requestToken = 0
// 上一次创建提交的指纹与 request_id：失败后原样重试沿用同一标识，避免超时重试创建第二条批准。
let pendingCreate = null

const failureText = (failure, fallback) => {
  const detail = failure?.response?.data?.detail
  return detail?.message || failure?.message || fallback
}

const selectedCapability = computed(
  () => capabilities.value.find((item) => capabilityKey(item) === form.capabilityKey) || null
)
const hasActiveApproval = computed(() => approvals.value.some((approval) => approvalIsActive(approval)))

const resetForm = () => {
  form.capabilityKey = ''
  form.scopeRelationModes = []
  form.targetKinds = []
  form.deliveryKinds = []
  form.targetObjectIds = ''
  form.deliveryObjectIds = ''
}

/** 选择能力后默认勾选它声明的全部目标与交付类型，管理员再按需收窄。 */
const selectCapability = (value) => {
  form.capabilityKey = String(value || '')
  const capability = selectedCapability.value
  form.targetKinds = [...(capability?.target_kinds || [])]
  form.deliveryKinds = [...(capability?.delivery_kinds || [])]
}

const toggleValue = (field, value, checked) => {
  const current = new Set(form[field])
  if (checked) current.add(value)
  else current.delete(value)
  form[field] = [...current]
}

/** 读取批准目录；管理员再读取可批准的能力目录，失败时只影响新增表单。 */
const load = async () => {
  const instanceId = String(props.instanceId || '')
  if (!instanceId) return
  const token = ++requestToken
  loading.value = true
  loadError.value = ''
  catalogError.value = ''
  try {
    const listed = await botApi.listUnattendedApprovals(instanceId)
    if (token !== requestToken) return
    approvals.value = Array.isArray(listed?.approvals) ? listed.approvals : []
    canManage.value = listed?.can_manage === true
    if (!canManage.value) {
      capabilities.value = []
      return
    }
    try {
      const catalog = await botApi.getCapabilityCatalog(instanceId)
      if (token !== requestToken) return
      capabilities.value = approvableCapabilities(catalog)
      if (!form.capabilityKey && capabilities.value.length) selectCapability(capabilityKey(capabilities.value[0]))
    } catch (failure) {
      if (token !== requestToken) return
      capabilities.value = []
      catalogError.value = failureText(failure, '无法读取可批准的能力目录')
    }
  } catch (failure) {
    if (token !== requestToken) return
    loadError.value = failureText(failure, '无法读取无人值守写入批准')
  } finally {
    if (token === requestToken) loading.value = false
  }
}

const create = async () => {
  const capability = selectedCapability.value
  if (busy.value || !canManage.value || !capability) return
  if (!form.targetKinds.length || !form.deliveryKinds.length) {
    notice.value = { kind: 'error', text: '至少选择一种目标类型和一种交付类型。' }
    return
  }
  const payload = {
    capability_id: capability.capability_id,
    capability_version: capability.version,
    constraints: buildApprovalConstraints(form, capability)
  }
  const fingerprint = JSON.stringify(payload)
  if (!pendingCreate || pendingCreate.fingerprint !== fingerprint) {
    pendingCreate = { fingerprint, requestId: requestId('bot-unattended-approval') }
  }
  busy.value = true
  creating.value = true
  notice.value = null
  try {
    await botApi.createUnattendedApproval(String(props.instanceId), {
      request_id: pendingCreate.requestId,
      ...payload
    })
    pendingCreate = null
    emit('changed')
    await load()
    notice.value = {
      kind: 'success',
      text: `已批准 ${capabilityKey(capability)} 的无人值守写入；关联自动化可以自动执行该命令。`
    }
  } catch (failure) {
    notice.value = { kind: 'error', text: failureText(failure, '创建批准失败') }
  } finally {
    creating.value = false
    busy.value = false
  }
}

const revoke = async (approval) => {
  if (busy.value || !canManage.value) return
  busy.value = true
  revokingId.value = String(approval.approval_id)
  notice.value = null
  try {
    await botApi.revokeUnattendedApproval(String(props.instanceId), String(approval.approval_id), {
      reason: revokeReason.value.trim()
    })
    revokeReason.value = ''
    emit('changed')
    await load()
    notice.value = { kind: 'success', text: '已撤销该批准；关联自动化不再自动执行该命令。' }
  } catch (failure) {
    notice.value = { kind: 'error', text: failureText(failure, '撤销批准失败') }
  } finally {
    revokingId.value = ''
    busy.value = false
  }
}

watch(
  () => props.instanceId,
  () => {
    requestToken += 1
    loading.value = false
    busy.value = false
    approvals.value = []
    canManage.value = false
    capabilities.value = []
    notice.value = null
    revokeReason.value = ''
    resetForm()
    pendingCreate = null
    void load()
  }
)

onMounted(() => {
  void load()
})
</script>

<style scoped lang="less">
.unattended-approvals {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--gray-200);
}

.section-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
}

.section-head p {
  margin: 4px 0 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.state {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.state--error,
.inline-error {
  color: var(--color-error-700);
  font-size: 12px;
}

.muted {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.approval-list,
.constraint-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.approval-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.approval {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  font-size: 12px;
}

.approval-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.approval-status {
  flex: 0 0 auto;
  font-size: 11px;
}

.approval-status--success {
  color: var(--color-success-700);
}

.approval-status--warning {
  color: var(--color-warning-700);
}

.approval-status--neutral {
  color: var(--color-text-tertiary);
}

.constraint-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--color-text-tertiary);
  overflow-wrap: anywhere;
}

.create-form {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.create-form h4 {
  margin: 0;
  font-size: 12px;
  font-weight: 500;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0;
  padding: 0;
  border: 0;
  font-size: 12px;
}

.field legend,
.field > span {
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.field legend {
  padding: 0;
}

.field input[type='text'],
.field select {
  width: 100%;
  min-height: 30px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin-right: 10px;
}

.btn,
.primary-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  align-self: flex-start;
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
.field input:disabled,
.field select:disabled {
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

.notice {
  margin: 0;
  font-size: 12px;
}

.notice--success {
  color: var(--color-success-700);
}

.notice--error {
  color: var(--color-error-700);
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
