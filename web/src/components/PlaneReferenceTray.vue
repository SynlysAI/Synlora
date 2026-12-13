<template>
  <div class="plane-reference-tray" aria-label="已带入的科研空间引用">
    <span
      v-for="(reference, index) in references"
      :key="`${reference.kind}-${index}`"
      class="plane-reference-chip"
      :class="`plane-reference-${reference.kind}`"
      :title="reference.raw"
    >
      <component :is="PLANE_REFERENCE_ICONS[reference.kind]" :size="13" />
      <span class="plane-reference-label">{{ reference.label }}</span>
      <span
        v-if="!reference.resolvable"
        class="plane-reference-warn"
        title="这条引用缺少可解析的节点，Agent 可能读不到；请从科研空间重新选择"
      >
        无法解析
      </span>
      <button
        type="button"
        class="plane-reference-remove"
        :aria-label="`移除引用 ${reference.label}`"
        @click="$emit('remove', reference.raw)"
      >
        <X :size="12" />
      </button>
    </span>
  </div>
</template>

<script setup>
import { Database, GitBranch, ListChecks, X } from '@lucide/vue'

defineProps({
  references: { type: Array, default: () => [] }
})

defineEmits(['remove'])

const PLANE_REFERENCE_ICONS = { data: Database, chain: GitBranch, stage: ListChecks }
</script>

<style scoped lang="less">
.plane-reference-tray {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 4px 8px;
}

.plane-reference-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 2px 4px 2px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 999px;
  background: var(--gray-50);
  color: var(--gray-800);
  font-size: 12px;
  line-height: 18px;
}

.plane-reference-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plane-reference-warn {
  flex: none;
  color: var(--color-warning-700);
  font-size: 11px;
}

.plane-reference-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: var(--gray-500);
  cursor: pointer;

  &:hover {
    background: var(--gray-200);
    color: var(--gray-900);
  }
}
</style>
