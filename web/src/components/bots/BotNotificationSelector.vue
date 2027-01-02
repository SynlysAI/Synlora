<template>
  <div class="notification-selector">
    <label class="field">
      <span>通知方式</span>
      <select
        :value="selection.mode"
        :disabled="effectiveDisabled"
        :aria-label="`${ariaLabel}方式`"
        @change="setMode($event.target.value)"
      >
        <option v-for="option in modeOptions" :key="option.key" :value="option.key">
          {{ option.label }}
        </option>
      </select>
    </label>

    <template v-if="selection.mode === 'roles' || selection.mode === 'users'">
      <div class="field">
        <span>{{ selection.mode === 'roles' ? '已选角色' : '已选成员' }}</span>
        <div
          v-if="selectedTags.length"
          class="selected-tags"
          :aria-label="selection.mode === 'roles' ? '已选角色' : '已选成员'"
        >
          <span
            v-for="item in selectedTags"
            :key="item.key"
            class="selected-tag"
            :class="{ 'selected-tag--warning': item.warning }"
          >
            <span>
              <strong>{{ item.label }}</strong>
              <small v-if="item.warning">{{ item.warning }}</small>
            </span>
            <button
              type="button"
              :disabled="effectiveDisabled"
              :aria-label="`移除${selection.mode === 'roles' ? '角色' : '成员'} ${item.label}`"
              @click="removeTag(item.key)"
            >
              <X :size="12" aria-hidden="true" />
            </button>
          </span>
        </div>
        <p v-else class="selector-hint">
          {{ selection.mode === 'roles' ? '尚未选择角色。' : '尚未选择成员。' }}
        </p>
      </div>

      <div class="field">
        <label :for="searchId">
          {{ selection.mode === 'roles' ? '搜索角色' : '搜索成员' }}
        </label>
        <input
          :id="searchId"
          v-model="search"
          type="search"
          autocomplete="off"
          :disabled="effectiveDisabled"
          :placeholder="selection.mode === 'roles' ? '输入角色名称' : '输入姓名或成员标识'"
        />
      </div>

      <div v-if="visibleCandidates.length" class="candidate-list" aria-label="可选对象">
        <button
          v-for="candidate in visibleCandidates"
          :key="candidate.key"
          type="button"
          class="candidate"
          :disabled="effectiveDisabled"
          :aria-label="`添加${selection.mode === 'roles' ? '角色' : '成员'} ${candidate.label}`"
          @click="addTag(candidate)"
        >
          <span>{{ candidate.label }}</span>
          <Plus :size="12" aria-hidden="true" />
        </button>
      </div>
      <p v-else-if="search.trim()" class="selector-hint">没有匹配的候选项。</p>
      <p v-if="hiddenCandidateCount" class="selector-hint">
        还有 {{ hiddenCandidateCount }} 项，请继续输入搜索。
      </p>
    </template>

    <label v-if="showIncludeOwner" class="include-owner">
      <input
        type="checkbox"
        :checked="selection.include_owner"
        :disabled="effectiveDisabled"
        @change="setIncludeOwner($event.target.checked)"
      />
      <span>收件人另加 Bot 启用者（资格由 Plane 复核）</span>
    </label>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Plus, X } from '@lucide/vue'

const props = defineProps({
  modelValue: { type: Object, required: true },
  directory: { type: Object, default: () => ({ members: [], selectors: [], roles: [] }) },
  resolution: { type: Object, default: null },
  disabled: { type: Boolean, default: false },
  available: { type: Boolean, default: true },
  allowUsers: { type: Boolean, default: false },
  showIncludeOwner: { type: Boolean, default: false },
  ariaLabel: { type: String, default: '通知对象' }
})
const emit = defineEmits(['update:modelValue'])

const search = ref('')
const searchId = `notification-search-${Math.random().toString(36).slice(2)}`
const MAX_VISIBLE_CANDIDATES = 30

