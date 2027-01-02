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

      </template>

      <template v-else-if="section === 'availability'">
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
              工作区实例由本页「可见与可用」中的实时管理员操作管理，不能改回个人或团队实例。
            </small>
            <small v-else-if="instance.visibility !== 'workspace'" class="muted">
              工作区可见性由 Plane 工作区设置管理；这里只切换个人与团队。
            </small>
          </div>

          <template v-if="form.visibility === 'team'">
            <div class="field">
              <span>科研小组</span>
              <div class="option-grid">
                <label
                  v-for="unit in scopeOptions.units"
                  :key="unit.org_unit_id"
                  class="option"
                >
                  <input
                    v-model="form.scope.orgUnitIds"
                    type="checkbox"
                    :value="unit.org_unit_id"
                    :disabled="!canManage || form.scope.allWorkspace"
                  />
                  <span>
                    {{ unit.name }}
                    <template v-if="unit.member_count != null">（{{ unit.member_count }} 人）</template>
                  </span>
                </label>
                <label
                  v-for="unit in scopeOptions.requestableUnits"
                  :key="unit.org_unit_id"
                  class="option"
                >
                  <input
                    v-model="form.scope.orgUnitIds"
                    type="checkbox"
                    :value="unit.org_unit_id"
                    :disabled="!canManage || form.scope.allWorkspace"
                  />
                  <span>
                    {{ unit.name }}
                    <template v-if="unit.member_count != null">（{{ unit.member_count }} 人）</template>
                    ，需审批
                  </span>
                </label>
              </div>
              <p
                v-if="showEmptyScopeHint"
                class="muted small"
              >
                你所在或可管理的小组为空，只能保持个人可见或申请全员可见。
              </p>
              <p v-if="scopeOptions.isAdministrative" class="muted small">
                {{ administrativeHint }}
              </p>
              <p v-if="scopeOptionsError" class="muted small">
                {{ scopeOptionsError }}
                <button type="button" class="text-btn" @click="reloadScopeOptions">重试</button>
              </p>
            </div>
            <div class="field">
              <label class="option">
                <input
                  v-model="form.scope.allWorkspace"
                  type="checkbox"
                  :disabled="!canManage"
                  @change="form.scope.orgUnitIds = []"
                />
                <span>
                  覆盖整个工作区{{ scopeOptions.allWorkspaceAllowed ? '' : '（需管理员审批）' }}
                </span>
              </label>
            </div>
            <div v-if="needsApproval" class="field">
              <span>申请理由</span>
              <textarea
                v-model="form.scope.reason"
                rows="2"
                maxlength="500"
                :disabled="!canManage"
                placeholder="说明为什么需要超出自己小组的可见范围"
              ></textarea>
            </div>
            <div v-if="governance" class="readonly-box">
              <p>
                当前范围：{{ scopeSummary }}
              </p>
              <p v-if="pendingApproval" class="muted small">
                申请中的范围：{{ pendingScopeSummary }}
              </p>
              <p v-if="pendingApproval" class="muted small">
                范围待管理员审批，批准前只有启用者可见。
              </p>
              <p v-else-if="governance.scope.pending" class="muted small">
                范围尚未生效，请重新提交范围申请。
              </p>
              <p v-else-if="governance.scope.stale" class="muted small">
                范围快照已超过 7 天，派发前会重新核对；也可以立即刷新。
              </p>
              <p v-if="governance.admin_archive" class="muted small">
                由 {{ governance.admin_archive.actor_uid }} 代为归档：{{
                  governance.admin_archive.reason
                }}
              </p>
              <button
                type="button"
                class="ghost"
                :disabled="!canManage || refreshingScope || governance.scope.pending"
                @click="refreshScope"
              >
                {{ refreshingScope ? '刷新中…' : '刷新范围' }}
              </button>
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

      <template v-else-if="section === 'capabilities'">
        <section class="settings-section">
          <div class="section-head">
            <h3>普通工具确认</h3>
            <p>普通工具确认与必须确认的操作分别生效；前者不授予业务权限，也不批准无人值守写入。</p>
          </div>
          <label class="field">
            <span>普通工具确认</span>
            <select v-model="form.approvalMode" :disabled="!canManage">
              <option value="default">关键审批</option>
              <option value="always_trust">完全允许</option>
            </select>
            <small>{{ confirmationOrdinary.reason }}</small>
          </label>
          <div class="readonly-box">
            <p><strong>必须确认的操作</strong></p>
            <p v-if="!confirmationRequired.available" class="muted small">
              {{ confirmationRequired.reason }}
            </p>
            <ul v-else-if="confirmationRequired.items?.length" class="rule-list">
              <li v-for="item in confirmationRequired.items" :key="`${item.capability_id}@${item.version}`">
                <strong>{{ item.title }}</strong>
                <code>{{ item.capability_id }}@{{ item.version }}</code>
                <small>{{ item.rules.join('、') }}</small>
              </li>
            </ul>
            <p v-else class="muted small">当前目录没有额外强制确认规则。</p>
          </div>
        </section>

        <section class="settings-section">
          <div class="section-head">
            <h3>能力声明</h3>
            <p>角色与工具档位的展示名由服务端词表提供；未知标识保持原样。</p>
          </div>
          <div v-if="roleLabels.length" class="field">
            <span>声明角色</span>
            <div class="chips">
              <span v-for="role in roleLabels" :key="role.key" class="chip chip--static">
                {{ role.label }}
              </span>
            </div>
          </div>
          <div class="field">
            <span>工具档位</span>
            <div class="chips">
              <button
                v-for="tool in availableTools"
                :key="tool.key"
                type="button"
                class="chip"
                :class="{ 'is-on': form.requiresTools.includes(tool.key) }"
                :aria-pressed="form.requiresTools.includes(tool.key)"
                :disabled="!canManage || !definition.editable"
                @click="toggleTier(tool.key)"
              >
                {{ tool.label }}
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

        <section class="settings-section">
          <div class="section-head">
            <h3>Plane 能力目录</h3>
            <p>当前 Plane 目录决定能力说明、目标与交付要求、强制规则和风险。</p>
          </div>
          <p v-if="!capabilityCatalog.available" class="inline-guide">
            {{ capabilityCatalog.reason }}
            <code v-if="capabilityCatalog.reason_code">{{ capabilityCatalog.reason_code }}</code>
          </p>
          <div v-else class="capability-list">
            <article
              v-for="capability in capabilityCatalog.items"
              :key="`${capability.capability_id}@${capability.version}`"
              class="capability-card"
            >
              <header class="capability-head">
                <div>
                  <h4>{{ capability.title }}</h4>
                  <p>{{ capability.description }}</p>
                </div>
                <span class="chip" :class="{ 'chip--warn': !capability.available }">
                  {{ capability.available ? '可用' : '不可用' }}
                </span>
              </header>
              <p v-if="!capability.available" class="inline-warning" role="status">
                {{ capability.reason }}
                <code v-if="capability.reason_code">{{ capability.reason_code }}</code>
              </p>
              <dl class="capability-facts">
                <template v-if="capability.target_kinds?.length">
                  <dt>目标要求</dt>
                  <dd>{{ capability.target_kinds.join('、') }}</dd>
                </template>
                <template v-if="capability.delivery_kinds?.length">
                  <dt>交付方式</dt>
                  <dd>{{ capability.delivery_kinds.join('、') }}</dd>
                </template>
                <template v-if="capability.required_confirmation_rules?.length">
                  <dt>强制确认</dt>
                  <dd>{{ capability.required_confirmation_rules.join('、') }}</dd>
                </template>
                <dt>风险</dt>
                <dd>{{ riskLabel(capability.risk) }}</dd>
                <dt>可撤销</dt>
                <dd>{{ capability.reversible ? '可撤销' : '不可撤销' }}</dd>
                <dt>无人值守</dt>
                <dd>{{ unattendedLabel(capability.unattended_policy) }}</dd>
                <dt>生命周期</dt>
                <dd>{{ capability.lifecycle }}</dd>
              </dl>
              <details class="capability-technical">
                <summary>技术标识</summary>
                <p>
                  {{ capability.capability_id }}@{{ capability.version }} ·
                  {{ capability.action_key }}
                </p>
              </details>
            </article>
          </div>
          <div class="readonly-box">
            <p><strong>默认目标与交付偏好</strong></p>
            <p class="muted small">
              {{ defaultTarget.reason }}
              <code v-if="defaultTarget.reason_code">{{ defaultTarget.reason_code }}</code>
            </p>
          </div>
        </section>
      </template>

      <template v-else-if="section === 'automation'">
        <section v-if="!automationPart.available" class="settings-section">
          <div class="section-head">
            <h3>自动化</h3>
            <p>{{ automationPart.reason }}</p>
          </div>
          <p class="inline-guide">
            <code v-if="automationPart.reason_code">{{ automationPart.reason_code }}</code>
          </p>
        </section>

        <section v-else class="settings-section">
          <div class="section-head">
            <h3>无人值守</h3>
            <p>无人值守需要平台管理员批准，并在授权范围内运行。</p>
          </div>
          <p class="inline-guide">{{ automationSummary }}</p>
          <BotUnattendedApprovalStatus v-if="canManage" :instance-id="instance.instance_id" />
        </section>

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
          <div v-if="notificationError" class="notification-load-error" role="alert">
            <span>{{ notificationError }}</span>
            <button type="button" class="text-btn" @click="loadNotificationSettings">
              重试
            </button>
          </div>
          <p v-if="notificationLoading" class="muted small" role="status">
            正在读取通知成员与角色目录…
          </p>
          <div
            v-if="!notificationAvailable && !notificationLoading"
            class="notification-unavailable"
            role="status"
          >
            <strong>通知选择器暂不可用</strong>
            <span>{{ notificationUnavailableReason }}</span>
            <code v-if="notificationProjection?.reason_code">
              {{ notificationProjection.reason_code }}
            </code>
          </div>
          <BotNotificationSelector
            :model-value="form.notification.recipients"
            :directory="notificationDirectory"
            :resolution="notificationProjection?.current?.recipients"
            :available="notificationAvailable"
            :disabled="!canManage"
            allow-users
            show-include-owner
            aria-label="收件人"
            @update:model-value="form.notification.recipients = $event"
          />
          <BotNotificationResolution
            :resolution="notificationProjection?.current?.recipients"
            title="当前收件人"
          />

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
          </div>
          <BotNotificationSelector
            v-if="form.notification.escalation.enabled"
            :model-value="form.notification.escalation"
            :directory="notificationDirectory"
            :resolution="notificationProjection?.current?.escalation"
            :available="notificationAvailable"
            :disabled="!canManage"
            aria-label="升级对象"
            @update:model-value="form.notification.escalation = $event"
          />
          <BotNotificationResolution
            v-if="form.notification.escalation.enabled"
            :resolution="notificationProjection?.current?.escalation"
            title="当前升级对象"
          />
        </section>

        <section class="settings-section">
          <div class="section-head">
            <h3>通知渠道</h3>
            <p>邮件、Webhook 与工作区投递开关在 Plane 工作区通知设置中管理。</p>
          </div>
          <p class="inline-guide">
            Synlora 只负责收件人、升级与提醒频率；个人是否接收 Bot 邮件在 Plane 账户通知设置中决定。
          </p>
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
import BotNotificationResolution from '@/components/bots/BotNotificationResolution.vue'
import BotNotificationSelector from '@/components/bots/BotNotificationSelector.vue'
import BotUnattendedApprovalStatus from '@/components/bots/BotUnattendedApprovalStatus.vue'
import { botApi } from '@/apis/bot_api'
import {
  botScopeWillBeSaved,
  buildBotSettingsInstancePayload,
  cloneBotNotification,
  sanitizeBotNotification
} from '@/utils/botSettings'
import { botIsArchived, botPurposePending } from '@/utils/botPresentation'

