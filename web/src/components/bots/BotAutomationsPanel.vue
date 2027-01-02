<template>
  <div class="automations-panel">
    <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
      {{ notice.text }}
      <button v-if="notice.itemId" type="button" class="text-btn" @click="emit('open-items')">
        查看事项
      </button>
    </p>

    <div v-if="blockedReason" class="blocked-note" role="status">
      <Lock :size="14" aria-hidden="true" />
      <span>{{ blockedReason }}</span>
    </div>
    <div v-if="needsPlaneBinding" class="blocked-note" role="status">
      <Lock :size="14" aria-hidden="true" />
      <span>Plane 型定时与事件自动化已暂停；先接入工作区后恢复。</span>
    </div>
    <p v-if="projection?.automation?.entry?.available" class="boundary-note">
      无人值守只在授权范围内只读运行；事件自动化按增量发现，没有新增不启动；夜间记忆整理由记忆维护接管。
    </p>

    <div v-if="loading && !automations.length" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取自动化…
    </div>
    <div v-else-if="loadError" class="state state--error" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="text-btn" @click="load">重试</button>
    </div>
    <div v-else-if="!automations.length" class="empty">
      <h2>暂无自动化</h2>
      <p>可以按周期或事件运行；声明发现结果的 Bot 用事件自动化做增量发现。</p>
    </div>
    <div v-else class="list">
      <article v-for="automation in automations" :key="automation.automation_id" class="row">
        <div class="row-head">
          <div class="row-copy">
            <h3>{{ kindLabel(automation.kind) }}</h3>
            <p>{{ describeAutomation(automation) }}</p>
            <p v-if="automation.kind === 'LOOK_AROUND'" class="muted small">
              旧版固定巡检；新的发现请用事件自动化。
            </p>
            <p class="row-meta">
              {{ automationReason(automation) || (automation.enabled ? '已启用' : '已暂停') }}
              <template v-if="!automationBlocked(automation) && automation.enabled && automation.next_run_at">
                · 下次 {{ formatTime(automation.next_run_at) }}
              </template>
              <template v-if="automation.last_run">
                · 上次 {{ formatTime(automation.last_run.at) }}
                {{ lastRunLabel(automation.last_run.status) }}
              </template>
            </p>
          </div>
          <span
            class="chip"
            :class="{ 'chip--accent': automation.enabled && !automationBlocked(automation) }"
          >
            {{
              automationBlocked(automation)
                ? '不可运行'
                : automation.enabled
                  ? '已启用'
                  : '已暂停'
            }}
          </span>
        </div>
        <div v-if="canManage" class="row-actions">
          <button
            type="button"
            class="btn"
            :disabled="Boolean(busyId) || (!automation.enabled && automationBlocked(automation))"
            @click="toggleEnabled(automation)"
          >
            <Loader2 v-if="busyId === automation.automation_id" :size="13" class="spinning" />
            <Pause v-else-if="automation.enabled" :size="13" />
            <Play v-else :size="13" />
            {{ automation.enabled ? '暂停' : '恢复' }}
          </button>
          <button
            type="button"
            class="btn"
            :disabled="
              Boolean(busyId) ||
              Boolean(blockedReason) ||
              automationBlocked(automation)
            "
            @click="runNow(automation)"
          >
            <Play :size="13" />
            立即运行
          </button>
          <button
            type="button"
            class="btn btn-ghost"
            :disabled="
              Boolean(busyId) ||
              Boolean(blockedReason) ||
              automationBlocked(automation)
            "
            @click="openEditor(automation)"
          >
            <Pencil :size="13" />
            编辑
          </button>
          <button
            type="button"
            class="btn btn-ghost"
            :disabled="Boolean(busyId)"
            @click="remove(automation)"
          >
            <Trash2 :size="13" />
            删除
          </button>
        </div>
      </article>
    </div>

    <div v-if="canManage && !blockedReason && canCreateAutomation" class="create-row">
      <button type="button" class="primary-btn" @click="openEditor(null)">
        <Plus :size="14" />
        新建自动化
      </button>
    </div>

    <a-modal
      v-if="editor"
      :open="true"
      :title="editor.step === 1 ? '核对默认值' : '确认影响'"
      :footer="null"
      :width="680"
      @cancel="closeEditor"
    >
      <p class="eyebrow">{{ editor.step === 1 ? '第 1 步' : '第 2 步' }}</p>
      <template v-if="editor.step === 1">
        <label class="field">
          <span>类型</span>
          <select
            :value="editor.kind"
            :disabled="Boolean(editor.automationId)"
            @change="setEditorKind($event.target.value)"
          >
            <option value="SCHEDULE" :disabled="needsPlaneBinding">周期</option>
            <option value="EVENT" :disabled="needsPlaneBinding">事件</option>
            <option v-if="editor.kind === 'LOOK_AROUND'" value="LOOK_AROUND" disabled>
              四处看看（旧版）
            </option>
          </select>
        </label>

        <template v-if="editor.kind !== 'EVENT'">
          <div class="field-grid">
            <label class="field">
              <span>周期</span>
              <select v-model="editor.schedule.every">
                <option value="hourly">每小时</option>
                <option value="daily">每天</option>
                <option value="workdays">工作日</option>
                <option value="weekly">每周</option>
              </select>
            </label>
            <label class="field">
              <span>时间</span>
              <input
                :value="editor.schedule.at"
                type="time"
                step="60"
                @change="setScheduleAt($event.target.value)"
              />
            </label>
          </div>
          <label v-if="editor.schedule.every !== 'hourly'" class="field">
            <span>多次触发（可选，逗号分隔）</span>
            <input
              :value="editor.schedule.times.join(', ')"
              type="text"
              placeholder="例如 08:00, 12:00, 16:00, 20:00"
              @change="setScheduleTimes($event.target.value)"
            />
          </label>
          <div v-if="editor.schedule.every === 'weekly'" class="field">
            <span>星期</span>
            <div class="weekdays">
              <label v-for="day in weekdays" :key="day.value" class="option">
                <input v-model="editor.schedule.weekdays" type="checkbox" :value="day.value" />
                <span>{{ day.label }}</span>
              </label>
            </div>
          </div>
          <label class="field">
            <span>时区</span>
            <input v-model="editor.schedule.timezone" type="text" placeholder="Asia/Shanghai" />
          </label>
        </template>

        <div v-else class="field">
          <span>事件</span>
          <div class="event-list">
            <label v-for="eventKey in eventKeys" :key="eventKey.key" class="option">
              <input v-model="editor.eventKeys" type="checkbox" :value="eventKey.key" />
              <span>{{ eventKey.label }}</span>
            </label>
          </div>
          <div
            v-for="eventKey in editor.eventKeys"
            :key="`filters-${eventKey}`"
            class="event-filters"
          >
            <strong>{{
              eventKeys.find((item) => item.key === eventKey)?.label || eventKey
            }}</strong>
            <label
              v-for="field in eventFilterFieldsFor(eventKey, eventKeys, eventFilterFields)"
              :key="field.key"
              class="filter-field"
            >
              <span>{{ field.label }}</span>
              <input
                :value="filterText(eventKey, field.key)"
                type="text"
                :placeholder="field.placeholder"
                @change="setEventFilter(eventKey, field.key, $event.target.value)"
              />
            </label>
          </div>
        </div>

        <label class="field">
          <span>要交付什么</span>
          <textarea
            v-model="editor.intent"
            rows="2"
            maxlength="4000"
            :disabled="briefLoading || editor.saving"
            placeholder="说明这次自动化要形成的结果或更新"
            @input="markBriefDirty('intent')"
          />
        </label>

        <div class="brief-editor">
          <div class="brief-editor-head">
            <div>
              <strong>范围、目标、交付与写入边界</strong>
              <p>只显示该实例可用的目录字段；未选择时沿用现有默认交付。</p>
            </div>
            <button
              type="button"
              class="text-btn"
              :disabled="briefLoading || !editor"
              @click="resolveBrief"
            >
              {{ briefLoading ? '正在核对…' : '核对当前选择' }}
            </button>
          </div>
          <p v-if="briefError" class="inline-error" role="alert">
            {{ briefError }}
            <button type="button" class="text-btn" @click="loadBriefForm(editor?.automationId)">
              重试
            </button>
          </p>
          <p v-if="briefLoading && !taskBriefForm" class="muted small" role="status">
            正在读取任务目录…
          </p>
          <BotTaskBriefFields
            v-if="taskBriefForm"
            v-model="briefDraft"
            :form="taskBriefForm"
            :preview="briefPreview"
            :disabled="editor.saving"
            @change="markBriefDirty"
          />
        </div>

        <p class="muted small">将按：{{ describeDraft() }}</p>
        <p v-if="editor.error" class="inline-error" role="alert">{{ editor.error }}</p>
        <div class="modal-foot">
          <button type="button" class="btn btn-ghost" @click="closeEditor">取消</button>
          <button type="button" class="primary-btn" @click="nextStep">下一步</button>
        </div>
      </template>

      <template v-else>
        <dl class="kv">
          <dt>Bot</dt>
          <dd>{{ botDisplayName(instance) }}</dd>
          <dt>类型</dt>
          <dd>{{ kindLabel(editor.kind) }}</dd>
          <dt>计划</dt>
          <dd>{{ describeDraft() }}</dd>
          <template v-if="briefSummary">
            <dt>任务简报</dt>
            <dd>{{ briefSummary }}</dd>
          </template>
          <dt>运行身份</dt>
          <dd>以启用者身份在授权范围内运行</dd>
          <dt>边界</dt>
          <dd>{{ botAutomationBoundaryNote(editor.kind) }}</dd>
          <dt>结果去向</dt>
          <dd>事项与站内收件箱（有待你处理或失败时提醒）</dd>
        </dl>
        <p v-if="editor.error" class="inline-error" role="alert">{{ editor.error }}</p>
        <div class="modal-foot">
          <button type="button" class="btn btn-ghost" @click="closeEditor">取消</button>
          <button type="button" class="btn" @click="editor.step = 1">返回修改</button>
          <button type="button" class="primary-btn" :disabled="editor.saving" @click="save">
            <Loader2 v-if="editor.saving" :size="14" class="spinning" />
            保存
          </button>
        </div>
      </template>
    </a-modal>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Loader2, Lock, Pause, Pencil, Play, Plus, Trash2 } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'
