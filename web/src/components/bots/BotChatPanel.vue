<template>
  <section class="chat-panel" aria-label="与 Bot 的主对话">
    <p class="sr-only" role="status" aria-live="polite">{{ statusAnnouncement }}</p>
    <div ref="scroller" class="chat-scroll">
      <div v-if="loading && !items.length" class="chat-state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在读取对话…
      </div>
      <div v-else-if="loadError && !items.length" class="chat-state chat-state--error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" class="text-btn" @click="loadChat">重试</button>
      </div>
      <div v-else-if="!items.length" class="chat-empty">
        <BotAvatar :avatar="instance.display?.avatar" :name="botName" :size="48" />
        <div>
          <h2>还没有交给它的事。</h2>
          <p>从一件反复出现、能说清结果的小事开始。建议只会填入任务，不会直接派发。</p>
          <div v-if="entryHints.length" class="hint-list">
            <button
              v-for="hint in entryHints"
              :key="hint"
              type="button"
              class="hint-chip"
              @click="fillTask(hint)"
            >
              试试：{{ hint }}
            </button>
          </div>
          <small>完成标准可以稍后再写，但写清会更便于验收。</small>
        </div>
      </div>

      <ol v-else class="chat-thread">
        <li v-for="item in items" :key="item.item_id" class="chat-turn">
          <div class="user-turn">
            <div class="user-message">{{ item.intent || item.title }}</div>
            <time :datetime="item.created_at">{{ formatTime(item.created_at) }}</time>
          </div>

          <div class="assistant-turn">
            <BotAvatar :avatar="instance.display?.avatar" :name="botName" :size="26" />
            <div class="assistant-copy">
              <div class="assistant-meta">
                <span>{{ botName }}</span>
                <span class="reply-status" :class="`reply-status--${botChatMessage(item).tone}`">
                  {{ botChatMessage(item).label }}
                </span>
              </div>

              <div v-if="botChatShouldPoll([item])" class="working-line" role="status">
                <span class="working-dots" aria-hidden="true"> <i></i><i></i><i></i> </span>
                正在处理，过程记录可在右侧查看
              </div>

              <template v-else>
                <p class="assistant-message">{{ botChatMessage(item).text }}</p>
                <details v-if="botChatMessage(item).detail" class="reply-detail">
                  <summary>展开完整回复</summary>
                  <div class="detail-body">{{ botChatMessage(item).detail }}</div>
                </details>
              </template>

              <BotDecisionCard
                v-if="item.status === 'NEEDS_YOU'"
                :item="item"
                :busy="answeringId === item.item_id"
                @answer="submitAnswer(item, $event)"
              />

              <div class="turn-actions">
                <button
                  v-if="item.run?.run_id"
                  type="button"
                  class="text-btn"
                  @click="emit('open-item', item.item_id)"
                >
                  查看事项与过程
                </button>
              </div>
            </div>
          </div>
        </li>
      </ol>
    </div>

    <form class="composer" @submit.prevent="send">
      <p v-if="syncWarning" class="sync-warning" role="status">
        <span>{{ syncWarning }}</span>
        <button type="button" class="text-btn" @click="loadChat({ quiet: true })">重试</button>
      </p>
      <p
        v-if="dispatchNotice"
        class="dispatch-notice"
        :class="`dispatch-notice--${dispatchNotice.tone}`"
        :role="dispatchNotice.tone === 'danger' ? 'alert' : 'status'"
      >
        {{ dispatchNotice.message }}
      </p>
      <p v-if="actionError" class="composer-error" role="alert">
        {{ actionError }}
      </p>
      <div class="composer-box" :class="{ 'is-disabled': !instanceActive }">
        <label for="bot-chat-message" class="composer-label">交给它一件事</label>
        <textarea
          id="bot-chat-message"
          ref="composerInput"
          v-model="draft"
          rows="1"
          maxlength="4000"
          :placeholder="
            instanceActive ? '例如：检查本周课题进度，并列出需要我处理的风险' : '当前实例不可用'
          "
          :disabled="!instanceActive"
          @input="resizeComposer"
          @keydown.enter.exact="handleEnter"
        />
        <div class="composer-toolbar">
          <button
            type="button"
            class="criterion-toggle"
            :aria-expanded="showCriterion"
            :disabled="!instanceActive"
            @click="showCriterion = !showCriterion"
          >
            <ChevronDown :size="14" :class="{ rotated: showCriterion }" aria-hidden="true" />
            完成标准
            <span v-if="doneMeans.trim()">已填写</span>
          </button>
          <span v-if="draft.length > 3600" class="message-count"> {{ draft.length }} / 4000 </span>
          <span class="toolbar-spacer"></span>
          <span v-if="composerState.disabled" class="composer-hint">
            {{ composerState.reason }}
          </span>
          <button type="submit" class="send-btn" :disabled="sendDisabled" aria-label="发送消息">
            <Loader2 v-if="sending" :size="15" class="spinning" />
            <ArrowUp v-else :size="15" />
          </button>
        </div>
        <div v-if="showCriterion" class="criterion-field">
          <label for="bot-chat-criterion" class="criterion-label">怎样才算完成？（可选）</label>
          <textarea
            id="bot-chat-criterion"
            v-model="doneMeans"
            rows="1"
            maxlength="2000"
            placeholder="写清结果或验收方式，Bot 完成时会按此核对"
            :disabled="!instanceActive"
          />
        </div>
      </div>
      <p v-if="!instanceActive" class="composer-blocked">
        {{ statusNote }}
      </p>
    </form>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowUp, ChevronDown, Loader2 } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotDecisionCard from '@/components/bots/BotDecisionCard.vue'
