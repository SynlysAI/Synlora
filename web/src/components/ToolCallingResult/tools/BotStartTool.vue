<template>
  <div v-if="error" class="bot-start-result is-error" role="alert">
    <AlertCircle :size="14" aria-hidden="true" />
    <span>派发失败：{{ error }}</span>
  </div>
  <div v-else-if="itemId" class="bot-start-result" role="status" aria-live="polite">
    <Bot :size="14" aria-hidden="true" />
    <span>已交给 {{ botName }}，事项已创建</span>
    <RouterLink :to="itemLink">查看事项</RouterLink>
  </div>
  <div v-else class="bot-start-result" role="status">
    <Loader2 :size="14" class="spinning" aria-hidden="true" />
    <span>正在派发…</span>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { AlertCircle, Bot, Loader2 } from '@lucide/vue'
import { storeToRefs } from 'pinia'
import { useBotsStore } from '@/stores/bots'
import { botDisplayName } from '@/utils/bot_mentions'
import { parseToolCallResult } from '../toolRegistry'

const props = defineProps({
  toolCall: { type: Object, required: true }
})

const botsStore = useBotsStore()
const { instances } = storeToRefs(botsStore)

const result = computed(() => {
  const parsed = parseToolCallResult(props.toolCall)
  return parsed && typeof parsed === 'object' ? parsed : null
})
const instanceId = computed(() => String(result.value?.instance_id || ''))
const itemId = computed(() => String(result.value?.item_id || ''))
const error = computed(() => {
  if (result.value?.status !== 'error' && result.value?.status !== 'failed') return ''
  return result.value.message || result.value.code || '请稍后重试'
})
const instance = computed(() => instances.value.find((item) => item.instance_id === instanceId.value))
const botName = computed(() => (instance.value ? botDisplayName(instance.value) : '常驻 Bot'))
const itemLink = computed(
  () => `/bots/${encodeURIComponent(instanceId.value)}?item=${encodeURIComponent(itemId.value)}`
)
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

.bot-start-result.is-error {
  border-color: var(--color-error-100);
  background: var(--color-error-50);
  color: var(--color-error-700);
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
