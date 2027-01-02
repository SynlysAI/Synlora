<template>
  <div class="items-panel">
    <p v-if="error" class="inline-error" role="alert">{{ error }}</p>
    <div v-if="syncWarning && items.length" class="sync-warning" role="status">
      <span>{{ syncWarning }}</span>
      <button type="button" class="text-btn" @click="refreshSilently">重试</button>
    </div>

    <div v-if="loading && !items.length" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取事项…
    </div>
    <div v-else-if="!items.length" class="empty empty--compact">
      <h2>还没有事项</h2>
      <p>交给它一件事，运行记录会出现在这里。</p>
    </div>
    <div v-else class="groups">
      <section v-for="group in visibleGroups" :key="group.status" class="group">
        <button
          v-if="group.status === 'CLOSED'"
          type="button"
          class="group-toggle"
          :aria-expanded="closedOpen"
          @click="closedOpen = !closedOpen"
        >
          <ChevronDown v-if="closedOpen" :size="14" />
          <ChevronRight v-else :size="14" />
          {{ group.label }}
          <span>{{ group.items.length }}</span>
        </button>
        <h2 v-else class="group-title">
          {{ groupLabel(group) }}
          <span>{{ group.items.length }}</span>
        </h2>

        <template v-if="group.status !== 'CLOSED' || closedOpen">
          <article
            v-for="item in group.items"
            :key="item.item_id"
            class="item"
            :data-bot-item-id="item.item_id"
            tabindex="-1"
          >
            <div class="item-head">
              <div class="item-copy">
                <div class="item-title-row">
                  <h3>{{ item.title }}</h3>
                  <span class="item-status" :class="`item-status--${itemStatusTone(item)}`">
                    {{ botItemStatusDisplay(item) }}
                  </span>
                </div>
                <p v-if="botReadableItemSummary(item)">{{ botReadableItemSummary(item) }}</p>
                <div v-if="botItemUnverifiedPaths(item).length" class="unverified-paths" role="note">
                  <strong>以下路径尚未由文件服务确认，不能作为已交付产物打开：</strong>
                  <code v-for="path in botItemUnverifiedPaths(item)" :key="path">{{ path }}</code>
                </div>
                <BotArtifactList :artifacts="itemArtifacts(item)" />
                <p class="item-meta">
                  {{ itemMetaLabel(item) }}
                  <template v-if="item.evidence_refs?.length">
                    · 附 {{ item.evidence_refs.length }} 项依据
                  </template>
                </p>
                <p v-if="item.done_means" class="item-meta">完成标准：{{ item.done_means }}</p>
                <p v-if="item.start_failed" class="item-error" role="alert">
                  运行未能启动：{{ item.error_code || '未知错误' }}。已有输入和材料未改动。
                </p>
                <p v-if="item.status === 'CLOSED' && item.close_note" class="item-meta">
                  关闭说明：{{ item.close_note }}
                </p>
              </div>
            </div>

            <BotDecisionCard
              v-if="item.status === 'NEEDS_YOU'"
              :item="item"
              :busy="answeringId === item.item_id"
              @answer="answer(item, $event)"
            />

            <BotProposalCard
              v-for="proposal in proposalsFor(item.item_id)"
              :key="proposal.proposal_id"
              :proposal="proposal"
              :busy="proposalBusyId === proposal.proposal_id"
              :can-act="proposal.can_accept !== false"
              @accept="acceptProposal(proposal, $event)"
              @reject="rejectProposal(proposal)"
            />

            <div class="item-actions">
              <button
                v-if="
                  item.run?.run_id ||
                  item.status === 'PLANNED' ||
                  item.evidence_refs?.length
                "
                type="button"
                class="text-btn"
                :aria-expanded="expandedItemId === item.item_id"
                @click="toggleRun(item)"
              >
                {{
                  expandedItemId === item.item_id
                    ? '收起过程'
                    : item.run?.run_id
                      ? '运行过程'
                      : item.status === 'PLANNED'
                        ? '排队详情'
                        : '查看依据'
                }}
              </button>
              <template v-if="canManage && item.status === 'SUGGESTED'">
                <button
                  type="button"
                  class="btn"
                  :disabled="Boolean(actingId)"
                  @click="openCloseDraft(item, 'dismissed')"
                >
                  忽略
                </button>
              </template>
              <button
                v-if="canManage && ['IN_PROGRESS', 'PLANNED'].includes(item.status)"
                type="button"
                class="btn"
                :disabled="Boolean(actingId)"
                @click="openCloseDraft(item, 'cancelled')"
              >
                取消
              </button>
              <button
                v-if="
                  canManage &&
                  canRerunBotItem(item)
                "
                type="button"
                class="text-btn"
                :disabled="Boolean(rerunningId)"
                @click="rerun(item)"
              >
                <Loader2 v-if="rerunningId === item.item_id" :size="13" class="spinning" />
                <RotateCcw v-else :size="13" />
                重新发起
              </button>
            </div>

            <div v-if="closeDraft?.itemId === item.item_id" class="close-draft">
              <label class="close-draft-label" for="bot-close-note">关闭说明（可选）</label>
              <textarea
                id="bot-close-note"
                v-model="closeDraft.note"
                rows="2"
                maxlength="2000"
                placeholder="补充关闭说明"
              />
              <div class="close-draft-actions">
                <button type="button" class="btn" @click="closeDraft = null">返回</button>
                <button
                  type="button"
                  class="primary-btn"
                  :disabled="Boolean(actingId)"
                  @click="confirmClose(item)"
                >
                  确认关闭
                </button>
              </div>
            </div>

            <div v-if="expandedItemId === item.item_id" class="run-detail">
              <p v-if="runDetail[item.item_id]?.loading" role="status">
                <Loader2 :size="13" class="spinning" />
                正在读取运行过程…
              </p>
              <p v-else-if="runDetail[item.item_id]?.error" class="inline-error" role="alert">
                {{ runDetail[item.item_id].error }}
              </p>
              <template v-else>
                <BotTimeline
                  :item="runDetail[item.item_id]?.item || item"
                  :events="runDetail[item.item_id]?.events || []"
                />
                <p
                  v-if="runDetail[item.item_id]?.executionLoading"
                  class="technical-state"
                  role="status"
                >
                  <Loader2 :size="12" class="spinning" />
                  正在读取队列与 Worker 信息…
                </p>
                <p
                  v-else-if="runDetail[item.item_id]?.executionError"
                  class="inline-error"
                  role="alert"
                >
                  {{ runDetail[item.item_id].executionError }}
                </p>
                <template v-else-if="runDetail[item.item_id]?.execution">
                  <BotExecutionDetails
                    v-if="item.status === 'PLANNED'"
                    :detail="runDetail[item.item_id].execution"
                  />
                  <details v-else class="technical-fold">
                    <summary>Worker 与技术详情</summary>
                    <BotExecutionDetails :detail="runDetail[item.item_id].execution" />
                  </details>
                </template>
                <p
                  v-if="mayReadNotifications && runDetail[item.item_id]?.notificationError"
                  class="technical-state"
                  role="status"
                >
                  {{ runDetail[item.item_id].notificationError }}
                </p>
                <details
                  v-if="mayReadNotifications && runDetail[item.item_id]?.notification"
                  class="technical-fold"
                >
                  <summary>通知与跳过原因</summary>
                  <BotNotificationResolution
                    :resolution="runDetail[item.item_id].notification.current?.recipients"
                    title="当前收件人"
                  />
                  <BotNotificationResolution
                    v-if="runDetail[item.item_id].notification.current?.escalation?.enabled"
                    :resolution="runDetail[item.item_id].notification.current.escalation"
                    title="超时升级"
                  />
                </details>
              </template>
            </div>
          </article>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { ChevronDown, ChevronRight, Loader2, RotateCcw } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'
