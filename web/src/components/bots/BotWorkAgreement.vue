<template>
  <section class="work-agreement" aria-label="工作约定">
    <dl class="agreement-grid">
      <div v-for="item in items" :key="item.label" class="agreement-item">
        <dt>{{ item.label }}</dt>
        <dd :title="item.value">{{ item.value }}</dd>
      </div>
    </dl>
    <p>能力会按当前授权收窄；定义、权限与高级参数仍由 Synlora 和服务端授权共同决定。</p>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { botWorkAgreement } from '@/utils/botPresentation'

const props = defineProps({
  instance: { type: Object, required: true }
})

const items = computed(() => botWorkAgreement(props.instance))
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.work-agreement {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding-top: 10px;
  border-top: 1px solid var(--gray-150);
}

.agreement-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 8px 16px;
  margin: 0;
}

.agreement-item {
  min-width: 0;
}

dt {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

dd {
  margin: 2px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

p {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 10px;
  line-height: 1.55;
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

  .agreement-details dl,
  .agreement-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