const selection = computed(() => ({
  ...(props.modelValue || {}),
  mode: String(props.modelValue?.mode || 'owner'),
  roles: Array.isArray(props.modelValue?.roles) ? props.modelValue.roles.map(String) : [],
  user_ids: Array.isArray(props.modelValue?.user_ids)
    ? props.modelValue.user_ids.map(String)
    : [],
  include_owner: props.modelValue?.include_owner !== false
}))
const effectiveDisabled = computed(() => props.disabled || !props.available)
const allowedModes = computed(() =>
  props.allowUsers ? ['owner', 'ask_scope', 'roles', 'users'] : ['owner', 'roles']
)
const modeOptions = computed(() =>
  allowedModes.value.map((key) => {
    const found = (props.directory?.selectors || []).find((item) => item.key === key)
    return { key, label: found?.label || key }
  })
)
const roleLabels = computed(
  () => new Map((props.directory?.roles || []).map((item) => [String(item.key), item.label]))
)
const memberLabels = computed(
  () => new Map((props.directory?.members || []).map((item) => [String(item.user_id), item.display_name]))
)
const skippedById = computed(
  () => new Map((props.resolution?.skipped || []).map((item) => [String(item.user_id), item]))
)
const selectedTags = computed(() => {
  if (selection.value.mode === 'roles') {
    return selection.value.roles.map((key) => ({
      key,
      label: roleLabels.value.get(key) || key,
      warning: roleLabels.value.has(key) ? '' : '当前目录未提供该角色'
    }))
  }
  if (selection.value.mode === 'users') {
    return selection.value.user_ids.map((userKey) => {
      const skipped = skippedById.value.get(userKey)
      return {
        key: userKey,
        label: memberLabels.value.get(userKey) || skipped?.display_name || userKey,
        warning: skipped?.reason || (memberLabels.value.has(userKey) ? '' : '当前成员目录未包含此人')
      }
    })
  }
  return []
})
const query = computed(() => search.value.trim().toLowerCase())
const candidates = computed(() => {
  if (selection.value.mode === 'roles') {
    return [...roleLabels.value.entries()]
      .filter(([key]) => !selection.value.roles.includes(key))
      .filter(([key, label]) => `${key} ${label}`.toLowerCase().includes(query.value))
      .map(([key, label]) => ({ key, label }))
  }
  if (selection.value.mode === 'users') {
    return [...memberLabels.value.entries()]
      .filter(([key]) => !selection.value.user_ids.includes(key))
      .filter(([key, label]) => `${key} ${label}`.toLowerCase().includes(query.value))
      .map(([key, label]) => ({ key, label }))
  }
  return []
})
const visibleCandidates = computed(() => candidates.value.slice(0, MAX_VISIBLE_CANDIDATES))
const hiddenCandidateCount = computed(() =>
  Math.max(0, candidates.value.length - MAX_VISIBLE_CANDIDATES)
)

const update = (patch) => {
  emit('update:modelValue', { ...selection.value, ...patch })
  search.value = ''
}

const setMode = (mode) => {
  update({
    mode,
    roles: mode === 'roles' ? selection.value.roles : [],
    user_ids: mode === 'users' ? selection.value.user_ids : []
  })
}

const addTag = (candidate) => {
  if (selection.value.mode === 'roles') {
    update({ roles: [...selection.value.roles, candidate.key] })
  } else if (selection.value.mode === 'users' && selection.value.user_ids.length < 100) {
    update({ user_ids: [...selection.value.user_ids, candidate.key] })
  }
}

const removeTag = (key) => {
  if (selection.value.mode === 'roles') {
    update({ roles: selection.value.roles.filter((item) => item !== key) })
  } else {
    update({ user_ids: selection.value.user_ids.filter((item) => item !== key) })
  }
}

const setIncludeOwner = (value) => {
  update({ include_owner: Boolean(value) })
}
</script>

<style scoped>
.notification-selector {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.field > span,
.field > label {
  color: var(--color-text-secondary);
  font-size: 12px;
}

.field select,
.field input {
  width: 100%;
  min-height: 34px;
  padding: 6px 9px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-family: inherit;
  font-size: 12px;
}

.field select:focus,
.field input:focus {
  border-color: var(--main-300);
  outline: 0;
  box-shadow: 0 0 0 2px var(--main-30);
}

.field select:disabled,
.field input:disabled {
  background: var(--gray-50);
  color: var(--color-text-secondary);
  cursor: not-allowed;
}

.selected-tags,
.candidate-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.selected-tag {
  display: inline-flex;
  max-width: 100%;
  align-items: center;
  gap: 6px;
  padding: 4px 5px 4px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 999px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 11px;
}

.selected-tag > span {
  display: flex;
  min-width: 0;
  align-items: baseline;
  gap: 5px;
}

.selected-tag strong {
  overflow: hidden;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.selected-tag small {
  color: var(--color-warning-700);
  font-size: 10px;
}

.selected-tag--warning {
  border-color: var(--color-warning-300);
  background: var(--color-warning-50);
}

.selected-tag button,
.candidate {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
}

.selected-tag button {
  width: 20px;
  height: 20px;
  border-radius: 50%;
}

.selected-tag button:hover,
.selected-tag button:focus-visible {
  background: var(--gray-100);
}

.candidate {
  gap: 5px;
  min-height: 28px;
  padding: 4px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text-secondary);
  font-size: 11px;
}

.candidate:hover,
.candidate:focus-visible {
  border-color: var(--main-300);
  color: var(--color-text);
}

.selected-tag button:disabled,
.candidate:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.selector-hint {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.include-owner {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.include-owner input {
  width: 14px;
  height: 14px;
}
</style>
