<template>
  <a-modal
    :open="open"
    :title="title"
    width="min(360px, 100vw)"
    :footer="null"
    wrap-class-name="responsive-drawer"
    :after-close="() => $emit('after-close')"
    @cancel="$emit('update:open', false)"
  >
    <slot />
  </a-modal>
</template>

<script setup>
defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, required: true }
})

defineEmits(['update:open', 'after-close'])
</script>

<style lang="less">
.responsive-drawer .ant-modal {
  top: 0;
  width: min(360px, 100vw);
  max-width: 100%;
  margin: 0;
  padding: 0;

  .ant-modal-content {
    display: flex;
    flex-direction: column;
    height: 100vh;
    height: 100dvh;
    padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom)
      env(safe-area-inset-left);
    border-radius: 0;
  }

  .ant-modal-header {
    flex: 0 0 auto;
    margin: 0;
    padding: 12px 16px;
    border-bottom: 1px solid var(--gray-150);
  }

  .ant-modal-close {
    top: env(safe-area-inset-top);
    inset-inline-end: env(safe-area-inset-right);
    width: 44px;
    height: 44px;
  }

  .ant-modal-body {
    flex: 1 1 0;
    min-height: 0;
    overflow: auto;
  }
}
</style>
