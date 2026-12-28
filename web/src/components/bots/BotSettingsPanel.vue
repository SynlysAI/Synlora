<template>
  <div class="settings-panel">
    <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
      {{ notice.text }}
    </p>
    <p v-if="botIsArchived(instance)" class="blocked-note" role="status">
      该 Bot 已移除；历史与记忆继续保留，重新启用后再修改设置。
    </p>
    <p v-else-if="!canManage" class="blocked-note" role="status">
      只有启用者与对应工作区管理员可以修改设置；当前页面保留只读查看。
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
      <div class="module-status" :class="`module-status--${moduleState.tone}`">
        <strong>{{ moduleState.label }}</strong>
        <span>{{ moduleState.text }}</span>
      </div>

      <template v-if="section === 'profile'">
        <section class="settings-section">
          <div class="section-head">
            <h3>身份</h3>
            <p>这些信息会出现在 Bot 列表、主对话和事项中。</p>
          </div>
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
              <button type="button" class="btn" :disabled="!canManage" @click="avatarOpen = true">
                <Pencil :size="13" />
                换头像
              </button>
            </div>
          </div>
          <label class="field">
            <span>一句话职责</span>
            <textarea
              v-model="form.purpose"
              rows="3"
              maxlength="200"
              :disabled="!canManage || !definition.editable"
              aria-label="一句话职责"
            />
            <small v-if="!definition.editable" class="muted">
              {{
                definition.origin === 'preset'
                  ? '预置模板的职责与能力由模板维护；名称和头像可按实例覆盖。'
                  : '这个 Bot 的定义由创建者维护；名称和头像可按实例覆盖。'
              }}
            </small>
            <span
              v-if="botPurposePending({ bot: definition.bot || instance.bot })"
              class="pending-purpose-note"
            >
              {{
                definition.editable
                  ? '当前职责由名称回填，可能不够准确；补充并保存后会清除待补标记。'
                  : '当前职责由名称回填，需由创建者补充；不影响派发。'
              }}
            </span>
          </label>
        </section>

        <section class="settings-section">
          <div class="section-head">
            <h3>能力</h3>
            <p>能力决定 Bot 在 Plane 中能读取或处理什么。</p>
          </div>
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
            <small v-if="!definition.editable" class="muted">
              当前能力由模板声明，实例不能单独增减。
            </small>
          </div>
          <label class="field">
            <span>结果类型</span>
            <select v-model="form.resultKind" :disabled="!canManage || !definition.editable">
              <option value="report">报告</option>
              <option value="findings">发现</option>
              <option value="json">JSON</option>
            </select>
          </label>
        </section>
      </template>

      <template v-else-if="section === 'access'">
        <section class="settings-section">
          <div class="section-head">
            <h3>审批方式</h3>
            <p>默认模式会在写入或高风险操作前询问；总是允许只适合可核对的任务。</p>
          </div>
          <p v-if="weeklyReportLocked" class="inline-guide">
            周报正式提交始终需要审批；「总是允许」不适用于本 Bot。
          </p>
          <label v-else class="field">
            <span>默认审批模式</span>
            <select v-model="form.approvalMode" :disabled="!canManage">
              <option value="default">危险时询问</option>
              <option value="always_trust">总是允许</option>
            </select>
          </label>
        </section>

        <section class="settings-section">
          <div class="section-head">
            <h3>谁能问</h3>
            <p>可见范围决定谁能在侧栏或 Plane 中找到并启用这个实例。</p>
          </div>
          <div class="field">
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
                <label
                  v-for="department in teamOptions.departments"
                  :key="department.id"
                  class="option"
                >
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

          <div
            v-if="instance.plane_workspace && form.visibility === 'workspace'"
            class="readonly-box"
          >
            <p>
              工作区：{{
                instance.plane_workspace.workspace_slug || instance.plane_workspace.workspace_id
              }}
            </p>
            <p>
              谁能问：{{
                instance.plane_workspace.ask_scope === 'users'
                  ? `指定成员（${instance.plane_workspace.ask_user_ids?.length || 0} 人）`
                  : '全部成员'
              }}
            </p>
          </div>
        </section>
      </template>

      <template v-else-if="section === 'automation'">
        <section class="settings-section">
          <div class="section-head">
            <h3>记忆</h3>
            <p>记忆帮助 Bot 接续长期工作事实，不保存凭据和隐藏运行内容。</p>
          </div>
          <label class="switch-row" :class="{ disabled: !canManage }">
            <span>
              <strong>实例记忆</strong>
              <small>让这个实例在新运行中使用已确认的工作记忆。</small>
            </span>
            <input
              v-model="form.memoryEnabled"
              type="checkbox"
              :disabled="!canManage"
              @change="onMemoryToggle"
            />
            <i aria-hidden="true"></i>
          </label>
        </section>

        <section class="settings-section">
          <div class="section-head">
            <h3>无人值守</h3>
            <p>无人值守需要平台管理员批准，并在授权范围内运行。</p>
          </div>
          <label class="switch-row" :class="{ disabled: !canManage || !automationApproved }">
            <span>
              <strong>四处看看</strong>
              <small>按周期发现值得处理的变化，只给出建议。</small>
            </span>
            <input
              v-model="form.lookAroundEnabled"
              type="checkbox"
              :disabled="!canManage || !automationApproved"
            />
            <i aria-hidden="true"></i>
          </label>
          <label
            class="switch-row"
            :class="{
              disabled: !canManage || !automationApproved || !form.memoryEnabled
            }"
          >
            <span>
              <strong>夜间记忆整理</strong>
              <small>整理待审修订，确认前不会覆盖现有记忆。</small>
            </span>
            <input
              v-model="form.memoryUpkeepEnabled"
              type="checkbox"
              :disabled="!canManage || !automationApproved || !form.memoryEnabled"
            />
            <i aria-hidden="true"></i>
          </label>
          <p v-if="!automationApproved" class="inline-guide">
            {{ automationGuide }}
          </p>
        </section>
      </template>

      <template v-else-if="section === 'limits'">
        <section class="settings-section">
          <div class="section-head">
            <h3>运行上限</h3>
            <p>配额限制同时执行和无值守运行的数量，避免一个实例占满工作区资源。</p>
          </div>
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
              <small>同一实例同时处理的运行数。</small>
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
              <small>周期任务与事件触发的每日上限。</small>
            </label>
          </div>
        </section>
      </template>

      <template v-else-if="section === 'notifications'">
        <section class="settings-section">
          <div class="section-head">
            <h3>收件人与升级</h3>
            <p>需要你处理的事项会进入收件箱；超时后可升级给指定对象。</p>
          </div>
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

          <label class="switch-row" :class="{ disabled: !canManage }">
            <span>
              <strong>待处理超时升级</strong>
              <small>事项超过时限仍未处理时通知升级对象。</small>
            </span>
            <input
              v-model="form.notification.escalation.enabled"
              type="checkbox"
              :disabled="!canManage"
            />
            <i aria-hidden="true"></i>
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
        </section>

        <section class="settings-section">
          <div class="section-head">
            <h3>通知渠道</h3>
            <p>当前只投递站内收件箱；其他渠道尚未开放。</p>
          </div>
          <label class="switch-row" :class="{ disabled: !canManage }">
            <span>
              <strong>站内收件箱</strong>
              <small>在 Plane Agent Dock 与 Synlora 中显示待办。</small>
            </span>
            <input
              v-model="form.notification.channels.inbox"
              type="checkbox"
              :disabled="!canManage"
            />
            <i aria-hidden="true"></i>
          </label>
          <div class="unavailable-row">
            <span>
              <strong>邮件</strong>
              <small>后续版本开放</small>
            </span>
            <em>暂未开放</em>
          </div>
          <div class="unavailable-row">
            <span>
              <strong>Webhook</strong>
              <small>后续版本开放</small>
            </span>
            <em>暂未开放</em>
          </div>
        </section>

        <section class="settings-section">
          <div class="section-head">
            <h3>通知频率</h3>
            <p>限制重复提醒，避免同一事项持续打扰。</p>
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
      </template>

      <template v-else>
        <section class="settings-section">
          <div class="section-head">
            <h3>执行参数</h3>
            <p>这些参数只影响自建 Bot；预置模板由模板维护并在这里只读展示。</p>
          </div>
          <p v-if="!definition.editable" class="inline-guide">
            当前 Bot 是预置模板，高级参数不可在实例上覆盖。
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
        </section>
      </template>

      <footer class="module-actions">
        <div class="save-state">
          <strong>{{ hasChanges ? '有未保存更改' : '当前模块已保存' }}</strong>
          <span v-if="hasChanges">保存只影响这个模块。</span>
          <span v-else>切换模块不会丢失其他模块的草稿。</span>
        </div>
        <button type="button" class="btn" :disabled="saving || !hasChanges" @click="reset">
          还原
        </button>
        <button type="submit" class="primary-btn" :disabled="!canManage || saving || !hasChanges">
          <Loader2 v-if="saving" :size="14" class="spinning" />
          保存{{ saveLabel }}
        </button>
      </footer>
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
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { Loader2, Pencil } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotAvatarPicker from '@/components/bots/BotAvatarPicker.vue'
import { botApi } from '@/apis/bot_api'
import {
  buildBotSettingsInstancePayload,
  cloneBotNotification,
  sanitizeBotNotification
} from '@/utils/botSettings'
import { botIsArchived, botPurposePending } from '@/utils/botPresentation'

