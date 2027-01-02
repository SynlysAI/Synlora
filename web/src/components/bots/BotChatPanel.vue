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
          <h2>还没有事项</h2>
          <p>把任务交给它，运行结果会留在这里。</p>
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
                <span class="reply-status" :class="`reply-status--${replyOf(item).tone}`">
                  {{ replyOf(item).label }}
                </span>
              </div>

              <div v-if="botChatShouldPoll([item])" class="working-line" role="status">
                <span class="working-dots" aria-hidden="true"> <i></i><i></i><i></i> </span>
                正在处理，过程可在下方展开
              </div>

              <template v-else>
                <p v-if="replyOf(item).text" class="assistant-message">{{ replyOf(item).text }}</p>
                <p v-if="replyOf(item).conclusion" class="assistant-conclusion">
                  {{ replyOf(item).conclusion }}
                </p>

                <div
                  v-if="replyOf(item).body"
                  class="reply-body"
                  :class="{ 'is-collapsed': isBodyCollapsed(item.item_id) }"
                >
                  <MarkdownPreview
                    :content="bodyOf(item).text"
                    policy="bot"
                    code-copy
                    class="message-md"
                  />
                  <div
                    v-if="isBodyCollapsed(item.item_id)"
                    class="reply-fade"
                    aria-hidden="true"
                  ></div>
                </div>
                <p v-if="bodyOf(item).truncated" class="reply-truncated">
                  内容较长，此处只显示前 20000 字符。
                </p>

                <ul v-if="replyOf(item).findings.length" class="finding-list">
                  <li
                    v-for="finding in replyOf(item).findings"
                    :key="finding.key"
                    class="finding-card"
                  >
                    <div class="finding-head">
                      <strong>{{ finding.title }}</strong>
                      <span v-if="finding.categoryLabel" class="finding-category">
                        {{ finding.categoryLabel }}
                      </span>
                    </div>
                    <p v-if="finding.description" class="finding-description">
                      {{ finding.description }}
                    </p>
                    <ul v-if="finding.evidence.total" class="evidence-list">
                      <li
                        v-for="entry in finding.evidence.items"
                        :key="entry.key"
                        class="evidence-chip"
                        :title="entry.ref"
                      >
                        <span>{{ entry.label }}</span>
                        <span v-if="entry.shortId" class="evidence-id">{{ entry.shortId }}</span>
                      </li>
                    </ul>
                  </li>
                </ul>
                <section
                  v-else-if="replyOf(item).evidence?.total"
                  class="evidence"
                  aria-label="依据"
                >
                  <p class="evidence-title">依据 · {{ replyOf(item).evidence.total }}</p>
                  <ul class="evidence-list">
                    <li
                      v-for="entry in replyOf(item).evidence.items"
                      :key="entry.key"
                      class="evidence-chip"
                      :title="entry.ref"
                    >
                      <span>{{ entry.label }}</span>
                      <span v-if="entry.shortId" class="evidence-id">{{ entry.shortId }}</span>
                    </li>
                  </ul>
                </section>
                <div
                  v-if="replyOf(item).unverifiedPaths?.length"
                  class="unverified-paths"
                  role="note"
                >
                  <strong>以下路径尚未由文件服务确认，不能作为已交付产物打开：</strong>
                  <code v-for="path in replyOf(item).unverifiedPaths" :key="path">{{ path }}</code>
                </div>
                <BotArtifactList :artifacts="replyOf(item).artifacts" />
              </template>

              <BotDecisionCard
                v-if="item.status === 'NEEDS_YOU'"
                :item="item"
                :busy="answeringId === item.item_id"
                @answer="submitAnswer(item, $event)"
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

              <div v-if="processState[item.item_id]?.open" class="reply-process">
                <p v-if="processState[item.item_id].loading" class="process-note">正在读取过程…</p>
                <p
                  v-else-if="processState[item.item_id].error"
                  class="process-note process-note--error"
                >
                  {{ processState[item.item_id].error }}
                  <button type="button" class="text-btn" @click="loadProcess(item)">重试</button>
                </p>
                <BotTimeline
                  v-else
                  :item="item"
                  :events="processState[item.item_id].events"
                  :show-evidence="false"
                  :show-technical="false"
                />
              </div>

              <div class="turn-actions">
                <button
                  v-if="isBodyCollapsible(item.item_id)"
                  type="button"
                  class="text-btn"
                  @click="toggleBody(item.item_id)"
                >
                  {{ isBodyCollapsed(item.item_id) ? '展开完整回复' : '收起' }}
                </button>
                <button
                  v-if="item.run?.run_id"
                  type="button"
                  class="text-btn"
                  @click="toggleProcess(item)"
                >
                  {{ processState[item.item_id]?.open ? '收起过程' : '查看过程' }}
                </button>
                <button
                  v-if="replyOf(item).text || replyOf(item).body"
                  type="button"
                  class="text-btn"
                  @click="copyReply(item)"
                >
                  {{ copiedId === item.item_id ? '已复制' : '复制' }}
                </button>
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
        <component
          :is="dispatchForm.component"
          v-if="dispatchForm"
          v-model="dispatchState"
          :disabled="!instanceActive || sending"
        />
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
            :aria-expanded="showTaskBrief"
            :disabled="!instanceActive"
            @click="toggleTaskBrief"
          >
            <SlidersHorizontal :size="14" aria-hidden="true" />
            任务简报
            <span v-if="taskBriefSelectionCount">{{ taskBriefSelectionCount }} 项已选</span>
          </button>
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
        <section v-if="showTaskBrief" class="task-brief-panel" aria-label="任务简报目录表单">
          <div class="task-brief-head">
            <div>
              <strong>范围、目标、交付与写入边界</strong>
              <p>填写后可先核对解析结果；未选择的字段保持原派发行为。</p>
            </div>
            <button
              type="button"
              class="text-btn"
              :disabled="taskBriefLoading || !instanceActive"
              @click="refreshTaskBriefPreview"
            >
              {{ taskBriefLoading ? '正在核对…' : '核对当前选择' }}
            </button>
          </div>
          <p v-if="taskBriefError" class="inline-error" role="alert">
            {{ taskBriefError }}
            <button type="button" class="text-btn" @click="loadTaskBriefForm">重试</button>
          </p>
          <p v-if="taskBriefLoading && !taskBriefForm" class="brief-loading" role="status">
            <Loader2 :size="14" class="spinning" />
            正在读取任务目录…
          </p>
          <BotTaskBriefFields
            v-if="taskBriefForm"
            v-model="taskBriefDraft"
            :form="taskBriefForm"
            :preview="taskBriefPreview"
            :disabled="!instanceActive || sending"
            :include-params="!dispatchForm"
            @change="onTaskBriefChange"
          />
        </section>
      </div>
      <p v-if="!instanceActive" class="composer-blocked">
        {{ statusNote }}
      </p>
    </form>
  </section>