import { botApi } from '@/apis/bot_api'
import { useVisiblePolling } from '@/composables/useVisiblePolling'
import { botChatComposerState, botChatMessage, botChatShouldPoll } from '@/utils/botChat'
import { botDispatchReceipt, botEntryHints, botIsArchived, botStatusDetail } from '@/utils/botPresentation'

const props = defineProps({
  instance: { type: Object, required: true }
})
const emit = defineEmits(['changed', 'open-item'])

const scroller = ref(null)
const composerInput = ref(null)
const items = ref([])
const loading = ref(false)
const loadError = ref('')
const syncWarning = ref('')
const draft = ref('')
const doneMeans = ref('')
const showCriterion = ref(false)
const sending = ref(false)
const answeringId = ref('')
const actionError = ref('')
const dispatchNotice = ref(null)
const statusAnnouncement = ref('')
let requestVersion = 0
let pollTimer = null
let polling = false
let disposed = false

const botName = computed(() => props.instance.display?.name || props.instance.bot_slug || 'Bot')
const instanceActive = computed(
  () => props.instance.status === 'ACTIVE' && !botIsArchived(props.instance)
)
const entryHints = computed(() => botEntryHints(props.instance))
const composerState = computed(() => botChatComposerState(items.value))
const sendDisabled = computed(
  () =>
    !instanceActive.value || sending.value || !draft.value.trim() || composerState.value.disabled
)
const statusNote = computed(() => `${botStatusDetail(props.instance)}。`)

const formatTime = (value) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

const isNearBottom = () => {
  const element = scroller.value
  if (!element) return true
  return element.scrollHeight - element.scrollTop - element.clientHeight < 120
}

const scrollToBottom = async ({ smooth = false } = {}) => {
  await nextTick()
  const element = scroller.value
  if (!element) return
  const reducedMotion =
    typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  element.scrollTo({
    top: element.scrollHeight,
    behavior: smooth && !reducedMotion ? 'smooth' : 'auto'
  })
}

const stopPolling = () => {
  if (pollTimer) clearTimeout(pollTimer)
  pollTimer = null
}

const replaceItem = (updated, { keepBottom = true } = {}) => {
  const index = items.value.findIndex((item) => item.item_id === updated.item_id)
  if (index < 0) return false
  const previous = items.value[index]
  if (JSON.stringify(previous) === JSON.stringify(updated)) return false
  const stick = keepBottom && isNearBottom()
  items.value.splice(index, 1, updated)
  if (stick) void scrollToBottom()
  return true
}

