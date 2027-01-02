<template>
  <div class="task-brief-fields">
    <fieldset class="brief-section" :disabled="disabled">
      <legend>范围</legend>
      <p class="section-hint">选择这次要检查的对象关系；实际命中由领域服务解析。</p>
      <div class="option-grid">
        <label v-for="option in scopeOptions" :key="option.key" class="choice-row">
          <input
            type="checkbox"
            :checked="scopeModes.includes(option.key)"
            :disabled="disabled || !inspectedForm.scope?.available"
            @change="toggleScopeMode(option.key, $event.target.checked)"
          />
          <span>
            <strong>{{ option.label }}</strong>
            <small>{{ option.description }}</small>
          </span>
        </label>
      </div>
      <p v-if="!inspectedForm.scope?.available" class="section-reason">
        {{ sectionReason(inspectedForm.scope) }}
      </p>
      <div v-if="preview?.scope?.resolved" class="resolution" role="status">
        <template v-if="preview.scope.resolved.available">
          <strong>命中 {{ preview.scope.resolved.object_count }} 个对象</strong>
          <span v-if="preview.scope.resolved.truncated">
            当前结果已截断，提交后仍需由领域服务重新解析。
          </span>
          <ul v-if="preview.scope.resolved.objects?.length" class="object-list">
            <li v-for="item in preview.scope.resolved.objects.slice(0, 8)" :key="item.key">
              {{ scopeObjectLabel(item) }}
            </li>
          </ul>
        </template>
        <template v-else>
          {{ sectionReason(preview.scope.resolved) }}
        </template>
      </div>
      <p v-for="item in errorsFor('scope')" :key="errorKey(item)" class="section-error" role="alert">
        {{ item.reason }}
      </p>
    </fieldset>

    <fieldset class="brief-section" :disabled="disabled">
      <legend>目标</legend>
      <template v-if="inspectedForm.target?.available">
        <p class="section-hint">只列出当前账号有权选择且仍有效的对象。</p>
        <label class="field">
          <span>目标对象</span>
          <select
            :value="selectedTargetKey"
            :disabled="disabled"
            @change="setTarget($event.target.value)"
          >
            <option value="">不指定目标</option>
            <optgroup v-for="group in targetGroups" :key="group.kind" :label="group.label">
              <option v-for="choice in group.choices" :key="choice.key" :value="choice.key">
                {{ choice.label }}{{ choice.status ? ` · ${choice.status}` : '' }}
              </option>
            </optgroup>
          </select>
        </label>
        <p v-if="inspectedForm.target.required && !draft.target" class="section-reason">
          所选能力需要目标对象。
        </p>
        <p v-if="inspectedForm.target.truncated" class="section-reason">
          目标候选已截断，未显示的对象不会被自动选择。
        </p>
      </template>
      <p v-else class="section-reason">{{ sectionReason(inspectedForm.target) }}</p>
      <p v-for="item in errorsFor('target')" :key="errorKey(item)" class="section-error" role="alert">
        {{ item.reason }}
      </p>
    </fieldset>

    <fieldset class="brief-section" :disabled="disabled">
      <legend>交付</legend>
      <template v-if="inspectedForm.delivery?.available">
        <p class="section-hint">交付位置不会在失败后自动改选。</p>
        <div class="option-grid">
          <label
            v-for="kind in inspectedForm.delivery.kinds || []"
            :key="kind.kind"
            class="choice-row"
            :class="{ 'is-disabled': !kind.available }"
          >
            <input
              type="radio"
              name="task-brief-delivery"
              :value="kind.kind"
              :checked="selectedDeliveryKind === kind.kind"
              :disabled="disabled || (!kind.available && selectedDeliveryKind !== kind.kind)"
              @change="setDeliveryKind(kind.kind)"
            />
            <span>
              <strong>{{ kind.label }}</strong>
              <small>{{ kind.description }}</small>
              <small v-if="!kind.available" class="inline-reason">
                {{ sectionReason(kind) }}
              </small>
            </span>
          </label>
        </div>

        <div v-if="selectedDeliveryKind === 'PROJECT_FILE'" class="delivery-fields">
          <label v-for="field in selectedDelivery?.fields || []" :key="field.key" class="field">
            <span>
              {{ field.label }}
              <small v-if="field.required" aria-hidden="true">*</small>
            </span>
            <input
              :value="draft.delivery?.[field.key] || ''"
              type="text"
              :maxlength="field.max_length || 1024"
              :disabled="disabled"
              :placeholder="field.key === 'path' ? '例如 docs/report.md' : '留空由服务端按唯一副本解析'"
              @input="setDeliveryField(field.key, $event.target.value)"
            />
          </label>
        </div>

        <div v-if="preview?.delivery?.resolved" class="resolution" role="status">
          <template v-if="preview.delivery.resolved.available">
            <strong>交付位置已解析</strong>
            <span v-if="preview.delivery.resolved.display_path">
              规范位置：{{ preview.delivery.resolved.display_path }}
            </span>
            <span v-if="preview.delivery.resolved.delivery?.version">
              版本：{{ preview.delivery.resolved.delivery.version }}
            </span>
            <span v-if="preview.delivery.resolved.binding_label">
              {{ preview.delivery.resolved.binding_label }}
            </span>
            <span v-else>
              {{ preview.delivery.resolved.exists ? '将覆盖已有版本' : '将创建新版本' }}
            </span>
          </template>
          <template v-else>
            {{ sectionReason(preview.delivery.resolved) }}
          </template>
          <label
            v-if="preview.delivery.resolved.candidates?.length"
            class="field"
          >
            <span>可写工作副本</span>
            <select
              :value="draft.delivery?.working_copy_id || ''"
              :disabled="disabled"
              @change="setDeliveryField('working_copy_id', $event.target.value)"
            >
              <option value="">请选择</option>
              <option
                v-for="candidate in preview.delivery.resolved.candidates"
                :key="candidate.working_copy_id"
                :value="candidate.working_copy_id"
              >
                {{ candidate.branch || candidate.working_copy_id }}
              </option>
            </select>
          </label>
        </div>
      </template>
      <p v-else class="section-reason">{{ sectionReason(inspectedForm.delivery) }}</p>
      <p v-for="item in errorsFor('delivery')" :key="errorKey(item)" class="section-error" role="alert">
        {{ item.reason }}
      </p>
    </fieldset>

    <fieldset v-if="includeParams" class="brief-section" :disabled="disabled">
      <legend>时间窗与运行参数</legend>
      <template v-if="inspectedForm.time_window?.available">
        <p class="section-hint">字段来自该 Bot 清单声明的运行参数。</p>
        <label v-for="field in inspectedForm.time_window.fields" :key="field.key" class="field">
          <span>
            {{ field.label }}
            <small v-if="field.required" aria-hidden="true">*</small>
          </span>
          <select
            v-if="field.choices?.length"
            :value="choiceIndex(field)"
            :disabled="disabled"
            @change="setChoiceParam(field, $event.target.value)"
          >
            <option value="">请选择</option>
            <option
              v-for="(choice, index) in field.choices"
              :key="`${field.key}-${index}`"
              :value="index"
            >
              {{ choiceLabel(choice) }}
            </option>
          </select>
          <input
            v-else-if="field.type === 'boolean'"
            type="checkbox"
            :checked="Boolean(draft.params?.[field.key])"
            :disabled="disabled"
            @change="setParam(field, $event.target.checked)"
          />
          <input
            v-else
            :value="draft.params?.[field.key] ?? ''"
            :type="field.type === 'integer' || field.type === 'number' ? 'number' : 'text'"
            :min="field.minimum"
            :max="field.maximum"
            :maxlength="field.max_length"
            :disabled="disabled"
            @input="setParam(field, $event.target.value)"
          />
          <small v-if="field.description" class="field-help">{{ field.description }}</small>
        </label>
      </template>
      <p v-else class="section-reason">{{ sectionReason(inspectedForm.time_window) }}</p>
      <p v-for="item in errorsFor('time_window')" :key="errorKey(item)" class="section-error" role="alert">
        {{ item.reason }}
      </p>
    </fieldset>

    <fieldset class="brief-section" :disabled="disabled">
      <legend>写入策略</legend>
      <template v-if="inspectedForm.write_policy?.available">
        <p class="section-hint">
          选择本次允许使用的精确能力；未选择时保持该 Bot 原有授权行为。
        </p>
        <div class="capability-list">
          <article
            v-for="item in inspectedForm.write_policy.items || []"
            :key="`${item.capability_id}@${item.version}`"
            class="capability-card"
            :class="{ 'is-unavailable': !item.available }"
          >
            <label class="capability-select">
              <input
                type="checkbox"
                :checked="isCapabilitySelected(item)"
                :disabled="disabled || (!item.available && !isCapabilitySelected(item))"
                @change="toggleCapability(item, $event.target.checked)"
              />
              <span>
                <strong>{{ item.title }}</strong>
                <small>{{ item.description }}</small>
              </span>
            </label>
            <div class="capability-meta">
              <span>{{ item.policy?.label }}</span>
              <span>风险：{{ item.risk }}</span>
              <span>{{ item.reversible ? '可撤销' : '不可撤销' }}</span>
              <span v-if="item.required_confirmation_rules?.length">
                必须确认：{{ item.required_confirmation_rules.join('、') }}
              </span>
            </div>
            <p v-if="!item.available" class="inline-reason">{{ sectionReason(item) }}</p>
            <details v-if="item.input_fields?.length" class="input-requirements">
              <summary>该能力需要的输入</summary>
              <ul>
                <li v-for="field in item.input_fields" :key="field.key">
                  {{ field.label }}（{{ field.type }}）
                  <span v-if="field.required">必填</span>
                  <span v-if="field.choices?.length">
                    · 可选值：{{ field.choices.map(choiceLabel).join('、') }}
                  </span>
                  <small v-if="field.description"> · {{ field.description }}</small>
                </li>
              </ul>
            </details>
          </article>
        </div>
      </template>
      <p v-else class="section-reason">{{ sectionReason(inspectedForm.write_policy) }}</p>
      <p v-for="item in errorsFor('write_policy')" :key="errorKey(item)" class="section-error" role="alert">
        {{ item.reason }}
      </p>
    </fieldset>

    <ul v-if="generalErrors.length" class="preview-errors" aria-live="polite">
      <li v-for="item in generalErrors" :key="errorKey(item)">
        {{ item.reason }}
        <code v-if="item.reason_code">{{ item.reason_code }}</code>
      </li>
    </ul>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  form: { type: Object, required: true },
  modelValue: { type: Object, required: true },
  preview: { type: Object, default: null },
  disabled: { type: Boolean, default: false },
  includeParams: { type: Boolean, default: true }
})
const emit = defineEmits(['update:modelValue', 'change'])

