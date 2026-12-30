<template>
  <div class="bot-item-result" aria-live="polite">
    <p v-if="failure" class="bot-item-error" role="alert">读取 Bot 事项失败：{{ failure }}</p>
    <p v-else-if="missingItem" class="bot-item-error" role="alert">
      未返回 Bot 事项，请到常驻 Bot 页面确认。
    </p>
    <template v-else-if="item">
      <p class="bot-item-status" role="status">
        <span>{{ statusText }}</span>
        <RouterLink v-if="itemLink" :to="itemLink">查看事项</RouterLink>
      </p>
      <p v-if="error" class="bot-item-error" role="alert">{{ error }}</p>
      <BotDecisionCard v-if="pending" :item="item" :busy="busy" @answer="answer" />
    </template>
    <p v-else class="bot-item-status" role="status">正在读取 Bot 事项…</p>
  </div>
</template>

<script setup>
import { computed, inject, ref, watch } from 'vue'
import { botApi } from '@/apis/bot_api'
import BotDecisionCard from '@/components/bots/BotDecisionCard.vue'
import { isPendingBotDecision } from '@/utils/botThreadDecisions'
import { itemStatusLabel } from '@/utils/botPresentation'
import { getToolCallStatus, hasToolCallResult, parseToolCallResult } from '../toolRegistry'

const props = defineProps({
  toolCall: { type: Object, required: true },
  appearance: { type: String, default: 'card' },
  defaultExpanded: { type: Boolean, default: false }
})

const sharedItems = inject('botDecisionItems', null)
const getSession = inject('botDecisionSession', null)
const writeSharedItem = inject('writeBotDecisionItem', null)

const result = computed(() => {
  const parsed = parseToolCallResult(props.toolCall)
  return parsed && typeof parsed === 'object' ? parsed : null
})
const resultKey = computed(() => (result.value ? JSON.stringify(result.value) : ''))
const hasResult = computed(() => hasToolCallResult(props.toolCall))
const callStatus = computed(() => getToolCallStatus(props.toolCall))
const hasProjectedStatus = computed(() => typeof props.toolCall?.status === 'string')
const failure = computed(() => {
  const value = result.value
  if (callStatus.value === 'error') {
    return String(value?.message || value?.code || props.toolCall?.error_message || '本次调用失败')
  }
  if (hasResult.value && !value) return 'Bot 事项结果无法解析，请到常驻 Bot 页面确认。'
  if (callStatus.value === 'completed' && !hasResult.value) return '本次调用没有返回 Bot 事项。'
  // 历史投影的调用一定带 status；没有结果说明这次调用没有返回，不能一直显示读取中。
  if (!hasResult.value && hasProjectedStatus.value) return '本次调用没有返回结果。'
  if (props.toolCall?.error_message) return String(props.toolCall.error_message)
  return ''
})
const localItem = ref(null)
const busy = ref(false)
const error = ref('')
const enrichedIds = new Set()

const itemId = computed(() => String(result.value?.item_id || ''))
const item = computed(() => {
  const shared = sharedItems?.value?.get?.(itemId.value)
  return shared || localItem.value
})

const currentSession = () => (getSession ? getSession() : null)
const writeShared = (value, session) => {
  if (!value?.item_id || !writeSharedItem) return
  writeSharedItem(value, session)
}

const snapshotItem = (value) => ({
  item_id: String(value.item_id),
  instance_id: String(value.instance_id || ''),
  status: String(value.item_status || ''),
  summary: String(value.summary || ''),
  decision: value.decision || null,
  closed_reason: value.closed_reason || null
})

watch(
  resultKey,
  (value) => {
    error.value = ''
    const parsed = result.value
    if (!value || !parsed || failure.value || !parsed.item_id) {
      localItem.value = null
      return
    }
    localItem.value = snapshotItem(parsed)
  },
  { immediate: true }
)

// `bot_status` 只回状态与事项标识，缺决策与实例标识时补一次完整事项。
watch(
  () => [itemId.value, Boolean(item.value?.decision), Boolean(item.value?.instance_id)].join('|'),
  async () => {
    const id = itemId.value
    if (!id || failure.value || enrichedIds.has(id)) return
    if (item.value?.decision && item.value?.instance_id) return
    enrichedIds.add(id)
    const session = currentSession()
    try {
      const fresh = await botApi.getItem(id)
      if (fresh?.item_id) {
        localItem.value = fresh
        writeShared(fresh, session)
      }
    } catch {
      // 补读失败时保留工具快照，线程级面板会继续刷新。
    }
  },
  { immediate: true }
)

const missingItem = computed(() => Boolean(result.value) && !failure.value && !item.value)
const pending = computed(() => isPendingBotDecision(item.value))
const statusText = computed(() => (item.value ? itemStatusLabel(item.value) : ''))
const itemLink = computed(() => {
  const current = item.value
  if (!current?.item_id || !current?.instance_id) return ''
  return `/bots/${encodeURIComponent(current.instance_id)}?item=${encodeURIComponent(current.item_id)}`
})

const answer = async (payload) => {
  if (!item.value?.item_id || busy.value) return
  busy.value = true
  error.value = ''
  const session = currentSession()
  try {
    const updated = await botApi.answer(item.value.item_id, payload)
    localItem.value = updated
    writeShared(updated, session)
  } catch (reason) {
    error.value = reason?.response?.data?.detail?.message || reason?.message || '回答未提交'
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.bot-item-result {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 6px 0;
}

.bot-item-status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.bot-item-status a {
  color: var(--main-color);
  text-decoration: none;
}

.bot-item-error {
  margin: 0;
  color: var(--color-error-700);
  font-size: 12px;
}
</style>
