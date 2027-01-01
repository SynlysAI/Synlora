<template>
  <a-modal
    v-if="open"
    :open="true"
    title="实例治理"
    :footer="null"
    :width="720"
    @cancel="close"
  >
    <div class="bot-governance">
      <form class="lookup" @submit.prevent="load">
        <label class="lookup-field">
          <span>实例 ID</span>
          <input
            v-model="instanceIdInput"
            type="text"
            placeholder="输入实例 ID 查看治理事实"
            :disabled="loading || busy"
          />
        </label>
        <button
          type="submit"
          class="primary-btn"
          :disabled="loading || busy || !instanceIdInput.trim()"
        >
          读取
        </button>
      </form>
      <p class="muted small">
        只读取治理所需字段（范围、审批与代归档），不展示实例内容与记忆。
      </p>

      <div v-if="loading" class="state" role="status">
        <Loader2 :size="16" class="spinning" aria-hidden="true" />
        正在读取治理事实…
      </div>
      <p v-else-if="loadError" class="state state--error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" class="text-btn" @click="load">重试</button>
      </p>

      <template v-else-if="governance">
        <dl class="kv">
          <dt>Bot</dt>
          <dd>{{ governance.bot_slug }}</dd>
          <dt>启用者</dt>
          <dd>{{ governance.owner_uid }}</dd>
          <dt>可见性</dt>
          <dd>{{ governance.visibility }}</dd>
          <dt>状态</dt>
          <dd>{{ governance.status }}</dd>
          <dt>生效范围</dt>
          <dd>{{ scopeLabel }}</dd>
          <dt>最近申请</dt>
          <dd>{{ approvalLabel }}</dd>
          <template v-if="governance.archived_at">
            <dt>已移除</dt>
            <dd>{{ formatTime(governance.archived_at) }}</dd>
          </template>
        </dl>

        <p v-if="governance.admin_archive" class="archive-note">
          由 {{ governance.admin_archive.actor_uid }} 代为归档：{{ governance.admin_archive.reason }}
        </p>

        <div v-if="!isArchived" class="governance-actions">
          <button type="button" class="btn" :disabled="busy || !canRefresh" @click="refreshScope">
            {{ refreshing ? '刷新中…' : '刷新范围' }}
          </button>
          <button
            v-if="canArchive"
            type="button"
            class="primary-btn"
            :disabled="busy || archiving"
            @click="submitArchive"
          >
            {{ archiving ? '归档中…' : '代为归档' }}
          </button>
        </div>

        <div v-if="!isArchived && canArchive" class="archive-form">
          <textarea
            v-model="archiveReason"
            rows="2"
            maxlength="500"
            placeholder="说明为什么需要代为归档这个 Bot"
            aria-label="代归档原因"
          ></textarea>
          <small class="muted">
            归档后只有启用者本人可以重新启用；主 PI 与管理员不能代为重新启用。原因会写入审计记录。
          </small>
        </div>
        <p v-if="!isArchived && governance.visibility === 'workspace'" class="muted small">
          工作区实例请在 Plane「工作区设置 › Bot」中下架。
        </p>

        <BotUnattendedApprovalPanel
          v-if="loadedInstanceId"
          :instance-id="loadedInstanceId"
          @changed="emit('changed')"
        />

        <p v-if="notice" class="notice" :class="`notice--${notice.kind}`" role="status">
          {{ notice.text }}
        </p>
      </template>
    </div>
  </a-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Loader2 } from '@lucide/vue'
import BotUnattendedApprovalPanel from '@/components/bots/BotUnattendedApprovalPanel.vue'
import { botApi, requestId } from '@/apis/bot_api'
import { formatDateTime } from '@/utils/time'

const props = defineProps({
  open: { type: Boolean, default: false },
  instanceId: { type: String, default: '' }
})
const emit = defineEmits(['close', 'changed'])

const instanceIdInput = ref('')
const governance = ref(null)
const loading = ref(false)
const loadError = ref('')
const busy = ref(false)
const refreshing = ref(false)
const archiving = ref(false)
const factsStale = ref(false)
const archiveReason = ref('')
const notice = ref(null)

