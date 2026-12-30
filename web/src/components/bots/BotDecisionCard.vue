<template>
  <div v-if="item.status === 'NEEDS_YOU'" class="decision-card">
    <p v-if="expired" class="decision-expired" role="status">
      决策已过期，等待系统关闭后重新发起。
    </p>

    <p v-else-if="!canAnswer" class="decision-blocked" role="status">
      该决策只允许发起本次运行的用户处理。
    </p>

    <template v-else-if="decisionKind === 'question'">
      <div v-for="question in questions" :key="question.question_id" class="question">
        <div class="question-head">
          <p>
            {{
              question.multi_select ? '多选题' : question.options.length ? '单选题' : '问答题'
            }}：{{ question.question }}
          </p>
          <button
            type="button"
            class="text-btn"
            :disabled="busy"
            @click="toggleQuestionSkip(question.question_id)"
          >
            {{ skipped[question.question_id] ? '取消跳过' : '跳过' }}
          </button>
        </div>
        <label v-for="option in question.options" :key="option.key" class="option">
          <input
            :type="question.multi_select ? 'checkbox' : 'radio'"
            :name="`${item.item_id}-${question.question_id}`"
            :checked="selectedOptions(question).includes(option.key)"
            :disabled="busy"
            @change="toggleOption(question, option.key, $event.target.checked)"
          />
          <span>{{ option.label }}</span>
        </label>
        <input
          v-if="question.allow_other"
          v-model="drafts[question.question_id].text"
          type="text"
          class="other-input"
          placeholder="其他（可选）"
          :aria-label="`${question.question}的其他回答`"
          :disabled="busy"
        />
      </div>
      <button
        type="button"
        class="primary-btn"
        :disabled="!answersReady || busy"
        @click="submitQuestion"
      >
        <Loader2 v-if="busy" :size="14" class="spinning" />
        提交回答
      </button>
    </template>

    <template v-else-if="decisionKind === 'approval'">
      <p class="decision-title">{{ item.decision?.tool?.name || '工具审批' }}</p>
      <small>
        {{
          item.decision?.tool?.resource ||
          item.decision?.tool?.args_preview ||
          '允许 Bot 执行这一步？'
        }}
      </small>
      <div class="decision-actions">
        <button type="button" class="btn" :disabled="busy" @click="answer({ approved: false })">
          拒绝
        </button>
        <button
          type="button"
          class="primary-btn"
          :disabled="busy"
          @click="answer({ approved: true })"
        >
          <Loader2 v-if="busy" :size="14" class="spinning" />
          允许
        </button>
      </div>
    </template>

    <template v-else-if="decisionKind === 'proposal'">
      <p class="decision-title">需要你审批一项提案</p>
      <p>{{ proposalSummary }}</p>
      <a v-if="proposalHref" :href="proposalHref" class="inline-link">去审批</a>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Loader2 } from '@lucide/vue'
import {
  decisionExpiryDelay,
  decisionFingerprint,
  isDecisionExpired
} from '@/utils/botItemState'

const props = defineProps({
  item: { type: Object, required: true },
  busy: { type: Boolean, default: false }
})
const emit = defineEmits(['answer'])

const drafts = reactive({})
const skipped = reactive({})
const now = ref(Date.now())
let expiryTimer = null

