<script setup>
/**
 * 能力清单（manifest）的表单化编辑：入口开关、定时默认值、参数表单、入口提示。
 * 参数和入口提示默认收起，标题带计数；没有定时入口保存权限的人看不到那个开关。
 * 每次改动整体回写 manifest；父组件负责放进 config_json 并保存。预置智能体只读。
 */
import { computed, ref, watch } from 'vue'
import { ChevronDown, ChevronRight, Plus, Trash2 } from '@lucide/vue'
import { PAGE_KIND_OPTIONS, paramTypeLabel } from '@/utils/agentMarket'

const props = defineProps({
  manifest: { type: Object, default: null },
  /** 只有平台管理员能保存定时入口。 */
  canSchedule: { type: Boolean, default: false },
  readonly: { type: Boolean, default: false }
})
const emit = defineEmits(['update'])

const model = computed(() => props.manifest || {})
const surfaces = computed(() => new Set(model.value.surfaces || []))
const schedule = computed(() => model.value.schedule || null)
const hasSchedule = computed(() => surfaces.value.has('schedule'))
const paramTypeOptions = ['string', 'integer', 'number', 'boolean'].map((value) => ({
  value,
  label: paramTypeLabel(value)
}))

const params = computed(() => {
  const properties = schedule.value?.params_schema?.properties || {}
  const required = new Set(schedule.value?.params_schema?.required || [])
  return Object.entries(properties).map(([name, field]) => ({
    name,
    title: field.title || '',
    type: field.type || 'string',
    default: field.default ?? '',
    required: required.has(name)
  }))
})
const hints = computed(() => model.value.entry_hints || [])
const paramsOpen = ref(false)
const hintsOpen = ref(false)

const setSurface = (key, enabled) => {
  const next = new Set(surfaces.value)
  if (enabled) next.add(key)
  else next.delete(key)
  const updated = { ...model.value, surfaces: [...next] }
  if (key === 'schedule') {
    if (enabled) {
      updated.task = { roles: [], requires_tools: ['research.read'], result_kind: 'report' }
      updated.schedule = {
        scope: 'workspace',
        default: { every: 'daily', at: '08:00', timezone: 'Asia/Shanghai' }
      }
    } else {
      delete updated.schedule
      delete updated.task
    }
  }
  emit('update', updated)
}

const updateDefault = (patch) => {
  const def = { ...(schedule.value?.default || {}), ...patch }
  if (def.every !== 'weekly') delete def.weekday
  emit('update', { ...model.value, schedule: { ...schedule.value, default: def } })
}

/** 参数行的本地草稿：新加的行在填了参数名之前不写回清单，避免 param_1 这种占位落库。 */
const draftParams = ref([])
watch(
  () => schedule.value?.params_schema,
  () => {
    draftParams.value = params.value.map((row) => ({ ...row }))
  },
  { immediate: true }
)

/** 把参数行写回 params_schema；参数名为空的行跳过（保存后再打开就不会再有它）。 */
const writeParams = (rows) => {
  draftParams.value = rows
  const properties = {}
  const required = []
  for (const row of rows) {
    const name = row.name?.trim()
    if (!name) continue
    const field = { type: row.type || 'string' }
    if (row.title?.trim()) field.title = row.title.trim()
    if (row.default !== '' && row.default != null) field.default = row.default
    properties[name] = field
    if (row.required) required.push(name)
  }
  const next = { ...schedule.value }
  if (Object.keys(properties).length) {
    next.params_schema = { type: 'object', properties, additionalProperties: false }
    if (required.length) next.params_schema.required = required
  } else {
    delete next.params_schema
  }
  emit('update', { ...model.value, schedule: next })
}
const addParam = () =>
  writeParams([
    ...draftParams.value,
    { name: '', title: '', type: 'string', default: '', required: false }
  ])
const removeParam = (index) =>
  writeParams(draftParams.value.filter((_, position) => position !== index))
const updateParam = (index, patch) =>
  writeParams(
    draftParams.value.map((row, position) => (position === index ? { ...row, ...patch } : row))
  )