const props = defineProps({
  instance: { type: Object, required: true },
  canManage: { type: Boolean, default: false },
  section: { type: String, default: 'profile' }
})
const emit = defineEmits(['updated'])

const toolTiers = [
  'research.read',
  'research.experiment_read',
  'administrative.read',
  'workspace.read',
  'workspace.propose',
  'research.propose'
]
const visibilityOptions = [
  { value: 'personal', label: '个人' },
  { value: 'team', label: '团队' },
  { value: 'workspace', label: '工作区' }
]
const sectionLabels = {
  profile: '基本资料',
  access: '使用权限',
  automation: '自动化与记忆',
  limits: '运行限额',
  notifications: '通知与升级',
  advanced: '高级运行'
}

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
const snapshots = reactive({
  profile: '',
  access: '',
  automation: '',
  limits: '',
  notifications: '',
  advanced: ''
})
const hydratedNotification = ref(null)
const hydratedApprovalMode = ref('')

const name = computed(() => props.instance.display?.name || props.instance.bot_slug || 'Bot')
const workspaceLocked = computed(() => props.instance.visibility === 'workspace')
const automationApproved = computed(
  () => (definition.value.automation_state || props.instance.automation_state) === 'approved'
)
const automationGuide = computed(() => {
  const state = definition.value.automation_state || props.instance.automation_state
  if (state === 'none') return '该 Bot 仅支持人工派发，不提供自动化。'
  if (state === 'blocked') return '这个 Bot 的自动化在当前配置下不可用。'
  return '这个 Bot 的自动化尚未获得批准，可先保存记忆设置，两个周期任务会保持关闭。'
})
const weeklyReportLocked = computed(() =>
  (props.instance.bot?.capabilities?.roles || []).includes('research.weekly_report')
)
const approvalChanged = computed(
  () => !weeklyReportLocked.value && form.approvalMode !== hydratedApprovalMode.value
)
const canEditContext = (key) =>
  Boolean(
    definition.value.editable &&
    Object.prototype.hasOwnProperty.call(definition.value.context || {}, key)
  )
