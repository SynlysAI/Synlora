<template>
  <main class="bots-view">
    <div class="bots-shell">
      <header class="bots-page-header">
        <div>
          <p class="bots-eyebrow">常驻 Bot</p>
          <h1>{{ instance ? botName(instance) : '事项与运行' }}</h1>
        </div>
        <RouterLink to="/agent" class="bots-back-link">返回主会话</RouterLink>
      </header>

      <div v-if="instancesLoading && !instance" class="bots-state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在加载 Bot…
      </div>
      <div
        v-else-if="instancesError && !instance"
        class="bots-state bots-state--error"
        role="alert"
      >
        <span>{{ instancesError }}</span>
        <button type="button" @click="reloadInstances">重试</button>
      </div>
      <div v-else-if="!instanceId" class="bots-empty">
        <Bot :size="24" aria-hidden="true" />
        <h2>选择一个常驻 Bot</h2>
        <p>从左侧 Bot 区进入，查看待处理事项、派发任务和运行过程。</p>
      </div>
      <div v-else-if="instancesLoaded && !instance" class="bots-empty">
        <Bot :size="24" aria-hidden="true" />
        <h2>Bot 不存在或不可见</h2>
        <p>实例可能已停用，或已不在你的可问范围内。</p>
      </div>
      <template v-else-if="instance">
        <section class="bots-bot-head">
          <div class="bots-bot-identity">
            <span class="bots-bot-avatar" aria-hidden="true"><Bot :size="18" /></span>
            <div>
              <strong>{{ botName(instance) }}</strong>
              <p>{{ visibilityLabel(instance) }} · {{ statusLabel(instance) }}</p>
            </div>
          </div>
          <button type="button" class="bots-icon-button" aria-label="刷新事项" @click="loadItems">
            <RefreshCw :size="15" :class="{ spinning: itemsLoading }" />
          </button>

          <form class="bots-dispatch" @submit.prevent="dispatch">
            <label for="bot-dispatch-intent" class="sr-only">交给它一件事</label>
            <textarea
              id="bot-dispatch-intent"
              v-model="intent"
              rows="2"
              placeholder="交给它一件事"
              :disabled="instance.status !== 'ACTIVE' || dispatching"
            />
            <button
              type="submit"
              class="bots-primary-button"
              :disabled="!intent.trim() || instance.status !== 'ACTIVE' || dispatching"
            >
              <Loader2 v-if="dispatching" :size="14" class="spinning" />
              <Send v-else :size="14" />
              派发
            </button>
          </form>
          <p v-if="instance.status !== 'ACTIVE'" class="bots-inline-note">
            {{
              instance.invalid_reason ||
              (instance.status === 'PENDING_BINDING' ? '等待接入 Plane' : '实例当前已暂停')
            }}
          </p>
          <p v-if="actionError" class="bots-inline-error" role="alert">{{ actionError }}</p>
        </section>

        <div v-if="itemsLoading && !items.length" class="bots-state" role="status">
          <Loader2 :size="16" class="spinning" />
          正在读取事项…
        </div>
        <div
          v-else-if="itemsError && !items.length"
          class="bots-state bots-state--error"
          role="alert"
        >
          <span>{{ itemsError }}</span>
          <button type="button" @click="loadItems">重试</button>
        </div>
        <div v-else-if="!items.length" class="bots-empty bots-empty--items">
          <h2>暂无事项</h2>
          <p>交给它一件事，运行和结果会留在这里。</p>
        </div>
        <div v-else class="bots-groups">
          <section
            v-for="group in groupDefinitions"
            :key="group.status"
            class="bots-group"
            :class="{ 'bots-group--closed': group.status === 'CLOSED' }"
          >
            <button
              v-if="group.status === 'CLOSED'"
              type="button"
              class="bots-group-toggle"
              :aria-expanded="closedOpen"
              @click="closedOpen = !closedOpen"
            >
              <ChevronDown v-if="closedOpen" :size="14" />
              <ChevronRight v-else :size="14" />
              {{ group.label }}
              <span>{{ groupedItems[group.status].length }}</span>
            </button>
            <h2 v-else class="bots-group-title">
              {{ group.label }}
              <span>{{ groupedItems[group.status].length }}</span>
            </h2>

            <template v-if="group.status !== 'CLOSED' || closedOpen">
              <div v-if="!groupedItems[group.status].length" class="bots-group-empty">无</div>
              <article
                v-for="item in groupedItems[group.status]"
                :key="item.item_id"
                class="bots-item"
              >
                <div class="bots-item-head">
                  <div>
                    <h3>{{ item.title }}</h3>
                    <p v-if="item.summary">{{ item.summary }}</p>
                    <p
                      v-if="item.status === 'CLOSED' && item.closed_reason"
                      class="bots-item-reason"
                    >
                      {{ closedLabel(item.closed_reason) }}
                    </p>
                  </div>
                  <button
                    v-if="item.run?.run_id"
                    type="button"
                    class="bots-text-button"
                    :aria-expanded="expandedItemId === item.item_id"
                    @click="toggleRun(item)"
                  >
                    {{ expandedItemId === item.item_id ? '收起过程' : '运行过程' }}
                  </button>
                </div>

                <p
                  v-if="item.status === 'NEEDS_YOU' && decisionExpired(item)"
                  class="bots-decision-note"
                  role="status"
                >
                  决策已过期，等待系统关闭后重新发起。
                </p>

                <div
                  v-if="
                    item.status === 'NEEDS_YOU' &&
                    !decisionExpired(item) &&
                    decisionKind(item) === 'question'
                  "
                  class="bots-decision bots-decision--question"
                >
                  <div
                    v-for="question in decisionQuestions(item)"
                    :key="question.question_id"
                    class="bots-question"
                  >
                    <div class="bots-question-head">
                      <p>
                        {{
                          question.multi_select
                            ? '多选题'
                            : question.options.length
                              ? '单选题'
                              : '问答题'
                        }}：
                        {{ question.question }}
                      </p>
                      <button
                        type="button"
                        class="bots-text-button"
                        :disabled="answeringId === item.item_id"
                        @click="toggleQuestionSkip(item.item_id, question.question_id)"
                      >
                        {{
                          isQuestionSkipped(item.item_id, question.question_id)
                            ? '取消跳过'
                            : '跳过'
                        }}
                      </button>
                    </div>
                    <label v-for="option in question.options" :key="option.key" class="bots-option">
                      <input
                        :type="question.multi_select ? 'checkbox' : 'radio'"
                        :name="`${item.item_id}-${question.question_id}`"
                        :checked="selectedOptions(item.item_id, question).includes(option.key)"
                        :disabled="answeringId === item.item_id"
                        @change="
                          toggleOption(item.item_id, question, option.key, $event.target.checked)
                        "
                      />
                      <span>{{ option.label }}</span>
                    </label>
                    <input
                      v-if="question.allow_other"
                      v-model="questionDraft(item.item_id, question.question_id).text"
                      type="text"
                      class="bots-other-input"
                      placeholder="其他（可选）"
                      :aria-label="`${question.question}的其他回答`"
                      :disabled="answeringId === item.item_id"
                    />
                  </div>
                  <button
                    type="button"
                    class="bots-primary-button"
                    :disabled="!questionAnswersReady(item) || answeringId === item.item_id"
                    @click="submitQuestion(item)"
                  >
                    <Loader2 v-if="answeringId === item.item_id" :size="14" class="spinning" />
                    提交回答
                  </button>
                </div>

                <div
                  v-else-if="
                    item.status === 'NEEDS_YOU' &&
                    !decisionExpired(item) &&
                    decisionKind(item) === 'approval'
                  "
                  class="bots-decision"
                >
                  <p>
                    {{ item.decision.tool?.name || '工具审批' }}
                  </p>
                  <small>
                    {{
                      item.decision.tool?.resource ||
                      item.decision.tool?.args_preview ||
                      '允许 Bot 执行这一步？'
                    }}
                  </small>
                  <div class="bots-decision-actions">
                    <button
                      type="button"
                      class="bots-secondary-button"
                      :disabled="Boolean(answeringId)"
                      @click="answer(item, { approved: false })"
                    >
                      拒绝
                    </button>
                    <button
                      type="button"
                      class="bots-primary-button"
                      :disabled="Boolean(answeringId)"
                      @click="answer(item, { approved: true })"
                    >
                      允许
                    </button>
                  </div>
                </div>

                <div
                  v-else-if="
                    item.status === 'NEEDS_YOU' &&
                    !decisionExpired(item) &&
                    decisionKind(item) === 'proposal'
                  "
                  class="bots-decision"
                >
                  <p>
                    {{ proposalSummary(item) }}
                  </p>
                  <a
                    v-if="proposalHref(item)"
                    :href="proposalHref(item)"
                    class="bots-inline-link"
                    >去审批</a
                  >
                </div>

                <button
                  v-if="
                    instance.can_manage === true &&
                    item.status === 'CLOSED' &&
                    ['failed', 'expired'].includes(item.closed_reason)
                  "
                  type="button"
                  class="bots-text-button bots-rerun"
                  :disabled="Boolean(rerunningId)"
                  @click="rerun(item)"
                >
                  <Loader2 v-if="rerunningId === item.item_id" :size="13" class="spinning" />
                  <RotateCcw v-else :size="13" />
                  重新发起
                </button>

                <div v-if="expandedItemId === item.item_id" class="bots-run-detail">
                  <p v-if="runDetail[item.item_id]?.loading" role="status">
                    <Loader2 :size="13" class="spinning" />
                    正在读取运行过程…
                  </p>
                  <p
                    v-else-if="runDetail[item.item_id]?.error"
                    class="bots-inline-error"
                    role="alert"
                  >
                    {{ runDetail[item.item_id].error }}
                  </p>
                  <template v-else>
                    <ol v-if="runDetail[item.item_id]?.events.length" class="bots-run-events">
                      <li
                        v-for="event in runDetail[item.item_id].events.slice(-20)"
                        :key="`${event.seq}-${event.type}`"
                      >
                        <strong>{{ event.type }}</strong>
                        {{ eventSummary(event) }}
                      </li>
                    </ol>
                    <p v-else>暂无运行事件。</p>
                    <div
                      v-if="runDetail[item.item_id]?.item.evidence_refs?.length"
                      class="bots-evidence"
                    >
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
      </template>
    </div>
  </main>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute } from 'vue-router'
