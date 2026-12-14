<template>
  <a-modal
    :open="open"
    :footer="null"
    :width="'94vw'"
    :style="{ maxWidth: '1400px' }"
    :bodyStyle="{ padding: '0', height: '86vh', overflow: 'hidden' }"
    :destroy-on-close="true"
    centered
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
import PlaneNodePreview from './PlaneNodePreview.vue'

defineProps({
  open: { type: Boolean, default: false },
  node: { type: Object, default: null },
  onNotFound: { type: Function, default: null }
})

const emit = defineEmits(['close'])
</script>