import BotArtifactList from '@/components/bots/BotArtifactList.vue'
import BotDecisionCard from '@/components/bots/BotDecisionCard.vue'
import BotExecutionDetails from '@/components/bots/BotExecutionDetails.vue'
import BotNotificationResolution from '@/components/bots/BotNotificationResolution.vue'
import BotProposalCard from '@/components/bots/BotProposalCard.vue'
import BotTimeline from '@/components/bots/BotTimeline.vue'
import { botItemUnverifiedPaths, botReadableItemSummary } from '@/utils/botChat'
import { botResultArtifacts } from '@/utils/botResultAdapter'
import { useVisiblePolling } from '@/composables/useVisiblePolling'
import { botItemStatusDisplay, canRerunBotItem, groupBotItems } from '@/utils/botItemState'
import { itemMetaLabel, itemStatusTone } from '@/utils/botPresentation'

const props = defineProps({
  instance: { type: Object, required: true },
  canManage: { type: Boolean, default: false },
  canReadNotification: { type: Boolean, default: false },
  focusItemId: { type: String, default: '' }
})
const emit = defineEmits(['changed'])

const items = ref([])
const proposals = ref([])
const loading = ref(false)
const error = ref('')
const syncWarning = ref('')
const closedOpen = ref(false)
const expandedItemId = ref('')
const answeringId = ref('')
const proposalBusyId = ref('')
const rerunningId = ref('')
const actingId = ref('')
const closeDraft = ref(null)
const runDetail = reactive({})
let requestVersion = 0
let proposalsVersion = 0
let missingFocusId = ''