import BotTaskBriefFields from '@/components/bots/BotTaskBriefFields.vue'
import { botDisplayName } from '@/utils/bot_mentions'
import {
  botAutomationBoundary,
  botAutomationBoundaryNote,
  botAutomationNeedsPlane
} from '@/utils/botRuns'
import {
  taskBriefCollaboration,
  taskBriefDefaults,
  taskBriefLoadedIntent,
  taskBriefParams,
  taskBriefResolvePayload,
  taskBriefSummary
} from '@/utils/botTaskBrief'
import {
  applyScheduleAt,
  applyScheduleTimes,
  eventFilterFieldsFor,
  normalizeTimes,
  parseCommaList
} from './botAutomationDraft'

const props = defineProps({
  instance: { type: Object, required: true },
  projection: { type: Object, default: null },
  canManage: { type: Boolean, default: false }
})
const emit = defineEmits(['changed', 'open-items'])

const automations = ref([])
const loading = ref(false)
const loadError = ref('')
const notice = ref(null)
const busyId = ref('')
const editor = ref(null)
const taskBriefForm = ref(null)
const briefDraft = ref(taskBriefDefaults(null))
const briefPreview = ref(null)
const briefLoading = ref(false)
const briefError = ref('')
let briefVersion = 0

const weekdays = [
  { value: 1, label: '周一' },
  { value: 2, label: '周二' },
  { value: 3, label: '周三' },
  { value: 4, label: '周四' },
  { value: 5, label: '周五' },
  { value: 6, label: '周六' },
  { value: 7, label: '周日' }
]

