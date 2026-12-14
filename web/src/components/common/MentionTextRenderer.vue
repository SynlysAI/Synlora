<template>
  <span class="mention-text-renderer">
    <template v-for="(segment, index) in segments" :key="`${segment.kind}-${index}`">
      <span v-if="segment.kind === 'text'" class="mention-text-segment">{{ segment.text }}</span>
      <span
        v-else-if="segment.kind === 'plane'"
        class="mention-ref-token plane-ref-token"
        :class="`plane-ref-${segment.reference.kind}`"
        :title="segment.raw"
      >
        <component
          :is="PLANE_REFERENCE_ICONS[segment.reference.kind]"
          class="mention-ref-icon"
          :size="MENTION_ICON_SIZE"
        />
        <span class="mention-ref-label">{{ segment.reference.label }}</span>
      </span>
      <span
        v-else
        class="mention-ref-token"
        :class="[`mention-ref-${segment.type}`, { 'mention-ref-editable': editable }]"
        :contenteditable="editable ? 'false' : undefined"
        :data-mention-raw="editable ? segment.raw : undefined"
        :data-mention-type="editable ? segment.type : undefined"
        :data-mention-value="editable ? segment.value : undefined"
        :title="segment.raw"
      >
        <FileTypeIcon
          v-if="segment.type === 'file'"
          class="mention-ref-icon"
          :name="segment.value"
          :is-dir="segment.value.endsWith('/')"
          :size="MENTION_ICON_SIZE"
        />
        <component
          v-else
          :is="getMentionIconComponent(segment.type, segment.value)"
          class="mention-ref-icon"
          :style="getMentionIconStyle(segment.type, segment.value)"
          :stroke-width="MENTION_ICON_STROKE_WIDTH"
          :size="MENTION_ICON_SIZE"
        />
        <span class="mention-ref-label">{{ getTokenLabel(segment) }}</span>
      </span>
    </template>
  </span>
</template>

<script setup>
import { computed } from 'vue'
import { Database, GitBranch, ListChecks } from '@lucide/vue'
import {
  getMentionIconComponent,
  getMentionIconStyle,
  MENTION_ICON_SIZE,
  MENTION_ICON_STROKE_WIDTH
} from '@/utils/mention_icon_utils'
import { getMentionDisplayLabel, parseMentionText } from '@/utils/mention_utils'
import { splitPlaneReferenceSegments } from '@/utils/planeTree'
import FileTypeIcon from '@/components/common/FileTypeIcon.vue'

const props = defineProps({
  content: {
    type: String,
    default: ''
  },
  editable: {
    type: Boolean,
    default: false
  },
  displayLabels: {
    type: Object,
    default: () => ({})
  }
})

// 科研空间引用（`[数据: …]` / `[课题: …]` / `[阶段: …]`）渲染为 chip；其余文本仍按 @ 提及解析。
const PLANE_REFERENCE_ICONS = { data: Database, chain: GitBranch, stage: ListChecks }

const segments = computed(() =>
  splitPlaneReferenceSegments(props.content).flatMap((segment) =>
    segment.kind === 'plane' ? [segment] : parseMentionText(segment.text)
  )
)

const getTokenLabel = (segment) =>
  getMentionDisplayLabel(segment.type, segment.value, props.displayLabels)
</script>

<style lang="less" scoped>
.mention-text-renderer {
  white-space: inherit;
}

.mention-text-segment {
  white-space: inherit;
}

.mention-ref-token {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  max-width: 100%;
  color: var(--main-700);
  line-height: normal;
  vertical-align: baseline;
  white-space: nowrap;
}

.mention-ref-editable {
  user-select: all;
}

.mention-ref-icon {
  position: relative;
  top: 2px;
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  font-size: 13px;
  line-height: 1;
  margin-left: 4px;
}

.mention-ref-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: normal;
  font-weight: 500;
}
</style>
