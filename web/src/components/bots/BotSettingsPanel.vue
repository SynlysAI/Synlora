<template>
  <div class="settings-panel">
    <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
      {{ notice.text }}
    </p>
    <p v-if="!canManage" class="blocked-note" role="status">
      只有启用者与管理员可以修改设置。
    </p>

    <div v-if="loading" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取设置…
    </div>
    <div v-else-if="loadError" class="state state--error" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="text-btn" @click="load">重试</button>
    </div>
    <form v-else class="form" @submit.prevent="save">
      <section class="section">
        <h3>身份</h3>
        <label class="field">
          <span>名称</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            :disabled="!canManage"
            aria-label="Bot 名称"
          />
        </label>
        <div class="field">
          <span>头像</span>
          <div class="avatar-row">
            <BotAvatar :avatar="form.avatar" :name="form.name || name" :size="40" />
            <button
              type="button"
              class="btn"
              :disabled="!canManage"
              @click="avatarOpen = true"
            >
              <Pencil :size="13" />
              换头像
            </button>
          </div>
        </div>
        <label class="field">
          <span>一句话职责</span>
          <textarea
            v-model="form.purpose"
            rows="2"
            maxlength="200"
            :disabled="!canManage || !definition.editable"
            aria-label="一句话职责"
          />
          <small v-if="!definition.editable" class="muted">
            预置模板的职责与能力由模板维护；可在这里覆盖实例名称与头像。
          </small>
        </label>
      </section>

      <section class="section">
        <h3>能力</h3>
        <div class="field">
          <span>工具档位</span>
          <div class="chips">
            <button
              v-for="tier in toolTiers"
              :key="tier"
              type="button"
              class="chip"
              :class="{ 'is-on': form.requiresTools.includes(tier) }"
              :aria-pressed="form.requiresTools.includes(tier)"
              :disabled="!canManage || !definition.editable"
              @click="toggleTier(tier)"
            >
              {{ tier }}
            </button>
          </div>
        </div>
        <label class="field">
          <span>结果类型</span>
          <select
            v-model="form.resultKind"
            :disabled="!canManage || !definition.editable"
          >
            <option value="report">报告</option>
            <option value="findings">发现</option>
            <option value="json">JSON</option>
          </select>
        </label>
      </section>

      <section class="section">
        <h3>权限与可见性</h3>
        <label class="field">
          <span>默认审批模式</span>
          <select v-model="form.approvalMode" :disabled="!canManage">
            <option value="default">危险时询问</option>
            <option value="always_trust">总是允许</option>
          </select>
        </label>
        <div class="field">
          <span>谁能问</span>
          <div class="seg" role="group" aria-label="可见性">
            <button
              v-for="layer in visibleVisibilityOptions"
              :key="layer.value"
              type="button"
              :class="{ 'is-on': form.visibility === layer.value }"
              :aria-pressed="form.visibility === layer.value"
              :disabled="!canManage || workspaceLocked"
              @click="form.visibility = layer.value"
            >
              {{ layer.label }}
            </button>
          </div>
          <small v-if="workspaceLocked" class="muted">
            工作区实例由管理员在 Plane「工作区设置 › Bot」上架与调整谁能问。
          </small>
          <small v-else-if="instance.visibility !== 'workspace'" class="muted">
            工作区可见性请在 Plane「工作区设置 › Bot」上架；这里可切换个人与团队。
          </small>
        </div>

        <template v-if="form.visibility === 'team'">
          <div class="field">
            <span>部门</span>
            <div class="option-grid">
              <label v-for="department in teamOptions.departments" :key="department.id" class="option">
                <input
                  v-model="form.team.department_ids"
                  type="checkbox"
                  :value="department.id"
                  :disabled="!canManage"
                />
                <span>{{ department.name }}</span>
              </label>
            </div>
            <p v-if="!teamOptions.departments.length" class="muted small">暂无可选部门。</p>
          </div>
          <div class="field">
            <span>成员</span>
            <input
              v-model="memberQuery"
              type="search"
              placeholder="搜索成员"
              :disabled="!canManage"
            />
            <div class="option-grid option-grid--members">
              <label v-for="member in filteredMembers" :key="member.uid" class="option">
                <input
                  v-model="form.team.user_uids"
                  type="checkbox"
                  :value="member.uid"
                  :disabled="!canManage"
                />
                <span>{{ member.name }}</span>
              </label>
            </div>
          </div>
        </template>

        <div v-if="instance.plane_workspace && form.visibility === 'workspace'" class="readonly-box">
          <p>工作区：{{ instance.plane_workspace.workspace_slug || instance.plane_workspace.workspace_id }}</p>
          <p>
            谁能问：
            {{ instance.plane_workspace.ask_scope === 'users' ? `指定成员（${instance.plane_workspace.ask_user_ids?.length || 0} 人）` : '全部成员' }}
          </p>
        </div>
      </section>

      <section class="section">
        <h3>自动化与记忆</h3>
        <label class="check-row">
          <input
            v-model="form.memoryEnabled"
            type="checkbox"
            :disabled="!canManage"
            @change="onMemoryToggle"
          />
          <span>实例记忆</span>
        </label>
        <label class="check-row">
          <input
            v-model="form.lookAroundEnabled"
            type="checkbox"
            :disabled="!canManage || !automationApproved"
          />
          <span>四处看看（自发发现建议）</span>
        </label>
        <label class="check-row">
          <input
            v-model="form.memoryUpkeepEnabled"
            type="checkbox"
            :disabled="!canManage || !automationApproved || !form.memoryEnabled"
          />
          <span>夜间记忆整理</span>
        </label>
        <p v-if="!automationApproved" class="muted small">
          这个 Bot 还没有获得无人值守批准，自动化入口不可用。
        </p>
      </section>

      <section class="section">
        <h3>配额</h3>
        <div class="field-grid">
          <label class="field">
            <span>并发上限</span>
            <input
              v-model.number="form.concurrencyLimit"
              type="number"
              min="1"
              max="20"
              :disabled="!canManage"
            />
          </label>
          <label class="field">
            <span>每日无值守上限</span>
            <input
              v-model.number="form.dailyUnattendedLimit"
              type="number"
              min="0"
              max="500"
              :disabled="!canManage"
            />
          </label>
        </div>
      </section>

      <section class="section">
        <h3>通知与升级</h3>
        <div class="field-grid">
          <label class="field">
            <span>收件人</span>
            <select v-model="form.notification.recipients.mode" :disabled="!canManage">
              <option value="owner">启用者</option>
              <option value="ask_scope">可问范围</option>
              <option value="roles">指定角色</option>
            </select>
          </label>
          <label v-if="form.notification.recipients.mode === 'roles'" class="field">
            <span>角色（逗号分隔）</span>
            <input
              v-model="recipientRolesText"
              type="text"
              placeholder="mentor, main_pi"
              :disabled="!canManage"
            />
          </label>
        </div>
        <label class="check-row">
          <input
            v-model="form.notification.escalation.enabled"
            type="checkbox"
            :disabled="!canManage"
          />
          <span>待处理超时升级</span>
        </label>
        <div v-if="form.notification.escalation.enabled" class="field-grid">
          <label class="field">
            <span>升级时限（小时）</span>
            <input
              v-model.number="form.notification.escalation.after_hours"
              type="number"
              min="1"
              max="720"
              :disabled="!canManage"
            />
          </label>
          <label class="field">
            <span>升级对象</span>
            <select v-model="form.notification.escalation.mode" :disabled="!canManage">
              <option value="owner">启用者</option>
              <option value="roles">指定角色</option>
            </select>
          </label>
          <label v-if="form.notification.escalation.mode === 'roles'" class="field">
            <span>升级角色（逗号分隔）</span>
            <input
              v-model="escalationRolesText"
              type="text"
              placeholder="main_pi"
              :disabled="!canManage"
            />
          </label>
        </div>
        <div class="field">
          <span>渠道</span>
          <label class="check-row">
            <input
              v-model="form.notification.channels.inbox"
              type="checkbox"
              :disabled="!canManage"
            />
            <span>站内收件箱</span>
          </label>
          <label class="check-row">
            <input type="checkbox" disabled />
            <span>邮件（v1 暂不投递）</span>
          </label>
          <label class="check-row">
            <input type="checkbox" disabled />
            <span>Webhook（v1 暂不投递）</span>
          </label>
        </div>
        <div class="field-grid">
          <label class="field">
            <span>每日通知上限</span>
            <input
              v-model.number="form.notification.limits.daily_cap"
              type="number"
              min="0"
              max="100"
              :disabled="!canManage"
            />
          </label>
          <label class="field">
            <span>冷却（小时）</span>
            <input
              v-model.number="form.notification.limits.cooldown_hours"
              type="number"
              min="0"
              max="720"
              :disabled="!canManage"
            />
          </label>
        </div>
      </section>

      <section class="section">
        <button
          type="button"
          class="advanced-toggle"
          :aria-expanded="advancedOpen"
          @click="advancedOpen = !advancedOpen"
        >
          {{ advancedOpen ? '收起高级' : '展开高级（模型、步数、摘要、token 上限）' }}
        </button>
        <div v-if="advancedOpen" class="advanced-body">
          <p v-if="!definition.editable" class="muted small">
            预置模板的高级参数由模板维护，这里只读展示。
          </p>
          <label class="field">
            <span>模型</span>
            <input
              v-model="form.context.model"
              type="text"
              placeholder="留空使用系统默认"
              :disabled="!canManage || !canEditContext('model')"
            />
          </label>
          <div class="field-grid">
            <label class="field">
              <span>单次运行步数</span>
              <input
                v-model.number="form.context.max_execution_steps"
                type="number"
                min="1"
                :disabled="!canManage || !canEditContext('max_execution_steps')"
              />
            </label>
            <label class="field">
              <span>摘要阈值</span>
              <input
                v-model.number="form.context.summary_threshold"
                type="number"
                min="0"
                :disabled="!canManage || !canEditContext('summary_threshold')"
              />
            </label>
            <label class="field">
              <span>摘要后保留消息数</span>
              <input
                v-model.number="form.context.summary_keep_messages"
                type="number"
                min="0"
                :disabled="!canManage || !canEditContext('summary_keep_messages')"
              />
            </label>
            <label class="field">
              <span>工具结果上限（K token）</span>
              <input
                v-model.number="form.context.tool_token_limit"
                type="number"
                min="1"
                :disabled="!canManage || !canEditContext('tool_token_limit')"
              />
            </label>
            <label class="field">
              <span>模型重试次数</span>
              <input
                v-model.number="form.context.model_retry_times"
                type="number"
                min="0"
                :disabled="!canManage || !canEditContext('model_retry_times')"
              />
            </label>
          </div>
        </div>
      </section>

      <div class="form-actions">
        <button
          type="submit"
          class="primary-btn"
          :disabled="!canManage || saving || !hasChanges"
        >
          <Loader2 v-if="saving" :size="14" class="spinning" />
          保存设置
        </button>
        <button type="button" class="btn" :disabled="saving || !hasChanges" @click="reset">
          还原
        </button>
        <span v-if="instance.visibility === 'workspace'" class="muted small">
          工作区实例的上架与谁能问在 Plane 管理。
        </span>
      </div>
    </form>

    <BotAvatarPicker
      :open="avatarOpen"
      :model-value="form.avatar"
      :name="form.name || name"
      @update:model-value="form.avatar = $event"
      @close="avatarOpen = false"
    />
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch, watchEffect } from 'vue'
import { Loader2, Pencil } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotAvatarPicker from '@/components/bots/BotAvatarPicker.vue'
import { botApi } from '@/apis/bot_api'