const visibleGroups = computed(() => groupBotItems(items.value))
const mayReadNotifications = computed(() => props.canManage || props.canReadNotification)
const itemArtifacts = (item) => botResultArtifacts(item)
const proposalsFor = (itemId) =>
  proposals.value.filter((proposal) => String(proposal.item_id || '') === String(itemId))

const loadProposals = async (instanceId) => {
  if (typeof botApi.listProposals !== 'function') return
  const version = ++proposalsVersion
  try {
    const response = await botApi.listProposals(instanceId)
    if (version !== proposalsVersion || props.instance.instance_id !== instanceId) return
    proposals.value = Array.isArray(response?.proposals) ? response.proposals : []
  } catch {
    // 提案读取失败不覆盖现有事项和已展示状态，下一次轮询继续恢复。
  }
}

const replaceProposal = (updated) => {
  if (!updated?.proposal_id) return
  proposals.value = proposals.value.map((proposal) =>
    proposal.proposal_id === updated.proposal_id ? updated : proposal
  )
}

const groupLabel = (group) => {
  if (group.status !== 'NEEDS_YOU') return group.label
  const blocked = group.items.some((item) => item.decision?.can_answer === false)
  const actionable = group.items.some((item) => item.decision?.can_answer !== false)
  if (blocked && !actionable) return '等待发起人处理'
  return blocked ? '待处理' : group.label
}

const refreshExpanded = async () => {
  const itemId = expandedItemId.value
  if (!itemId) return
  const current = items.value.find((item) => item.item_id === itemId)
  if (!current) return
  try {
    const fresh = await botApi.getItem(itemId)
    const events = (await botApi.itemEvents(fresh.item_id)).events || []
    if (expandedItemId.value === itemId) {
      runDetail[itemId] = {
        ...runDetail[itemId],
        item: fresh,
        events,
        loading: false,
        error: ''
      }
      await loadItemTechnical(itemId)
    }
  } catch {
    // 静默轮询失败时保留现有时间线和展开状态。
  }
}