</template>

<script setup>
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { ArrowUp, ChevronDown, Loader2, SlidersHorizontal } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotArtifactList from '@/components/bots/BotArtifactList.vue'
import BotDecisionCard from '@/components/bots/BotDecisionCard.vue'
import BotProposalCard from '@/components/bots/BotProposalCard.vue'
import BotTaskBriefFields from '@/components/bots/BotTaskBriefFields.vue'
import BotTimeline from '@/components/bots/BotTimeline.vue'
import MarkdownPreview from '@/components/common/MarkdownPreview.vue'
import { botApi } from '@/apis/bot_api'
import { useVisiblePolling } from '@/composables/useVisiblePolling'
import { botChatComposerState, botChatMessage, botChatShouldPoll } from '@/utils/botChat'
import { prepareBotMarkdown } from '@/utils/botMarkdown'
import { botDisplayName } from '@/utils/bot_mentions'
import { botDispatchReceipt, botEntryHints, botIsArchived, botStatusDetail } from '@/utils/botPresentation'
import {
  mergeTaskBriefParams,
  taskBriefCollaboration,
  taskBriefDefaults,
  taskBriefGenericParams,
  taskBriefParams,
  taskBriefResolvePayload,
  taskBriefTouched
} from '@/utils/botTaskBrief'