const eventKeys = [
  {
    key: 'research_chain.stage_submitted',
    label: '科研链阶段提交',
    filters: ['chain_ids', 'project_ids', 'statuses']
  },
  {
    key: 'research_chain.material_uploaded',
    label: '科研链材料上传',
    filters: ['chain_ids', 'project_ids', 'statuses']
  },
  {
    key: 'research_chain.task_updated',
    label: '科研链任务更新',
    filters: ['chain_ids', 'project_ids', 'statuses']
  },
  {
    key: 'work_item.status_changed',
    label: '工作项状态变化',
    filters: ['project_ids', 'statuses']
  },
  {
    key: 'reagent.alert_created',
    label: '试剂预警新建',
    filters: ['project_ids', 'statuses', 'severity']
  }
]

const eventFilterFields = [
  { key: 'chain_ids', label: '链 ID', placeholder: '多个 UUID 用逗号分隔' },
  { key: 'project_ids', label: '项目 ID', placeholder: '多个 UUID 用逗号分隔' },
  { key: 'statuses', label: '状态', placeholder: '例如 Done, BLOCKED' },
  { key: 'severity', label: '严重级别', placeholder: '例如 2, 3' }
]

const kindLabel = (kind) =>
  ({
    SCHEDULE: '周期',
    EVENT: '事件',
    LOOK_AROUND: '四处看看'
  })[kind] || kind