const props = defineProps({
  instance: { type: Object, required: true },
  canManage: { type: Boolean, default: false }
})
const emit = defineEmits(['updated'])

const toolTiers = [
  'research.read',
  'research.experiment_read',
  'workspace.read',
  'workspace.propose',
  'research.propose'
]
const visibilityOptions = [
  { value: 'personal', label: '个人' },
  { value: 'team', label: '团队' },
  { value: 'workspace', label: '工作区' }
]
const visibleVisibilityOptions = computed(() =>
  visibilityOptions.filter(
    (option) => option.value !== 'workspace' || props.instance.visibility === 'workspace'
  )
)

const definition = ref({
  editable: false,
  origin: 'preset',
  bot: {},
  editable_bot: null,
  context: {},
  automation_state: 'none'
})
const loading = ref(false)
const loadError = ref('')
const notice = ref(null)
const saving = ref(false)
const advancedOpen = ref(false)
const avatarOpen = ref(false)
const memberQuery = ref('')
const teamOptions = reactive({ departments: [], users: [] })

const form = reactive({
  name: '',
  avatar: { kind: 'builtin', key: 'general-bot' },
  purpose: '',
  requiresTools: [],
  resultKind: 'report',
  approvalMode: null,
  visibility: 'personal',
  team: { department_ids: [], user_uids: [] },
  memoryEnabled: false,
  lookAroundEnabled: false,
  memoryUpkeepEnabled: false,
  concurrencyLimit: 2,
  dailyUnattendedLimit: 20,
  notification: {
    recipients: { mode: 'owner', roles: [], include_owner: true },
    escalation: { enabled: true, after_hours: 24, mode: 'owner', roles: [] },
    channels: { inbox: true, email: false, webhook: false },
    limits: { daily_cap: 5, cooldown_hours: 24 }
  },
  context: {
    model: '',
    max_execution_steps: 300,
    summary_threshold: 100,
    summary_keep_messages: 10,
    tool_token_limit: 3,
    model_retry_times: 2
  }
})

