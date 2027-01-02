<template>
  <section class="work-agreement" aria-label="工作约定">
    <button
      type="button"
      class="agreement-toggle"
      :aria-expanded="expanded"
      aria-controls="bot-work-agreement-details"
      @click="expanded = !expanded"
    >
      <span class="agreement-summary">
        <span v-for="item in items" :key="item.label" class="agreement-summary-item">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
        </span>
      </span>
      <ChevronDown :size="15" aria-hidden="true" />
    </button>
    <div v-show="expanded" id="bot-work-agreement-details" class="agreement-details">
      <dl>
        <div v-for="item in items" :key="item.label">
          <dt>{{ item.label }}</dt>
          <dd>{{ item.value }}</dd>
          <small v-if="item.description">{{ item.description }}</small>
        </div>
      </dl>
    </div>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ChevronDown } from '@lucide/vue'
import { botWorkAgreement } from '@/utils/botPresentation'

const props = defineProps({
  instance: { type: Object, required: true },
  projection: { type: Object, default: null }
})

const items = computed(() => botWorkAgreement(props.instance, props.projection))
const expanded = ref(false)
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.work-agreement {
  padding-top: 8px;
  border-top: 1px solid var(--gray-150);
}

.agreement-toggle {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 12px;
  padding: 6px 0;
  border: 0;
  color: inherit;
  background: transparent;
  cursor: pointer;
  text-align: left;
}

.agreement-toggle:hover {
  color: var(--main-color);
}

.agreement-toggle:focus-visible {
  outline: 2px solid var(--main-color);
  outline-offset: 3px;
}

.agreement-toggle > svg {
  flex: 0 0 auto;
  color: var(--color-text-tertiary);
  transition: transform 0.16s ease;
}

.agreement-toggle[aria-expanded='true'] > svg {
  transform: rotate(180deg);
}

.agreement-summary {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-wrap: wrap;
  gap: 4px 18px;
}

.agreement-summary-item {
  display: inline-flex;
  min-width: 0;
  gap: 6px;
  font-size: 11px;
  line-height: 18px;
}

.agreement-summary-item span {
  color: var(--color-text-tertiary);
}

.agreement-summary-item strong {
  color: var(--color-text-secondary);
  font-weight: 500;
}

.agreement-details {
  padding: 8px 0 4px;
}

.agreement-details dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 10px 16px;
  margin: 0;
}

.agreement-details dt {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.agreement-details dd {
  margin: 2px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.agreement-details small {
  display: block;
  margin-top: 3px;
  color: var(--color-text-tertiary);
  font-size: 10px;
  line-height: 1.45;
}

@media @phone-layout {
  .agreement-toggle {
    min-height: @touch-target;
    padding-top: 4px;
    padding-bottom: 4px;
  }

  .agreement-summary {
    gap: 2px 12px;
  }

  .agreement-details dl {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