const lastRunLabel = (status) =>
  ({
    completed: '完成',
    failed: '失败',
    cancelled: '已取消',
    skipped: '已跳过'
  })[status] || status

const formatTime = (value) => {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString()
}

const describeSchedule = (schedule) => {
  if (!schedule) return '未设置周期'
  const every =
    { hourly: '每小时', daily: '每天', workdays: '工作日', weekly: '每周' }[schedule.every] ||
    schedule.every
  const weekdayText =
    Array.isArray(schedule.weekdays) && schedule.weekdays.length
      ? `（${schedule.weekdays.map((day) => weekdays.find((item) => item.value === day)?.label || day).join('、')}）`
      : ''
  const triggerText =
    Array.isArray(schedule.times) && schedule.times.length > 1
      ? schedule.times.join('、')
      : schedule.at || ''
  return `${every}${weekdayText} ${triggerText} ${schedule.timezone || ''}`.trim()
}

const describeAutomation = (automation) => {
  if (automation.kind === 'EVENT') {
    const keys = Array.isArray(automation.events) ? automation.events : []
    const filtered = keys.filter((entry) =>
      Object.values(entry.filters || {}).some((value) => value?.length)
    )
    return `${keys.length} 个事件订阅${filtered.length ? ` · ${filtered.length} 个带过滤` : ''}`
  }
  return describeSchedule(automation.schedule)
}

const describeDraft = () => {
  const state = editor.value
  if (!state) return ''
  if (state.kind === 'EVENT') {
    const labels = state.eventKeys.map(
      (key) => eventKeys.find((item) => item.key === key)?.label || key
    )
    return labels.length ? `事件：${labels.join('、')}` : '尚未选择事件'
  }
  return describeSchedule(state.schedule)
}

const blockedReason = computed(() => {
  const create = props.projection?.automation?.create
  if (!create) return '自动化适用性尚未加载。'
  return create.available ? '' : create.reason || '当前不能新建自动化。'
})

const needsPlaneBinding = computed(() =>
  botAutomationNeedsPlane(props.instance, props.projection)
)
const canCreateAutomation = computed(() => !blockedReason.value)
const automationReason = (automation) =>
  botAutomationBoundary(props.instance, automation, props.projection)
const automationBlocked = (automation) => Boolean(automationReason(automation))
const briefSummary = computed(() =>
  editor.value && briefPreview.value
    ? taskBriefSummary(briefPreview.value, briefDraft.value, {
        intent: editor.value.intent
      })
    : ''
)

const load = async () => {
  const requestedId = props.instance.instance_id
  loading.value = true
  loadError.value = ''
  try {
    const response = await botApi.listAutomations(requestedId)
    if (requestedId !== props.instance.instance_id) return
    automations.value = Array.isArray(response?.automations) ? response.automations : []
  } catch (failure) {
    if (requestedId !== props.instance.instance_id) return
    loadError.value =
      failure?.response?.data?.detail?.message || failure?.message || '无法读取自动化'
  } finally {
    if (requestedId === props.instance.instance_id) loading.value = false
  }
}

const filterText = (eventKey, field) => {
  const values = editor.value?.eventFilters?.[eventKey]?.[field]
  return Array.isArray(values) ? values.join(', ') : ''
}

