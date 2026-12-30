<template>
  <div aria-live="polite">
    <div v-if="view.kind === 'error'" class="bot-start-result is-error" role="alert">
      <AlertCircle :size="14" aria-hidden="true" />
      <span>派发失败：{{ view.message }}</span>
    </div>
    <div
      v-else-if="view.kind === 'receipt'"
      class="bot-start-result"
      :class="`is-${view.tone}`"
      role="status"
    >
      <AlertCircle v-if="view.tone === 'danger'" :size="14" aria-hidden="true" />
      <Bot v-else :size="14" aria-hidden="true" />
      <span>{{ view.message }}</span>
      <RouterLink v-if="itemLink" :to="itemLink">查看事项</RouterLink>
    </div>
    <div v-else class="bot-start-result" role="status">
      <Loader2 :size="14" class="spinning" aria-hidden="true" />
      <span>正在派发…</span>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { AlertCircle, Bot, Loader2 } from '@lucide/vue'
import { storeToRefs } from 'pinia'
import { useBotsStore } from '@/stores/bots'
import { botDisplayName } from '@/utils/bot_mentions'
import { botStartView } from '@/utils/botStartReceipt'
import { hasToolCallResult, parseToolCallResult } from '../toolRegistry'

const props = defineProps({
  toolCall: { type: Object, required: true }
})

const botsStore = useBotsStore()
const { instances } = storeToRefs(botsStore)

const result = computed(() => {
  const parsed = parseToolCallResult(props.toolCall)
  return parsed && typeof parsed === 'object' ? parsed : null
})
const hasResult = computed(() => hasToolCallResult(props.toolCall))
const instanceId = computed(() => String(result.value?.instance_id || ''))
const instance = computed(() => instances.value.find((item) => item.instance_id === instanceId.value))
const botName = computed(() => (instance.value ? botDisplayName(instance.value) : '常驻 Bot'))
const view = computed(() =>
  botStartView(result.value, botName.value, { hasResult: hasResult.value })
)
const itemLink = computed(() => {
  const item = view.value.item
  if (!item?.item_id || !item?.instance_id) return ''
  return `/bots/${encodeURIComponent(item.instance_id)}?item=${encodeURIComponent(item.item_id)}`
})
</script>

<style scoped>
.bot-start-result {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 6px 0;
  padding: 8px 10px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--main-30);
  color: var(--color-text-secondary);
  font-size: 12px;
}

.bot-start-result.is-error,
.bot-start-result.is-danger {
  border-color: var(--color-error-100);
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.bot-start-result.is-warning {
  border-color: var(--color-warning-100);
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.bot-start-result a {
  margin-left: auto;
  color: var(--main-color);
  text-decoration: none;
}

.spinning {
  animation: bot-start-spin 0.9s linear infinite;
}

@keyframes bot-start-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