const snapshot = ref('')
const hydratedNotification = ref(null)
const hydratedApprovalMode = ref('')

const name = computed(() => props.instance.display?.name || props.instance.bot_slug || 'Bot')
const workspaceLocked = computed(() => props.instance.visibility === 'workspace')
const automationApproved = computed(
  () => (definition.value.automation_state || props.instance.automation_state) === 'approved'
)
const canEditContext = (key) =>
  Boolean(
    definition.value.editable &&
      Object.prototype.hasOwnProperty.call(definition.value.context || {}, key)
  )
const filteredMembers = computed(() => {
  const needle = memberQuery.value.trim().toLowerCase()
  if (!needle) return teamOptions.users
  return teamOptions.users.filter((member) => member.name.toLowerCase().includes(needle))
})

const onMemoryToggle = () => {
  if (!form.memoryEnabled) form.memoryUpkeepEnabled = false
}

const recipientRolesText = computed({
  get: () => form.notification.recipients.roles.join(', '),
  set: (value) =>
    (form.notification.recipients.roles = splitList(value))
})
const escalationRolesText = computed({
  get: () => form.notification.escalation.roles.join(', '),
  set: (value) =>
    (form.notification.escalation.roles = splitList(value))
})

const splitList = (value) =>
  String(value || '')
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)