const setEventFilter = (eventKey, field, value) => {
  if (!editor.value) return
  const values = parseCommaList(value)
  editor.value.eventFilters = {
    ...(editor.value.eventFilters || {}),
    [eventKey]: {
      ...(editor.value.eventFilters?.[eventKey] || {}),
      [field]: values
    }
  }
}

const setScheduleAt = (value) => {
  if (!editor.value || !value) return
  editor.value.schedule = applyScheduleAt(editor.value.schedule, value)
}

const setScheduleTimes = (value) => {
  if (!editor.value) return
  editor.value.schedule = applyScheduleTimes(editor.value.schedule, value)
}

const setEditorKind = (kind) => {
  if (!editor.value) return
  const defaults = props.instance.bot?.automation_defaults?.schedule || {}
  let schedule = editor.value.schedule
  if (kind === 'SCHEDULE') {
    schedule = {
      every: defaults.every || 'daily',
      at: defaults.at || '08:00',
      weekdays: Array.isArray(defaults.weekdays) ? [...defaults.weekdays] : [],
      times: Array.isArray(defaults.times) ? [...defaults.times] : [],
      timezone: defaults.timezone || 'Asia/Shanghai'
    }
  }
  editor.value = { ...editor.value, kind, schedule, error: '' }
}

const loadBriefForm = async (automationId = '') => {
  const requestedId = props.instance.instance_id
  const version = ++briefVersion
  taskBriefForm.value = null
  briefPreview.value = null
  briefDraft.value = taskBriefDefaults(null)
  briefLoading.value = true
  briefError.value = ''
  try {
    const response = await botApi.getTaskBriefForm(requestedId, {
      surface: 'automation',
      automation_id: automationId || undefined
    })
    if (
      version !== briefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return
    }
    taskBriefForm.value = response
    briefDraft.value = taskBriefDefaults(response)
    briefPreview.value = response
    if (editor.value) {
      editor.value.intent = taskBriefLoadedIntent(editor.value, response.intent)
    }
  } catch (failure) {
    if (
      version !== briefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return
    }
    briefError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '任务目录暂时无法读取'
  } finally {
    if (
      version === briefVersion &&
      requestedId === props.instance.instance_id
    ) {
      briefLoading.value = false
    }
  }
}

const markBriefDirty = (section) => {
  if (!editor.value) return
  editor.value.error = ''
  if (section !== 'time_window') {
    editor.value.briefCollaborationDirty = true
    briefPreview.value = null
    briefError.value = ''
  } else {
    editor.value.briefParamsDirty = true
  }
}

const resolveBrief = async () => {
  if (!taskBriefForm.value || briefLoading.value) return null
  const requestedId = props.instance.instance_id
  const version = ++briefVersion
  briefLoading.value = true
  briefError.value = ''
  try {
    const collaborationDirty = editor.value?.briefCollaborationDirty === true
    const response = await botApi.resolveTaskBriefForm(
      requestedId,
      collaborationDirty
        ? taskBriefResolvePayload(briefDraft.value)
        : { params: taskBriefParams(briefDraft.value) },
      {
        surface: 'automation',
        automation_id: editor.value?.automationId || undefined
      }
    )
    if (
      version !== briefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return null
    }
    if (response?.can_submit && response.selection?.params) {
      briefDraft.value = {
        ...briefDraft.value,
        params: { ...response.selection.params }
      }
    }
    briefPreview.value =
      !collaborationDirty && briefPreview.value
        ? {
            ...briefPreview.value,
            time_window: response.time_window,
            errors: response.errors,
            can_submit: response.can_submit
          }
        : response
    if (!response?.can_submit) {
      if (editor.value) {
        editor.value.error =
          response?.errors?.[0]?.reason || '任务简报还有未解决的问题。'
      }
      return response
    }
    return response
  } catch (failure) {
    if (
      version !== briefVersion ||
      requestedId !== props.instance.instance_id
    ) {
      return null
    }
    briefError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '任务简报暂时无法核对'
    if (editor.value) editor.value.error = briefError.value
    return null
  } finally {
    if (
      version === briefVersion &&
      requestedId === props.instance.instance_id
    ) {
      briefLoading.value = false
    }
  }
}

