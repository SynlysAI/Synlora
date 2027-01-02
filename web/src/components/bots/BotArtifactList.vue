<template>
  <div v-if="artifacts.length" class="artifact-list" aria-label="已提交产物">
    <BotArtifactCard v-for="artifact in artifacts" :key="artifact.key" :artifact="artifact" />
  </div>
</template>

<script setup>
import BotArtifactCard from './BotArtifactCard.vue'

defineProps({
  artifacts: { type: Array, default: () => [] }
})
</script>

<style scoped>
.artifact-list {
  display: grid;
  gap: 8px;
  min-width: 0;
}
</style>
