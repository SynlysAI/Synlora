<template>
  <div class="runs-panel">
    <div class="runs-head">
      <p class="muted small">运行按开始时间倒序，可查看事件、取消、回答或重跑。</p>
      <button type="button" class="text-btn" :disabled="loading" @click="load">
        <RefreshCw :size="13" :class="{ spinning: loading }" />
        刷新
      </button>
    </div>
    <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
      {{ notice.text }}
    </p>

    <div v-if="loading && !runs.length && !queue.length" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取运行…
    </div>
    <div v-else-if="loadError && !queue.length" class="state state--error" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="text-btn" @click="load">重试</button>
    </div>
    <div v-else-if="!runs.length && !queue.length && !queueError" class="empty">
      <h2>暂无运行记录</h2>
      <p>派发或自动化运行后会留在这里。</p>
    </div>
    <template v-else>
      <p v-if="loadError" class="inline-error" role="alert">{{ loadError }}</p>
      <section v-if="queue.length || queueError" class="queue-section" aria-label="等待启动队列">
        <header class="queue-head">
          <div>
            <h3>等待启动</h3>
            <p>容量不足或临时冲突会保留在这里，由系统自动继续。</p>
          </div>
          <span v-if="queue.length" class="queue-count">{{ queue.length }}</span>
        </header>
        <p v-if="queueError" class="inline-error" role="status">{{ queueError }}</p>
        <article v-for="entry in queue" :key="entry.item_id" class="queue-row">
          <div class="queue-main">
            <div class="queue-title">
              <strong>{{ entry.trigger?.label || 'Bot 运行' }}</strong>
              <span class="run-status run-status--pending">{{ entry.state_label }}</span>
            </div>
            <p>{{ entry.reason }}</p>
            <p class="queue-meta">
              {{ entry.requester?.label || '成员' }} · {{ formatTime(entry.queued_at) }}
              · 已尝试 {{ entry.attempts ?? 0 }} 次
              <template v-if="entry.next_attempt_at">
                · 下次 {{ formatTime(entry.next_attempt_at) }}
              </template>
            </p>
          </div>
          <button type="button" class="text-btn" @click="emit('open-item', entry.item_id)">
            查看任务
          </button>
        </article>
      </section>

      <div class="run-list">
        <button
          v-for="run in runs"
          :key="run.run_id"
          type="button"
          class="run-row"
          :class="{ active: selectedRunId === run.run_id }"
          :aria-pressed="selectedRunId === run.run_id"
          @click="selectRun(run)"
        >
          <span class="run-time">{{ formatTime(run.started_at) }}</span>
          <span class="run-kind">{{ kindLabel(run.kind) }}</span>
          <span class="run-who">{{ requesterLabel(run.requester) }}</span>
          <span class="run-status" :class="runStatusClass(run)">
            {{ runStatusLabel(run) }}
          </span>
        </button>
      </div>

      <section v-if="selectedRun" class="run-detail">
        <header class="detail-head">
          <div>
            <span class="eyebrow">Bot 运行</span>
            <h3>{{ botDisplayName(instance) }} · {{ kindLabel(selectedRun.kind) }}</h3>
            <p class="muted small">
              发起：{{ requesterLabel(selectedRun.requester) }} ·
              {{ formatTime(selectedRun.started_at) }}
              <template v-if="selectedRun.finished_at">
                → {{ formatTime(selectedRun.finished_at) }}
              </template>
            </p>
          </div>
          <span class="run-status" :class="runStatusClass(selectedRun)">
            {{ runStatusLabel(selectedRun) }}
          </span>
        </header>

        <p v-if="runError" class="run-error" role="alert">
          {{ runError.message }}
          <span v-if="runError.code" class="run-error-code">错误码 {{ runError.code }}</span>
        </p>
        <div
          v-if="resultView"
          class="run-result"
          :class="{ 'run-result--warning': resultView.tone === 'warning' }"
        >
          <h4>{{ resultView.label }}</h4>
          <p v-if="resultView.text">{{ resultView.text }}</p>
          <div v-if="resultView.unverifiedPaths?.length" class="unverified-paths" role="note">
            <strong>以下路径尚未由文件服务确认，不能作为已交付产物打开：</strong>
            <code v-for="path in resultView.unverifiedPaths" :key="path">{{ path }}</code>
          </div>
          <BotArtifactList :artifacts="resultView.artifacts" />
        </div>

        <div class="actions">
          <button
            v-if="['running', 'pending', 'interrupted'].includes(selectedRun.status)"
            type="button"
            class="btn"
            :disabled="Boolean(busy)"
            @click="cancel(selectedRun)"
          >
            <Loader2 v-if="busy === 'cancel'" :size="13" class="spinning" />
            <Square v-else :size="13" />
            取消运行
          </button>
          <button
            v-if="selectedRun.status === 'interrupted' && selectedRun.item_id"
            type="button"
            class="primary-btn"
            @click="emit('open-item', selectedRun.item_id)"
          >
            去回答
          </button>
          <button
            v-if="canManage && selectedRun.item_id && canRerun(selectedRun)"
            type="button"
            class="btn"
            :disabled="Boolean(busy)"
            @click="rerun(selectedRun)"
          >
            <RotateCcw :size="13" />
            重跑
          </button>
        </div>

        <div v-if="detailLoading" class="state" role="status">
          <Loader2 :size="14" class="spinning" />
          正在读取运行过程…
        </div>
        <template v-else>
          <p v-if="detailError" class="inline-error" role="alert">{{ detailError }}</p>
          <BotTimeline v-if="timelineItem" :item="timelineItem" :events="selectedEvents" />
        </template>

        <details v-if="runFacts.length" class="run-facts">
          <summary>运行标识</summary>
          <dl>
            <template v-for="fact in runFacts" :key="fact.label">
              <dt>{{ fact.label }}</dt>
              <dd>{{ fact.value }}</dd>
            </template>
          </dl>
        </details>

        <details class="execution-details">
          <summary>Worker 与技术详情</summary>
          <p v-if="executionLoading" class="muted small" role="status">
            <Loader2 :size="12" class="spinning" />
            正在读取队列与 Worker 信息…
          </p>
          <p v-else-if="executionError" class="inline-error" role="alert">
            {{ executionError }}
          </p>
          <BotExecutionDetails v-else-if="selectedExecution" :detail="selectedExecution" />
        </details>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Loader2, RefreshCw, RotateCcw, Square } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'
