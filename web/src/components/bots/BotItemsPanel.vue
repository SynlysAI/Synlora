<template>
  <div class="items-panel">
    <p v-if="error" class="inline-error" role="alert">{{ error }}</p>

    <div v-if="loading && !items.length" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取事项…
    </div>
    <div v-else-if="!items.length" class="empty">
      <h2>暂无事项</h2>
      <p>交给它一件事，运行和结果会留在这里。</p>
    </div>
    <div v-else class="groups">
      <section v-for="group in groupDefinitions" :key="group.status" class="group">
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
          <span>{{ groupedItems[group.status].length }}</span>
        </button>
        <h2 v-else class="group-title">
          {{ group.label }}
          <span>{{ groupedItems[group.status].length }}</span>
        </h2>

        <template v-if="group.status !== 'CLOSED' || closedOpen">
          <div v-if="!groupedItems[group.status].length" class="group-empty">无</div>
          <article
            v-for="item in groupedItems[group.status]"
            :key="item.item_id"
            class="item"
          >
            <div class="item-head">
              <div class="item-copy">
                <h3>{{ item.title }}</h3>
                <p v-if="item.summary">{{ item.summary }}</p>
                <p v-if="item.done_means" class="item-meta">完成标准：{{ item.done_means }}</p>
                <p class="item-meta">
                  {{ sourceLabel(item.source) }} · {{ formatTime(item.updated_at || item.created_at) }}
                  <template v-if="item.status === 'CLOSED' && item.closed_reason">
                    · {{ closedLabel(item.closed_reason) }}
                  </template>
                </p>
                <p v-if="item.status === 'CLOSED' && item.close_note" class="item-meta">
                  关闭说明：{{ item.close_note }}
                </p>
              </div>
              <button
                v-if="item.run?.run_id"
                type="button"
                class="text-btn"
                :aria-expanded="expandedItemId === item.item_id"
                @click="toggleRun(item)"
              >
                {{ expandedItemId === item.item_id ? '收起过程' : '运行过程' }}
              </button>
            </div>

            <p v-if="item.status === 'NEEDS_YOU' && decisionExpired(item)" class="decision-note" role="status">
              决策已过期，等待系统关闭后重新发起。
            </p>

            <div
              v-if="item.status === 'NEEDS_YOU' && !decisionExpired(item) && decisionKind(item) === 'question'"
              class="decision decision--question"
            >
              <div
                v-for="question in decisionQuestions(item)"
                :key="question.question_id"
                class="question"
              >
                <div class="question-head">
                  <p>
                    {{ question.multi_select ? '多选题' : question.options.length ? '单选题' : '问答题' }}：
                    {{ question.question }}
                  </p>
                  <button
                    type="button"
                    class="text-btn"
                    :disabled="answeringId === item.item_id"
                    @click="toggleQuestionSkip(item.item_id, question.question_id)"
                  >
                    {{ isQuestionSkipped(item.item_id, question.question_id) ? '取消跳过' : '跳过' }}
                  </button>
                </div>
                <label v-for="option in question.options" :key="option.key" class="option">
                  <input
                    :type="question.multi_select ? 'checkbox' : 'radio'"
                    :name="`${item.item_id}-${question.question_id}`"
                    :checked="selectedOptions(item.item_id, question).includes(option.key)"
                    :disabled="answeringId === item.item_id"
                    @change="toggleOption(item.item_id, question, option.key, $event.target.checked)"
                  />
                  <span>{{ option.label }}</span>
                </label>
                <input
                  v-if="question.allow_other"
                  v-model="questionDraft(item.item_id, question.question_id).text"
                  type="text"
                  class="other-input"
                  placeholder="其他（可选）"
                  :aria-label="`${question.question}的其他回答`"
                  :disabled="answeringId === item.item_id"
                />
              </div>
              <button
                type="button"
                class="primary-btn"
                :disabled="!questionAnswersReady(item) || answeringId === item.item_id"
                @click="submitQuestion(item)"
              >
                <Loader2 v-if="answeringId === item.item_id" :size="14" class="spinning" />
                提交回答
              </button>
            </div>

            <div
              v-else-if="item.status === 'NEEDS_YOU' && !decisionExpired(item) && decisionKind(item) === 'approval'"
              class="decision"
            >
              <p>{{ item.decision.tool?.name || '工具审批' }}</p>
              <small>
                {{
                  item.decision.tool?.resource ||
                  item.decision.tool?.args_preview ||
                  '允许 Bot 执行这一步？'
                }}
              </small>
              <div class="decision-actions">
                <button
                  type="button"
                  class="btn"
                  :disabled="Boolean(answeringId)"
                  @click="answer(item, { approved: false })"
                >
                  拒绝
                </button>
                <button
                  type="button"
                  class="primary-btn"
                  :disabled="Boolean(answeringId)"
                  @click="answer(item, { approved: true })"
                >
                  允许
                </button>
              </div>
            </div>

            <div
              v-else-if="item.status === 'NEEDS_YOU' && !decisionExpired(item) && decisionKind(item) === 'proposal'"
              class="decision"
            >
              <p>{{ proposalSummary(item) }}</p>
              <a v-if="proposalHref(item)" :href="proposalHref(item)" class="inline-link">去审批</a>
            </div>

            <div v-if="canManage" class="item-actions">
              <template v-if="item.status === 'SUGGESTED'">
                <button
                  type="button"
                  class="primary-btn"
                  :disabled="Boolean(actingId)"
                  @click="acceptSuggestion(item)"
                >
                  <Loader2 v-if="actingId === item.item_id" :size="13" class="spinning" />
                  接受建议
                </button>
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
                v-if="['IN_PROGRESS', 'PLANNED'].includes(item.status)"
                type="button"
                class="btn"
                :disabled="Boolean(actingId)"
                @click="openCloseDraft(item, 'cancelled')"
              >
                取消
              </button>
              <button
                v-if="item.status === 'CLOSED' && ['failed', 'expired'].includes(item.closed_reason)"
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
                <button type="button" class="primary-btn" :disabled="Boolean(actingId)" @click="confirmClose(item)">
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
                <ol v-if="runDetail[item.item_id]?.events.length" class="run-events">
                  <li
                    v-for="event in runDetail[item.item_id].events.slice(-20)"
                    :key="`${event.seq}-${event.type}`"
                  >
                    <strong>{{ event.type }}</strong>
                    {{ eventSummary(event) }}
                  </li>
                </ol>
                <p v-else class="muted">暂无运行事件。</p>
                <div v-if="runDetail[item.item_id]?.item.evidence_refs?.length" class="evidence">
                  <span>证据</span>
                  <code
                    v-for="ref in runDetail[item.item_id].item.evidence_refs.slice(0, 12)"
                    :key="ref"
                    :title="ref"
                  >
                    {{ ref }}
                  </code>
                </div>
              </template>
            </div>
          </article>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ChevronDown, ChevronRight, Loader2, RotateCcw } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'

