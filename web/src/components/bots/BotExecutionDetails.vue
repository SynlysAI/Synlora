<template>
  <section v-if="detail" class="execution-detail" aria-label="执行技术详情">
    <div v-if="detail.queue" class="execution-block">
      <header class="execution-head">
        <strong>{{ detail.queue.state_label || '等待执行' }}</strong>
        <time v-if="detail.queue.queued_at">{{ formatTime(detail.queue.queued_at) }}</time>
      </header>
      <p class="execution-reason">{{ detail.queue.reason }}</p>
      <dl>
        <dt>来源</dt>
        <dd>{{ detail.queue.trigger?.label || 'Bot 运行' }}</dd>
        <dt>发起人</dt>
        <dd>{{ detail.queue.requester?.label || '成员' }}</dd>
        <dt>已尝试</dt>
        <dd>{{ detail.queue.attempts ?? 0 }} 次</dd>
        <template v-if="detail.queue.next_attempt_at">
          <dt>下次尝试</dt>
          <dd>{{ formatTime(detail.queue.next_attempt_at) }}</dd>
        </template>
        <template v-if="detail.queue.last_error_code">
          <dt>最近错误码</dt>
          <dd><code>{{ detail.queue.last_error_code }}</code></dd>
        </template>
      </dl>
    </div>

    <div v-if="detail.run" class="execution-block">
      <header class="execution-head">
        <strong>{{ detail.run.status_label }}</strong>
        <time v-if="detail.run.finished_at">{{ formatTime(detail.run.finished_at) }}</time>
      </header>
      <dl>
        <dt>运行</dt>
        <dd><code>{{ detail.run.run_id }}</code></dd>
        <template v-if="detail.run.started_at">
          <dt>开始</dt>
          <dd>{{ formatTime(detail.run.started_at) }}</dd>
        </template>
        <template v-if="detail.run.finished_at">
          <dt>结束</dt>
          <dd>{{ formatTime(detail.run.finished_at) }}</dd>
        </template>
        <template v-if="detail.run.error_code">
          <dt>错误分类</dt>
          <dd><code>{{ detail.run.error_code }}</code></dd>
        </template>
      </dl>
    </div>

    <div v-if="detail.attempts?.length" class="execution-block">
      <strong class="attempts-title">Worker 执行尝试</strong>
      <ol class="attempt-list">
        <li v-for="attempt in detail.attempts" :key="attempt.attempt_no">
          <div class="attempt-head">
            <strong>第 {{ attempt.attempt_no }} 次 · {{ attempt.outcome_label }}</strong>
            <code>{{ attempt.worker }}</code>
          </div>
          <dl>
            <template v-if="attempt.started_at">
              <dt>开始</dt>
              <dd>{{ formatTime(attempt.started_at) }}</dd>
            </template>
            <template v-if="attempt.heartbeat_at">
              <dt>心跳</dt>
              <dd>{{ formatTime(attempt.heartbeat_at) }}</dd>
            </template>
            <template v-if="attempt.lease_expires_at">
              <dt>租约到期</dt>
              <dd>{{ formatTime(attempt.lease_expires_at) }}</dd>
            </template>
            <template v-if="attempt.finished_at">
              <dt>结束</dt>
              <dd>{{ formatTime(attempt.finished_at) }}</dd>
            </template>
            <template v-if="attempt.error_code">
              <dt>错误分类</dt>
              <dd><code>{{ attempt.error_code }}</code></dd>
            </template>
          </dl>
        </li>
      </ol>
      <p v-if="detail.attempts_truncated" class="execution-note">
        仅显示最近上限内的 {{ detail.attempts.length }} 次尝试。
      </p>
    </div>
    <p v-else-if="detail.run" class="execution-note">尚未创建 Worker 执行尝试。</p>
  </section>
</template>

<script setup>
defineProps({
  detail: { type: Object, default: null }
})

const formatTime = (value) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString()
}
</script>

<style scoped>
.execution-detail {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.execution-block {
  display: flex;
  flex-direction: column;
  gap: 7px;
  padding: 9px 10px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-50);
}

.execution-head,
.attempt-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.execution-head strong,
.attempts-title,
.attempt-head strong {
  color: var(--color-text);
  font-size: 11px;
  font-weight: 600;
}

.execution-head time,
.execution-reason,
.execution-note {
  color: var(--color-text-secondary);
  font-size: 11px;
}

.execution-reason,
.execution-note {
  margin: 0;
  line-height: 1.5;
}

.execution-block dl {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 3px 9px;
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 11px;
}

.execution-block dt {
  color: var(--color-text-tertiary);
  font-weight: 500;
}

.execution-block dd {
  margin: 0;
  overflow-wrap: anywhere;
}

.execution-block code {
  font-size: 10px;
  overflow-wrap: anywhere;
}

.attempt-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.attempt-list > li {
  padding-top: 7px;
  border-top: 1px solid var(--gray-150);
}

.attempt-head {
  margin-bottom: 5px;
}

.attempt-head code {
  flex: 0 0 auto;
  color: var(--color-text-tertiary);
}
</style>