const loadItemTechnical = async (itemId) => {
  const requestedInstanceId = props.instance.instance_id
  const current = runDetail[itemId]
  if (!current) return
  current.executionLoading = true
  current.executionError = ''
  current.notificationError = ''
  const failureMessage = (failure, fallback) =>
    failure?.response?.data?.detail?.message || failure?.message || fallback
  const executionTask = botApi
    .getItemExecutionDetail(itemId)
    .then((data) => ({ data }))
    .catch((failure) => ({
      error: failureMessage(failure, '队列与 Worker 信息暂时无法读取')
    }))
  const notificationTask = mayReadNotifications.value
    ? botApi
        .getItemNotificationSettings(itemId)
        .then((data) => ({ data }))
        .catch((failure) => ({
          error: failureMessage(failure, '通知与跳过原因暂时无法读取')
        }))
    : Promise.resolve(null)
  const [executionResult, notificationResult] = await Promise.all([
    executionTask,
    notificationTask
  ])
  if (
    requestedInstanceId !== props.instance.instance_id ||
    expandedItemId.value !== itemId ||
    !runDetail[itemId]
  ) {
    return
  }
  runDetail[itemId].executionLoading = false
  if (executionResult?.data) {
    runDetail[itemId].execution = executionResult.data
    runDetail[itemId].executionError = ''
  } else {
    runDetail[itemId].executionError =
      executionResult?.error || '队列与 Worker 信息暂时无法读取'
  }
  if (notificationResult?.data) {
    runDetail[itemId].notification = notificationResult.data
    runDetail[itemId].notificationError = ''
  } else if (notificationResult?.error) {
    runDetail[itemId].notificationError = notificationResult.error
  }
}

const focusItemElement = async (itemId) => {
  await nextTick()
  if (typeof document === 'undefined' || !itemId) return
  const target = Array.from(document.querySelectorAll('[data-bot-item-id]')).find(
    (element) => element.getAttribute('data-bot-item-id') === String(itemId)
  )
  if (!target) return
  target.scrollIntoView?.({ block: 'nearest' })
  target.focus?.({ preventScroll: true })
}

const ensureFocusedItem = async (itemId, instanceId) => {
  if (!itemId || !instanceId) return
  try {
    const fresh = await botApi.getItem(itemId)
    if (props.instance.instance_id !== instanceId) return
    if (String(fresh?.instance_id || '') !== String(instanceId)) return
    if (!items.value.some((entry) => entry.item_id === fresh.item_id)) {
      items.value = [fresh, ...items.value]
    }
    if (fresh.status === 'CLOSED') closedOpen.value = true
    if (fresh.run?.run_id && expandedItemId.value !== fresh.item_id) void toggleRun(fresh)
    void focusItemElement(fresh.item_id)
  } catch {
    // 深链事项可能已删除或超出可见范围，保留当前列表。
  }
}

