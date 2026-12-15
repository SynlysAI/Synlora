<template>
  <a-modal
    :open="open"
    :footer="null"
    :width="isCompact ? '100vw' : '94vw'"
    :style="isCompact ? viewportStyle : { maxWidth: '1400px' }"
    :bodyStyle="modalBodyStyle"
    :destroy-on-close="true"
    :centered="!isCompact"
    :closable="false"
    wrapClassName="plane-node-preview-modal"
    @cancel="emit('close')"
  >
    <PlaneNodePreview
      v-if="node"
      :node="node"
      :file-name="node.label"
      :on-not-found="onNotFound"
      expanded
      @close="emit('close')"
    />
  </a-modal>
</template>

<script setup>
import { computed } from 'vue'
import PlaneNodePreview from './PlaneNodePreview.vue'
import { useResponsiveLayout } from '@/composables/useResponsiveLayout'

defineProps({
  open: { type: Boolean, default: false },
  node: { type: Object, default: null },
  onNotFound: { type: Function, default: null }
})

const emit = defineEmits(['close'])

// 与工作区文件预览弹窗同一口径：紧凑布局占满视口，手机上跟随可见视口与安全区。
const { isCompact, viewportStyle } = useResponsiveLayout()
const modalBodyStyle = computed(() => ({
  padding: isCompact.value
    ? 'env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left)'
    : '0',
  height: isCompact.value ? 'var(--app-viewport-height, 100dvh)' : '86vh',
  overflow: 'hidden'
}))
</script>

<style lang="less">
@media (max-width: 1023.98px) {
  .plane-node-preview-modal .ant-modal {
    top: 0;
    width: 100% !important;
    max-width: none !important;
    margin: 0;
    padding: 0;

    .ant-modal-content {
      padding: 0;
      border-radius: 0;
    }
  }
}
</style>