const props = defineProps({
  instance: { type: Object, required: true },
  canManage: { type: Boolean, default: false },
  focusItemId: { type: String, default: '' }
})
const emit = defineEmits(['changed'])

const items = ref([])
const loading = ref(false)
const error = ref('')
const closedOpen = ref(false)
const expandedItemId = ref('')
const answeringId = ref('')
const rerunningId = ref('')
const actingId = ref('')
const closeDraft = ref(null)
const runDetail = reactive({})
const drafts = reactive({})
const skippedQuestions = reactive({})
let requestVersion = 0

const groupDefinitions = [
  { status: 'NEEDS_YOU', label: '待你处理' },
  { status: 'IN_PROGRESS', label: '进行中' },
  { status: 'SUGGESTED', label: '建议' },
  { status: 'PLANNED', label: '计划' },
  { status: 'CLOSED', label: '已关闭' }
]

const groupedItems = computed(() =>
  Object.fromEntries(
    groupDefinitions.map((group) => [
      group.status,
      items.value.filter((item) => item.status === group.status)
    ])
  )
)

const sourceLabel = (source) =>
  ({
    DISPATCH: '派发',
    SCHEDULE: '定时',
    EVENT: '事件',
    LOOK_AROUND: '四处看看',
    MEMORY_UPKEEP: '夜间整理'
  })[source] || source