// 每次读取/动作与目标切换都推进代次：旧响应只在代次仍匹配时写回界面。
let requestToken = 0

const failureText = (failure, fallback) => {
  const detail = failure?.response?.data?.detail
  return detail?.message || failure?.message || fallback
}

const formatTime = (value) => formatDateTime(value)

const isArchived = computed(() => Boolean(governance.value?.archived_at))
const loadedInstanceId = computed(() => String(governance.value?.instance_id || ''))

const scopeLabel = computed(() => {
  const scope = governance.value?.scope
  if (!scope) return '尚未读取'
  if (scope.pending) {
    return governance.value?.approval?.status === 'PENDING'
      ? '待管理员审批'
      : '范围未生效（需重新提交申请）'
  }
  if (scope.all_workspace) return `覆盖整个工作区（${scope.member_count} 人）`
  if (scope.org_unit_ids?.length) {
    return `${scope.org_unit_ids.length} 个科研小组（${scope.member_count} 人）`
  }
  return '未设置'
})

const approvalLabel = computed(() => {
  const approval = governance.value?.approval
  if (!approval) return '没有申请记录'
  return `${approval.status}（${approval.reason || '未填写理由'}）`
})

const canRefresh = computed(() => {
  const scope = governance.value?.scope
  if (!scope || isArchived.value || factsStale.value) return false
  return Boolean(scope.all_workspace || scope.org_unit_ids?.length)
})

const canArchive = computed(() => {
  if (!governance.value || isArchived.value || factsStale.value) return false
  return governance.value.visibility !== 'workspace'
})

/** 读取显式实例的治理事实；没有实例 ID 时不发请求。 */
const load = async () => {
  if (loading.value || busy.value) return
  const instanceId = instanceIdInput.value.trim()
  if (!instanceId) return
  const token = ++requestToken
  loading.value = true
  loadError.value = ''
  governance.value = null
  factsStale.value = false
  notice.value = null
  archiveReason.value = ''
  try {
    const facts = await botApi.getGovernance(instanceId)
    if (token !== requestToken) return
    governance.value = facts
  } catch (failure) {
    if (token !== requestToken) return
    loadError.value = failureText(failure, '无法读取治理事实')
  } finally {
    if (token === requestToken) loading.value = false
  }
}

/** 按当前组织成员刷新范围快照；以服务端返回的治理事实为准。 */
const refreshScope = async () => {
  const instanceId = loadedInstanceId.value
  if (busy.value || !canRefresh.value || !instanceId) return
  const token = ++requestToken
  busy.value = true
  refreshing.value = true
  notice.value = null
  try {
    const refreshed = await botApi.refreshScope(instanceId)
    if (token !== requestToken) return
    if (refreshed) governance.value = refreshed
    notice.value = { kind: 'success', text: '已按当前组织成员刷新范围快照。' }
    emit('changed')
  } catch (failure) {
    if (token !== requestToken) return
    if (failure?.response?.data?.detail?.code === 'bot_instance_archived') {
      factsStale.value = true
      archiveReason.value = ''
    }
    notice.value = { kind: 'error', text: failureText(failure, '刷新范围失败，请重试') }
  } finally {
    if (token === requestToken) {
      refreshing.value = false
      busy.value = false
    }
  }
}

/**
 * 代 owner 归档：必填原因、二次确认，成功后重读治理事实回显归档人。
 * 归档后只有启用者本人可以重新启用，主 PI 与管理员不能代为重新启用。
 */
