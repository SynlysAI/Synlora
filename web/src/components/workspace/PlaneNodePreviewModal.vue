<template>
  <a-modal
    :open="open"
    :footer="null"
    :width="'92vw'"
    :style="{ maxWidth: '1200px' }"
    :bodyStyle="{ padding: '0', height: '82vh', overflow: 'hidden' }"
    :destroy-on-close="true"
    centered
    @cancel="emit('close')"
  >
    <PlaneNodePreview
      v-if="node"
      :node="node"
      :file-name="node.label"
      expanded
      @close="emit('close')"
    />
  </a-modal>
</template>

<script setup>
import PlaneNodePreview from './PlaneNodePreview.vue'

defineProps({
  open: { type: Boolean, default: false },
  node: { type: Object, default: null }
})

const emit = defineEmits(['close'])
</script>