const cloneNotification = (notification = {}) => ({
  recipients: {
    mode: notification.recipients?.mode || 'owner',
    roles: Array.isArray(notification.recipients?.roles)
      ? [...notification.recipients.roles]
      : [],
    include_owner: notification.recipients?.include_owner !== false
  },
  escalation: {
    enabled: notification.escalation?.enabled !== false,
    after_hours: Number(notification.escalation?.after_hours ?? 24),
    mode: notification.escalation?.mode || 'owner',
    roles: Array.isArray(notification.escalation?.roles)
      ? [...notification.escalation.roles]
      : []
  },
  channels: {
    inbox: notification.channels?.inbox !== false,
    email: notification.channels?.email === true,
    webhook: notification.channels?.webhook === true
  },
  limits: {
    daily_cap: Number(notification.limits?.daily_cap ?? 5),
    cooldown_hours: Number(notification.limits?.cooldown_hours ?? 24)
  }
})

const hydrateForm = () => {
  const instance = props.instance
  const bot = definition.value.editable_bot || definition.value.bot || instance.bot || {}
  const capabilities = bot.capabilities || {}
  const context = definition.value.context || {}
  form.name = instance.display?.name || definition.value.name || instance.bot_slug || ''
  form.avatar = { ...(instance.display?.avatar || bot.avatar || { kind: 'builtin', key: 'general-bot' }) }
  form.purpose = bot.purpose || definition.value.description || ''
  form.requiresTools = Array.isArray(capabilities.requires_tools)
    ? [...capabilities.requires_tools]
    : []
  form.resultKind = capabilities.result_kind || 'report'
  form.approvalMode = instance.approval_mode || bot.approval || 'default'
  form.visibility = instance.visibility || 'personal'
  form.team = {
    department_ids: Array.isArray(instance.team?.department_ids)
      ? [...instance.team.department_ids]
      : [],
    user_uids: Array.isArray(instance.team?.user_uids) ? [...instance.team.user_uids] : []
  }
  form.memoryEnabled = Boolean(instance.memory_enabled)
  form.lookAroundEnabled = Boolean(instance.look_around_enabled)
  form.memoryUpkeepEnabled = form.memoryEnabled && Boolean(instance.memory_upkeep_enabled)
  form.concurrencyLimit = Number(instance.concurrency_limit ?? 2)
  form.dailyUnattendedLimit = Number(instance.daily_unattended_limit ?? 20)
  Object.assign(form.notification, cloneNotification(instance.notification || {}))
  hydratedNotification.value = cloneNotification(instance.notification || {})
  hydratedApprovalMode.value = form.approvalMode
  form.context = {
    model: context.model || '',
    max_execution_steps: Number(context.max_execution_steps ?? 300),
    summary_threshold: Number(context.summary_threshold ?? 100),
    summary_keep_messages: Number(context.summary_keep_messages ?? 10),
    tool_token_limit: Number(context.tool_token_limit ?? 3),
    model_retry_times: Number(context.model_retry_times ?? 2)
  }
  snapshot.value = JSON.stringify({
    name: form.name,
    avatar: form.avatar,
    purpose: form.purpose,
    requiresTools: form.requiresTools,
    resultKind: form.resultKind,
    approvalMode: form.approvalMode,
    visibility: form.visibility,
    team: form.team,
    memoryEnabled: form.memoryEnabled,
    lookAroundEnabled: form.lookAroundEnabled,
    memoryUpkeepEnabled: form.memoryUpkeepEnabled,
    concurrencyLimit: form.concurrencyLimit,
    dailyUnattendedLimit: form.dailyUnattendedLimit,
    notification: form.notification,
    context: editableContextValues()
  })
}