const updateHint = (index, patch) =>
  emit('update', {
    ...model.value,
    entry_hints: hints.value.map((hint, position) =>
      position === index ? { ...hint, ...patch } : hint
    )
  })
const addHint = () =>
  emit('update', { ...model.value, entry_hints: [...hints.value, { page_kinds: [], label: '' }] })
const removeHint = (index) =>
  emit('update', {
    ...model.value,
    entry_hints: hints.value.filter((_, position) => position !== index)
  })
</script>

<template>
  <div class="manifest-form">
    <div class="manifest-row">
      <label class="manifest-switch">
        <a-switch
          :checked="surfaces.has('chat')"
          :disabled="readonly"
          size="small"
          @change="(value) => setSurface('chat', value)"
        />
        <span>对话入口</span>
      </label>
      <label v-if="canSchedule || hasSchedule" class="manifest-switch">
        <a-switch
          :checked="hasSchedule"
          :disabled="readonly"
          size="small"
          @change="(value) => setSurface('schedule', value)"
        />
        <span>定时入口</span>
      </label>
    </div>

    <template v-if="hasSchedule">
      <div class="manifest-subform">
        <h4>默认周期</h4>
        <div class="manifest-inline">
          <a-select
            :value="schedule.default.every"
            :disabled="readonly"
            :options="[
              { value: 'hourly', label: '每小时' },
              { value: 'daily', label: '每天' },
              { value: 'weekly', label: '每周' }
            ]"
            @change="(value) => updateDefault({ every: value })"
          />
          <a-input
            :value="schedule.default.at"
            :disabled="readonly"
            style="width: 88px"
            aria-label="时间"
            @change="(event) => updateDefault({ at: event.target.value })"
          />
          <a-select
            v-if="schedule.default.every === 'weekly'"
            :value="schedule.default.weekday || 1"
            :disabled="readonly"
            :options="[
              { value: 1, label: '周一' },
              { value: 2, label: '周二' },
              { value: 3, label: '周三' },
              { value: 4, label: '周四' },
              { value: 5, label: '周五' },
              { value: 6, label: '周六' },
              { value: 7, label: '周日' }
            ]"
            @change="(value) => updateDefault({ weekday: value })"
          />
          <span class="manifest-note">Asia/Shanghai</span>
        </div>
      </div>

      <div class="manifest-subform">
        <button
          type="button"
          class="manifest-fold"
          :aria-expanded="paramsOpen"
          @click="paramsOpen = !paramsOpen"
        >
          <ChevronRight v-if="!paramsOpen" :size="14" aria-hidden="true" />
          <ChevronDown v-else :size="14" aria-hidden="true" />
          <span>参数{{ draftParams.length ? `（${draftParams.length}）` : '' }}</span>
        </button>
        <template v-if="paramsOpen">
          <p class="manifest-desc">Plane 的定时配置按这里生成的表单预填；只支持一层标量字段。</p>
          <div v-if="draftParams.length" class="manifest-params">
            <div v-for="(param, index) in draftParams" :key="index" class="manifest-param-row">
              <a-input
                :value="param.name"
                :disabled="readonly"
                size="small"
                placeholder="参数名"
                @change="(event) => updateParam(index, { name: event.target.value })"
              />
              <a-input
                :value="param.title"
                :disabled="readonly"
                size="small"
                placeholder="标题"
                @change="(event) => updateParam(index, { title: event.target.value })"
              />
              <a-select
                :value="param.type"
                :disabled="readonly"
                size="small"
                :options="paramTypeOptions"
                @change="(value) => updateParam(index, { type: value })"
              />
              <a-input
                :value="String(param.default)"
                :disabled="readonly"
                size="small"
                placeholder="默认值"
                @change="(event) => updateParam(index, { default: event.target.value })"
              />
              <a-button
                v-if="!readonly"
                type="text"
                size="small"
                class="lucide-icon-btn"
                aria-label="删除参数"
                @click="removeParam(index)"
              >
                <Trash2 :size="13" />
              </a-button>
            </div>
          </div>
          <a-button
            v-if="!readonly"
            type="link"
            size="small"
            class="manifest-add"
            @click="addParam"
          >
            <Plus :size="13" />添加参数
          </a-button>
        </template>
      </div>
    </template>

    <div class="manifest-subform">
      <button
        type="button"
        class="manifest-fold"
        :aria-expanded="hintsOpen"
        @click="hintsOpen = !hintsOpen"
      >
        <ChevronRight v-if="!hintsOpen" :size="14" aria-hidden="true" />
        <ChevronDown v-else :size="14" aria-hidden="true" />
        <span>入口提示{{ hints.length ? `（${hints.length}）` : '' }}</span>
      </button>
      <template v-if="hintsOpen">
        <p class="manifest-desc">
          用户在指定页面键入 @ 时，这句提示会替代描述显示，并把它排到前面。
        </p>
        <div v-if="hints.length" class="manifest-hints">
          <div v-for="(hint, index) in hints" :key="index" class="manifest-hint-row">
            <a-select
              :value="hint.page_kinds"
              mode="multiple"
              :disabled="readonly"
              size="small"
              :options="PAGE_KIND_OPTIONS"
              class="manifest-hint-select"
              placeholder="页面类型"
              @change="(value) => updateHint(index, { page_kinds: value })"
            />
            <a-input
              :value="hint.label"
              :disabled="readonly"
              size="small"
              class="manifest-hint-input"
              placeholder="提示文案"
              @change="(event) => updateHint(index, { label: event.target.value })"
            />
            <a-button
              v-if="!readonly"
              type="text"
              size="small"
              class="lucide-icon-btn"
              aria-label="删除提示"
              @click="removeHint(index)"
            >
              <Trash2 :size="13" />
            </a-button>
          </div>
        </div>
        <a-button v-if="!readonly" type="link" size="small" class="manifest-add" @click="addHint">
          <Plus :size="13" />添加提示
        </a-button>
      </template>
    </div>

    <p v-if="readonly" class="manifest-readonly">预置智能体的清单由代码拥有，这里只读。</p>
    <p v-else-if="!canSchedule" class="manifest-readonly">定时入口由平台管理员配置。</p>
  </div>