const draft = computed(() => props.modelValue || {})
const inspectedForm = computed(() => props.preview || props.form)
const scopeOptions = computed(() => inspectedForm.value.scope?.options || [])
const scopeModes = computed(() => props.modelValue?.scope?.relation_modes || [])
const selectedDeliveryKind = computed(() => props.modelValue?.delivery?.kind || '')
const selectedDelivery = computed(() =>
  (inspectedForm.value.delivery?.kinds || []).find(
    (item) => item.kind === selectedDeliveryKind.value
  )
)
const targetGroups = computed(() => {
  const groups = (inspectedForm.value.target?.groups || []).map((group) => ({
    ...group,
    choices: [...(group.choices || [])]
  }))
  const selected = inspectedForm.value.target?.selected
  if (!selected?.key) return groups
  const found = groups.some((group) =>
    group.choices.some((choice) => choice.key === selected.key)
  )
  if (found) return groups
  return [
    {
      kind: 'selected',
      label: '当前目标',
      choices: [selected]
    },
    ...groups
  ]
})
const selectedTargetKey = computed(() => {
  const target = props.modelValue?.target
  if (!target) return ''
  for (const group of targetGroups.value) {
    const match = group.choices.find(
      (choice) =>
        choice.provider === target.provider &&
        choice.kind === target.kind &&
        choice.object_id === target.object_id &&
        choice.version === target.version
    )
    if (match) return match.key
  }
  return ''
})