const editableContextValues = () => {
  const source = definition.value.context || {}
  return Object.fromEntries(Object.keys(source).map((key) => [key, form.context[key]]))
}

const currentSnapshot = computed(() =>
  JSON.stringify({
    name: form.name,
    avatar: form.avatar,
    purpose: form.purpose,
    requiresTools: form.requiresTools,
    resultKind: form.resultKind,
    approvalMode: form.approvalMode,
    visibility: form.visibility,
    team: form.team,
    memoryEnabled: form.memoryEnabled,
    lookAroundEnabled: form.lookAroundEnabled,
    memoryUpkeepEnabled: form.memoryUpkeepEnabled,
    concurrencyLimit: form.concurrencyLimit,
    dailyUnattendedLimit: form.dailyUnattendedLimit,
    notification: form.notification,
    context: editableContextValues()
  })
)

const hasChanges = computed(() => currentSnapshot.value !== snapshot.value)

const load = async () => {
  loading.value = true
  loadError.value = ''
  try {
    const [definitionResponse, teamResponse] = await Promise.all([
      botApi.getDefinition(props.instance.instance_id),
      botApi.listTeamOptions().catch(() => ({ departments: [], users: [] }))
    ])
    definition.value = definitionResponse || definition.value
    teamOptions.departments = Array.isArray(teamResponse?.departments)
      ? teamResponse.departments
      : []
    teamOptions.users = Array.isArray(teamResponse?.users) ? teamResponse.users : []
    hydrateForm()
  } catch (failure) {
    loadError.value =
      failure?.response?.data?.detail?.message || failure?.message || '无法读取设置'
  } finally {
    loading.value = false
  }
}