const schedulePolling = () => {
  stopPolling()
  if (
    disposed ||
    polling ||
    !botChatShouldPoll(items.value) ||
    (typeof document !== 'undefined' && document.visibilityState !== 'visible')
  ) {
    return
  }
  pollTimer = setTimeout(pollActiveItems, 1500)
}

const pollActiveItems = async () => {
  if (
    disposed ||
    polling ||
    (typeof document !== 'undefined' && document.visibilityState !== 'visible')
  ) {
    return
  }
  polling = true
  let changed = false
  try {
    const active = items.value.filter((item) => botChatShouldPoll([item]))
    for (const item of active) {
      try {
        const fresh = await botApi.getItem(item.item_id)
        changed = replaceItem(fresh) || changed
      } catch {
        // 单次轮询失败不打断对话；下一次仍按运行事实继续读取。
      }
    }
    if (changed) emit('changed')
    if (changed && !botChatShouldPoll(items.value)) {
      const last = items.value[items.value.length - 1]
      statusAnnouncement.value = last?.status === 'NEEDS_YOU' ? 'Bot 需要你处理。' : 'Bot 已回复。'
    }
  } finally {
    polling = false
    schedulePolling()
  }
}

const loadChat = async ({ quiet = false } = {}) => {
  const version = ++requestVersion
  const nearBottom = isNearBottom()
  const previousScrollTop = scroller.value?.scrollTop ?? 0
  if (!quiet) {
    loading.value = true
    loadError.value = ''
  }
  try {
    const response = await botApi.listChat(props.instance.instance_id, 50)
    if (version !== requestVersion) return
    items.value = Array.isArray(response?.items) ? response.items : []
    loadError.value = ''
    syncWarning.value = ''
    await nextTick()
    if (quiet) {
      if (nearBottom) await scrollToBottom()
      else if (scroller.value) scroller.value.scrollTop = previousScrollTop
    } else {
      await scrollToBottom()
    }
    schedulePolling()
  } catch (failure) {
    if (version !== requestVersion) return
    const detail = failure?.response?.data?.detail?.message || failure?.response?.data?.message
    if (quiet && items.value.length) {
      syncWarning.value = '对话更新暂时中断，稍后会自动重试。'
    } else {
      loadError.value = detail || failure?.message || '无法读取主对话'
    }
  } finally {
    if (version === requestVersion) loading.value = false
  }
}

useVisiblePolling(() => loadChat({ quiet: true }), {
  intervalMs: 15000,
  enabled: () => Boolean(props.instance?.instance_id)
})

/** 把空态建议只填入任务输入框，不自动发送。 */
const fillTask = async (hint) => {
  draft.value = hint
  actionError.value = ''
  dispatchNotice.value = null
  await nextTick()
  const input = composerInput.value
  if (!input) return
  input.focus()
  input.style.height = 'auto'
  input.style.height = `${Math.min(input.scrollHeight, 144)}px`
}

const resizeComposer = (event) => {
  const input = event.target
  input.style.height = 'auto'
  input.style.height = `${Math.min(input.scrollHeight, 144)}px`
}

const resetComposerHeight = async () => {
  await nextTick()
  if (composerInput.value) composerInput.value.style.height = 'auto'
}

const handleEnter = (event) => {
  if (event.isComposing) return
  event.preventDefault()
  void send()
}

const send = async () => {
  if (sendDisabled.value) return
  const intent = draft.value.trim()
  if (!intent) return
  sending.value = true
  actionError.value = ''
  dispatchNotice.value = null
  try {
    const item = await botApi.dispatch(
      props.instance.instance_id,
      intent,
      null,
      doneMeans.value.trim()
    )
    items.value = [...items.value, item]
    const receipt = botDispatchReceipt(item, botName.value)
    dispatchNotice.value = receipt
    statusAnnouncement.value = receipt.message
    if (!receipt.keepDraft) {
      draft.value = ''
      doneMeans.value = ''
      showCriterion.value = false
      await resetComposerHeight()
    }
    await scrollToBottom({ smooth: true })
    emit('changed')
    schedulePolling()
  } catch (failure) {
    actionError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '消息没有发出，请保留内容后重试'
  } finally {
    sending.value = false
  }
}