import { Bot, ChevronDown, ChevronRight, Loader2, RefreshCw, RotateCcw, Send } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'

const route = useRoute()
const botsStore = useBotsStore()
const {
  isLoading: instancesLoading,
  hasLoaded: instancesLoaded,
  error: instancesError
} = storeToRefs(botsStore)

const instanceId = computed(() => String(route.params.instance_id || ''))
const instance = computed(() => botsStore.getInstance(instanceId.value))

const items = ref([])
const itemsLoading = ref(false)
const itemsError = ref('')
const intent = ref('')
const dispatching = ref(false)
const actionError = ref('')
const answeringId = ref('')
const rerunningId = ref('')
const closedOpen = ref(false)
const expandedItemId = ref('')
const runDetail = reactive({})
const drafts = reactive({})
const skippedQuestions = reactive({})
let itemsRequestVersion = 0
let instanceGeneration = 0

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

const botName = (bot) => bot?.display?.name || bot?.bot_slug || 'Bot'
const visibilityLabel = (bot) => {
  if (bot.visibility === 'workspace') return '工作区'
  if (bot.visibility === 'team') return '团队'
  return '个人'
}
const statusLabel = (bot) =>
  ({
    ACTIVE: '可派发',
    PAUSED: '已暂停',
    INVALID: '实例失效',
    PENDING_BINDING: '等待接入'
  })[bot.status] || bot.status