const update = (changes, section) => {
  emit('update:modelValue', { ...props.modelValue, ...changes })
  emit('change', section)
}

const toggleScopeMode = (key, checked) => {
  const current = new Set(scopeModes.value)
  if (checked) current.add(key)
  else current.delete(key)
  update(
    {
      scope: {
        ...(props.modelValue.scope || {}),
        relation_modes: [...current]
      }
    },
    'scope'
  )
}

const resourceRef = (choice) => ({
  provider: choice.provider,
  kind: choice.kind,
  object_id: choice.object_id,
  version: choice.version
})

const setTarget = (key) => {
  const choice = targetGroups.value
    .flatMap((group) => group.choices || [])
    .find((item) => item.key === key)
  const currentDelivery = props.modelValue.delivery
  let delivery = currentDelivery
  if (currentDelivery?.kind && currentDelivery.kind !== 'THREAD_ARTIFACT') {
    delivery = { kind: currentDelivery.kind }
    if (currentDelivery.kind === 'PROJECT_FILE' && currentDelivery.path) {
      delivery.path = currentDelivery.path
    }
  }
  update(
    {
      target: choice ? resourceRef(choice) : null,
      ...(delivery !== currentDelivery ? { delivery } : {})
    },
    'target'
  )
}

const setDeliveryKind = (kind) => {
  const previous = props.modelValue.delivery
  const next = previous?.kind === kind ? previous : { kind }
  update({ delivery: { ...next, delivery_ref: null } }, 'delivery')
}