import BotArtifactList from '@/components/bots/BotArtifactList.vue'
import BotExecutionDetails from '@/components/bots/BotExecutionDetails.vue'
import { botDisplayName } from '@/utils/bot_mentions'
import BotTimeline from '@/components/bots/BotTimeline.vue'
import {
  botRunErrorView,
  botRunFacts,
  botRunItemView,
  botRunResultView,
  canRerunBotRun,
  isInvalidBotLookAround
} from '@/utils/botRuns'

const props = defineProps({
  instance: { type: Object, required: true },
  projection: { type: Object, default: null },
  canManage: { type: Boolean, default: false }
})
const emit = defineEmits(['changed', 'open-item'])

const runs = ref([])
const loading = ref(false)
const loadError = ref('')
const notice = ref(null)
const selectedRunId = ref('')
const selectedRun = ref(null)
const selectedEvents = ref([])
const detailLoading = ref(false)
const detailError = ref('')
const queue = ref([])
const queueError = ref('')
const selectedExecution = ref(null)
const executionLoading = ref(false)
const executionError = ref('')
const busy = ref('')
let detailRequestVersion = 0

const kindLabel = (kind) =>
  ({
    dispatch: '派发',
    automation: '定时',
    event: '事件',
    look_around: '四处看看',
    memory_upkeep: '夜间记忆整理'
  })[kind] || kind

const statusLabel = (status) =>
  ({
    pending: '排队中',
    running: '运行中',
    interrupted: '等待回答',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消'
  })[status] || status

const canRerun = canRerunBotRun
const runStatusLabel = (run) =>
  isInvalidBotLookAround(run, props.instance, props.projection) ? '无效' : statusLabel(run.status)
const runStatusClass = (run) =>
  isInvalidBotLookAround(run, props.instance, props.projection)
    ? 'run-status--invalid'
    : `run-status--${run.status}`
const resultView = computed(() =>
  botRunResultView(selectedRun.value, props.instance, props.projection)
)
const timelineItem = computed(() => botRunItemView(selectedRun.value))
const runError = computed(() => botRunErrorView(selectedRun.value))
const runFacts = computed(() => botRunFacts(selectedRun.value))

const requesterLabel = (requester) => {
  if (!requester) return '未知'
  if (requester.label) return requester.label
  if (requester.kind === 'automation') return '自动化'
  if (requester.kind === 'event') return '事件'
  if (requester.kind === 'bot') return 'Bot'
  return requester.uid || '成员'
}

const formatTime = (value) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString()
}