const filteredMembers = computed(() => {
  const needle = memberQuery.value.trim().toLowerCase()
  if (!needle) return teamOptions.users
  return teamOptions.users.filter((member) =>
    String(member.name || '')
      .toLowerCase()
      .includes(needle)
  )
})
const sourceBot = () =>
  definition.value.editable_bot || definition.value.bot || props.instance.bot || {}
const sourceContext = () => definition.value.context || {}

const editableContextValues = () => {
  const source = sourceContext()
  return Object.fromEntries(
    Object.keys(source)
      .filter((key) => canEditContext(key))
      .map((key) => [key, form.context[key]])
  )
}

const currentSnapshotFor = (section) => {
  if (section === 'profile') {
    return JSON.stringify({
      name: form.name,
      avatar: form.avatar,
      purpose: form.purpose,
      requiresTools: form.requiresTools,
      resultKind: form.resultKind
    })
  }
  if (section === 'access') {
    return JSON.stringify({
      approvalMode: form.approvalMode,
      visibility: form.visibility,
      team: form.team
    })
  }
  if (section === 'automation') {
    return JSON.stringify({
      memoryEnabled: form.memoryEnabled,
      lookAroundEnabled: form.lookAroundEnabled,
      memoryUpkeepEnabled: form.memoryUpkeepEnabled
    })
  }
  if (section === 'limits') {
    return JSON.stringify({
      concurrencyLimit: form.concurrencyLimit,
      dailyUnattendedLimit: form.dailyUnattendedLimit
    })
  }
  if (section === 'notifications') {
    return JSON.stringify({ notification: form.notification })
  }
  return JSON.stringify(editableContextValues())
}