const toggleTier = (tier) => {
  form.requiresTools = form.requiresTools.includes(tier)
    ? form.requiresTools.filter((item) => item !== tier)
    : [...form.requiresTools, tier]
}

const reset = () => {
  hydrateForm()
  notice.value = null
}

const sanitizeNotification = () => {
  const notification = cloneNotification(form.notification)
  if (notification.recipients.mode !== 'roles') notification.recipients.roles = []
  if (notification.escalation.mode !== 'roles') notification.escalation.roles = []
  return notification
}

const buildNotificationPatch = () => {
  const current = sanitizeNotification()
  const baseline = hydratedNotification.value || {}
  const patch = {}
  for (const section of ['recipients', 'escalation', 'channels', 'limits']) {
    const changed = {}
    for (const key of Object.keys(current[section] || {})) {
      if (JSON.stringify(current[section][key]) !== JSON.stringify(baseline[section]?.[key])) {
        changed[key] = current[section][key]
      }
    }
    if (changed.roles !== undefined && changed.mode === undefined) {
      changed.mode = current[section].mode
    }
    if (Object.keys(changed).length) patch[section] = changed
  }
  return Object.keys(patch).length ? patch : null
}

const save = async () => {
  if (!props.canManage || saving.value) return
  if (form.visibility === 'team' && !form.team.department_ids.length && !form.team.user_uids.length) {
    notice.value = { kind: 'error', text: '团队实例至少选择一个部门或成员。' }
    return
  }
  const definitionBase = definition.value.editable_bot || definition.value.bot || props.instance.bot || {}
  if (!form.requiresTools.length && (definitionBase.surfaces || []).includes('automation')) {
    notice.value = { kind: 'error', text: '启用自动化的 Bot 至少保留一个工具档位。' }
    return
  }
  saving.value = true
  notice.value = null
  try {
    let latestInstance = props.instance
    const baseBot = definitionBase
    const contextValues = editableContextValues()
    const nextCapabilities = form.requiresTools.length
      ? {
          ...(baseBot.capabilities || {}),
          requires_tools: [...form.requiresTools],
          result_kind: form.resultKind
        }
      : null
    const definitionChanged =
      definition.value.editable &&
      (form.name !== (props.instance.display?.name || definition.value.name) ||
        JSON.stringify(form.avatar) !==
          JSON.stringify(props.instance.display?.avatar || baseBot.avatar || {}) ||
        form.purpose !== (baseBot.purpose || '') ||
        JSON.stringify([...form.requiresTools].sort()) !==
          JSON.stringify([...(baseBot.capabilities?.requires_tools || [])].sort()) ||
        form.resultKind !== (baseBot.capabilities?.result_kind || 'report') ||
        JSON.stringify(contextValues) !== JSON.stringify(definition.value.context || {}))

    if (definitionChanged) {
      const response = await botApi.updateDefinition(props.instance.instance_id, {
        revision: latestInstance.revision,
        name: form.name,
        purpose: form.purpose,
        bot: {
          ...baseBot,
          purpose: form.purpose,
          avatar: form.avatar,
          capabilities: nextCapabilities
        },
        context: contextValues
      })
      if (response?.instance) {
        latestInstance = response.instance
        emit('updated', response.instance)
      }
      if (response?.definition) definition.value = response.definition
    }

    const instancePayload = {
      revision: latestInstance.revision,
      memory_enabled: form.memoryEnabled,
      look_around_enabled: form.lookAroundEnabled,
      memory_upkeep_enabled: form.memoryUpkeepEnabled,
      concurrency_limit: form.concurrencyLimit,
      daily_unattended_limit: form.dailyUnattendedLimit
    }
    if (form.approvalMode !== hydratedApprovalMode.value) {
      instancePayload.approval_mode = form.approvalMode
    }
    const notificationPatch = buildNotificationPatch()
    if (notificationPatch) instancePayload.notification = notificationPatch
    if (!definition.value.editable) {
      instancePayload.display = { name: form.name, avatar: form.avatar }
    }
    if (!workspaceLocked.value && form.visibility !== props.instance.visibility) {
      instancePayload.visibility = form.visibility
      if (form.visibility === 'team') instancePayload.team = form.team
    } else if (form.visibility === 'team') {
      instancePayload.team = form.team
    }
    const updated = await botApi.updateInstance(props.instance.instance_id, instancePayload)
    emit('updated', updated)
    snapshot.value = currentSnapshot.value
    hydratedNotification.value = cloneNotification(sanitizeNotification())
    hydratedApprovalMode.value = form.approvalMode
    notice.value = { kind: 'success', text: '设置已保存。' }
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text:
        failure?.response?.data?.detail?.message || failure?.message || '保存失败，请留在原地重试'
    }
  } finally {
    saving.value = false
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    notice.value = null
    void load()
  }
)