const load = async () => {
  const requestedId = props.instance.instance_id
  loading.value = true
  loadError.value = ''
  queueError.value = ''
  try {
    const [runsResult, queueResult] = await Promise.allSettled([
      botApi.listRuns(requestedId),
      botApi.getExecutionQueue(requestedId)
    ])
    if (requestedId !== props.instance.instance_id) return
    if (runsResult.status === 'fulfilled') {
      runs.value = Array.isArray(runsResult.value?.runs) ? runsResult.value.runs : []
      if (selectedRunId.value) {
        const stillThere = runs.value.find((run) => run.run_id === selectedRunId.value)
        if (stillThere) {
          selectedRun.value = stillThere
        } else {
          selectedRunId.value = ''
          selectedRun.value = null
          selectedEvents.value = []
          selectedExecution.value = null
        }
      }
    } else {
      loadError.value =
        runsResult.reason?.response?.data?.detail?.message ||
        runsResult.reason?.message ||
        '无法读取运行'
    }
    if (queueResult.status === 'fulfilled') {
      queue.value = Array.isArray(queueResult.value?.items) ? queueResult.value.items : []
    } else {
      queue.value = []
      queueError.value =
        queueResult.reason?.response?.data?.detail?.message ||
        queueResult.reason?.message ||
        '等待启动队列暂时无法读取'
    }
  } finally {
    if (requestedId === props.instance.instance_id) loading.value = false
  }
}

const loadEvents = async (run, requestVersion) => {
  const requestedId = props.instance.instance_id
  const requestedRunId = run.run_id
  detailLoading.value = true
  detailError.value = ''
  selectedEvents.value = []
  try {
    let events = []
    let itemReadFailed = false
    let runReadFailed = false
    if (run.item_id) {
      try {
        const itemEvents = await botApi.itemEvents(run.item_id)
        if (Array.isArray(itemEvents?.events)) events = itemEvents.events
        else itemReadFailed = true
      } catch {
        itemReadFailed = true
      }
    }
    if (!events.length) {
      try {
        const response = await botApi.runEvents(run.run_id)
        if (Array.isArray(response?.events)) events = response.events
        else runReadFailed = true
      } catch {
        runReadFailed = true
      }
    }
    if (
      requestedId !== props.instance.instance_id ||
      requestedRunId !== selectedRunId.value ||
      requestVersion !== detailRequestVersion
    ) {
      return
    }
    selectedEvents.value = events
    const readFailed = run.item_id ? itemReadFailed && runReadFailed : runReadFailed
    if (!events.length && readFailed) {
      detailError.value = '无法读取运行事件，请稍后重试。'
    }
  } catch (failure) {
    if (
      requestedId !== props.instance.instance_id ||
      requestedRunId !== selectedRunId.value ||
      requestVersion !== detailRequestVersion
    ) {
      return
    }
    detailError.value =
      failure?.response?.data?.detail?.message || failure?.message || '无法读取运行事件'
  } finally {
    if (
      requestedId === props.instance.instance_id &&
      requestedRunId === selectedRunId.value &&
      requestVersion === detailRequestVersion
    ) {
      detailLoading.value = false
    }
  }
}

const loadExecution = async (run, requestVersion) => {
  const requestedId = props.instance.instance_id
  const requestedRunId = run.run_id
  selectedExecution.value = null
  executionError.value = ''
  if (!run.item_id) {
    executionLoading.value = false
    return
  }
  executionLoading.value = true
  try {
    const detail = await botApi.getItemExecutionDetail(run.item_id)
    if (
      requestedId !== props.instance.instance_id ||
      requestedRunId !== selectedRunId.value ||
      requestVersion !== detailRequestVersion
    ) {
      return
    }
    selectedExecution.value = detail
  } catch (failure) {
    if (
      requestedId !== props.instance.instance_id ||
      requestedRunId !== selectedRunId.value ||
      requestVersion !== detailRequestVersion
    ) {
      return
    }
    executionError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '队列与 Worker 信息暂时无法读取'
  } finally {
    if (
      requestedId === props.instance.instance_id &&
      requestedRunId === selectedRunId.value &&
      requestVersion === detailRequestVersion
    ) {
      executionLoading.value = false
    }
  }
}

const selectRun = async (run) => {
  const requestVersion = ++detailRequestVersion
  selectedRunId.value = run.run_id
  selectedRun.value = run
  await Promise.all([
    loadEvents(run, requestVersion),
    loadExecution(run, requestVersion)
  ])
}