const hasChanges = computed(() => currentSnapshotFor(props.section) !== snapshots[props.section])
const saveLabel = computed(() => sectionLabels[props.section] || '设置')
const moduleState = computed(() => {
  if (props.section === 'profile') {
    return definition.value.editable
      ? {
          tone: 'neutral',
          label: '自建 Bot',
          text: '名称、头像、职责与能力可随实例保存。'
        }
      : {
          tone: 'neutral',
          label: '预置模板',
          text: '职责与能力由模板维护；名称和头像可按实例覆盖。'
        }
  }
  if (props.section === 'access') {
    const label = workspaceLocked.value ? '工作区实例' : '可见范围'
    const text = workspaceLocked.value
      ? '上架、下架与谁能问由 Plane 工作区管理员管理。'
      : `${visibilityLabel(form.visibility)}，只有启用者与管理员可以修改设置。`
    return { tone: 'neutral', label, text }
  }
  if (props.section === 'automation') {
    return automationApproved.value
      ? {
          tone: 'success',
          label: '可开启无人值守',
          text: '周期运行仍会受 Plane 授权、配额和范围约束。'
        }
      : {
          tone: 'warning',
          label: '无人值守未批准',
          text: '可以保存记忆设置；四处看看和夜间整理保持关闭。'
        }
  }
  if (props.section === 'limits') {
    return {
      tone: 'neutral',
      label: `并发 ${form.concurrencyLimit} · 每日 ${form.dailyUnattendedLimit}`,
      text: '修改后只影响后续运行，不中断已经开始的运行。'
    }
  }
  if (props.section === 'notifications') {
    return {
      tone: 'neutral',
      label: form.notification.channels.inbox ? '站内收件箱' : '通知关闭',
      text: '邮件与 Webhook 尚未开放，不会在当前版本伪装为已投递。'
    }
  }
  return definition.value.editable
    ? {
        tone: 'neutral',
        label: '可编辑',
        text: '这些参数只影响后续运行，保存前不会改变现有配置。'
      }
    : {
        tone: 'neutral',
        label: '模板维护',
        text: '预置模板的高级参数只读展示。'
      }
})

const visibilityLabel = (value) =>
  visibilityOptions.find((option) => option.value === value)?.label || value

const onMemoryToggle = () => {
  if (!form.memoryEnabled) form.memoryUpkeepEnabled = false
}

const splitList = (value) =>
  String(value || '')
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)