const closedLabel = (reason) =>
  ({
    failed: '运行失败',
    expired: '决策已过期',
    completed: '已完成',
    cancelled: '已取消',
    dismissed: '已忽略'
  })[reason] || '已关闭'

const formatTime = (value) => {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString()
}

const decisionKind = (item) => String(item.decision?.kind || '')
const decisionExpired = (item) => {
  const expiresAt = Date.parse(String(item.decision?.expires_at || ''))
  return Number.isFinite(expiresAt) && expiresAt <= Date.now()
}

const proposalSummary = (item) => {
  const proposal = item.decision?.proposal || {}
  return String(
    proposal.summary || item.decision?.summary || item.decision?.title || 'Bot 需要你审批一项提案'
  )
}
const proposalHref = (item) => String(item.decision?.proposal?.href || item.decision?.url || '')

const decisionQuestions = (item) =>
  (Array.isArray(item.decision?.questions) ? item.decision.questions : []).map((question, index) => ({
    question_id: String(question.question_id || `q-${index + 1}`),
    question: String(question.question || ''),
    multi_select: Boolean(question.multi_select),
    allow_other: question.allow_other !== false,
    options: (Array.isArray(question.options) ? question.options : []).map((option) => ({
      key: String(option.key ?? option.value ?? option.label ?? ''),
      label: String(option.label ?? option.value ?? option.key ?? '')
    }))
  }))

const questionDraft = (itemId, questionId) => {
  if (!drafts[itemId]) drafts[itemId] = {}
  if (!drafts[itemId][questionId]) drafts[itemId][questionId] = { selected: [], text: '' }
  return drafts[itemId][questionId]
}

const selectedOptions = (itemId, question) => questionDraft(itemId, question.question_id).selected

const toggleOption = (itemId, question, key, checked) => {
  const draft = questionDraft(itemId, question.question_id)
  if (question.multi_select) {
    draft.selected = checked
      ? Array.from(new Set([...draft.selected, key]))
      : draft.selected.filter((value) => value !== key)
  } else {
    draft.selected = checked ? [key] : []
  }
}

const isQuestionSkipped = (itemId, questionId) => Boolean(skippedQuestions[itemId]?.[questionId])
const toggleQuestionSkip = (itemId, questionId) => {
  if (!skippedQuestions[itemId]) skippedQuestions[itemId] = {}
  skippedQuestions[itemId][questionId] = !skippedQuestions[itemId][questionId]
}

const answerFor = (itemId, question) => {
  const draft = questionDraft(itemId, question.question_id)
  const text = draft.text.trim()
  if (question.options.length && question.allow_other && text) {
    return { type: 'other', text, selected: [...draft.selected] }
  }
  if (!question.options.length) return text
  if (question.multi_select) return [...draft.selected]
  return draft.selected[0] || ''
}

const questionAnswersReady = (item) =>
  decisionQuestions(item).every((question) => {
    if (isQuestionSkipped(item.item_id, question.question_id)) return true
    const value = answerFor(item.item_id, question)
    return Array.isArray(value) ? value.length > 0 : Boolean(value)
  })

const loadItems = async () => {
  const requestedInstanceId = props.instance.instance_id
  const version = ++requestVersion
  loading.value = true
  error.value = ''
  try {
    const response = await botApi.listItems(requestedInstanceId)
    if (version !== requestVersion) return
    items.value = Array.isArray(response?.items) ? response.items : []
    const focused = items.value.find((item) => item.item_id === props.focusItemId)
    if (focused) {
      if (focused.status === 'CLOSED') closedOpen.value = true
      if (focused.run?.run_id && expandedItemId.value !== focused.item_id) void toggleRun(focused)
    }
  } catch (failure) {
    if (version !== requestVersion) return
    error.value =
      failure?.response?.data?.detail?.message || failure?.message || '无法读取事项'
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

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
    error.value =
      failure?.response?.data?.detail?.message || failure?.message || '回答未提交'
  } finally {
    answeringId.value = ''
  }
}

