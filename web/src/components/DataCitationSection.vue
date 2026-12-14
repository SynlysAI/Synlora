<template>
  <div class="source-section data-citation-section">
    <div class="section-title">数据引用 ({{ citations.length }})</div>
    <div class="citation-list">
      <a-tooltip
        v-for="citation in citations"
        :key="citationKey(citation)"
        :title="citationTooltip(citation)"
        placement="top"
      >
        <button type="button" class="citation-chip" @click="copyCitation(citation)">
          <Database :size="12" />
          <span class="citation-title">{{ citation.title }}</span>
          <span
            v-if="citation.asset_version !== null && citation.asset_version !== undefined"
            class="citation-version"
          >
            v{{ citation.asset_version }}
          </span>
          <Copy :size="11" />
        </button>
      </a-tooltip>
    </div>
  </div>
</template>

<script setup>
import { Copy, Database } from '@lucide/vue'
import { useClipboard } from '@vueuse/core'
import { message as antMessage } from 'ant-design-vue'

defineProps({
  citations: {
    type: Array,
    default: () => []
  }
})

const { copy } = useClipboard()

const citationKey = (citation) =>
  `${citation.asset_id}::${citation.asset_version ?? ''}::${citation.revision_id || ''}`

const citationTooltip = (citation) => {
  const lines = []
  if (citation.excerpt) lines.push(citation.excerpt)
  lines.push(`asset_id: ${citation.asset_id}`)
  if (citation.asset_version !== null && citation.asset_version !== undefined) {
    lines.push(`版本: ${citation.asset_version}`)
  }
  if (citation.content_hash) lines.push(`content_hash: ${citation.content_hash}`)
  return lines.join('\n')
}

const copyCitation = async (citation) => {
  await copy(citation.asset_id)
  antMessage.success('已复制数据资产 ID')
}
</script>

<style scoped lang="less">
.data-citation-section {
  .section-title {
    font-size: 12px;
    color: var(--gray-700);
    margin-bottom: 8px;
    font-weight: 600;
  }
}

.citation-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.citation-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 260px;
  padding: 2px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 999px;
  background: var(--surface-1);
  color: var(--gray-700);
  font-size: 11px;
  line-height: 18px;
  cursor: pointer;
}

.citation-chip:hover {
  border-color: var(--color-primary-500);
  color: var(--color-primary-700);
}

.citation-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.citation-version {
  flex: none;
  color: var(--gray-500);
}
</style>