const cancel = async (run) => {
  if (busy.value) return
  if (!window.confirm('取消这次运行？事项会保留为已取消。')) return
  busy.value = 'cancel'
  notice.value = null
  try {
    await botApi.cancelRun(run.run_id)
    notice.value = { kind: 'success', text: '已请求取消运行。' }
    await load()
    if (selectedRunId.value === run.run_id) {
      const refreshed = runs.value.find((entry) => entry.run_id === run.run_id)
      if (refreshed) await selectRun(refreshed)
    }
    emit('changed')
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: failure?.response?.data?.detail?.message || failure?.message || '取消失败'
    }
  } finally {
    busy.value = ''
  }
}

const rerun = async (run) => {
  if (busy.value || !run.item_id) return
  busy.value = 'rerun'
  notice.value = null
  try {
    await botApi.rerun(run.item_id)
    notice.value = { kind: 'success', text: '已重新发起，新的运行会出现在列表中。' }
    await load()
    emit('changed')
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: failure?.response?.data?.detail?.message || failure?.message || '重跑失败'
    }
  } finally {
    busy.value = ''
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    detailRequestVersion += 1
    runs.value = []
    selectedRunId.value = ''
    selectedRun.value = null
    selectedEvents.value = []
    selectedExecution.value = null
    executionLoading.value = false
    executionError.value = ''
    queue.value = []
    queueError.value = ''
    notice.value = null
    void load()
  }
)

onMounted(load)

defineExpose({ reload: load })
</script>

<style scoped>
.runs-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.runs-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.queue-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-50);
}

.queue-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.queue-head h3 {
  margin: 0;
  color: var(--color-text);
  font-size: 12px;
  font-weight: 600;
}

.queue-head p,
.queue-row p {
  margin: 2px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.queue-count {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--main-30);
  color: var(--main-700);
  font-size: 10px;
}

.queue-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--gray-150);
}

.queue-main {
  min-width: 0;
}

.queue-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.queue-title strong {
  color: var(--color-text);
  font-size: 11px;
  font-weight: 600;
}

.queue-meta {
  color: var(--color-text-tertiary) !important;
}

.state,
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 32px 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: center;
}

.state {
  flex-direction: row;
  justify-content: center;
}

.empty h2 {
  margin: 0;
  font-size: 14px;
  color: var(--color-text);
}

.empty p {
  margin: 0;
}

.run-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.run-row {
  display: grid;
  grid-template-columns: 1.3fr 0.8fr 1fr auto;
  align-items: center;
  gap: 8px;
  padding: 8px 9px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.run-row:hover,
.run-row.active {
  background: var(--gray-100);
  color: var(--color-text);
}

.run-time {
  white-space: nowrap;
}

.run-kind,
.run-who {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.run-status {
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  white-space: nowrap;
}

.run-status--running,
.run-status--pending {
  background: var(--main-30);
  color: var(--main-700);
}

.run-status--failed {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.run-status--completed {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.run-status--interrupted {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.run-status--invalid {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.run-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--gray-150);
}

.detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.detail-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
}

.run-error {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--color-error-50);
  color: var(--color-error-700);
  font-size: 12px;
}

.run-error-code {
  margin-left: 6px;
  color: var(--color-error-700);
  font-size: 11px;
}

.run-facts {
  color: var(--color-text-secondary);
  font-size: 11px;
}

.run-facts summary {
  cursor: pointer;
}

.run-facts dl {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 2px 8px;
  margin: 6px 0 0;
}

.run-facts dt {
  color: var(--color-text-secondary);
  font-weight: 500;
}

.run-facts dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.execution-details {
  padding: 8px 10px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-50);
}

.execution-details > summary {
  color: var(--color-text-secondary);
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
}

.execution-details[open] > summary {
  margin-bottom: 8px;
}

.run-result {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gray-50);
}

.run-result h4 {
  margin: 0 0 4px;
  font-size: 11px;
  color: var(--color-text-secondary);
}

.run-result p {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.run-result--warning {
  background: var(--color-warning-50);
}

.unverified-paths {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  margin-top: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 12px;
}

.unverified-paths strong {
  flex-basis: 100%;
  font-weight: 500;
}

.unverified-paths code {
  overflow-wrap: anywhere;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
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
.primary-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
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

.notice {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gray-50);
  font-size: 12px;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.inline-error {
  margin: 0;
  color: var(--color-error-700);
  font-size: 12px;
}

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 11px;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 520px) {
  .run-row {
    grid-template-columns: 1fr auto;
  }

  .run-kind,
  .run-who {
    display: none;
  }
}
</style>
