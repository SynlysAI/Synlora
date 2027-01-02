<template>
  <section v-if="resolution" class="notification-resolution" :aria-label="title || '通知资格'">
    <strong v-if="title" class="resolution-title">{{ title }}</strong>
    <p v-if="!resolution.available" class="resolution-warning" role="status">
      {{ resolution.reason || '当前收件人资格暂时无法解析。' }}
    </p>
    <template v-else>
      <p v-if="resolution.enabled === false" class="resolution-note">
        超时升级已关闭；下面的选择会在开启后生效。
      </p>
      <div v-if="resolution.recipients?.length" class="resolution-recipients">
        <span class="resolution-label">当前可投递</span>
        <span
          v-for="recipient in resolution.recipients"
          :key="recipient.user_id"
          class="recipient-chip"
        >
          {{ recipient.display_name }}
        </span>
      </div>
      <p v-else class="resolution-note">{{ resolution.reason || '当前没有可投递对象。' }}</p>
      <div v-if="resolution.skipped?.length" class="resolution-skipped" role="status">
        <p class="resolution-label">以下成员已跳过，不会改投其他人</p>
        <ul>
          <li v-for="item in resolution.skipped" :key="`${item.user_id}:${item.reason_code}`">
            <strong>{{ item.display_name }}</strong>
            <span>：{{ item.reason || '当前不具备收件资格' }}</span>
          </li>
        </ul>
      </div>
    </template>
  </section>
</template>

<script setup>
defineProps({
  resolution: { type: Object, default: null },
  title: { type: String, default: '' }
})
</script>

<style scoped>
.notification-resolution {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 10px 11px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.55;
}

.resolution-title,
.resolution-label {
  color: var(--color-text);
  font-size: 11px;
  font-weight: 600;
}

.resolution-note,
.resolution-warning,
.resolution-skipped p,
.resolution-skipped ul {
  margin: 0;
}

.resolution-warning {
  color: var(--color-warning-700);
}

.resolution-recipients {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.recipient-chip {
  padding: 2px 7px;
  border: 1px solid var(--gray-200);
  border-radius: 999px;
  background: var(--gray-0);
  color: var(--color-text);
}

.resolution-skipped {
  padding: 8px 9px;
  border-radius: 7px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.resolution-skipped ul {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px 0 0;
  list-style: none;
}

</style>