const closedLabel = (reason) =>
  ({
    failed: '运行失败',
    expired: '决策已过期',
    completed: '已完成',
    cancelled: '已取消',
    dismissed: '已忽略'
  })[reason] || '已关闭'

const decisionKind = (item) => String(item.decision?.kind || '')
const decisionExpired = (item) => {
  const expiresAt = Date.parse(String(item.decision?.expires_at || ''))
  return Number.isFinite(expiresAt) && expiresAt <= Date.now()
}
const isQuestionSkipped = (itemId, questionId) =>
  Boolean(skippedQuestions[itemId]?.[questionId])
const toggleQuestionSkip = (itemId, questionId) => {
  if (!skippedQuestions[itemId]) skippedQuestions[itemId] = {}
  skippedQuestions[itemId][questionId] = !skippedQuestions[itemId][questionId]
}
const proposalSummary = (item) => {
  const proposal = item.decision?.proposal || {}
  return String(
    proposal.summary || item.decision?.summary || item.decision?.title || 'Bot 需要你审批一项提案'
  )
}
const proposalHref = (item) => String(item.decision?.proposal?.href || item.decision?.url || '')
const decisionQuestions = (item) =>
  (Array.isArray(item.decision?.questions) ? item.decision.questions : []).map(
    (question, index) => ({
      question_id: String(question.question_id || `q-${index + 1}`),
      question: String(question.question || ''),
      multi_select: Boolean(question.multi_select),
      allow_other: question.allow_other !== false,
      options: (Array.isArray(question.options) ? question.options : []).map((option) => ({
        key: String(option.key ?? option.value ?? option.label ?? ''),
        label: String(option.label ?? option.value ?? option.key ?? '')
      }))
    })
  )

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