const recipientRolesText = computed({
  get: () => form.notification.recipients.roles.join(', '),
  set: (value) => (form.notification.recipients.roles = splitList(value))
})
const escalationRolesText = computed({
  get: () => form.notification.escalation.roles.join(', '),
  set: (value) => (form.notification.escalation.roles = splitList(value))
})

const hydrateSection = (section) => {
  const instance = props.instance
  const bot = sourceBot()
  const capabilities = bot.capabilities || {}
  if (section === 'profile') {
    form.name = instance.display?.name || definition.value.name || instance.bot_slug || ''
    form.avatar = {
      ...(instance.display?.avatar || bot.avatar || { kind: 'builtin', key: 'general-bot' })
    }
    form.purpose = bot.purpose || definition.value.description || ''
    form.requiresTools = Array.isArray(capabilities.requires_tools)
      ? [...capabilities.requires_tools]
      : []
    form.resultKind = capabilities.result_kind || 'report'
  } else if (section === 'access') {
    form.approvalMode = instance.approval_mode || bot.approval || 'default'
    form.visibility = instance.visibility || 'personal'
    form.team = {
      department_ids: Array.isArray(instance.team?.department_ids)
        ? [...instance.team.department_ids]
        : [],
      user_uids: Array.isArray(instance.team?.user_uids) ? [...instance.team.user_uids] : []
    }
    hydratedApprovalMode.value = form.approvalMode
  } else if (section === 'automation') {
    form.memoryEnabled = Boolean(instance.memory_enabled)
    form.lookAroundEnabled = Boolean(instance.look_around_enabled)
    form.memoryUpkeepEnabled = form.memoryEnabled && Boolean(instance.memory_upkeep_enabled)
  } else if (section === 'limits') {
    form.concurrencyLimit = Number(instance.concurrency_limit ?? 2)
    form.dailyUnattendedLimit = Number(instance.daily_unattended_limit ?? 20)
  } else if (section === 'notifications') {
    Object.assign(form.notification, cloneBotNotification(instance.notification || {}))
    hydratedNotification.value = cloneBotNotification(instance.notification || {})
  } else {
    const context = sourceContext()
    form.context = {
      model: context.model || '',
      max_execution_steps: Number(context.max_execution_steps ?? 300),
      summary_threshold: Number(context.summary_threshold ?? 100),
      summary_keep_messages: Number(context.summary_keep_messages ?? 10),
      tool_token_limit: Number(context.tool_token_limit ?? 3),
      model_retry_times: Number(context.model_retry_times ?? 2)
    }
  }
  snapshots[section] = currentSnapshotFor(section)
}

const hydrateForm = () => {
  Object.keys(snapshots).forEach((section) => hydrateSection(section))
}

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
    loadError.value = failure?.response?.data?.detail?.message || failure?.message || '无法读取设置'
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
  hydrateSection(props.section)
  notice.value = null
}

const saveProfile = async () => {
  const bot = sourceBot()
  const baseCapabilities = bot.capabilities || {}
  const nextCapabilities = form.requiresTools.length
    ? {
        ...baseCapabilities,
        requires_tools: [...form.requiresTools],
        result_kind: form.resultKind
      }
    : null
  if (definition.value.editable) {
    const response = await botApi.updateDefinition(props.instance.instance_id, {
      revision: props.instance.revision,
      name: form.name,
      purpose: form.purpose,
      bot: {
        ...bot,
        purpose: form.purpose,
        avatar: form.avatar,
        capabilities: nextCapabilities
      }
    })
    if (response?.definition) definition.value = response.definition
    return response?.instance || props.instance
  }
  return botApi.updateInstance(props.instance.instance_id, {
    revision: props.instance.revision,
    display: { name: form.name, avatar: form.avatar }
  })
}

const saveAccess = () => {
  return botApi.updateInstance(
    props.instance.instance_id,
    buildBotSettingsInstancePayload({
      section: 'access',
      instance: props.instance,
      form,
      approvalBaseline: hydratedApprovalMode.value,
      notificationBaseline: hydratedNotification.value,
      workspaceLocked: workspaceLocked.value,
      approvalLocked: weeklyReportLocked.value
    })
  )
}