const canAnswer = computed(() => props.item.decision?.can_answer !== false)
const decisionKind = computed(() => String(props.item.decision?.kind || ''))
const expired = computed(() => isDecisionExpired(props.item.decision, now.value))
const fingerprint = computed(() => decisionFingerprint(props.item))
const questions = computed(() =>
  (Array.isArray(props.item.decision?.questions) ? props.item.decision.questions : []).map(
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
)
const proposal = computed(() => props.item.decision?.proposal || {})
const proposalSummary = computed(() =>
  String(
    proposal.value.summary ||
      props.item.decision?.summary ||
      props.item.decision?.title ||
      'Bot 需要你审批一项提案'
  )
)
const proposalHref = computed(() => {
  const value = String(proposal.value.href || props.item.decision?.url || '').trim()
  if (!value) return ''
  if (value.startsWith('/') || /^https?:\/\//i.test(value)) return value
  return ''
})
const answersReady = computed(() =>
  questions.value.every((question) => {
    if (skipped[question.question_id]) return true
    const value = answerFor(question)
    return Array.isArray(value) ? value.length > 0 : Boolean(value)
  })
)

const ensureDraft = (questionId) => {
  if (!drafts[questionId]) drafts[questionId] = { selected: [], text: '' }
  return drafts[questionId]
}

const selectedOptions = (question) => ensureDraft(question.question_id).selected

const toggleOption = (question, key, checked) => {
  const draft = ensureDraft(question.question_id)
  if (question.multi_select) {
    draft.selected = checked
      ? Array.from(new Set([...draft.selected, key]))
      : draft.selected.filter((value) => value !== key)
  } else {
    draft.selected = checked ? [key] : []
  }
}

const toggleQuestionSkip = (questionId) => {
  skipped[questionId] = !skipped[questionId]
}

const answerFor = (question) => {
  const draft = ensureDraft(question.question_id)
  const text = draft.text.trim()
  if (question.options.length && question.allow_other && text) {
    return { type: 'other', text, selected: [...draft.selected] }
  }
  if (!question.options.length) return text
  if (question.multi_select) return [...draft.selected]
  return draft.selected[0] || ''
}

const submitQuestion = () => {
  if (isDecisionExpired(props.item.decision, Date.now()) || !answersReady.value) return
  const answers = {}
  for (const question of questions.value) {
    if (skipped[question.question_id]) continue
    answers[question.question_id] = answerFor(question)
  }
  emit('answer', { answers })
}

const answer = (payload) => {
  if (isDecisionExpired(props.item.decision, Date.now())) return
  emit('answer', payload)
}

const resetQuestionDrafts = () => {
  Object.keys(drafts).forEach((key) => delete drafts[key])
  Object.keys(skipped).forEach((key) => delete skipped[key])
  questions.value.forEach((question) => ensureDraft(question.question_id))
}

const clearExpiryTimer = () => {
  if (expiryTimer) {
    clearTimeout(expiryTimer)
    expiryTimer = null
  }
}

const scheduleExpiry = () => {
  clearExpiryTimer()
  const delay = decisionExpiryDelay(props.item.decision, Date.now())
  if (delay === null) return
  expiryTimer = setTimeout(() => {
    expiryTimer = null
    now.value = Date.now()
    if (!isDecisionExpired(props.item.decision, now.value)) scheduleExpiry()
  }, delay + 50)
}

watch(
  fingerprint,
  () => {
    now.value = Date.now()
    scheduleExpiry()
    resetQuestionDrafts()
  },
  { immediate: true }
)

onBeforeUnmount(clearExpiryTimer)
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.decision-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-50);
}

.decision-card p {
  margin: 0;
  line-height: 1.55;
}

.decision-title {
  color: var(--color-text);
  font-size: 12px;
  font-weight: 500;
}

.decision-blocked {
  color: var(--color-text-secondary);
  font-size: 12px;
}

.decision-expired {
  padding: 2px 0;
  color: var(--color-warning-700);
  font-size: 12px;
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

.question-head p {
  color: var(--color-text);
  font-size: 12px;
}

.option {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
}

.other-input {
  min-height: 30px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.decision-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.btn,
.primary-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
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
.primary-btn:disabled,
.text-btn:disabled {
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

.inline-link {
  color: var(--main-color);
  font-size: 12px;
  text-decoration: none;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media @phone-layout {
  .other-input {
    min-height: @touch-target;
    font-size: 16px;
  }

  .btn,
  .primary-btn {
    min-height: @touch-target;
  }
}
</style>