const reloadInstances = () => {
  botsStore.loadInstances({ force: true }).catch(() => undefined)
}

const loadItems = async () => {
  if (!instanceId.value) {
    items.value = []
    return
  }
  const requestVersion = ++itemsRequestVersion
  const requestedInstanceId = instanceId.value
  itemsLoading.value = true
  itemsError.value = ''
  try {
    const response = await botApi.listItems(requestedInstanceId)
    if (requestVersion !== itemsRequestVersion || instanceId.value !== requestedInstanceId) return
    items.value = Array.isArray(response?.items) ? response.items : []
    const focused = items.value.find(
      (item) => item.item_id === String(route.query.item || '')
    )
    if (focused) void toggleRun(focused)
  } catch (error) {
    if (requestVersion !== itemsRequestVersion) return
    itemsError.value = error?.message || '无法读取事项'
  } finally {
    if (requestVersion === itemsRequestVersion) itemsLoading.value = false
  }
}

const dispatch = async () => {
  const text = intent.value.trim()
  if (!text || !instance.value || dispatching.value) return
  const requestedInstanceId = instance.value.instance_id
  const generation = instanceGeneration
  dispatching.value = true
  actionError.value = ''
  try {
    const item = await botApi.dispatch(requestedInstanceId, text)
    if (instanceId.value !== requestedInstanceId || generation !== instanceGeneration) return
    items.value = [item, ...items.value.filter((entry) => entry.item_id !== item.item_id)]
    intent.value = ''
    botsStore.refreshCounts().catch(() => undefined)
  } catch (error) {
    if (generation !== instanceGeneration) return
    actionError.value = error?.message || '派发失败，请重试'
  } finally {
    if (generation === instanceGeneration) dispatching.value = false
  }
}

const replaceItem = (updated) => {
  items.value = items.value.map((item) => (item.item_id === updated.item_id ? updated : item))
  if (runDetail[updated.item_id]) runDetail[updated.item_id].item = updated
}