const saveAutomation = () =>
  botApi.updateInstance(
    props.instance.instance_id,
    buildBotSettingsInstancePayload({
      section: 'automation',
      instance: props.instance,
      form,
      approvalBaseline: hydratedApprovalMode.value,
      notificationBaseline: hydratedNotification.value
    })
  )

const saveLimits = () =>
  botApi.updateInstance(
    props.instance.instance_id,
    buildBotSettingsInstancePayload({
      section: 'limits',
      instance: props.instance,
      form,
      approvalBaseline: hydratedApprovalMode.value,
      notificationBaseline: hydratedNotification.value
    })
  )

const saveNotifications = () => {
  return botApi.updateInstance(
    props.instance.instance_id,
    buildBotSettingsInstancePayload({
      section: 'notifications',
      instance: props.instance,
      form,
      approvalBaseline: hydratedApprovalMode.value,
      notificationBaseline: hydratedNotification.value,
      workspaceLocked: workspaceLocked.value
    })
  )
}

const saveAdvanced = async () => {
  const response = await botApi.updateDefinition(props.instance.instance_id, {
    revision: props.instance.revision,
    context: editableContextValues()
  })
  if (response?.definition) definition.value = response.definition
  return response?.instance || props.instance
}

const save = async () => {
  if (!props.canManage || saving.value || !hasChanges.value) return
  if (
    props.section === 'access' &&
    form.visibility === 'team' &&
    !form.team.department_ids.length &&
    !form.team.user_uids.length
  ) {
    notice.value = {
      kind: 'error',
      text: '团队实例至少选择一个部门或成员。'
    }
    return
  }
  if (
    props.section === 'profile' &&
    !form.requiresTools.length &&
    (sourceBot().surfaces || []).includes('automation')
  ) {
    notice.value = {
      kind: 'error',
      text: '启用自动化的 Bot 至少保留一个工具档位。'
    }
    return
  }

  saving.value = true
  notice.value = null
  const activeSection = props.section
  try {
    const saveBySection = {
      profile: saveProfile,
      access: saveAccess,
      automation: saveAutomation,
      limits: saveLimits,
      notifications: saveNotifications,
      advanced: saveAdvanced
    }
    const updated = await saveBySection[activeSection]()
    if (updated) emit('updated', updated)
    if (activeSection === 'notifications') {
      Object.assign(form.notification, sanitizeBotNotification(form.notification))
    }
    if (activeSection === 'access' && form.visibility !== 'team') {
      form.team = { department_ids: [], user_uids: [] }
    }
    snapshots[activeSection] = currentSnapshotFor(activeSection)
    if (activeSection === 'notifications') {
      hydratedNotification.value = cloneBotNotification(form.notification)
    }
    if (activeSection === 'access') {
      hydratedApprovalMode.value = form.approvalMode
    }
    notice.value = {
      kind: 'success',
      text:
        activeSection === 'access' &&
        approvalChanged.value &&
        Number(props.instance.counts?.in_progress || 0) > 0
          ? '设置已保存。当前运行仍按启动时的审批模式，新事项生效。'
          : `${sectionLabels[activeSection] || '设置'}已保存，后续运行会使用新配置。`
    }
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

watch(
  () => props.section,
  () => {
    notice.value = null
  }
)

onMounted(load)
</script>

<style scoped>
.settings-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 36px 12px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.state--error {
  color: var(--color-error-700);
}

.form {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.module-status {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-top: 16px;
  padding: 10px 0 12px;
  border-bottom: 1px solid var(--gray-150);
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.5;
}

.module-status strong {
  flex: 0 0 auto;
  color: var(--color-text);
  font-size: 12px;
  font-weight: 500;
}

.module-status--success strong {
  color: var(--color-success-700);
}

.module-status--warning strong {
  color: var(--color-warning-700);
}

.settings-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 20px 0;
  border-bottom: 1px solid var(--gray-150);
}

.section-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}

.section-head p {
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.5;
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
  min-height: 34px;
  padding: 6px 9px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-family: inherit;
  font-size: 12px;
}

.field input:focus,
.field select:focus,
.field textarea:focus {
  border-color: var(--main-300);
  outline: 0;
  box-shadow: 0 0 0 2px var(--main-30);
}

.field input:disabled,
.field select:disabled,
.field textarea:disabled {
  background: var(--gray-50);
  color: var(--color-text-secondary);
  cursor: not-allowed;
}

.field textarea {
  resize: vertical;
}

.field-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  padding: 4px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.chip.is-on {
  border-color: var(--main-300);
  background: var(--main-30);
  color: var(--main-700);
}

.chip:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.seg {
  display: inline-flex;
  align-self: flex-start;
  padding: 2px;
  border-radius: 8px;
  background: var(--gray-100);
}

.seg button {
  min-width: 64px;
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
  opacity: 0.62;
}

.option-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
  gap: 6px;
}