const submitAnswer = async (item, payload) => {
  if (answeringId.value) return
  answeringId.value = item.item_id
  actionError.value = ''
  try {
    const updated = await botApi.answer(item.item_id, payload)
    replaceItem(updated)
    emit('changed')
    statusAnnouncement.value = '回答已提交，Bot 正在继续处理。'
    schedulePolling()
  } catch (failure) {
    actionError.value =
      failure?.response?.data?.detail?.message || failure?.message || '回答未提交，请重试'
  } finally {
    answeringId.value = ''
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    stopPolling()
    items.value = []
    actionError.value = ''
    dispatchNotice.value = null
    syncWarning.value = ''
    draft.value = ''
    doneMeans.value = ''
    showCriterion.value = false
    void loadChat()
  }
)

onMounted(() => loadChat())
onUnmounted(() => {
  disposed = true
  stopPolling()
})

defineExpose({
  reload: () => loadChat({ quiet: true }),
  fillTask
})
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.chat-panel {
  display: flex;
  min-width: 0;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  background: var(--gray-0);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.chat-scroll {
  min-height: 0;
  flex: 1;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-gutter: stable;
}

.chat-state,
.chat-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  min-height: 100%;
  padding: 40px 24px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: center;
}

.chat-state--error {
  flex-wrap: wrap;
  color: var(--color-error-700);
}

.chat-empty {
  color: var(--color-text-secondary);
}

.chat-empty > div {
  max-width: 440px;
  text-align: left;
}

.chat-empty h2 {
  margin: 2px 0 0;
  color: var(--color-text);
  font-family: var(--font-editorial);
  font-size: 20px;
  font-weight: 500;
  line-height: 1.4;
}

.chat-empty p {
  margin: 5px 0 0;
  line-height: 1.6;
}