const openEditor = (automation) => {
  notice.value = null
  if (automation) {
    const schedule = automation.schedule || {
      every: 'daily',
      at: '08:00',
      timezone: 'Asia/Shanghai'
    }
    editor.value = {
      automationId: automation.automation_id,
      revision: automation.revision,
      enabled: Boolean(automation.enabled),
      step: 1,
      kind: automation.kind,
      schedule: {
        every: schedule.every || 'daily',
        at: schedule.at || '08:00',
        weekdays: Array.isArray(schedule.weekdays) ? [...schedule.weekdays] : [],
        times: Array.isArray(schedule.times) ? [...schedule.times] : [],
        timezone: schedule.timezone || 'Asia/Shanghai'
      },
      eventKeys: Array.isArray(automation.events)
        ? automation.events.map((entry) => entry.event_key).filter(Boolean)
        : [],
      eventFilters: Object.fromEntries(
        (automation.events || []).map((entry) => [entry.event_key, { ...(entry.filters || {}) }])
      ),
      intent: '',
      briefCollaborationDirty: false,
      briefParamsDirty: false,
      originalParams: { ...(automation.params || {}) },
      saving: false,
      error: ''
    }
    void loadBriefForm(automation.automation_id)
    return
  }
  const defaults = props.instance.bot?.automation_defaults?.schedule || {}
  const defaultKind = props.instance.bot?.automation_defaults?.events?.length ? 'EVENT' : 'SCHEDULE'
  editor.value = {
    automationId: null,
    revision: null,
    enabled: true,
    step: 1,
    kind: defaultKind,
    schedule: {
      every: defaults.every || 'daily',
      at: defaults.at || '08:00',
      weekdays: Array.isArray(defaults.weekdays) ? [...defaults.weekdays] : [],
      times: Array.isArray(defaults.times) ? [...defaults.times] : [],
      timezone: defaults.timezone || 'Asia/Shanghai'
    },
    eventKeys: [...(props.instance.bot?.automation_defaults?.events || [])],
    eventFilters: Object.fromEntries(
      (props.instance.bot?.automation_defaults?.events || []).map((eventKey) => [eventKey, {}])
    ),
    intent: '',
    briefCollaborationDirty: false,
    briefParamsDirty: false,
    originalParams: {},
    saving: false,
    error: ''
  }
  void loadBriefForm()
}

const closeEditor = () => {
  briefVersion += 1
  editor.value = null
  taskBriefForm.value = null
  briefPreview.value = null
  briefDraft.value = taskBriefDefaults(null)
  briefLoading.value = false
  briefError.value = ''
}

const nextStep = async () => {
  const state = editor.value
  if (!state) return
  state.error = ''
  if (needsPlaneBinding.value) {
    state.error = '请先接入 Plane 工作区，再新建或编辑 Plane 型自动化'
    return
  }
  if (state.kind === 'EVENT' && !state.eventKeys.length) {
    state.error = '请选择至少一个事件'
    return
  }
  if (
    state.kind !== 'EVENT' &&
    state.schedule.every === 'weekly' &&
    !state.schedule.weekdays.length
  ) {
    state.error = '每周周期至少选择一天'
    return
  }
  if (
    state.kind !== 'EVENT' &&
    state.schedule.every !== 'hourly' &&
    state.schedule.times.length > 24
  ) {
    state.error = '多次触发最多填写 24 个时点'
    return
  }
  if (
    state.kind !== 'EVENT' &&
    state.schedule.every !== 'hourly' &&
    state.schedule.times.some((value) => !/^([01]\d|2[0-3]):[0-5]\d$/.test(value))
  ) {
    state.error = '多次触发必须使用 HH:MM，并用逗号分隔'
    return
  }
  if (state.intent.length > 4000) {
    state.error = '任务说明不能超过 4000 字'
    return
  }
  if (state.briefCollaborationDirty || state.briefParamsDirty) {
    if (!taskBriefForm.value) {
      state.error = briefError.value || '任务目录尚未读取，暂时不能核对任务简报'
      return
    }
    const preview = await resolveBrief()
    if (!preview?.can_submit) return
    const collaboration = taskBriefCollaboration(preview, briefDraft.value, {
      intent: state.intent
    })
    if (collaboration && !collaboration.delivery) {
      state.error = '自动运行必须提前绑定交付位置。'
      return
    }
  }
  state.step = 2
}