const submitQuestion = (item) => {
  const answers = {}
  for (const question of decisionQuestions(item)) {
    if (isQuestionSkipped(item.item_id, question.question_id)) continue
    answers[question.question_id] = answerFor(item.item_id, question)
  }
  void answer(item, { answers })
}

const acceptSuggestion = async (item) => {
  if (actingId.value) return
  actingId.value = item.item_id
  error.value = ''
  try {
    replaceItem(await botApi.acceptItem(item.item_id))
    emit('changed')
  } catch (failure) {
    error.value =
      failure?.response?.data?.detail?.message || failure?.message || '接受建议失败'
  } finally {
    actingId.value = ''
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
    error.value =
      failure?.response?.data?.detail?.message || failure?.message || '关闭事项失败'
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
    error.value =
      failure?.response?.data?.detail?.message || failure?.message || '重新发起失败'
  } finally {
    rerunningId.value = ''
  }
}

const eventSummary = (event) => {
  const payload = event.payload || {}
  const phase = typeof payload.phase === 'string' ? payload.phase.trim() : ''
  const summary = String(
    payload.summary ||
      payload.message ||
      payload.text ||
      payload.title ||
      payload.tool_name ||
      payload.status ||
      payload.to ||
      ''
  ).trim()
  return phase && summary ? `${phase} · ${summary}` : phase || summary || event.type
}

const toggleRun = async (item) => {
  if (expandedItemId.value === item.item_id) {
    expandedItemId.value = ''
    return
  }
  expandedItemId.value = item.item_id
  runDetail[item.item_id] = { item, events: [], loading: true, error: '' }
  try {
    const fresh = await botApi.getItem(item.item_id)
    const events = (await botApi.itemEvents(fresh.item_id)).events || []
    runDetail[item.item_id] = { item: fresh, events, loading: false, error: '' }
  } catch (failure) {
    runDetail[item.item_id] = {
      item,
      events: [],
      loading: false,
      error: failure?.message || '无法读取运行过程'
    }
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    items.value = []
    expandedItemId.value = ''
    closedOpen.value = false
    error.value = ''
    Object.keys(runDetail).forEach((key) => delete runDetail[key])
    void loadItems()
  }
)

watch(
  () => props.focusItemId,
  (itemId) => {
    if (!itemId) return
    const focused = items.value.find((item) => item.item_id === itemId)
    if (!focused) return
    if (focused.status === 'CLOSED') closedOpen.value = true
    if (focused.run?.run_id && expandedItemId.value !== itemId) void toggleRun(focused)
  }
)

onMounted(loadItems)

defineExpose({ reload: loadItems })
</script>

<style scoped>
.items-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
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
  margin: 0;
  font-size: 14px;
  color: var(--color-text);
}

.empty p {
  margin: 0;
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

.group-empty {
  padding: 8px 0;
  border-top: 1px solid var(--gray-150);
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.item {
  padding: 12px 0;
  border-top: 1px solid var(--gray-150);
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

.item h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
  overflow-wrap: anywhere;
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

.inline-link {
  color: var(--main-color);
  font-size: 12px;
  text-decoration: none;
}

.decision {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 10px;
  padding: 10px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-50);
}

.decision-note {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--color-warning-50);
  color: var(--color-warning-700) !important;
}

.question {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.question-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.question p {
  margin: 0;
  color: var(--color-text);
}

.option {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
}

.other-input {
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  font-size: 12px;
}

.decision-actions,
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

.run-detail p {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 0;
}

.run-events {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.run-events li {
  color: var(--color-text-secondary);
  font-size: 11px;
  overflow-wrap: anywhere;
}

.run-events strong {
  margin-right: 4px;
  color: var(--color-text);
}

.evidence {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  margin-top: 8px;
  font-size: 10px;
  color: var(--color-text-tertiary);
}

.evidence code {
  max-width: 100%;
  padding: 2px 5px;
  overflow: hidden;
  border-radius: 4px;
  background: var(--gray-100);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.inline-error {
  margin: 0;
  color: var(--color-error-700);
  font-size: 12px;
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