const props = defineProps({
  instance: { type: Object, required: true },
  dispatchForm: { type: Object, default: null }
})
const emit = defineEmits(['changed', 'open-item'])

const scroller = ref(null)
const composerInput = ref(null)
const items = ref([])
const proposals = ref([])
const loading = ref(false)
const loadError = ref('')
const syncWarning = ref('')
const draft = ref('')
const dispatchState = ref(props.dispatchForm?.defaults?.() || {})
const showTaskBrief = ref(false)
const taskBriefForm = ref(null)
const taskBriefPreview = ref(null)
const taskBriefDraft = ref(taskBriefDefaults(null))
const taskBriefLoading = ref(false)
const taskBriefError = ref('')
const taskBriefDirty = ref(false)
const taskBriefCollaborationDirty = ref(false)
const doneMeans = ref('')
const showCriterion = ref(false)
const sending = ref(false)
const answeringId = ref('')
const proposalBusyId = ref('')
const actionError = ref('')
const dispatchNotice = ref(null)
const statusAnnouncement = ref('')
let requestVersion = 0
let proposalsVersion = 0
let taskBriefVersion = 0
let pollTimer = null
let polling = false
let disposed = false

const botName = computed(() => botDisplayName(props.instance))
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
const taskBriefSelectionCount = computed(() => {
  const current = taskBriefDraft.value
  return (
    (current?.scope?.relation_modes?.length || 0) +
    (current?.scope?.object_ids?.length || 0) +
    (current?.target ? 1 : 0) +
    (current?.delivery ? 1 : 0) +
    (current?.declared_capabilities?.length || 0)
  )
})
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
    // 提案刷新失败保留当前卡片，下一次可见轮询继续读取。
  }
}

const replaceProposal = (updated) => {
  if (!updated?.proposal_id) return
  proposals.value = proposals.value.map((proposal) =>
    proposal.proposal_id === updated.proposal_id ? updated : proposal
  )
}

// 正文超过这个长度才默认折叠，避免短回复被无意义的展开按钮打断阅读。
const BODY_COLLAPSE_LENGTH = 600

const expandedBodies = reactive({})
const processState = reactive({})
const copiedId = ref('')
let copyTimer = null

const replies = computed(() =>
  Object.fromEntries(items.value.map((item) => [item.item_id, botChatMessage(item)]))
)
const preparedBodies = computed(() =>
  Object.fromEntries(
    items.value
      .filter((item) => replies.value[item.item_id]?.body)
      .map((item) => [item.item_id, prepareBotMarkdown(replies.value[item.item_id].body)])
  )
)

const replyOf = (item) => replies.value[item.item_id] || botChatMessage(item)
const bodyOf = (item) => preparedBodies.value[item.item_id] || { text: '', truncated: false }
const isBodyCollapsible = (itemId) =>
  (preparedBodies.value[itemId]?.text.length || 0) > BODY_COLLAPSE_LENGTH
const isBodyCollapsed = (itemId) => isBodyCollapsible(itemId) && !expandedBodies[itemId]

const toggleBody = (itemId) => {
  expandedBodies[itemId] = !expandedBodies[itemId]
}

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

const lastEventSeq = (events) =>
  events.reduce((max, event) => Math.max(max, Number(event?.seq) || 0), 0)

const mergeEvents = (existing, incoming) => {
  const bySeq = new Map(existing.map((event) => [String(event.seq), event]))
  incoming.forEach((event) => bySeq.set(String(event.seq), event))
  return [...bySeq.values()].sort((left, right) => Number(left.seq) - Number(right.seq))
}

