<template>
  <article class="artifact-card" :aria-label="`产物 ${artifact.title}`">
    <header class="artifact-head">
      <div class="artifact-title">
        <FileText :size="15" aria-hidden="true" />
        <div>
          <span class="artifact-kind">{{ artifact.kindLabel }}</span>
          <h4>{{ artifact.title }}</h4>
        </div>
      </div>
      <span
        class="artifact-status"
        :class="{ 'is-unavailable': artifact.availabilityLabel === '已不可访问' }"
      >
        {{ artifact.availabilityLabel }}
      </span>
    </header>

    <p v-if="artifact.unavailableReason" class="artifact-unavailable" role="status">
      {{ artifact.unavailableReason }}
    </p>

    <dl v-if="facts.length" class="artifact-facts">
      <template v-for="fact in facts" :key="fact.label">
        <dt>{{ fact.label }}</dt>
        <dd>{{ fact.value }}</dd>
      </template>
    </dl>

    <div v-if="hasActions" class="artifact-actions">
      <a
        v-if="artifact.openUrl"
        :href="artifact.openUrl"
        class="artifact-action"
        target="_blank"
        rel="noopener noreferrer"
        :aria-label="`打开${artifact.kindLabel}：${artifact.title}`"
      >
        <ExternalLink :size="13" aria-hidden="true" />
        打开
      </a>
      <a
        v-if="artifact.downloadUrl"
        :href="artifact.downloadUrl"
        class="artifact-action"
        rel="noopener noreferrer"
        :aria-label="`下载${artifact.kindLabel}：${artifact.title}`"
      >
        <Download :size="13" aria-hidden="true" />
        下载
      </a>
      <button
        v-if="artifact.reference"
        type="button"
        class="artifact-action"
        :aria-label="`复制${artifact.kindLabel}引用：${artifact.title}`"
        @click="copyReference"
      >
        <Check v-if="copied" :size="13" aria-hidden="true" />
        <Copy v-else :size="13" aria-hidden="true" />
        {{ copyLabel }}
      </button>
    </div>
    <p v-if="copyError" class="artifact-copy-error" role="alert">{{ copyError }}</p>
  </article>
</template>

<script setup>
import { computed, onUnmounted, ref, watch } from 'vue'
import { Check, Copy, Download, ExternalLink, FileText } from '@lucide/vue'
import { formatBotTimestamp } from '@/utils/botPresentation.js'

const props = defineProps({
  artifact: { type: Object, required: true }
})

const copied = ref(false)
const copyError = ref('')
let copyTimer = null

const facts = computed(() => {
  const artifact = props.artifact
  return [
    { label: '所属项目', value: artifact.project },
    { label: '规范位置', value: artifact.location },
    { label: '访问范围', value: artifact.access },
    { label: '版本', value: artifact.version },
    { label: '更新时间', value: formatBotTimestamp(artifact.updatedAt) }
  ].filter((item) => item.value)
})

const hasActions = computed(() =>
  Boolean(props.artifact.openUrl || props.artifact.downloadUrl || props.artifact.reference)
)
const copyLabel = computed(() =>
  copied.value ? '已复制' : copyError.value ? '重试复制' : '复制引用'
)

const copyReference = async () => {
  const reference = String(props.artifact.reference || '')
  if (!reference) return
  copyError.value = ''
  try {
    await navigator.clipboard.writeText(reference)
    copied.value = true
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = setTimeout(() => {
      copied.value = false
    }, 1500)
  } catch {
    copyError.value = '无法写入剪贴板，请选择引用后手动复制。'
  }
}

watch(
  () => props.artifact.key,
  () => {
    copied.value = false
    copyError.value = ''
    if (copyTimer) clearTimeout(copyTimer)
    copyTimer = null
  }
)

onUnmounted(() => {
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<style scoped>
.artifact-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  padding: 10px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-0);
}

.artifact-head,
.artifact-title {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.artifact-head {
  justify-content: space-between;
}

.artifact-title {
  min-width: 0;
  color: var(--color-text-secondary);
}

.artifact-title > svg {
  flex: 0 0 auto;
  margin-top: 2px;
}

.artifact-kind {
  display: block;
  color: var(--color-text-tertiary);
  font-size: 10px;
  line-height: 1.35;
}

.artifact-title h4 {
  margin: 0;
  color: var(--color-text);
  font-size: 12px;
  font-weight: 500;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.artifact-status {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--color-success-50);
  color: var(--color-success-700);
  font-size: 10px;
  line-height: 18px;
}

.artifact-status.is-unavailable {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.artifact-unavailable,
.artifact-copy-error {
  margin: 0;
  color: var(--color-warning-700);
  font-size: 11px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.artifact-copy-error {
  color: var(--color-error-700);
}

.artifact-facts {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 3px 10px;
  margin: 0;
  font-size: 11px;
  line-height: 1.55;
}

.artifact-facts dt {
  color: var(--color-text-tertiary);
}

.artifact-facts dd {
  margin: 0;
  color: var(--color-text-secondary);
  overflow-wrap: anywhere;
}

.artifact-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.artifact-action {
  display: inline-flex;
  min-height: 28px;
  align-items: center;
  gap: 5px;
  padding: 0 9px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font: inherit;
  font-size: 11px;
  text-decoration: none;
  cursor: pointer;
}

.artifact-action:hover,
.artifact-action:focus-visible {
  border-color: var(--main-300);
  color: var(--main-700);
}

@media (max-width: 600px) {
  .artifact-facts {
    grid-template-columns: 1fr;
  }

  .artifact-facts dt {
    margin-top: 4px;
  }
}
</style>