const payloadFromEditor = () => {
  const state = editor.value
  const payload = {
    kind: state.kind,
    params: taskBriefForm.value
      ? taskBriefParams(briefDraft.value)
      : { ...state.originalParams },
    enabled: state.enabled !== false
  }
  if (state.briefCollaborationDirty) {
    const collaboration = taskBriefCollaboration(
      briefPreview.value,
      briefDraft.value,
      { intent: state.intent }
    )
    if (collaboration) {
      payload.collaboration = collaboration
      payload.task_brief_selection = taskBriefResolvePayload(briefDraft.value)
    }
  }
  if (state.kind === 'EVENT') {
    payload.events = state.eventKeys.map((eventKey) => ({
      event_key: eventKey,
      filters: state.eventFilters?.[eventKey] || {}
    }))
  } else {
    const schedule = {
      every: state.schedule.every,
      at: state.schedule.at,
      timezone: state.schedule.timezone || 'Asia/Shanghai'
    }
    if (state.schedule.every === 'weekly') {
      schedule.weekdays = [...state.schedule.weekdays]
    }
    if (state.schedule.every !== 'hourly' && state.schedule.times.length) {
      schedule.times = normalizeTimes(state.schedule.times, schedule.at)
    }
    payload.schedule = schedule
  }
  return payload
}

const save = async () => {
  const state = editor.value
  if (!state || state.saving) return
  if (needsPlaneBinding.value) {
    state.error = '请先接入 Plane 工作区，再新建或编辑 Plane 型自动化'
    return
  }
  if (state.briefCollaborationDirty) {
    if (!briefPreview.value?.can_submit) {
      state.error =
        briefPreview.value?.errors?.[0]?.reason ||
        briefError.value ||
        '任务简报尚未通过核对'
      return
    }
    const collaboration = taskBriefCollaboration(
      briefPreview.value,
      briefDraft.value,
      { intent: state.intent }
    )
    if (collaboration && !collaboration.delivery) {
      state.error = '自动运行必须提前绑定交付位置。'
      return
    }
  }
  state.saving = true
  state.error = ''
  try {
    if (state.automationId) {
      const payload = payloadFromEditor()
      delete payload.kind
      await botApi.updateAutomation(props.instance.instance_id, state.automationId, {
        revision: state.revision,
        ...payload
      })
    } else {
      await botApi.createAutomation(props.instance.instance_id, payloadFromEditor())
    }
    closeEditor()
    notice.value = { kind: 'success', text: '自动化已保存。' }
    await load()
    emit('changed')
  } catch (failure) {
    state.error =
      failure?.response?.data?.detail?.message || failure?.message || '保存失败，请留在原地重试'
  } finally {
    if (editor.value) editor.value.saving = false
  }
}

const toggleEnabled = async (automation) => {
  if (busyId.value) return
  busyId.value = automation.automation_id
  notice.value = null
  try {
    await botApi.updateAutomation(props.instance.instance_id, automation.automation_id, {
      revision: automation.revision,
      enabled: !automation.enabled
    })
    await load()
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: failure?.response?.data?.detail?.message || failure?.message || '开关保存失败'
    }
  } finally {
    busyId.value = ''
  }
}

const runNow = async (automation) => {
  if (busyId.value) return
  busyId.value = automation.automation_id
  notice.value = null
  try {
    const item = await botApi.runAutomationNow(props.instance.instance_id, automation.automation_id)
    notice.value = {
      kind: 'success',
      text: `已创建事项：${item?.title || '立即运行'}`,
      itemId: item?.item_id || ''
    }
    await load()
    emit('changed')
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: failure?.response?.data?.detail?.message || failure?.message || '立即运行没有开始'
    }
  } finally {
    busyId.value = ''
  }
}

const remove = async (automation) => {
  if (busyId.value) return
  if (!window.confirm(`删除「${kindLabel(automation.kind)}」自动化？历史事项会保留。`)) return
  busyId.value = automation.automation_id
  notice.value = null
  try {
    await botApi.deleteAutomation(props.instance.instance_id, automation.automation_id)
    await load()
    emit('changed')
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: failure?.response?.data?.detail?.message || failure?.message || '删除失败'
    }
  } finally {
    busyId.value = ''
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    automations.value = []
    briefVersion += 1
    editor.value = null
    taskBriefForm.value = null
    briefPreview.value = null
    briefDraft.value = taskBriefDefaults(null)
    briefLoading.value = false
    briefError.value = ''
    notice.value = null
    void load()
  }
)