/** 读取某一轮的事项事件；增量刷新只取已读到的最后序号之后的事件。 */
const loadProcess = async (item, { incremental = false } = {}) => {
  const state = processState[item.item_id]
  if (!state) return
  const afterSeq = incremental ? lastEventSeq(state.events) : 0
  state.loading = !incremental
  state.error = ''
  try {
    const response = await botApi.itemEvents(item.item_id, {
      after_seq: afterSeq || undefined,
      tail: !incremental
    })
    const events = Array.isArray(response?.events) ? response.events : []
    state.events = incremental ? mergeEvents(state.events, events) : events
  } catch (failure) {
    state.error =
      failure?.response?.data?.detail?.message || failure?.message || '过程暂时不可用。'
  } finally {
    state.loading = false
  }
}

const toggleProcess = async (item) => {
  const state = processState[item.item_id]
  if (state?.open) {
    state.open = false
    state.auto = false
    return
  }
  processState[item.item_id] = { open: true, auto: false, loading: true, error: '', events: [] }
  await loadProcess(item)
}

/**
 * 让过程面板跟随运行事实：进行中的轮次默认展开并增量刷新，收敛后自动收起；
 * 用户手动展开的轮次保持不变。
 */
const syncProcessPanels = () => {
  items.value.forEach((item) => {
    const state = processState[item.item_id]
    const active = botChatShouldPoll([item]) && Boolean(item.run?.run_id)
    if (active) {
      if (!state) {
        processState[item.item_id] = { open: true, auto: true, loading: true, error: '', events: [] }
        void loadProcess(item)
      } else if (state.open) {
        void loadProcess(item, { incremental: true })
      }
      return
    }
    if (state?.auto) {
      state.open = false
      state.auto = false
    }
  })
}

const copyReply = async (item) => {
  const reply = replyOf(item)
  const content = reply.body || reply.text
  if (!content) return
  try {
    await navigator.clipboard.writeText(content)
    copiedId.value = item.item_id
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copiedId.value = ''
    }, 1500)
  } catch {
    actionError.value = '复制失败，请手动选择正文复制。'
  }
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
    if (changed) {
      emit('changed')
      syncProcessPanels()
    }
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
    void loadProposals(props.instance.instance_id)
    loadError.value = ''
    syncWarning.value = ''
    await nextTick()
    if (quiet) {
      if (nearBottom) await scrollToBottom()
      else if (scroller.value) scroller.value.scrollTop = previousScrollTop
    } else {
      await scrollToBottom()
    }
    syncProcessPanels()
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

const loadTaskBriefForm = async () => {
  const requestedId = props.instance.instance_id
  const version = ++taskBriefVersion
  taskBriefLoading.value = true
  taskBriefError.value = ''
  try {
    const response = await botApi.getTaskBriefForm(requestedId, { surface: 'dispatch' })
    if (
      version !== taskBriefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return
    }
    taskBriefForm.value = response
    taskBriefDraft.value = taskBriefDefaults(response)
    taskBriefPreview.value = response
    taskBriefDirty.value = false
    taskBriefCollaborationDirty.value = false
  } catch (failure) {
    if (
      version !== taskBriefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return
    }
    taskBriefError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '任务目录暂时无法读取'
  } finally {
    if (
      version === taskBriefVersion &&
      requestedId === props.instance.instance_id
    ) {
      taskBriefLoading.value = false
    }
  }
}

const toggleTaskBrief = () => {
  showTaskBrief.value = !showTaskBrief.value
  if (showTaskBrief.value && !taskBriefForm.value && !taskBriefLoading.value) {
    void loadTaskBriefForm()
  }
}

const onTaskBriefChange = (section) => {
  taskBriefDirty.value = true
  if (section !== 'time_window') {
    taskBriefCollaborationDirty.value = true
    taskBriefPreview.value = null
  }
}

