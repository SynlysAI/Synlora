<template>
  <div class="unattended-status">
    <h4>无人值守写入批准</h4>
    <p v-if="loading" class="muted" role="status">正在读取批准状态…</p>
    <p v-else-if="loadError" class="muted" role="alert">{{ loadError }}</p>
    <template v-else>
      <p v-if="!approvals.length" class="muted">
        尚未获得无人值守写入批准：自动化的写入命令只会生成提案，等待你确认后执行。
      </p>
      <ul v-else class="status-list">
        <li v-for="approval in approvals" :key="approval.approval_id">
          <strong>{{ approval.capability_id }}@{{ approval.capability_version }}</strong>
          <span class="status" :class="`status--${approvalStatusTone(approval)}`">
            {{ approvalStatusLabel(approval) }}
          </span>
          <small v-if="approval.revoke_reason">撤销原因：{{ approval.revoke_reason }}</small>
          <small v-else-if="approval.effective_status === 'INVALID'">
            能力版本、策略或约束已经变化，需要重新批准
          </small>
        </li>
      </ul>
      <p class="muted">批准由平台管理员在「实例治理」中处理；这里只显示状态，不能修改。</p>
    </template>
  </div>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'
import { botApi } from '@/apis/bot_api'
import { approvalStatusLabel, approvalStatusTone } from '@/utils/botUnattendedApproval'

const props = defineProps({
  instanceId: { type: String, default: '' }
})

const approvals = ref([])
const loading = ref(false)
const loadError = ref('')

let requestToken = 0

/** 只读当前实例的批准状态；读取失败时显示后端原因，不提供任何批准入口。 */
const load = async () => {
  const instanceId = String(props.instanceId || '')
  if (!instanceId) return
  const token = ++requestToken
  loading.value = true
  loadError.value = ''
  try {
    const listed = await botApi.listUnattendedApprovals(instanceId)
    if (token !== requestToken) return
    approvals.value = Array.isArray(listed?.approvals) ? listed.approvals : []
  } catch (failure) {
    if (token !== requestToken) return
    approvals.value = []
    loadError.value =
      failure?.response?.data?.detail?.message || failure?.message || '无法读取无人值守写入批准状态'
  } finally {
    if (token === requestToken) loading.value = false
  }
}

watch(
  () => props.instanceId,
  () => {
    requestToken += 1
    loading.value = false
    approvals.value = []
    loadError.value = ''
    void load()
  }
)

onMounted(() => {
  void load()
})
</script>

<style scoped lang="less">
.unattended-status {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 10px;
  border-top: 1px solid var(--gray-200);
}

.unattended-status h4 {
  margin: 0;
  font-size: 12px;
  font-weight: 500;
}

.muted {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.status-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0;
  padding: 0;
  list-style: none;
  font-size: 12px;
}

.status-list li {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
}

.status-list small {
  color: var(--color-text-tertiary);
}

.status--success {
  color: var(--color-success-700);
}

.status--warning {
  color: var(--color-warning-700);
}

.status--neutral {
  color: var(--color-text-tertiary);
}
</style>
