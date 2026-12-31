<template>
  <div class="bot-timeline" aria-label="执行过程">
    <template v-if="timeline.visibleEntries.length">
      <p v-if="timeline.hiddenCount" class="timeline-more">
        较早的 {{ timeline.hiddenCount }} 条摘要已收起。
      </p>
      <ol class="timeline-list">
        <li
          v-for="(entry, index) in timeline.visibleEntries"
          :key="entry.key"
          class="timeline-item"
        >
          <span
            class="timeline-dot"
            :class="[
              `timeline-dot--${entry.tone}`,
              {
                'is-current':
                  index === timeline.visibleEntries.length - 1 && item.status === 'IN_PROGRESS'
              }
            ]"
            aria-hidden="true"
          ></span>
          <div class="timeline-head">
            <strong>
              {{ entry.label }}
              <span v-if="entry.repeat > 1" class="timeline-repeat">{{ entry.repeat }} 次更新</span>
            </strong>
            <time v-if="entry.time">{{ entry.time }}</time>
          </div>
          <p v-if="entry.detail" class="timeline-detail">{{ entry.detail }}</p>
        </li>
      </ol>
    </template>
    <p v-else class="timeline-empty">暂无可读进展。</p>
    <section v-if="showEvidence && evidence.total" class="evidence" aria-label="依据">
      <p class="evidence-title">依据 · {{ evidence.total }}</p>
      <ul class="evidence-list">
        <li
          v-for="entry in evidence.items"
          :key="entry.key"
          class="evidence-chip"
          :title="entry.ref"
        >
          <span>{{ entry.label }}</span>
          <span v-if="entry.shortId" class="evidence-id">{{ entry.shortId }}</span>
        </li>
      </ul>
      <p v-if="evidence.hiddenCount" class="evidence-more">
        另有 {{ evidence.hiddenCount }} 项见技术详情。
      </p>
    </section>
    <details v-if="showTechnical" class="technical-details">
      <summary>技术详情</summary>
      <p>运行 ID、原始证据引用、结构化结果与脱敏后的事件。</p>
      <pre>{{ technicalJson }}</pre>
    </details>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import {
  buildBotEvidence,
  buildBotTimeline,
  buildTechnicalDetails
} from '@/utils/botPresentation'
import { botReadableItemSummary } from '@/utils/botChat'

const props = defineProps({
  item: { type: Object, required: true },
  events: { type: Array, default: () => [] },
  showEvidence: { type: Boolean, default: true },
  showTechnical: { type: Boolean, default: true }
})

const timeline = computed(() =>
  buildBotTimeline(props.events, { limit: 12, summary: botReadableItemSummary(props.item) })
)
const evidence = computed(() => buildBotEvidence(props.item.evidence_refs, { limit: 6 }))
const technicalJson = computed(() =>
  JSON.stringify(buildTechnicalDetails(props.item, props.events), null, 2)
)
</script>

<style scoped>
.bot-timeline {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.timeline-more,
.timeline-empty {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.timeline-list {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 11px;
  margin: 0 0 0 4px;
  padding: 0 0 0 14px;
  border-left: 1px solid var(--gray-150);
  list-style: none;
}

.timeline-item {
  position: relative;
}

.timeline-dot {
  position: absolute;
  top: 5px;
  left: -18px;
  width: 7px;
  height: 7px;
  border: 2px solid var(--gray-0);
  border-radius: 50%;
  background: var(--color-text-tertiary);
}

.timeline-dot--active {
  background: var(--main-color);
}

.timeline-dot--success {
  background: var(--color-success-700);
}

.timeline-dot--warning {
  background: var(--color-warning-700);
}

.timeline-dot--danger {
  background: var(--color-error-700);
}

.timeline-dot.is-current {
  animation: timeline-pulse 1.4s ease-in-out infinite;
}

.timeline-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.timeline-head strong {
  min-width: 0;
  color: var(--color-text);
  font-size: 11px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.timeline-head time {
  flex: 0 0 auto;
  color: var(--color-text-tertiary);
  font-size: 9px;
}

.timeline-repeat {
  margin-left: 4px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-tertiary);
  font-size: 9px;
  font-weight: 400;
}

.timeline-detail {
  margin: 2px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.evidence {
  padding-top: 9px;
  border-top: 1px solid var(--gray-150);
}

.evidence-title {
  margin: 0 0 6px;
  color: var(--color-text-secondary);
  font-size: 10px;
  font-weight: 500;
}

.evidence-list {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.evidence-chip {
  display: inline-flex;
  max-width: 100%;
  align-items: baseline;
  gap: 4px;
  padding: 2px 6px;
  border: 1px solid var(--gray-150);
  border-radius: 5px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 1.5;
}

.evidence-chip > span:first-child {
  flex: 0 0 auto;
}

.evidence-id {
  overflow: hidden;
  color: var(--color-text-tertiary);
  font-family: var(--mono-font, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 9px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-more {
  margin: 5px 0 0;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.technical-details {
  padding: 8px 10px;
  border: 1px solid var(--gray-150);
  border-radius: 7px;
  background: var(--gray-50);
}

.technical-details summary {
  color: var(--color-text-secondary);
  font-size: 10px;
  font-weight: 500;
  cursor: pointer;
}

.technical-details p {
  margin: 5px 0 0;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.technical-details pre {
  max-height: 256px;
  margin: 7px 0 0;
  overflow: auto;
  color: var(--color-text-secondary);
  font-family: var(--mono-font, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 10px;
  line-height: 1.55;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

@keyframes timeline-pulse {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.45;
  }
}

@media (prefers-reduced-motion: reduce) {
  .timeline-dot.is-current {
    animation: none;
  }
}
</style>