const submitArchive = async () => {
  const instanceId = loadedInstanceId.value
  if (busy.value || archiving.value || !canArchive.value || !instanceId) return
  const reason = archiveReason.value.trim()
  if (!reason) {
    notice.value = { kind: 'error', text: '代归档必须填写原因。' }
    return
  }
  if (globalThis.confirm?.(`确认代为归档「${governance.value.bot_slug}」？归档后只有启用者本人可以重新启用。`) !== true) {
    return
  }
  const token = ++requestToken
  busy.value = true
  archiving.value = true
  notice.value = null
  try {
    const archived = await botApi.adminArchiveInstance(instanceId, {
      request_id: requestId('bot-admin-archive'),
      reason,
      owner_uid: String(governance.value.owner_uid || ''),
      revision: governance.value.revision
    })
    // 归档已经落到服务端：即使弹窗已关闭或切换目标，也要通报列表刷新。
    emit('changed')
    if (token !== requestToken) return
    // 归档接口直接返回治理事实；缺失时再读一次，仍读不到就标记过期并禁用动作，不假装已同步。
    let refreshed =
      archived && typeof archived === 'object' && 'scope' in archived ? archived : null
    if (!refreshed) refreshed = await botApi.getGovernance(instanceId).catch(() => null)
    if (token !== requestToken) return
    archiveReason.value = ''
    if (refreshed) {
      governance.value = refreshed
      factsStale.value = false
      notice.value = { kind: 'success', text: '已代为归档该 Bot；只有启用者本人可以重新启用。' }
    } else {
      factsStale.value = true
      notice.value = { kind: 'error', text: '已代为归档该 Bot，但治理事实未能刷新，请重新读取。' }
    }
  } catch (failure) {
    const code = failure?.response?.data?.detail?.code
    if (code === 'bot_instance_archived') emit('changed')
    if (token !== requestToken) return
    if (code === 'bot_instance_archived' || code === 'bot_revision_conflict') {
      const refreshed = await botApi.getGovernance(instanceId).catch(() => null)
      if (token !== requestToken) return
      if (refreshed) {
        governance.value = refreshed
        factsStale.value = false
        if (code === 'bot_instance_archived') archiveReason.value = ''
      } else {
        factsStale.value = true
      }
      notice.value = {
        kind: 'error',
        text:
          code === 'bot_instance_archived'
            ? '该 Bot 已被归档，已重新读取治理事实。'
            : failureText(failure, '实例状态已变化，请重新读取后再试')
      }
      return
    }
    notice.value = { kind: 'error', text: failureText(failure, '代归档失败，请刷新后重试') }
  } finally {
    if (token === requestToken) {
      archiving.value = false
      busy.value = false
    }
  }
}

const close = () => emit('close')

watch(
  () => [props.open, props.instanceId],
  ([isOpen, instanceId]) => {
    // 关闭、重开或切换目标时让在途请求失效，避免旧响应覆盖新目标的治理事实。
    requestToken += 1
    loading.value = false
    busy.value = false
    refreshing.value = false
    archiving.value = false
    if (!isOpen) return
    instanceIdInput.value = String(instanceId || '')
    governance.value = null
    loadError.value = ''
    notice.value = null
    archiveReason.value = ''
    factsStale.value = false
    if (instanceIdInput.value.trim()) void load()
  },
  { immediate: true }
)

// 输入框改成另一个实例后，旧的治理事实不再对应当前输入：清空以避免按旧事实操作错实例。
watch(instanceIdInput, (value) => {
  if (governance.value && String(value).trim() !== loadedInstanceId.value) {
    governance.value = null
    notice.value = null
    archiveReason.value = ''
    factsStale.value = false
  }
})
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.bot-governance {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.lookup {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}

.lookup-field {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.lookup-field input {
  width: 100%;
}

.state {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.state--error {
  color: var(--danger);
}

.kv {
  display: grid;
  grid-template-columns: 96px 1fr;
  row-gap: 6px;
  margin: 0;
  font-size: 12px;
}

.kv dt {
  color: var(--text-tertiary);
}

.kv dd {
  margin: 0;
  word-break: break-all;
}

.archive-note {
  margin: 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--bg-muted);
  font-size: 12px;
}

.governance-actions {
  display: flex;
  gap: 8px;
}

.archive-form {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.archive-form textarea {
  width: 100%;
}

.notice {
  margin: 0;
  font-size: 12px;
}

.notice--success {
  color: var(--success);
}

.notice--error {
  color: var(--danger);
}
</style>