.chat-empty small {
  display: block;
  margin-top: 7px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.hint-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.hint-chip {
  max-width: 100%;
  padding: 4px 9px;
  border: 1px solid var(--gray-200);
  border-radius: 999px;
  background: var(--gray-0);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 1.4;
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
}

.hint-chip:hover {
  background: var(--gray-50);
}

.chat-thread {
  display: flex;
  width: min(100%, 780px);
  flex-direction: column;
  gap: 28px;
  margin: 0 auto;
  padding: 28px 28px 36px;
  list-style: none;
}

.chat-turn {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.user-turn {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}

.user-message {
  max-width: min(82%, 560px);
  padding: 8px 12px;
  border-radius: 12px 12px 4px 12px;
  background: var(--gray-100);
  color: var(--color-text);
  font-size: 13px;
  line-height: 1.55;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.user-turn time {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.assistant-turn {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.assistant-copy {
  min-width: 0;
  flex: 1;
  padding-top: 1px;
}

.assistant-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 5px;
  color: var(--color-text-secondary);
  font-size: 11px;
}

.assistant-meta > span:first-child {
  color: var(--color-text);
  font-weight: 600;
}

.reply-status {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 17px;
}

.reply-status--success {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.reply-status--attention {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.reply-status--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.assistant-message {
  margin: 0;
  color: var(--color-text);
  font-size: 13px;
  line-height: 1.72;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.reply-detail {
  margin-top: 8px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.reply-detail summary {
  width: fit-content;
  color: var(--main-color);
  cursor: pointer;
}

.detail-body {
  margin-top: 8px;
  padding: 10px 0 0 12px;
  border-left: 2px solid var(--gray-150);
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.working-line {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.working-dots {
  display: inline-flex;
  gap: 3px;
}

.working-dots i {
  width: 4px;
  height: 4px;
  border-radius: 50%;
  background: var(--color-text-tertiary);
  animation: pulse 1.2s ease-in-out infinite;
}

.working-dots i:nth-child(2) {
  animation-delay: 0.16s;
}

.working-dots i:nth-child(3) {
  animation-delay: 0.32s;
}

.turn-actions {
  display: flex;
  gap: 10px;
  margin-top: 8px;
}

.text-btn {
  display: inline-flex;
  align-items: center;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 11px;
  cursor: pointer;
}

.composer {
  flex: 0 0 auto;
  padding: 12px 24px 18px;
  background: var(--gray-0);
}

.sync-warning,
.dispatch-notice {
  display: flex;
  width: min(100%, 780px);
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 0 auto 7px;
  padding: 7px 9px;
  border-radius: 7px;
  font-size: 11px;
}

.sync-warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.dispatch-notice {
  background: var(--gray-50);
  color: var(--color-text-secondary);
}

.dispatch-notice--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.dispatch-notice--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.composer-box {
  width: min(100%, 780px);
  margin: 0 auto;
  padding: 10px 10px 8px 12px;
  border: 1px solid var(--gray-200);
  border-radius: 12px;
  background: var(--gray-0);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.03);
  transition:
    border-color 0.15s ease,
    box-shadow 0.15s ease;
}

.composer-box:focus-within {
  border-color: var(--main-300);
  box-shadow: 0 0 0 2px var(--main-30);
}

.composer-box.is-disabled {
  background: var(--gray-50);
}

.composer-box > textarea {
  width: 100%;
  min-height: 30px;
  max-height: 144px;
  padding: 2px 2px 6px;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--color-text);
  font-family: inherit;
  font-size: 13px;
  line-height: 1.55;
  resize: none;
}

.composer-box > textarea::placeholder {
  color: var(--color-text-tertiary);
}

.composer-label {
  display: block;
  margin-bottom: 4px;
  color: var(--color-text-secondary);
  font-size: 10px;
  font-weight: 500;
}

.composer-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 28px;
}

.criterion-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.criterion-toggle:hover {
  background: var(--gray-100);
  color: var(--color-text);
}

.criterion-toggle span {
  color: var(--main-color);
}

.criterion-toggle svg {
  transition: transform 0.15s ease;
}

.criterion-toggle svg.rotated {
  transform: rotate(180deg);
}

.message-count,
.composer-hint {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.toolbar-spacer {
  flex: 1;
}

.send-btn {
  display: inline-grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 0;
  border-radius: 8px;
  background: var(--main-color);
  color: var(--main-0);
  cursor: pointer;
}

.send-btn:disabled {
  cursor: not-allowed;
  opacity: 0.38;
}

.criterion-field {
  margin-top: 4px;
  padding-top: 8px;
  border-top: 1px solid var(--gray-150);
}

.criterion-field textarea {
  width: 100%;
  min-height: 32px;
  padding: 5px 6px;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--color-text);
  font-family: inherit;
  font-size: 12px;
  line-height: 1.5;
  resize: none;
}

.criterion-label {
  display: block;
  margin-bottom: 4px;
  color: var(--color-text-secondary);
  font-size: 10px;
  font-weight: 500;
}

.composer-error,
.composer-blocked {
  width: min(100%, 780px);
  margin: 0 auto 7px;
  color: var(--color-error-700);
  font-size: 11px;
}

.composer-blocked {
  margin-top: 7px;
  color: var(--color-warning-700);
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes pulse {
  0%,
  100% {
    opacity: 0.35;
  }
  50% {
    opacity: 1;
  }
}

@media @phone-layout {
  .chat-thread {
    padding: 20px 16px 28px;
  }

  .user-message {
    max-width: 90%;
  }

  .composer {
    padding: 8px 10px 10px;
  }

  .composer-hint {
    display: none;
  }

  .composer-box > textarea,
  .criterion-field textarea {
    font-size: 16px;
  }

  .composer-toolbar {
    min-height: @touch-target;
  }

  .criterion-toggle {
    min-height: @touch-target;
    padding-right: 6px;
    padding-left: 6px;
  }

  .send-btn {
    width: @touch-target;
    height: @touch-target;
  }
}

@media (orientation: landscape) and (max-width: 1023.98px) and (max-height: 500px) {
  .composer {
    padding-top: 4px;
    padding-bottom: 4px;
  }

  .composer-box {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: end;
    column-gap: 6px;
  }

  .composer-label {
    display: none;
  }

  .composer-box > textarea {
    grid-column: 1;
    min-height: @touch-target;
    max-height: 72px;
  }

  .composer-toolbar {
    grid-column: 2;
  }

  .criterion-field {
    grid-column: 1 / -1;
  }
}

@media (prefers-reduced-motion: reduce) {
  .working-dots i,
  .spinning {
    animation: none;
  }
}
</style>