onMounted(load)

defineExpose({ reload: load })
</script>

<style scoped>
.automations-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.state,
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 32px 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
  text-align: center;
}

.empty h2 {
  margin: 0;
  font-size: 14px;
  color: var(--color-text);
}

.empty p {
  margin: 0;
}

.state {
  flex-direction: row;
  justify-content: center;
}

.list {
  display: flex;
  flex-direction: column;
}

.row {
  padding: 12px 0;
  border-top: 1px solid var(--gray-150);
}

.row-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.row-copy h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
}

.row-copy p {
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.row-copy .row-meta {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.chip {
  flex: 0 0 auto;
  padding: 2px 7px;
  border: 1px solid var(--gray-150);
  border-radius: 999px;
  color: var(--color-text-secondary);
  font-size: 10px;
}

.chip--accent {
  border-color: var(--main-200);
  background: var(--main-30);
  color: var(--main-700);
}

.btn,
.primary-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 28px;
  padding: 0 10px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  cursor: pointer;
}

.primary-btn {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn:disabled,
.primary-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.btn-ghost {
  border-color: transparent;
  background: transparent;
  color: var(--color-text-secondary);
}

.btn-ghost:hover {
  background: var(--gray-100);
}

.text-btn {
  margin-left: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 11px;
  cursor: pointer;
}

.blocked-note {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 12px;
}

.boundary-note {
  margin: 0;
  padding-left: 9px;
  border-left: 2px solid var(--gray-150);
  color: var(--color-text-tertiary);
  font-size: 11px;
  line-height: 1.6;
}

.notice {
  display: flex;
  align-items: center;
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gray-50);
  font-size: 12px;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.create-row {
  display: flex;
  padding-top: 8px;
  border-top: 1px solid var(--gray-150);
}

.inline-error {
  margin: 0;
  color: var(--color-error-700);
  font-size: 12px;
}

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 11px;
}

.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  background: rgb(0 0 0 / 35%);
}

.modal {
  display: flex;
  width: min(500px, 100%);
  max-height: 90vh;
  flex-direction: column;
  gap: 12px;
  padding: 18px;
  overflow-y: auto;
  border-radius: 12px;
  background: var(--gray-0);
}

.modal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.eyebrow {
  margin: 0 0 3px;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.modal-head h2 {
  margin: 0;
  font-size: 16px;
}

.icon-btn {
  display: inline-flex;
  width: 28px;
  height: 28px;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-tertiary);
  cursor: pointer;
}

.icon-btn:hover {
  background: var(--gray-100);
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.field > span {
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.field input,
.field select,
.field textarea {
  min-height: 32px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.field textarea {
  padding-top: 6px;
  padding-bottom: 6px;
  font-family: inherit;
  line-height: 1.5;
  resize: vertical;
}

.brief-editor {
  display: grid;
  gap: 8px;
  margin-top: 4px;
  padding-top: 10px;
  border-top: 1px solid var(--gray-150);
}

.brief-editor-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.brief-editor-head strong {
  color: var(--color-text);
  font-size: 12px;
  font-weight: 500;
}

.brief-editor-head p {
  margin: 3px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.field-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

.weekdays,
.event-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
  gap: 6px;
}

.event-filters {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-top: 8px;
  padding: 10px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
}

.event-filters strong {
  grid-column: 1 / -1;
  font-size: 12px;
  font-weight: 500;
}

.filter-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  color: var(--color-text-secondary);
  font-size: 11px;
}

.filter-field input {
  min-width: 0;
  padding: 6px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.option {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.param {
  display: grid;
  grid-template-columns: 1fr 1.4fr;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.kv {
  display: grid;
  grid-template-columns: 84px 1fr;
  gap: 8px 12px;
  margin: 0;
  font-size: 12px;
}

.kv dt {
  color: var(--color-text-tertiary);
}

.kv dd {
  margin: 0;
  color: var(--color-text);
}

.modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 4px;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
