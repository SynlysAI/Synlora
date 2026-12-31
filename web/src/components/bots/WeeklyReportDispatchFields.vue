<template>
  <fieldset class="weekly-dispatch" :disabled="disabled">
    <legend>周报操作</legend>
    <div class="weekly-dispatch-row">
      <label class="weekly-field">
        <span>动作</span>
        <select
          :value="modelValue.action"
          aria-label="周报动作"
          @change="update('action', $event.target.value)"
        >
          <option v-for="option in WEEKLY_REPORT_ACTIONS" :key="option.value" :value="option.value">
            {{ option.label }}
          </option>
        </select>
      </label>
      <label v-if="needsSource" class="weekly-field">
        <span>来源周期</span>
        <input
          :value="modelValue.source_period_key"
          maxlength="8"
          placeholder="2026-W52"
          aria-label="来源周报周期"
          @input="update('source_period_key', $event.target.value)"
        />
      </label>
      <label v-if="modelValue.action === 'change_period'" class="weekly-field">
        <span>目标周期</span>
        <input
          :value="modelValue.target_period_key"
          maxlength="8"
          placeholder="2026-W51"
          aria-label="目标周报周期"
          @input="update('target_period_key', $event.target.value)"
        />
      </label>
      <label v-if="needsSource" class="weekly-field weekly-field--reason">
        <span>变更说明（可选）</span>
        <input
          :value="modelValue.reason"
          maxlength="500"
          placeholder="例如：创建时误选了周期"
          aria-label="周报变更说明"
          @input="update('reason', $event.target.value)"
        />
      </label>
    </div>
    <p v-if="needsSource" class="weekly-hint">
      周期按 YYYY-Www 填写；发送后还需在审批卡确认。有提交历史的周报会进入审阅。
    </p>
  </fieldset>
</template>

<script setup>
import { computed } from 'vue'
import { WEEKLY_REPORT_ACTIONS } from '@/utils/weeklyReportDispatch'

const props = defineProps({
  modelValue: { type: Object, required: true },
  disabled: { type: Boolean, default: false }
})
const emit = defineEmits(['update:modelValue'])

const needsSource = computed(() => ['change_period', 'void'].includes(props.modelValue.action))

const update = (key, value) => emit('update:modelValue', { ...props.modelValue, [key]: value })
</script>

<style scoped>
.weekly-dispatch {
  display: grid;
  gap: 8px;
  min-width: 0;
  margin: 0;
  padding: 0 2px 8px;
  border: 0;
}

.weekly-dispatch legend {
  padding: 0;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.weekly-dispatch-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  align-items: end;
}

.weekly-field {
  display: grid;
  gap: 4px;
  min-width: 0;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.weekly-field--reason {
  grid-column: 1 / -1;
}

.weekly-field select,
.weekly-field input {
  width: 100%;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--color-text);
  font: inherit;
  font-size: 13px;
}

.weekly-field select:focus-visible,
.weekly-field input:focus-visible {
  outline: 2px solid var(--main-300);
  outline-offset: 1px;
}

.weekly-dispatch:disabled {
  opacity: 0.6;
}

.weekly-hint {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 12px;
  line-height: 1.45;
}

@media (max-width: 640px) {
  .weekly-dispatch-row {
    grid-template-columns: 1fr;
  }

  .weekly-field--reason {
    grid-column: auto;
  }
}
</style>
