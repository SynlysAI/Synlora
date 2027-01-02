<template>
  <nav class="bot-workbench-nav" aria-label="Bot 主入口">
    <RouterLink
      v-for="entry in visibleEntries"
      :key="entry.id"
      :to="entry.href"
      class="workbench-nav-link"
      :class="{ active: active === entry.id }"
      :aria-current="active === entry.id ? 'page' : undefined"
    >
      {{ entry.label }}
    </RouterLink>
  </nav>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  entries: { type: Array, default: () => [] },
  active: { type: String, default: '' }
})

const visibleEntries = computed(() =>
  props.entries.filter((entry) => entry?.available === true && entry.href)
)
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.bot-workbench-nav {
  display: flex;
  min-width: 0;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.workbench-nav-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 32px;
  padding: 0 11px;
  border: 1px solid transparent;
  border-radius: 7px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-decoration: none;
  white-space: nowrap;
}

.workbench-nav-link:hover {
  background: var(--gray-50);
  color: var(--color-text);
}

.workbench-nav-link:focus-visible {
  outline: 2px solid var(--main-color);
  outline-offset: 1px;
}

.workbench-nav-link.active {
  border-color: var(--gray-200);
  background: var(--main-30);
  color: var(--main-700);
  font-weight: 500;
}

@media @phone-layout {
  .bot-workbench-nav {
    gap: 2px;
  }

  .workbench-nav-link {
    min-height: @touch-target;
    padding: 0 8px;
    font-size: 11px;
  }
}
</style>