onMounted(load)

watchEffect(() => {
  if (!loading.value && !snapshot.value) hydrateForm()
})
</script>

<style scoped>
.settings-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 32px 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.state--error {
  color: var(--color-error-700);
}

.form {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.section {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--gray-150);
}

.section:first-child {
  padding-top: 0;
  border-top: 0;
}

.section h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.field > span {
  color: var(--color-text-secondary);
  font-size: 12px;
}

.field input,
.field select,
.field textarea {
  width: 100%;
  min-height: 32px;
  padding: 5px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
}

.field textarea {
  resize: vertical;
}

.field-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  padding: 4px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 999px;
  background: var(--gray-0);
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.chip.is-on {
  border-color: var(--main-color);
  background: var(--main-30);
  color: var(--main-700);
}

.chip:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}

.seg {
  display: inline-flex;
  align-self: flex-start;
  padding: 2px;
  border-radius: 8px;
  background: var(--gray-100);
}

.seg button {
  min-width: 60px;
  padding: 5px 10px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.seg button.is-on {
  background: var(--gray-0);
  color: var(--color-text);
  font-weight: 600;
}

.seg button:disabled {
  cursor: not-allowed;
}

.option-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
  gap: 6px;
}

.option-grid--members {
  max-height: 150px;
  overflow-y: auto;
}

.option,
.check-row {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
}

.option {
  padding: 5px 7px;
  border: 1px solid var(--gray-150);
  border-radius: 7px;
}

.check-row {
  padding: 2px 0;
}

.avatar-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.readonly-box {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gray-50);
  font-size: 12px;
  color: var(--color-text-secondary);
}

.readonly-box p {
  margin: 0 0 4px;
}

.readonly-box p:last-child {
  margin-bottom: 0;
}

.advanced-toggle {
  align-self: flex-start;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 12px;
  cursor: pointer;
}

.advanced-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.form-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid var(--gray-150);
}

.btn,
.primary-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 0 12px;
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

.text-btn {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 12px;
  cursor: pointer;
}

.notice {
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

.blocked-note {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 12px;
}

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 11px;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 460px) {
  .field-grid {
    grid-template-columns: 1fr;
  }
}
</style>