const refreshTaskBriefPreview = async () => {
  if (!taskBriefForm.value || taskBriefLoading.value) return
  const requestedId = props.instance.instance_id
  const version = ++taskBriefVersion
  taskBriefLoading.value = true
  taskBriefError.value = ''
  try {
    const response = await botApi.resolveTaskBriefForm(
      requestedId,
      taskBriefResolvePayload(taskBriefDraft.value),
      { surface: 'dispatch' }
    )
    if (
      version !== taskBriefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return
    }
    if (response?.can_submit && response.selection?.params) {
      taskBriefDraft.value = {
        ...taskBriefDraft.value,
        params: { ...response.selection.params }
      }
    }
    taskBriefPreview.value = response
  } catch (failure) {
    if (
      version !== taskBriefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return
    }
    taskBriefError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '任务简报暂时无法核对'
  } finally {
    if (
      version === taskBriefVersion &&
      requestedId === props.instance.instance_id
    ) {
      taskBriefLoading.value = false
    }
  }
}

const send = async () => {
  if (sendDisabled.value) return
  const intent = draft.value.trim()
  if (!intent) return
  const dispatchPayload = props.dispatchForm?.build
    ? props.dispatchForm.build(dispatchState.value)
    : { params: null, error: '' }
  if (dispatchPayload.error) {
    actionError.value = dispatchPayload.error
    return
  }
  sending.value = true
  actionError.value = ''
  dispatchNotice.value = null
  try {
    let collaboration = null
    let taskBriefPreviewForSend = taskBriefPreview.value
    const briefTouched = taskBriefDirty.value && taskBriefTouched(taskBriefDraft.value)
    if (briefTouched) {
      const previewPayload = taskBriefCollaborationDirty.value
        ? taskBriefResolvePayload(taskBriefDraft.value)
        : { params: taskBriefParams(taskBriefDraft.value) }
      taskBriefPreviewForSend = await botApi.resolveTaskBriefForm(
        props.instance.instance_id,
        previewPayload,
        { surface: 'dispatch' }
      )
      taskBriefPreview.value = taskBriefPreviewForSend
      if (!taskBriefPreviewForSend?.can_submit) {
        const firstError = taskBriefPreviewForSend?.errors?.[0]
        actionError.value =
          firstError?.reason || '任务简报还有未解决的问题，请核对后再发送。'
        return
      }
      if (taskBriefPreviewForSend.selection?.params) {
        taskBriefDraft.value = {
          ...taskBriefDraft.value,
          params: { ...taskBriefPreviewForSend.selection.params }
        }
      }
      if (taskBriefCollaborationDirty.value) {
        collaboration = taskBriefCollaboration(
          taskBriefPreviewForSend,
          taskBriefDraft.value
        )
      }
    }
    const mergedParams = mergeTaskBriefParams(
      dispatchPayload.params,
      briefTouched
        ? taskBriefGenericParams(taskBriefDraft.value, {
            dedicatedForm: Boolean(props.dispatchForm)
          })
        : {}
    )
    if (mergedParams.error) {
      actionError.value = mergedParams.error
      return
    }
    const item = await botApi.dispatch(
      props.instance.instance_id,
      intent,
      mergedParams.params,
      doneMeans.value.trim(),
      collaboration
    )
    items.value = [...items.value, item]
    syncProcessPanels()
    const receipt = botDispatchReceipt(item, botName.value)
    dispatchNotice.value = receipt
    statusAnnouncement.value = receipt.message
    if (!receipt.keepDraft) {
      draft.value = ''
      doneMeans.value = ''
      if (props.dispatchForm?.reset) props.dispatchForm.reset(dispatchState.value)
      taskBriefDraft.value = taskBriefDefaults(taskBriefForm.value)
      taskBriefPreview.value = taskBriefForm.value
      taskBriefDirty.value = false
      taskBriefCollaborationDirty.value = false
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
    syncProcessPanels()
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

const acceptProposal = async (proposal, payload = {}) => {
  if (proposalBusyId.value) return
  proposalBusyId.value = proposal.proposal_id
  actionError.value = ''
  try {
    const response = await botApi.acceptProposal(proposal.proposal_id, payload)
    if (response?.proposal) replaceProposal(response.proposal)
    emit('changed')
    statusAnnouncement.value = '提案已接受，系统正在排队执行。'
    await loadProposals(props.instance.instance_id)
  } catch (failure) {
    actionError.value =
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
  actionError.value = ''
  try {
    replaceProposal(await botApi.rejectProposal(proposal.proposal_id))
    emit('changed')
    await loadProposals(props.instance.instance_id)
  } catch (failure) {
    actionError.value =
      failure?.response?.data?.detail?.message ||
      failure?.response?.data?.message ||
      failure?.message ||
      '提案拒绝失败'
  } finally {
    proposalBusyId.value = ''
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    stopPolling()
    items.value = []
    proposals.value = []
    proposalsVersion += 1
    actionError.value = ''
    dispatchNotice.value = null
    syncWarning.value = ''
    draft.value = ''
    doneMeans.value = ''
    dispatchState.value = props.dispatchForm?.defaults?.() || {}
    taskBriefVersion += 1
    showTaskBrief.value = false
    taskBriefForm.value = null
    taskBriefPreview.value = null
    taskBriefDraft.value = taskBriefDefaults(null)
    taskBriefLoading.value = false
    taskBriefError.value = ''
    taskBriefDirty.value = false
    taskBriefCollaborationDirty.value = false
    showCriterion.value = false
    void loadChat()
  }
)

watch(
  () => props.dispatchForm,
  (dispatchForm) => {
    dispatchState.value = dispatchForm?.defaults?.() || {}
  }
)

onMounted(() => loadChat())
onUnmounted(() => {
  disposed = true
  stopPolling()
  if (copyTimer) clearTimeout(copyTimer)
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

.assistant-conclusion {
  margin: 0 0 6px;
  color: var(--color-text);
  font-size: 13px;
  font-weight: 500;
  line-height: 1.6;
}

.unverified-paths {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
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

.reply-body {
  position: relative;
  color: var(--color-text);
  font-size: 14px;
  line-height: 1.7;

  &.is-collapsed {
    max-height: 420px;
    overflow: hidden;
  }

  :deep(.yk-markdown-preview) {
    font-size: 14px;
    line-height: 1.7;
  }

  :deep(table) {
    display: block;
    max-width: 100%;
    overflow-x: auto;
  }

  :deep(img) {
    max-width: 100%;
    height: auto;
  }
}

.reply-fade {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  height: 72px;
  background: linear-gradient(180deg, transparent, var(--gray-0));
  pointer-events: none;
}

.reply-truncated {
  margin: 6px 0 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.finding-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 10px 0 0;
  padding: 0;
  list-style: none;
}

.finding-card {
  padding: 9px 11px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-0);
}

.finding-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.finding-head strong {
  color: var(--color-text);
  font-size: 13px;
  font-weight: 600;
}

.finding-category {
  flex: none;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 16px;
}

.finding-description {
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.evidence {
  margin-top: 10px;
}

.evidence-title {
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 11px;
}

.evidence-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 6px 0 0;
  padding: 0;
  list-style: none;
}

.evidence-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  max-width: 100%;
  padding: 2px 6px;
  border: 1px solid var(--gray-150);
  border-radius: 5px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 10px;
}

.evidence-id {
  color: var(--color-text-tertiary);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.reply-process {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--gray-150);
}

.process-note {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.process-note--error {
  color: var(--color-error-700);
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

.task-brief-panel {
  display: grid;
  gap: 9px;
  max-height: min(56vh, 560px);
  margin-top: 6px;
  padding-top: 9px;
  overflow: auto;
  border-top: 1px solid var(--gray-150);
}

.task-brief-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.task-brief-head strong {
  color: var(--color-text);
  font-size: 12px;
  font-weight: 500;
}

.task-brief-head p {
  margin: 3px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.brief-loading {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 11px;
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

  .task-brief-head {
    flex-direction: column;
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

  .task-brief-panel {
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