const loadItems = async ({ quiet = false } = {}) => {
  const requestedInstanceId = props.instance.instance_id
  const version = ++requestVersion
  if (!quiet) {
    loading.value = true
    error.value = ''
  }
  try {
    const response = await botApi.listItems(requestedInstanceId)
    if (version !== requestVersion) return
    items.value = Array.isArray(response?.items) ? response.items : []
    void loadProposals(requestedInstanceId)
    error.value = ''
    syncWarning.value = ''
    const focused = items.value.find((item) => item.item_id === props.focusItemId)
    if (focused) {
      const wasMissing = missingFocusId === props.focusItemId
      missingFocusId = ''
      if (focused.status === 'CLOSED') closedOpen.value = true
      if (focused.run?.run_id && expandedItemId.value !== focused.item_id) void toggleRun(focused)
      if (!quiet || wasMissing) void focusItemElement(focused.item_id)
    } else if (!quiet && props.focusItemId && missingFocusId !== props.focusItemId) {
      missingFocusId = props.focusItemId
      void ensureFocusedItem(props.focusItemId, requestedInstanceId)
    }
    if (quiet && expandedItemId.value) await refreshExpanded()
  } catch (failure) {
    if (version !== requestVersion) return
    const detail = failure?.response?.data?.detail?.message || failure?.response?.data?.message
    if (quiet && items.value.length) {
      syncWarning.value = '事项更新暂时中断，稍后会自动重试。'
    } else {
      error.value = detail || failure?.message || '无法读取事项'
    }
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

const refreshSilently = () => loadItems({ quiet: true })
useVisiblePolling(refreshSilently, {
  intervalMs: 15000,
  enabled: () => Boolean(props.instance?.instance_id)
})

const replaceItem = (updated) => {
  items.value = items.value.map((item) => (item.item_id === updated.item_id ? updated : item))
  if (updated.item_id === props.focusItemId && updated.status === 'CLOSED') closedOpen.value = true
  if (runDetail[updated.item_id]) runDetail[updated.item_id].item = updated
}

const answer = async (item, payload) => {
  if (answeringId.value) return
  answeringId.value = item.item_id
  error.value = ''
  try {
    replaceItem(await botApi.answer(item.item_id, payload))
    emit('changed')
  } catch (failure) {
    error.value = failure?.response?.data?.detail?.message || failure?.message || '回答未提交'
  } finally {
    answeringId.value = ''
  }
}

const acceptProposal = async (proposal, payload = {}) => {
  if (proposalBusyId.value) return
  proposalBusyId.value = proposal.proposal_id
  error.value = ''
  try {
    const response = await botApi.acceptProposal(proposal.proposal_id, payload)
    if (response?.proposal) replaceProposal(response.proposal)
    emit('changed')
    await loadProposals(props.instance.instance_id)
  } catch (failure) {
    error.value =
      failure?.response?.data?.detail?.message ||
      failure?.response?.data?.message ||
      failure?.message ||
      '提案确认失败'
  } finally {
    proposalBusyId.value = ''
  }
}

const rejectProposal = async (proposal) => {
  if (proposalBusyId.value) return
  proposalBusyId.value = proposal.proposal_id
  error.value = ''
  try {
    replaceProposal(await botApi.rejectProposal(proposal.proposal_id))
    emit('changed')
    await loadProposals(props.instance.instance_id)
  } catch (failure) {
    error.value =
      failure?.response?.data?.detail?.message ||
      failure?.response?.data?.message ||
      failure?.message ||
      '提案拒绝失败'
  } finally {
    proposalBusyId.value = ''
  }
}

const openCloseDraft = (item, reason) => {
  closeDraft.value = { itemId: item.item_id, reason, note: '' }
}

const confirmClose = (item) => {
  const draft = closeDraft.value
  if (!draft) return
  closeDraft.value = null
  void closeItem(item, draft.reason, draft.note.trim())
}

const closeItem = async (item, reason, note = '') => {
  if (actingId.value) return
  actingId.value = item.item_id
  error.value = ''
  try {
    replaceItem(await botApi.closeItem(item.item_id, reason, note))
    emit('changed')
  } catch (failure) {
    error.value = failure?.response?.data?.detail?.message || failure?.message || '关闭事项失败'
  } finally {
    actingId.value = ''
  }
}

const rerun = async (item) => {
  if (rerunningId.value) return
  rerunningId.value = item.item_id
  error.value = ''
  try {
    const next = await botApi.rerun(item.item_id, item.intent || item.title)
    items.value = [next, ...items.value.filter((entry) => entry.item_id !== next.item_id)]
    emit('changed')
  } catch (failure) {
    error.value = failure?.response?.data?.detail?.message || failure?.message || '重新发起失败'
  } finally {
    rerunningId.value = ''
  }
}

const toggleRun = async (item) => {
  if (expandedItemId.value === item.item_id) {
    expandedItemId.value = ''
    return
  }
  expandedItemId.value = item.item_id
  runDetail[item.item_id] = {
    item,
    events: [],
    loading: true,
    error: '',
    execution: null,
    executionLoading: true,
    executionError: '',
    notification: null,
    notificationError: ''
  }
  try {
    const fresh = await botApi.getItem(item.item_id)
    const events = (await botApi.itemEvents(fresh.item_id)).events || []
    runDetail[item.item_id] = { item: fresh, events, loading: false, error: '' }
    void loadItemTechnical(item.item_id)
  } catch (failure) {
    runDetail[item.item_id] = {
      item,
      events: [],
      loading: false,
      error: failure?.message || '无法读取运行过程',
      execution: null,
      executionLoading: false,
      executionError: '',
      notification: null,
      notificationError: ''
    }
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    items.value = []
    proposals.value = []
    proposalsVersion += 1
    expandedItemId.value = ''
    closedOpen.value = false
    error.value = ''
    syncWarning.value = ''
    missingFocusId = ''
    Object.keys(runDetail).forEach((key) => delete runDetail[key])
    void loadItems()
  }
)

watch(
  () => props.focusItemId,
  (itemId) => {
    missingFocusId = ''
    if (!itemId) return
    const focused = items.value.find((item) => item.item_id === itemId)
    if (focused) {
      if (focused.status === 'CLOSED') closedOpen.value = true
      if (focused.run?.run_id && expandedItemId.value !== itemId) void toggleRun(focused)
      void focusItemElement(itemId)
      return
    }
    void ensureFocusedItem(itemId, props.instance.instance_id)
  }
)

onMounted(() => loadItems())

defineExpose({ reload: () => loadItems({ quiet: true }) })
</script>

<style scoped>
.items-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sync-warning {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 9px;
  border-radius: 7px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 11px;
}

.state,
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 36px 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: center;
}

.empty h2 {
  margin: 2px 0 0;
  color: var(--color-text);
  font-size: 20px;
  font-weight: 500;
  line-height: 1.4;
}

.empty p {
  max-width: 280px;
  margin: 0;
  font-size: 11px;
  line-height: 1.65;
}

.empty--compact {
  padding: 28px 12px;
}

.groups {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.group-title,
.group-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 6px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.group-title span,
.group-toggle span {
  color: var(--color-text-tertiary);
  font-weight: 400;
}

.item {
  padding: 12px 0;
  border-top: 1px solid var(--gray-150);
}

.item:focus {
  outline: 2px solid var(--main-color);
  outline-offset: 2px;
}

.item-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.item-copy {
  min-width: 0;
  flex: 1;
}

.item-title-row {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.item h3 {
  min-width: 0;
  flex: 1;
  margin: 0;
  font-size: 13px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.item-status {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 17px;
}

.item-status--active {
  background: var(--main-50);
  color: var(--main-700);
}

.item-status--success {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.item-status--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.item-status--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.item p {
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.item .item-meta {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.item .item-error {
  margin-top: 7px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--color-error-50);
  color: var(--color-error-700);
  font-size: 11px;
}

.text-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 11px;
  cursor: pointer;
}

.text-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.item-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.close-draft {
  margin-top: 8px;
  padding: 8px 10px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-50);
}

.close-draft-label {
  display: block;
  color: var(--color-text-secondary);
  font-size: 11px;
}

.close-draft textarea {
  width: 100%;
  min-height: 30px;
  max-height: 120px;
  margin-top: 4px;
  padding: 6px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  resize: vertical;
}

.close-draft-actions {
  display: flex;
  justify-content: flex-end;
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
  align-self: flex-start;
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn:disabled,
.primary-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.run-detail {
  margin-top: 10px;
  padding-left: 10px;
  border-left: 2px solid var(--gray-150);
}

.run-detail > p {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 0;
}

.run-detail {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.technical-state {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.technical-fold {
  padding: 8px 10px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-50);
}

.technical-fold > summary {
  color: var(--color-text-secondary);
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
}

.technical-fold[open] > summary {
  margin-bottom: 8px;
}

.inline-error {
  margin: 0;
  color: var(--color-error-700);
  font-size: 12px;
}

.unverified-paths {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin: 4px 0 6px;
  padding: 7px 9px;
  border-radius: 7px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 11px;
}

.unverified-paths strong {
  flex-basis: 100%;
  font-weight: 500;
}

.unverified-paths code {
  overflow-wrap: anywhere;
}

.muted {
  color: var(--color-text-tertiary);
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