.option-grid--members {
  max-height: 160px;
  overflow-y: auto;
}

.option {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 8px;
  border: 1px solid var(--gray-150);
  border-radius: 7px;
  font-size: 12px;
}

.avatar-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.readonly-box {
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.55;
}

.readonly-box p {
  margin: 0 0 3px;
}

.readonly-box p:last-child {
  margin-bottom: 0;
}

.switch-row,
.unavailable-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-height: 48px;
  padding: 6px 0;
}

.switch-row + .switch-row,
.unavailable-row {
  border-top: 1px solid var(--gray-150);
}

.switch-row > span,
.unavailable-row > span {
  display: flex;
  min-width: 0;
  flex-direction: column;
}

.switch-row strong,
.unavailable-row strong {
  font-size: 12px;
  font-weight: 500;
}

.switch-row small,
.unavailable-row small {
  margin-top: 2px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  line-height: 1.4;
}

.switch-row input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
}

.switch-row i {
  position: relative;
  width: 32px;
  height: 18px;
  flex: 0 0 auto;
  border-radius: 999px;
  background: var(--gray-200);
  transition: background 0.15s ease;
}

.switch-row i::after {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--gray-0);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.14);
  content: '';
  transition: transform 0.15s ease;
}

.switch-row input:checked + i {
  background: var(--main-color);
}

.switch-row input:checked + i::after {
  transform: translateX(14px);
}

.switch-row input:focus-visible + i {
  outline: 2px solid var(--main-300);
  outline-offset: 2px;
}

.switch-row.disabled {
  opacity: 0.55;
}

.switch-row.disabled i {
  cursor: not-allowed;
}

.unavailable-row em {
  flex: 0 0 auto;
  color: var(--color-text-tertiary);
  font-size: 11px;
  font-style: normal;
}

.inline-guide {
  margin: 0;
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.55;
}

.module-actions {
  position: sticky;
  z-index: 2;
  bottom: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 14px 0 4px;
  background: var(--gray-0);
}

.save-state {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
}

.save-state strong {
  font-size: 11px;
  font-weight: 500;
}

.save-state span {
  margin-top: 2px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.btn,
.primary-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 32px;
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
  opacity: 0.48;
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
  margin: 14px 0 0;
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 12px;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.notice--success {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.blocked-note {
  margin: 14px 0 0;
  padding: 9px 11px;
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

.pending-purpose-note {
  display: block;
  margin: 5px 0 0;
  color: var(--color-warning-700);
  font-size: 11px;
  line-height: 1.55;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 620px) {
  .field-grid {
    grid-template-columns: 1fr;
  }

  .module-actions {
    flex-wrap: wrap;
  }

  .save-state {
    flex-basis: 100%;
  }

  .module-status {
    align-items: flex-start;
    flex-direction: column;
    gap: 3px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .switch-row i,
  .switch-row i::after,
  .spinning {
    transition: none;
    animation: none;
  }
}
</style>