const answer = async (item, payload) => {
  if (answeringId.value || item.instance_id !== instanceId.value) return
  const requestedInstanceId = instanceId.value
  const generation = instanceGeneration
  answeringId.value = item.item_id
  actionError.value = ''
  try {
    const updated = await botApi.answer(item.item_id, payload)
    if (instanceId.value !== requestedInstanceId || generation !== instanceGeneration) return
    replaceItem(updated)
    botsStore.refreshCounts().catch(() => undefined)
  } catch (error) {
    if (generation !== instanceGeneration) return
    actionError.value = error?.message || '回答未提交'
  } finally {
    if (generation === instanceGeneration) answeringId.value = ''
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

const rerun = async (item) => {
  if (rerunningId.value || item.instance_id !== instanceId.value) return
  const requestedInstanceId = instanceId.value
  const generation = instanceGeneration
  rerunningId.value = item.item_id
  actionError.value = ''
  try {
    const next = await botApi.rerun(item.item_id, item.intent || item.title)
    if (instanceId.value !== requestedInstanceId || generation !== instanceGeneration) return
    items.value = [next, ...items.value.filter((entry) => entry.item_id !== next.item_id)]
    botsStore.refreshCounts().catch(() => undefined)
  } catch (error) {
    if (generation !== instanceGeneration) return
    actionError.value = error?.message || '重新发起失败'
  } finally {
    if (generation === instanceGeneration) rerunningId.value = ''
  }
}

const eventSummary = (event) => {
  const payload = event.payload || {}
  return String(
    payload.summary ||
      payload.message ||
      payload.title ||
      payload.tool_name ||
      payload.status ||
      payload.to ||
      event.type
  )
}

const toggleRun = async (item) => {
  const requestedInstanceId = instanceId.value
  const generation = instanceGeneration
  if (expandedItemId.value === item.item_id) {
    expandedItemId.value = ''
    return
  }
  expandedItemId.value = item.item_id
  runDetail[item.item_id] = { item, events: [], loading: true, error: '' }
  try {
    const fresh = await botApi.getItem(item.item_id)
    const events = (await botApi.itemEvents(fresh.item_id)).events || []
    if (instanceId.value !== requestedInstanceId || generation !== instanceGeneration) return
    runDetail[item.item_id] = { item: fresh, events, loading: false, error: '' }
  } catch (error) {
    if (instanceId.value !== requestedInstanceId || generation !== instanceGeneration) return
    runDetail[item.item_id] = {
      item,
      events: [],
      loading: false,
      error: error?.message || '无法读取运行过程'
    }
  }
}

watch(
  instanceId,
  () => {
    itemsRequestVersion += 1
    instanceGeneration += 1
    items.value = []
    itemsLoading.value = false
    itemsError.value = ''
    intent.value = ''
    dispatching.value = false
    answeringId.value = ''
    rerunningId.value = ''
    actionError.value = ''
    closedOpen.value = false
    expandedItemId.value = ''
    Object.keys(runDetail).forEach((key) => delete runDetail[key])
    Object.keys(drafts).forEach((key) => delete drafts[key])
    Object.keys(skippedQuestions).forEach((key) => delete skippedQuestions[key])
  },
  { immediate: true }
)

watch(instanceId, () => void loadItems(), { immediate: true })

onMounted(() => {
  botsStore.loadInstances().catch(() => undefined)
})
</script>

<style scoped>
.bots-view {
  height: 100%;
  overflow-y: auto;
  background: var(--main-10);
  color: var(--color-text);
}

.bots-shell {
  width: min(960px, calc(100% - 32px));
  margin: 0 auto;
  padding: 28px 0 48px;
}

.bots-page-header,
.bots-bot-head,
.bots-item-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.bots-page-header h1 {
  margin: 2px 0 0;
  font-size: 20px;
  font-weight: 600;
}

.bots-eyebrow {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.bots-back-link,
.bots-inline-link {
  color: var(--main-color);
  font-size: 12px;
  text-decoration: none;
}

.bots-back-link:hover,
.bots-inline-link:hover {
  text-decoration: underline;
}

.bots-bot-head {
  margin-top: 20px;
  padding: 18px;
  border: 1px solid var(--gray-200);
  border-radius: 10px;
  background: var(--main-1);
  flex-wrap: wrap;
}

.bots-bot-identity {
  display: flex;
  min-width: 220px;
  flex: 1;
  align-items: center;
  gap: 10px;
}

.bots-bot-identity p {
  margin: 2px 0 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.bots-bot-avatar {
  display: inline-flex;
  width: 34px;
  height: 34px;
  align-items: center;
  justify-content: center;
  border-radius: 9px;
  background: var(--main-50);
  color: var(--main-color);
}

.bots-icon-button,
.bots-text-button,
.bots-secondary-button,
.bots-primary-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  border-radius: 7px;
  cursor: pointer;
  font-size: 12px;
}

.bots-icon-button {
  width: 32px;
  height: 32px;
  border: 0;
  background: transparent;
  color: var(--color-text-secondary);
}

.bots-icon-button:hover {
  background: var(--gray-100);
}

.bots-dispatch {
  display: flex;
  width: 100%;
  align-items: flex-end;
  gap: 8px;
}

.bots-dispatch textarea,
.bots-other-input {
  width: 100%;
  border: 1px solid var(--gray-300);
  border-radius: 7px;
  background: var(--main-1);
  color: var(--color-text);
  font: inherit;
}

.bots-dispatch textarea {
  min-height: 44px;
  flex: 1;
  padding: 9px 10px;
  resize: vertical;
}

.bots-primary-button {
  min-height: 34px;
  padding: 0 12px;
  border: 0;
  background: var(--main-color);
  color: var(--main-0);
}

.bots-secondary-button {
  min-height: 34px;
  padding: 0 12px;
  border: 1px solid var(--gray-300);
  background: var(--main-1);
  color: var(--color-text);
}

.bots-primary-button:disabled,
.bots-secondary-button:disabled,
.bots-text-button:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

.bots-text-button {
  min-height: 26px;
  padding: 0 4px;
  border: 0;
  background: transparent;
  color: var(--main-color);
}

.bots-inline-note,
.bots-inline-error {
  width: 100%;
  margin: 0;
  font-size: 11px;
}

.bots-inline-note {
  color: var(--color-warning-700);
}

.bots-inline-error {
  color: var(--color-error-700);
}

.bots-state,
.bots-empty {
  display: flex;
  min-height: 180px;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: center;
}

.bots-state--error {
  flex-direction: column;
  color: var(--color-error-700);
}

.bots-state button {
  border: 0;
  background: transparent;
  color: var(--main-color);
  cursor: pointer;
  text-decoration: underline;
}

.bots-empty {
  flex-direction: column;
  margin-top: 20px;
  border: 1px dashed var(--gray-300);
  border-radius: 10px;
}

.bots-empty h2,
.bots-empty p {
  margin: 0;
}

.bots-empty p {
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.bots-groups {
  display: flex;
  flex-direction: column;
  gap: 18px;
  margin-top: 20px;
}

.bots-group-title,
.bots-group-toggle {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 6px;
  padding: 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 600;
}

.bots-group-title span,
.bots-group-toggle span {
  color: var(--color-text-tertiary);
  font-weight: 400;
}

.bots-group-toggle {
  border: 0;
  background: transparent;
  cursor: pointer;
}

.bots-group-empty {
  padding: 10px 0;
  border-top: 1px solid var(--gray-200);
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.bots-item {
  padding: 12px 0;
  border-top: 1px solid var(--gray-200);
}

.bots-item h3,
.bots-item p {
  margin: 0;
}

.bots-item h3 {
  font-size: 13px;
  font-weight: 500;
}

.bots-item p {
  margin-top: 4px;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.55;
}

.bots-item .bots-item-reason {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.bots-decision {
  margin-top: 10px;
  padding: 10px;
  border: 1px solid var(--gray-200);
  border-radius: 8px;
  background: var(--gray-25);
}

.bots-decision-note {
  margin: 10px 0 0;
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 11px;
}

.bots-decision small {
  display: block;
  margin-top: 4px;
  color: var(--color-text-tertiary);
  overflow-wrap: anywhere;
}

.bots-decision-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 10px;
}

.bots-question + .bots-question {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--gray-200);
}

.bots-question-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.bots-question-head p {
  margin: 0;
}

.bots-question-head .bots-text-button {
  min-height: 22px;
  flex: 0 0 auto;
}

.bots-option {
  display: flex;
  align-items: center;
  gap: 7px;
  min-height: 28px;
  color: var(--color-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.bots-other-input {
  min-height: 32px;
  margin-top: 4px;
  padding: 0 8px;
}

.bots-decision--question > .bots-primary-button {
  margin-top: 10px;
}

.bots-rerun {
  margin-top: 6px;
}

.bots-run-detail {
  margin-top: 10px;
  padding-left: 12px;
  border-left: 2px solid var(--gray-200);
  color: var(--color-text-secondary);
  font-size: 11px;
}

.bots-run-detail > p {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
}

.bots-run-events {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin: 0;
  padding-left: 18px;
}

.bots-run-events strong {
  margin-right: 5px;
  color: var(--color-text);
  font-weight: 500;
}

.bots-evidence {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 10px;
}

.bots-evidence span {
  width: 100%;
  color: var(--color-text);
  font-weight: 500;
}

.bots-evidence code {
  max-width: 100%;
  padding: 2px 5px;
  border-radius: 4px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
  animation: bots-spin 0.9s linear infinite;
}

@keyframes bots-spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .bots-shell {
    width: min(100% - 20px, 960px);
    padding-top: 18px;
  }

  .bots-bot-head {
    padding: 14px;
  }

  .bots-dispatch {
    align-items: stretch;
    flex-direction: column;
  }

  .bots-primary-button {
    min-height: 40px;
  }
}
</style>