const props = defineProps({
  instance: { type: Object, required: true },
  projection: { type: Object, default: null },
  canManage: { type: Boolean, default: false },
  section: { type: String, default: 'profile' }
})
const emit = defineEmits(['updated'])

const visibilityOptions = [
  { value: 'personal', label: '个人' },
  { value: 'team', label: '团队' },
  { value: 'workspace', label: '工作区' }
]
const sectionLabels = {
  profile: '基本资料',
  availability: '可见与可用',
  capabilities: '能力与默认目标',
  automation: '自动化与限额',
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
  context: {}
})
const loading = ref(false)
const loadError = ref('')
const notice = ref(null)
const saving = ref(false)
const avatarOpen = ref(false)
const scopeOptions = reactive({
  units: [],
  requestableUnits: [],
  allWorkspaceAllowed: false,
  isAdministrative: false
})
const scopeOptionsError = ref('')
const governance = ref(null)
const refreshingScope = ref(false)
const notificationProjection = ref(null)
const notificationLoading = ref(false)
const notificationError = ref('')

const form = reactive({
  name: '',
  avatar: { kind: 'builtin', key: 'general-bot' },
  purpose: '',
  requiresTools: [],
  resultKind: 'report',
  approvalMode: null,
  visibility: 'personal',
  scope: { orgUnitIds: [], allWorkspace: false, reason: '' },
  concurrencyLimit: 2,
  dailyUnattendedLimit: 20,
  notification: {
    recipients: { mode: 'owner', roles: [], user_ids: [], include_owner: true },
    escalation: { enabled: true, after_hours: 24, mode: 'owner', roles: [] },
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
  availability: '',
  capabilities: '',
  automation: '',
  notifications: '',
  advanced: ''
})
const hydratedNotification = ref(null)
const hydratedApprovalMode = ref('')
const hydratedScope = ref({ orgUnitIds: [], allWorkspace: false })

const name = computed(() => props.instance.display?.name || props.instance.bot_slug || 'Bot')
const workspaceLocked = computed(() => props.instance.visibility === 'workspace')
const capabilitySettings = computed(() => props.projection?.settings?.capabilities || {})
const roleLabels = computed(() => capabilitySettings.value.declaration?.roles || [])
const availableTools = computed(() => capabilitySettings.value.declaration?.available_tools || [])
const confirmationOrdinary = computed(
  () =>
    capabilitySettings.value.confirmation?.ordinary || {
      mode: 'default',
      label: '关键审批',
      reason: ''
    }
)
const confirmationRequired = computed(
  () =>
    capabilitySettings.value.confirmation?.required || {
      available: false,
      reason: '能力目录尚未加载。',
      reason_code: '',
      items: []
    }
)
const capabilityCatalog = computed(
  () =>
    capabilitySettings.value.catalog || {
      available: false,
      reason: '能力目录尚未加载。',
      reason_code: '',
      items: []
    }
)
const defaultTarget = computed(
  () =>
    capabilitySettings.value.default_target || {
      available: false,
      reason: '当前没有可持久化的默认目标与交付偏好。',
      reason_code: 'default_target_not_persisted'
    }
)
const automationPart = computed(
  () =>
    props.projection?.settings?.automation || {
      available: false,
      reason: '自动化适用性尚未加载。',
      reason_code: ''
    }
)
const automationSummary = computed(
  () => props.projection?.automation?.summary?.description || ''
)
const notificationAvailable = computed(() => notificationProjection.value?.available === true)
const notificationDirectory = computed(
  () =>
    notificationProjection.value?.directory || {
      members: [],
      selectors: [],
      roles: []
    }
)
const notificationUnavailableReason = computed(
  () =>
    notificationProjection.value?.reason ||
    (notificationError.value ? '通知目录暂时无法读取。' : '正在读取通知目录。')
)
const approvalChanged = computed(() => form.approvalMode !== hydratedApprovalMode.value)
const canEditContext = (key) =>
  Boolean(
    definition.value.editable &&
    Object.prototype.hasOwnProperty.call(definition.value.context || {}, key)
  )
const manageableUnitIds = computed(
  () => new Set(scopeOptions.units.map((item) => item.org_unit_id))
)

/** 当前选择是否超出可直接生效的范围，需要管理员审批。 */
const needsApproval = computed(() => {
  if (form.visibility !== 'team') return false
  if (form.scope.allWorkspace) return !scopeOptions.allWorkspaceAllowed
  return form.scope.orgUnitIds.some((unitId) => !manageableUnitIds.value.has(unitId))
})

/** 行政人员（不在任何科研组织）的范围说明；有无平台权限决定是否仍需审批。 */
const administrativeHint = computed(() =>
  scopeOptions.allWorkspaceAllowed
    ? '你是行政人员（未加入任何科研小组）；作为主 PI / 管理员可直接启用任意小组或全员可见。'
    : '你是行政人员（未加入任何科研小组），只能申请覆盖整个工作区，需主 PI 或管理员审批。'
)

/** 只有确实读到候选项且不是行政人员时，才把空列表说成「小组为空」。 */
const showEmptyScopeHint = computed(
  () =>
    !scopeOptionsError.value &&
    !scopeOptions.isAdministrative &&
    !scopeOptions.units.length &&
    !scopeOptions.requestableUnits.length
)

const riskLabel = (value) =>
  ({
    low: '低',
    medium: '中',
    high: '高'
  })[value] || value

const unattendedLabel = (value) =>
  ({
    allowed: '允许无人值守',
    approval_required: '需要平台批准',
    forbidden: '禁止无人值守'
  })[value] || value

/** 把范围候选项响应落到响应式状态；读不到时一律按空与非行政人员处理。 */
const applyScopeOptions = (response) => {
  scopeOptions.units = Array.isArray(response?.units) ? response.units : []
  scopeOptions.requestableUnits = Array.isArray(response?.requestable_units)
    ? response.requestable_units
    : []
  scopeOptions.allWorkspaceAllowed = Boolean(response?.all_workspace_allowed)
  scopeOptions.isAdministrative = Boolean(response?.is_administrative)
}

/** 只重读可见范围候选项；失败保留错误与重试入口，不把故障显示成「小组为空」。 */
const reloadScopeOptions = async () => {
  try {
    const response = await botApi.listScopeOptions(
      props.instance.plane_workspace?.workspace_id || ''
    )
    applyScopeOptions(response)
    scopeOptionsError.value = ''
  } catch (failure) {
    applyScopeOptions(null)
    scopeOptionsError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '可见范围候选项暂时无法读取'
  }
}

const scopeSummary = computed(() => {
  const scope = governance.value?.scope
  if (!scope) return '尚未读取'
  if (scope.pending) return pendingApproval.value ? '待管理员审批' : '范围未生效（需重新提交申请）'
  if (scope.all_workspace) return `覆盖整个工作区（${scope.member_count} 人）`
  if (scope.org_unit_ids.length) {
    return `${scope.org_unit_ids.length} 个科研小组（${scope.member_count} 人）`
  }
  return '未设置'
})

/** 待裁决的申请；已裁决后不再当作「申请中」的目标范围。 */
const pendingApproval = computed(() => {
  const approval = governance.value?.approval
  if (!governance.value?.scope?.pending || approval?.status !== 'PENDING') return null
  return approval
})

const unitNameById = computed(() => {
  const names = new Map()
  for (const unit of [...scopeOptions.units, ...scopeOptions.requestableUnits]) {
    names.set(String(unit.org_unit_id), String(unit.name || unit.org_unit_id))
  }
  return names
})

const pendingScopeSummary = computed(() => {
  const approval = pendingApproval.value
  if (!approval) return ''
  if (approval.requested_all_workspace) return '覆盖整个工作区'
  const ids = (approval.requested_org_unit_ids || []).map(String)
  if (!ids.length) return '未指定小组'
  return ids.map((id) => unitNameById.value.get(id) || id).join('、')
})

/** 表单与基线共用的范围：待审批时取申请中的目标范围，否则取生效范围。 */
const scopeFormValue = () => {
  const approval = pendingApproval.value
  if (approval) {
    return {
      orgUnitIds: (approval.requested_org_unit_ids || []).map(String),
      allWorkspace: Boolean(approval.requested_all_workspace)
    }
  }
  return {
    orgUnitIds: (governance.value?.scope?.org_unit_ids || []).map(String),
    allWorkspace: Boolean(governance.value?.scope?.all_workspace)
  }
}

/** 归一化范围字段，保证表单与基线的 JSON 快照键序一致。 */
const normalizedScope = (scope) => ({
  orgUnitIds: (scope?.orgUnitIds || []).map(String),
  allWorkspace: Boolean(scope?.allWorkspace),
  reason: String(scope?.reason || '')
})

/** 本次保存是否会提交范围；只有这时才要求至少一个小组与申请理由。 */
const scopeWillBeSaved = computed(() =>
  botScopeWillBeSaved({
    instance: props.instance,
    form,
    scopeBaseline: hydratedScope.value,
    workspaceLocked: workspaceLocked.value
  })
)

/** 只替换可用性快照里的范围基线，保留可见性的原基线。 */
const replaceAvailabilityScopeBaseline = (scope) => {
  const baseline = snapshots.availability ? JSON.parse(snapshots.availability) : {}
  snapshots.availability = JSON.stringify({ ...baseline, scope: normalizedScope(scope) })
}

/** 按当前 Plane 组织成员显式刷新范围快照。 */
const refreshScope = async () => {
  if (refreshingScope.value) return
  refreshingScope.value = true
  notice.value = null
  try {
    governance.value = await botApi.refreshScope(props.instance.instance_id)
    // 刷新只更新范围相关的基线与表单；审批方式与可见性的基线和未保存改动保持原样。
    const scope = scopeFormValue()
    const scopeDirty = scopeWillBeSaved.value
    hydratedScope.value = scope
    if (!scopeDirty) form.scope = { ...scope, reason: form.scope.reason }
    replaceAvailabilityScopeBaseline(scope)
    notice.value = { kind: 'success', text: '可见范围已按当前组织成员刷新。' }
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: failure?.response?.data?.detail?.message || failure?.message || '刷新范围失败'
    }
  } finally {
    refreshingScope.value = false
  }
}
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
      purpose: form.purpose
    })
  }
  if (section === 'availability') {
    return JSON.stringify({
      visibility: form.visibility,
      scope: normalizedScope(form.scope)
    })
  }
  if (section === 'capabilities') {
    return JSON.stringify({
      approvalMode: form.approvalMode,
      requiresTools: form.requiresTools,
      resultKind: form.resultKind
    })
  }
  if (section === 'automation') {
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
          text: '名称、头像与职责可随实例保存。'
        }
      : {
          tone: 'neutral',
          label: '预置模板',
          text: '职责由模板维护；名称和头像可按实例覆盖。'
        }
  }
  if (props.section === 'availability') {
    const label = workspaceLocked.value ? '工作区实例' : '可见范围'
    const text = workspaceLocked.value
      ? '工作区访问由本页「可见与可用」中的实时管理员操作管理，不能改回个人或团队。'
      : `${visibilityLabel(form.visibility)}，只有启用者与管理员可以修改设置。`
    return { tone: 'neutral', label, text }
  }
  if (props.section === 'capabilities') {
    return {
      tone: 'neutral',
      label: '能力与确认',
      text: '能力来自 Plane 目录；强制确认规则独立于普通工具确认。'
    }
  }
  if (props.section === 'automation') {
    return {
      tone: automationPart.value.available ? 'neutral' : 'warning',
      label: `并发 ${form.concurrencyLimit} · 每日 ${form.dailyUnattendedLimit}`,
      text: automationPart.value.available
        ? '自动化与运行上限只影响后续运行，不中断已经开始的运行。'
        : automationPart.value.reason
    }
  }
  if (props.section === 'notifications') {
    return {
      tone: 'neutral',
      label: '收件人策略',
      text: '渠道与投递开关由 Plane 工作区通知设置统一管理。'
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

const loadNotificationSettings = async () => {
  const requestedId = props.instance.instance_id
  notificationLoading.value = true
  notificationError.value = ''
  try {
    const response = await botApi.getNotificationSettings(requestedId)
    if (requestedId !== props.instance.instance_id) return
    notificationProjection.value = response
  } catch (failure) {
    if (requestedId !== props.instance.instance_id) return
    notificationProjection.value = null
    notificationError.value =
      failure?.response?.data?.detail?.message ||
      failure?.message ||
      '通知成员与角色目录暂时无法读取'
  } finally {
    if (requestedId === props.instance.instance_id) notificationLoading.value = false
  }
}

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
  } else if (section === 'availability') {
    form.visibility = instance.visibility || 'personal'
    const scope = scopeFormValue()
    form.scope = { ...scope, reason: '' }
    hydratedScope.value = scope
  } else if (section === 'capabilities') {
    form.requiresTools = Array.isArray(capabilities.requires_tools)
      ? [...capabilities.requires_tools]
      : []
    form.resultKind = capabilities.result_kind || 'report'
    form.approvalMode = instance.approval_mode || bot.approval || 'default'
    hydratedApprovalMode.value = form.approvalMode
  } else if (section === 'automation') {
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
  scopeOptionsError.value = ''
  notificationProjection.value = null
  notificationError.value = ''
  try {
    const definitionRequest =
      props.section === 'availability'
        ? Promise.resolve(definition.value)
        : botApi.getDefinition(props.instance.instance_id)
    const notificationRequest =
      props.section === 'notifications'
        ? loadNotificationSettings()
        : Promise.resolve(null)
    const [definitionResponse, scopeResponse, governanceResponse] = await Promise.all([
      definitionRequest,
      botApi
        .listScopeOptions(props.instance.plane_workspace?.workspace_id || '')
        .catch((error) => {
          scopeOptionsError.value =
            error?.response?.data?.detail?.message ||
            error?.message ||
            '可见范围候选项暂时无法读取'
          return null
        }),
      botApi.getGovernance(props.instance.instance_id).catch(() => null),
      notificationRequest
    ])
    definition.value = definitionResponse || definition.value
    applyScopeOptions(scopeResponse)
    governance.value = governanceResponse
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
  if (definition.value.editable) {
    const response = await botApi.updateDefinition(props.instance.instance_id, {
      revision: props.instance.revision,
      name: form.name,
      purpose: form.purpose,
      bot: {
        ...bot,
        purpose: form.purpose,
        avatar: form.avatar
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

const saveAvailability = () => {
  return botApi.updateInstance(
    props.instance.instance_id,
    buildBotSettingsInstancePayload({
      section: 'availability',
      instance: props.instance,
      form,
      approvalBaseline: hydratedApprovalMode.value,
      notificationBaseline: hydratedNotification.value,
      scopeBaseline: hydratedScope.value,
      workspaceLocked: workspaceLocked.value,
      approvalLocked: false
    })
  )
}

const saveCapabilities = async () => {
  const bot = sourceBot()
  const baseCapabilities = bot.capabilities || {}
  const capabilitiesChanged =
    definition.value.editable &&
    (JSON.stringify(form.requiresTools) !==
      JSON.stringify(baseCapabilities.requires_tools || []) ||
      form.resultKind !== (baseCapabilities.result_kind || 'report'))
  let latest = props.instance
  let capabilitiesSaved = false
  try {
    if (capabilitiesChanged) {
      const nextCapabilities = form.requiresTools.length
        ? {
            ...baseCapabilities,
            requires_tools: [...form.requiresTools],
            result_kind: form.resultKind
          }
        : null
      const response = await botApi.updateDefinition(props.instance.instance_id, {
        revision: latest.revision,
        bot: {
          ...bot,
          capabilities: nextCapabilities
        }
      })
      if (response?.definition) definition.value = response.definition
      latest = response?.instance || latest
      capabilitiesSaved = true
    }
    if (approvalChanged.value) {
      latest = await botApi.updateInstance(props.instance.instance_id, {
        revision: latest.revision,
        approval_mode: form.approvalMode
      })
    }
    return latest
  } catch (failure) {
    if (capabilitiesSaved) {
      const error = new Error('能力声明已保存，但普通工具确认尚未保存；请刷新后重试。')
      error.cause = failure
      throw error
    }
    throw failure
  }
}

const saveAutomation = () =>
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

const notificationPreviewSelection = (section, notification) => {
  const current = sanitizeBotNotification(notification)
  const selection = current[section] || {}
  if (section === 'recipients') {
    return {
      mode: selection.mode,
      roles: [...(selection.roles || [])],
      user_ids: [...(selection.user_ids || [])],
      include_owner: selection.include_owner !== false
    }
  }
  return {
    mode: selection.mode,
    roles: [...(selection.roles || [])]
  }
}

const notificationSelectionsEligible = async () => {
  const baseline = sanitizeBotNotification(hydratedNotification.value || {})
  const current = sanitizeBotNotification(form.notification)
  for (const section of ['recipients', 'escalation']) {
    if (JSON.stringify(current[section]) === JSON.stringify(baseline[section])) continue
    if (current[section]?.mode === 'roles' && !current[section].roles?.length) {
      notice.value = {
        kind: 'error',
        text: `${section === 'recipients' ? '收件人' : '升级对象'}至少选择一个角色。`
      }
      return false
    }
    if (section === 'recipients' && current[section]?.mode === 'users' && !current[section].user_ids?.length) {
      notice.value = {
        kind: 'error',
        text: '指定成员模式至少选择一名成员。'
      }
      return false
    }
    const response = await botApi.resolveNotificationSelection(
      props.instance.instance_id,
      {
        section,
        selection: notificationPreviewSelection(section, current)
      }
    )
    const skipped = Array.isArray(response?.resolution?.skipped)
      ? response.resolution.skipped
      : []
    if (skipped.length) {
      const label = section === 'recipients' ? '收件人' : '升级对象'
      const members = skipped
        .map(
          (item) =>
            `${item.display_name || item.user_id}（${item.reason || '当前不具备收件资格'}）`
        )
        .join('、')
      notice.value = {
        kind: 'error',
        text: `${label}中的 ${members} 已失去资格，请移除后重试；系统不会改投其他人。`
      }
      return false
    }
  }
  return true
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
  // 只有真的要提交范围时才校验小组与申请理由，范围无关的改动不被拦下。
  const submittedScope = props.section === 'availability' && scopeWillBeSaved.value
  if (submittedScope) {
    if (!form.scope.orgUnitIds.length && !form.scope.allWorkspace) {
      notice.value = {
        kind: 'error',
        text: '团队范围至少选择一个科研小组，或勾选覆盖整个工作区。'
      }
      return
    }
    if (needsApproval.value && !form.scope.reason.trim()) {
      notice.value = {
        kind: 'error',
        text: '超出自己小组的可见范围需要填写申请理由。'
      }
      return
    }
  }
  if (
    props.section === 'capabilities' &&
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
  // 审批方式是否改动必须在重设基线之前判定，否则保存后恒为未改动。
  const approvalModeChanged = activeSection === 'capabilities' && approvalChanged.value
  try {
    if (
      activeSection === 'notifications' &&
      !(await notificationSelectionsEligible())
    ) {
      return
    }
    const saveBySection = {
      profile: saveProfile,
      availability: saveAvailability,
      capabilities: saveCapabilities,
      automation: saveAutomation,
      notifications: saveNotifications,
      advanced: saveAdvanced
    }
    const updated = await saveBySection[activeSection]()
    if (updated) emit('updated', updated)
    if (activeSection === 'notifications') {
      Object.assign(form.notification, sanitizeBotNotification(form.notification))
    }
    let scopeFactsKnown = true
    if (activeSection === 'availability') {
      if (form.visibility !== 'team') {
        form.scope = { orgUnitIds: [], allWorkspace: false, reason: '' }
        hydratedScope.value = { orgUnitIds: [], allWorkspace: false }
      } else {
        // 保存后以服务端治理事实为准重设范围基线；读不到时以已提交的选择为基线。
        const refreshed = await botApi
          .getGovernance(props.instance.instance_id)
          .catch(() => null)
        scopeFactsKnown = Boolean(refreshed)
        if (refreshed) governance.value = refreshed
        const scope = refreshed
          ? scopeFormValue()
          : {
              orgUnitIds: form.scope.orgUnitIds.map(String),
              allWorkspace: Boolean(form.scope.allWorkspace)
            }
        form.scope = { ...scope, reason: '' }
        hydratedScope.value = scope
      }
    }
    snapshots[activeSection] = currentSnapshotFor(activeSection)
    if (activeSection === 'notifications') {
      hydratedNotification.value = cloneBotNotification(form.notification)
      void loadNotificationSettings()
    }
    if (activeSection === 'capabilities') {
      hydratedApprovalMode.value = form.approvalMode
    }
    const pendingScope = activeSection === 'availability' && Boolean(pendingApproval.value)
    const scopeNeedsResubmit =
      activeSection === 'availability' &&
      Boolean(governance.value?.scope?.pending) &&
      !pendingApproval.value
    notice.value = {
      kind: 'success',
      text: submittedScope && !scopeFactsKnown
        ? '设置已保存；可见范围是否需要审批暂时无法确认，请刷新后核对。'
        : pendingScope
        ? submittedScope
          ? '已提交审批，批准前只有启用者可见。'
          : '设置已保存；可见范围仍在审批中，批准前只有启用者可见。'
        : scopeNeedsResubmit
          ? '设置已保存；可见范围尚未生效，请重新提交范围申请。'
        : activeSection === 'capabilities' &&
            approvalModeChanged &&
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
  (section) => {
    notice.value = null
    if (section === 'notifications') void loadNotificationSettings()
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

.notification-load-error,
.notification-unavailable {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 8px;
  padding: 9px 10px;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.5;
}

.notification-load-error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.notification-unavailable {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.notification-unavailable code {
  font-size: 10px;
  overflow-wrap: anywhere;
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

.inline-warning {
  margin: 0;
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 11px;
  line-height: 1.5;
}

.chip--static {
  cursor: default;
}

.rule-list {
  display: grid;
  gap: 8px;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}

.rule-list li {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px;
}

.rule-list code,
.capability-technical code,
.inline-guide code,
.inline-warning code {
  font-size: 10px;
}

.capability-list {
  display: grid;
  gap: 10px;
}

.capability-card {
  display: grid;
  gap: 9px;
  padding: 12px;
  border: 1px solid var(--gray-200);
  border-radius: 9px;
  background: var(--gray-0);
}

.capability-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.capability-head h4 {
  margin: 0;
  color: var(--color-text);
  font-size: 13px;
  font-weight: 600;
}

.capability-head p {
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.capability-facts {
  display: grid;
  grid-template-columns: 76px minmax(0, 1fr);
  gap: 4px 10px;
  margin: 0;
  font-size: 11px;
}

.capability-facts dt {
  color: var(--color-text-tertiary);
}

.capability-facts dd {
  min-width: 0;
  margin: 0;
  color: var(--color-text-secondary);
  overflow-wrap: anywhere;
}

.capability-technical {
  border-top: 1px solid var(--gray-150);
  padding-top: 8px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.capability-technical summary {
  cursor: pointer;
}

.capability-technical p {
  margin: 6px 0 0;
  overflow-wrap: anywhere;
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

.btn:focus-visible,
.primary-btn:focus-visible,
.text-btn:focus-visible,
.chip:focus-visible,
.capability-technical summary:focus-visible {
  outline: 2px solid var(--main-color);
  outline-offset: 2px;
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