</template>

<style lang="less" scoped>
.manifest-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.manifest-desc {
  margin: 0 0 8px;
  color: var(--gray-500);
  font-size: 12px;
}

.manifest-row {
  display: flex;
  flex-wrap: wrap;
  gap: 20px;
}

.manifest-switch {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--gray-800);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.manifest-subform {
  padding: 12px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-25);

  h4 {
    margin: 0 0 8px;
    color: var(--gray-900);
    font-size: 13px;
    font-weight: 600;
  }
}

.manifest-fold {
  display: flex;
  align-items: center;
  gap: 4px;
  margin: -2px 0 0 -4px;
  padding: 2px 4px;
  border: 0;
  border-radius: 4px;
  background: none;
  color: var(--gray-900);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;

  &:hover {
    background: var(--gray-100);
  }

  svg {
    color: var(--gray-500);
  }
}

.manifest-inline {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.manifest-note {
  display: inline-flex;
  align-items: center;
  padding: 4px 8px;
  border: 1px solid var(--gray-150);
  border-radius: 6px;
  background: var(--gray-50);
  color: var(--gray-600);
  font-size: 12px;
}

.manifest-params {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.manifest-param-row {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(0, 1.2fr) 90px minmax(0, 1fr) 28px;
  gap: 8px;
  align-items: center;
}

.manifest-hints {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.manifest-hint-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.manifest-hint-select {
  min-width: 260px;
}

.manifest-hint-input {
  flex: 1 1 200px;
}

.manifest-add {
  margin-top: 6px;
  padding: 0;
  height: auto;
}

.manifest-readonly {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  padding: 8px 12px;
  border: 1px solid var(--gray-150);
  border-radius: 6px;
  background: var(--gray-50);
  color: var(--gray-600);
  font-size: 12px;
}
</style>