const setDeliveryField = (key, value) => {
  update(
    {
      delivery: {
        ...(props.modelValue.delivery || { kind: selectedDeliveryKind.value }),
        [key]: value,
        delivery_ref: null
      }
    },
    'delivery'
  )
}

const isCapabilitySelected = (item) =>
  (props.modelValue?.declared_capabilities || []).some(
    (selected) =>
      selected.capability_id === item.capability_id && selected.version === item.version
  )

const toggleCapability = (item, checked) => {
  if (!checked) {
    update(
      {
        declared_capabilities: (props.modelValue.declared_capabilities || []).filter(
          (selected) =>
            !(
              selected.capability_id === item.capability_id &&
              selected.version === item.version
            )
        )
      },
      'write_policy'
    )
    return
  }
  if (!item.available) return
  update(
    {
      declared_capabilities: [
        ...(props.modelValue.declared_capabilities || []),
        { capability_id: item.capability_id, version: item.version }
      ]
    },
    'write_policy'
  )
}

const setParam = (field, raw) => {
  const params = { ...(props.modelValue.params || {}) }
  if (raw === '') {
    if (field.type === 'string') params[field.key] = ''
    else delete params[field.key]
  } else if (field.type === 'integer' || field.type === 'number') {
    const value = Number(raw)
    params[field.key] = Number.isFinite(value) ? value : raw
  } else {
    params[field.key] = raw
  }
  update({ params }, 'time_window')
}

const choiceIndex = (field) => {
  const value = props.modelValue?.params?.[field.key]
  const index = (field.choices || []).findIndex((choice) => choice === value)
  return index >= 0 ? index : ''
}

const setChoiceParam = (field, rawIndex) => {
  const params = { ...(props.modelValue.params || {}) }
  if (rawIndex === '') delete params[field.key]
  else params[field.key] = field.choices[Number(rawIndex)]
  update({ params }, 'time_window')
}

const choiceLabel = (choice) =>
  ({
    true: '是',
    false: '否'
  })[String(choice)] || String(choice)

const sectionReason = (section) =>
  [section?.reason, section?.reason_code ? `（${section.reason_code}）` : '']
    .filter(Boolean)
    .join('')

const scopeObjectLabel = (item) => {
  const labels = new Map(scopeOptions.value.map((option) => [option.key, option.label]))
  const reasons = (item.reasons || []).map((reason) => labels.get(reason) || reason)
  const tail = item.object_id ? item.object_id.slice(0, 8) : ''
  return [item.kind, tail, reasons.join('、')].filter(Boolean).join(' · ')
}

const errorsFor = (section) =>
  (props.preview?.errors || []).filter((item) => item.section === section)
const generalErrors = computed(() =>
  (props.preview?.errors || []).filter((item) => item.section === 'collaboration')
)

const errorKey = (item) => `${item.section || ''}:${item.reason_code || ''}:${item.reason || ''}`
</script>

<style scoped>
.task-brief-fields {
  display: grid;
  gap: 10px;
  min-width: 0;
}

.brief-section {
  display: grid;
  gap: 8px;
  min-width: 0;
  margin: 0;
  padding: 10px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-50);
}

.brief-section legend {
  padding: 0 5px;
  color: var(--color-text);
  font-size: 12px;
  font-weight: 600;
}

.section-hint,
.section-reason,
.section-error,
.inline-reason,
.field-help {
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.section-reason,
.inline-reason {
  color: var(--color-text-tertiary);
}

.section-error {
  color: var(--color-error-700);
}

.option-grid,
.capability-list {
  display: grid;
  gap: 7px;
  min-width: 0;
}

.choice-row,
.capability-select {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
  padding: 7px 8px;
  border: 1px solid var(--gray-150);
  border-radius: 7px;
  background: var(--gray-0);
  cursor: pointer;
}

.choice-row.is-disabled {
  cursor: not-allowed;
}

.choice-row input,
.capability-select input {
  margin-top: 2px;
}

.choice-row span,
.capability-select span {
  display: grid;
  gap: 2px;
  min-width: 0;
}

.choice-row strong,
.capability-select strong {
  color: var(--color-text);
  font-size: 12px;
  font-weight: 500;
}

.choice-row small,
.capability-select small {
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.field {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.field > span {
  color: var(--color-text-secondary);
  font-size: 11px;
}

.field input[type='text'],
.field input[type='number'],
.field select {
  width: 100%;
  min-height: 32px;
  padding: 5px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font: inherit;
  font-size: 12px;
}

.field input[type='checkbox'] {
  width: 16px;
  height: 16px;
}

.delivery-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.resolution {
  display: grid;
  gap: 4px;
  padding: 7px 9px;
  border-radius: 7px;
  background: var(--main-30);
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.resolution strong {
  color: var(--color-text);
  font-weight: 500;
}

.object-list {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.object-list li {
  padding: 1px 6px;
  border: 1px solid var(--gray-150);
  border-radius: 5px;
  background: var(--gray-0);
  color: var(--color-text-secondary);
  font-size: 10px;
}

.capability-card {
  display: grid;
  gap: 7px;
  min-width: 0;
  padding: 8px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-0);
}

.capability-card.is-unavailable {
  border-style: dashed;
}

.capability-select {
  padding: 0;
  border: 0;
  background: transparent;
}

.capability-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.capability-meta span {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--gray-100);
}

.input-requirements {
  color: var(--color-text-secondary);
  font-size: 11px;
}

.input-requirements summary {
  cursor: pointer;
}

.input-requirements ul {
  margin: 5px 0 0;
  padding-left: 18px;
}

.preview-errors {
  display: grid;
  gap: 3px;
  margin: 0;
  padding: 8px 10px 8px 24px;
  border-radius: 7px;
  background: var(--color-error-50);
  color: var(--color-error-700);
  font-size: 11px;
  line-height: 1.5;
}

.preview-errors code {
  margin-left: 4px;
  font-size: 10px;
}

@media (max-width: 600px) {
  .delivery-fields {
    grid-template-columns: 1fr;
  }
}
</style>
