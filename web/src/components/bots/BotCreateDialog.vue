<template>
  <a-modal
    :open="open"
    :width="1040"
    :footer="null"
    :mask-closable="false"
    centered
    title="新建 Bot"
    wrap-class-name="bot-create-modal"
    @cancel="requestClose"
  >
    <div ref="createDialogRef" class="create-dialog">
      <div class="create-progress" aria-label="创建步骤">
        <button
          v-for="step in progressSteps"
          :key="step.key"
          type="button"
          class="progress-step"
          :class="{
            active: stage === step.key,
            complete: progressIndex > step.index
          }"
          :disabled="!canJumpTo(step.key)"
          @click="stage = step.key"
        >
          <span>{{ step.index }}</span>
          {{ step.label }}
        </button>
      </div>

      <div v-if="stage === 'method'" class="method-step">
        <div class="step-heading">
          <p>选择创建方式</p>
          <h2>从哪里开始？</h2>
        </div>
        <div class="method-grid">
          <button type="button" class="method-card" @click="startDialogue">
            <span class="method-icon method-icon--chat">
              <MessagesSquare :size="23" aria-hidden="true" />
            </span>
            <span class="method-copy">
              <strong>对话创建</strong>
              <span>描述要做的事，由助手整理成 Bot。</span>
            </span>
            <span class="method-foot">
              自动整理配置
              <ArrowRight :size="15" aria-hidden="true" />
            </span>
          </button>
          <button type="button" class="method-card" @click="stage = 'source'">
            <span class="method-icon method-icon--config">
              <SlidersHorizontal :size="23" aria-hidden="true" />
            </span>
            <span class="method-copy">
              <strong>配置创建</strong>
              <span>从模板、现有智能体或空白配置开始。</span>
            </span>
            <span class="method-foot">
              逐项确认配置
              <ArrowRight :size="15" aria-hidden="true" />
            </span>
          </button>
        </div>
        <div class="dialogue-starters">
          <span>对话创建常用起点</span>
          <div>
            <button
              v-for="starter in dialogueStarters"
              :key="starter.name"
              type="button"
              @click="startDialogue(starter.prompt)"
            >
              <strong>{{ starter.name }}</strong>
              <small>{{ starter.description }}</small>
            </button>
          </div>
        </div>
      </div>

      <div v-else-if="stage === 'source'" class="source-step">
        <div class="step-heading with-back">
          <button type="button" class="back-button" @click="stage = 'method'">
            <ArrowLeft :size="16" aria-hidden="true" />
            返回
          </button>
          <div>
            <p>配置创建</p>
            <h2>选择一个起点</h2>
          </div>
        </div>

        <div class="source-tabs" role="tablist" aria-label="创建来源">
          <button
            v-for="source in sourceOptions"
            :key="source.key"
            type="button"
            role="tab"
            :aria-selected="sourceMode === source.key"
            :class="{ active: sourceMode === source.key }"
            @click="sourceMode = source.key"
          >
            <component :is="source.icon" :size="16" aria-hidden="true" />
            <span>
              <strong>{{ source.label }}</strong>
              <small>{{ source.description }}</small>
            </span>
          </button>
        </div>

        <p v-if="optionsError" class="dialog-error" role="alert">
          {{ optionsError }}
          <button type="button" @click="loadOptions(true)">重试</button>
        </p>

        <div v-if="optionsLoading" class="dialog-state" role="status">
          <Loader2 :size="16" class="spinning" />
          正在读取可选内容…
        </div>

        <template v-else-if="sourceMode === 'template'">
          <div v-if="templates.length" class="source-grid">
            <button
              v-for="template in templates"
              :key="template.slug"
              type="button"
              class="source-card"
              @click="chooseTemplate(template)"
            >
              <BotAvatar :avatar="template.bot?.avatar" :name="template.name" :size="40" />
              <span class="source-card-copy">
                <strong>{{ template.name }}</strong>
                <span>{{ template.bot?.purpose || template.description }}</span>
              </span>
              <span class="source-card-meta">{{
                templateCapabilities(template).slice(0, 2).join(' · ')
              }}</span>
            </button>
          </div>
          <p v-else class="dialog-state">暂无可直接使用的模板。</p>
          <RouterLink
            v-if="route.path !== '/market'"
            to="/market?type=bot"
            class="template-library-link"
          >
            查看常驻 Bot 市场
          </RouterLink>
        </template>

        <template v-else-if="sourceMode === 'agent'">
          <div v-if="importableAgents.length" class="source-grid">
            <button
              v-for="agent in importableAgents"
              :key="agent.id"
              type="button"
              class="source-card"
              @click="chooseExistingAgent(agent)"
            >
              <span class="source-card-icon">
                <Bot :size="20" aria-hidden="true" />
              </span>
              <span class="source-card-copy">
                <strong>{{ agent.name }}</strong>
                <span>{{ agent.description || '基于该智能体的能力创建 Bot' }}</span>
              </span>
              <span class="source-card-meta">复制为独立配置</span>
            </button>
          </div>
          <p v-else class="dialog-state">没有可导入的对话智能体，可以直接新建专用智能体。</p>
        </template>

        <template v-else>
          <div class="source-grid">
            <button
              v-for="preset in dedicatedPresets"
              :key="preset.key"
              type="button"
              class="source-card"
              @click="chooseDedicatedPreset(preset)"
            >
              <span class="source-card-icon" :class="`source-card-icon--${preset.category}`">
                <component :is="preset.icon" :size="20" aria-hidden="true" />
              </span>
              <span class="source-card-copy">
                <strong>{{ preset.name }}</strong>
                <span>{{ preset.purpose }}</span>
              </span>
              <span class="source-card-meta">{{ preset.tools.join(' · ') }}</span>
            </button>
          </div>
        </template>
      </div>

      <div v-else-if="stage === 'configure'" class="configure-step">
        <div class="step-heading with-back">
          <button type="button" class="back-button" @click="stage = 'source'">
            <ArrowLeft :size="16" aria-hidden="true" />
            返回
          </button>
          <div>
            <p>{{ sourceLabel }}</p>
            <h2>完整配置</h2>
          </div>
        </div>

        <div class="configuration-list">
          <section v-for="section in sections" :key="section.key" class="config-section">
            <button
              type="button"
              class="config-section-head"
              :aria-expanded="expandedSections[section.key]"
              @click="expandedSections[section.key] = !expandedSections[section.key]"
            >
              <span class="config-section-icon">
                <component :is="section.icon" :size="16" aria-hidden="true" />
              </span>
              <span class="config-section-title">
                <strong>{{ section.label }}</strong>
                <small>{{ sectionSummary(section.key) }}</small>
              </span>
              <ChevronDown
                :size="16"
                class="config-section-chevron"
                :class="{ expanded: expandedSections[section.key] }"
                aria-hidden="true"
              />
            </button>

            <div v-show="expandedSections[section.key]" class="config-section-body">
              <template v-if="section.key === 'profile'">
                <div class="field-grid">
                  <label class="field">
                    <span>名称</span>
                    <input v-model="form.name" type="text" maxlength="100" />
                  </label>
                  <div class="field">
                    <span>头像</span>
                    <button type="button" class="avatar-control" @click="avatarOpen = true">
                      <BotAvatar :avatar="form.avatar" :name="form.name" :size="34" />
                      <span>更换头像</span>
                    </button>
                  </div>
                </div>
                <label class="field">
                  <span>一句话职责</span>
                  <textarea
                    v-model="form.purpose"
                    rows="3"
                    maxlength="200"
                    :disabled="definitionLocked"
                  ></textarea>
                  <small v-if="definitionLocked">职责由模板维护。</small>
                </label>
                <div class="field">
                  <span>常用能力</span>
                  <div class="choice-chips">
                    <button
                      v-for="tier in toolTiers"
                      :key="tier.value"
                      type="button"
                      :class="{ active: form.tools.includes(tier.value) }"
                      :disabled="definitionLocked"
                      :aria-pressed="form.tools.includes(tier.value)"
                      @click="toggleTool(tier.value)"
                    >
                      {{ tier.label }}
                    </button>
                  </div>
                  <small v-if="definitionLocked">能力来自所选模板，启用后由模板维护。</small>
                </div>
                <label class="field field--half">
                  <span>结果形式</span>
                  <select v-model="form.resultKind" :disabled="definitionLocked">
                    <option value="report">报告</option>
                    <option value="findings">发现</option>
                    <option value="json">结构化结果</option>
                  </select>
                </label>
              </template>

              <template v-else-if="section.key === 'access'">
                <div class="field">
                  <span>使用范围</span>
                  <div class="segmented">
                    <button
                      v-for="option in visibilityOptions"
                      :key="option.value"
                      type="button"
                      :class="{ active: form.visibility === option.value }"
                      :disabled="option.value === 'workspace' && !canCreateInWorkspace"
                      :title="
                        option.value === 'workspace' && !canCreateInWorkspace
                          ? '只有模板或工作区管理员可以直接创建工作区实例'
                          : ''
                      "
                      @click="setVisibility(option.value)"
                    >
                      {{ option.label }}
                    </button>
                  </div>
                  <small v-if="!canCreateInWorkspace">
                    工作区实例需要可管理工作区，并从已发布模板创建。
                  </small>
                  <small v-if="workspaceOptionsError">
                    {{ workspaceOptionsError }}
                  </small>
                </div>

                <template v-if="form.visibility === 'team'">
                  <div class="field">
                    <span>科研小组</span>
                    <div class="option-grid">
                      <label
                        v-for="item in scopeOptions.units"
                        :key="item.org_unit_id"
                        class="option"
                      >
                        <input
                          v-model="form.scope.orgUnitIds"
                          type="checkbox"
                          :value="item.org_unit_id"
                          :disabled="form.scope.allWorkspace"
                        />
                        <span>
                          {{ item.name }}
                          <template v-if="item.member_count != null">（{{ item.member_count }} 人）</template>
                        </span>
                      </label>
                      <label
                        v-for="item in scopeOptions.requestableUnits"
                        :key="item.org_unit_id"
                        class="option"
                      >
                        <input
                          v-model="form.scope.orgUnitIds"
                          type="checkbox"
                          :value="item.org_unit_id"
                          :disabled="form.scope.allWorkspace"
                        />
                        <span>
                          {{ item.name }}
                          <template v-if="item.member_count != null">（{{ item.member_count }} 人）</template>
                          ，需审批
                        </span>
                      </label>
                    </div>
                    <small v-if="showEmptyScopeHint">
                      你所在或可管理的小组为空，只能创建个人实例或申请全员可见。
                    </small>
                    <small v-if="scopeOptions.isAdministrative">{{ administrativeHint }}</small>
                    <small v-if="scopeOptionsError">
                      {{ scopeOptionsError }}
                      <button type="button" @click="retryScopeOptions">重试</button>
                    </small>
                  </div>
                  <div class="field">
                    <label class="option">
                      <input
                        v-model="form.scope.allWorkspace"
                        type="checkbox"
                        @change="form.scope.orgUnitIds = []"
                      />
                      <span>
                        覆盖整个工作区{{
                          scopeOptions.allWorkspaceAllowed ? '' : '（需管理员审批）'
                        }}
                      </span>
                    </label>
                  </div>
                  <div v-if="needsApproval" class="field">
                    <span>申请理由</span>
                    <textarea
                      v-model="form.scope.reason"
                      rows="2"
                      maxlength="500"
                      placeholder="说明为什么需要超出自己小组的可见范围"
                    ></textarea>
                  </div>
                </template>

                <template v-if="form.visibility === 'workspace'">
                  <label class="field">
                    <span>工作区</span>
                    <select v-model="form.workspaceId" @change="loadWorkspaceMembers">
                      <option value="">请选择</option>
                      <option
                        v-for="workspace in manageableWorkspaces"
                        :key="workspace.workspace_id"
                        :value="workspace.workspace_id"
                      >
                        {{ workspace.name || workspace.workspace_slug || workspace.workspace_id }}
                      </option>
                    </select>
                  </label>
                  <div class="field">
                    <span>谁能问</span>
                    <div class="segmented">
                      <button
                        type="button"
                        :class="{ active: form.workspaceScope === 'members' }"
                        @click="form.workspaceScope = 'members'"
                      >
                        全部成员
                      </button>
                      <button
                        type="button"
                        :class="{ active: form.workspaceScope === 'users' }"
                        @click="form.workspaceScope = 'users'"
                      >
                        指定成员
                      </button>
                    </div>
                  </div>
                  <div v-if="form.workspaceScope === 'users'" class="field">
                    <span>指定成员</span>
                    <div class="option-grid option-grid--members">
                      <label v-for="item in workspaceMembers" :key="item.user_id || item.id">
                        <input
                          v-model="form.workspaceUserIds"
                          type="checkbox"
                          :value="item.user_id || item.id"
                        />
                        <span>{{ item.display_name || item.name || item.email }}</span>
                      </label>
                    </div>
                  </div>
                </template>

                <label class="field">
                  <span>执行权限</span>
                  <select v-model="form.approvalMode" :disabled="approvalLocked">
                    <option value="always_trust">完全允许</option>
                    <option value="default">关键审批</option>
                  </select>
                  <small v-if="approvalLocked">正式提交必须审批，此规则不可关闭。</small>
                  <small v-else> 完全允许不会逐次确认，但仍受账号和工具权限约束。 </small>
                </label>
              </template>

              <template v-else-if="section.key === 'automation'">
                <label class="switch-row">
                  <span>
                    <strong>实例记忆</strong>
                    <small>在新运行中使用已确认的工作记忆。</small>
                  </span>
                  <input v-model="form.memoryEnabled" type="checkbox" />
                  <i aria-hidden="true"></i>
                </label>
                <label
                  class="switch-row"
                  :class="{ disabled: !form.memoryEnabled || automationBlocked }"
                >
                  <span>
                    <strong>夜间整理记忆</strong>
                    <small>只生成待审修订，确认前不覆盖现有记忆。</small>
                  </span>
                  <input
                    v-model="form.memoryUpkeepEnabled"
                    type="checkbox"
                    :disabled="!form.memoryEnabled || automationBlocked"
                  />
                  <i aria-hidden="true"></i>
                </label>
                <label class="switch-row" :class="{ disabled: lookAroundBlocked }">
                  <span>
                    <strong>四处看看</strong>
                    <small>
                      {{
                        lookAroundBlocked
                          ? sourceMode === 'template'
                            ? automationBlocked
                              ? '该模板尚未开放无人值守。'
                              : '需要先在 Plane 关联工作区，才能启用四处看看。'
                            : '新建 Bot 默认只接收人工派发。'
                          : '按周期发现变化，只给出带依据的发现。'
                      }}
                    </small>
                  </span>
                  <input
                    v-model="form.lookAroundEnabled"
                    type="checkbox"
                    :disabled="lookAroundBlocked"
                  />
                  <i aria-hidden="true"></i>
                </label>
              </template>

              <template v-else-if="section.key === 'limits'">
                <div class="field-grid">
                  <label class="field">
                    <span>并发运行</span>
                    <input v-model.number="form.concurrencyLimit" type="number" min="1" />
                  </label>
                  <label class="field">
                    <span>每日周期运行上限</span>
                    <input v-model.number="form.dailyUnattendedLimit" type="number" min="0" />
                  </label>
                </div>
                <p class="field-note">只限制之后的运行，不影响已经开始的运行。</p>
              </template>

              <template v-else-if="section.key === 'notifications'">
                <label class="field">
                  <span>收件人</span>
                  <select v-model="form.notification.recipients.mode">
                    <option value="owner">启用者</option>
                    <option value="ask_scope">可问范围</option>
                    <option value="roles">指定角色</option>
                  </select>
                </label>
                <label v-if="form.notification.recipients.mode === 'roles'" class="field">
                  <span>接收角色</span>
                  <input
                    v-model="recipientRolesText"
                    type="text"
                    placeholder="用逗号分隔角色标识"
                  />
                </label>
                <label class="field">
                  <span>升级条件</span>
                  <div class="inline-fields">
                    <label class="check-line">
                      <input v-model="form.notification.escalation.enabled" type="checkbox" />
                      超过
                    </label>
                    <input
                      v-model.number="form.notification.escalation.after_hours"
                      type="number"
                      min="1"
                      :disabled="!form.notification.escalation.enabled"
                    />
                    <span>小时未处理时发给</span>
                    <select
                      v-model="form.notification.escalation.mode"
                      :disabled="!form.notification.escalation.enabled"
                    >
                      <option value="owner">启用者</option>
                      <option value="roles">指定角色</option>
                    </select>
                  </div>
                </label>
                <label
                  v-if="
                    form.notification.escalation.enabled &&
                    form.notification.escalation.mode === 'roles'
                  "
                  class="field"
                >
                  <span>升级角色</span>
                  <input
                    v-model="escalationRolesText"
                    type="text"
                    placeholder="用逗号分隔角色标识"
                  />
                </label>
                <div class="field-grid">
                  <label class="field">
                    <span>每日通知上限</span>
                    <input
                      v-model.number="form.notification.limits.daily_cap"
                      type="number"
                      min="1"
                    />
                  </label>
                  <label class="field">
                    <span>重复通知间隔（小时）</span>
                    <input
                      v-model.number="form.notification.limits.cooldown_hours"
                      type="number"
                      min="1"
                    />
                  </label>
                </div>
                <p class="field-note">通知渠道由 Plane 工作区设置统一管理。</p>
              </template>

              <template v-else>
                <p v-if="definitionLocked" class="inline-guide">
                  高级运行参数由模板维护，创建后只读展示。
                </p>
                <p v-else-if="!canEditAdvanced" class="inline-guide">
                  运行策略参数由管理员维护；模型仍可自行选择。
                </p>
                <label class="field">
                  <span>模型</span>
                  <input
                    v-model="form.context.model"
                    type="text"
                    placeholder="留空使用系统默认"
                    :disabled="definitionLocked"
                  />
                </label>
                <div class="field-grid">
                  <label class="field">
                    <span>单次运行步数</span>
                    <input
                      v-model.number="form.context.max_execution_steps"
                      type="number"
                      min="1"
                      :disabled="definitionLocked || !canEditAdvanced"
                    />
                  </label>
                  <label class="field">
                    <span>摘要阈值</span>
                    <input
                      v-model.number="form.context.summary_threshold"
                      type="number"
                      min="0"
                      :disabled="definitionLocked || !canEditAdvanced"
                    />
                  </label>
                  <label class="field">
                    <span>摘要后保留消息</span>
                    <input
                      v-model.number="form.context.summary_keep_messages"
                      type="number"
                      min="0"
                      :disabled="definitionLocked || !canEditAdvanced"
                    />
                  </label>
                  <label class="field">
                    <span>工具结果上限（K token）</span>
                    <input
                      v-model.number="form.context.tool_token_limit"
                      type="number"
                      min="1"
                      :disabled="definitionLocked || !canEditAdvanced"
                    />
                  </label>
                  <label class="field">
                    <span>模型重试次数</span>
                    <input
                      v-model.number="form.context.model_retry_times"
                      type="number"
                      min="0"
                      :disabled="definitionLocked || !canEditAdvanced"
                    />
                  </label>
                </div>
              </template>
            </div>
          </section>
        </div>

        <p v-if="validationError" class="dialog-error" role="alert">{{ validationError }}</p>
        <div class="dialog-actions">
          <span>所有模块已列出，可以按摘要采用当前值。</span>
          <button type="button" class="btn" @click="stage = 'source'">上一步</button>
          <button type="button" class="btn btn-primary" @click="goReview">查看最终配置</button>
        </div>
      </div>

      <div v-else class="review-step">
        <div class="step-heading with-back">
          <button type="button" class="back-button" @click="stage = 'configure'">
            <ArrowLeft :size="16" aria-hidden="true" />
            修改
          </button>
          <div>
            <p>最后一步</p>
            <h2>确认创建</h2>
          </div>
        </div>

        <div class="review-grid">
          <section v-for="group in reviewGroups" :key="group.label" class="review-card">
            <h3>{{ group.label }}</h3>
            <dl>
              <div v-for="item in group.items" :key="item.label">
                <dt>{{ item.label }}</dt>
                <dd>{{ item.value }}</dd>
              </div>
            </dl>
          </section>
        </div>

        <p v-if="submitError" class="dialog-error" role="alert">{{ submitError }}</p>
        <div class="dialog-actions">
          <span>
            {{
              sourceMode === 'template'
                ? '创建只启用当前配置，不会自动派发任务。'
                : '创建后立即启用，全部配置会一次保存。'
            }}
          </span>
          <button type="button" class="btn" :disabled="submitting" @click="stage = 'configure'">
            返回修改
          </button>
          <button type="button" class="btn btn-primary" :disabled="submitting" @click="submit">
            <Loader2 v-if="submitting" :size="14" class="spinning" />
            {{
              submitting ? '正在创建…' : form.visibility === 'workspace' ? '开始接入' : '创建 Bot'
            }}
          </button>
        </div>
      </div>
    </div>

    <BotAvatarPicker
      :open="avatarOpen"
      :model-value="form.avatar"
      :name="form.name"
      @update:model-value="form.avatar = $event"
      @close="avatarOpen = false"
    />
  </a-modal>
</template>

<script setup>
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { Modal } from 'ant-design-vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowLeft,
  ArrowRight,
  Bell,
  Bot,
  BrainCircuit,
  CalendarClock,
  ChevronDown,
  CircleUserRound,
  Database,
  Gauge,
  LayoutTemplate,
  Loader2,
  MessagesSquare,
  Search,
  SlidersHorizontal,
  Sparkles,
  ShieldCheck
} from '@lucide/vue'
import { agentApi } from '@/apis/agent_api'
import { botApi } from '@/apis/bot_api'
import BotAvatar from '@/components/BotAvatar.vue'
import BotAvatarPicker from '@/components/bots/BotAvatarPicker.vue'
import { useBotsStore } from '@/stores/bots'
import { useUserStore } from '@/stores/user'
import { cloneBotNotification, sanitizeBotNotification } from '@/utils/botSettings'

const props = defineProps({
  open: { type: Boolean, default: false },
  initialTemplate: { type: Object, default: null },
  initialVisibility: { type: String, default: 'personal' },
  initialDraftId: { type: String, default: '' },
  initialSourceMode: { type: String, default: '' },
  initialWorkspaceId: { type: String, default: '' }
})

const emit = defineEmits(['close', 'created'])
const router = useRouter()
const route = useRoute()
const botsStore = useBotsStore()
const userStore = useUserStore()

const toolTiers = [
  { value: 'research.read', label: '科研只读' },
  { value: 'research.experiment_read', label: '实验只读' },
  { value: 'administrative.read', label: '行政只读' },
  { value: 'workspace.read', label: '工作区只读' },
  { value: 'workspace.propose', label: '工作区提案' },
  { value: 'research.propose', label: '科研提案' }
]

const visibilityOptions = [
  { value: 'personal', label: '个人' },
  { value: 'team', label: '团队' },
  { value: 'workspace', label: '工作区' }
]

const dedicatedPresets = [
  {
    key: 'general',
    name: '通用助手',
    purpose: '回答问题、整理资料并推进日常工作。',
    category: 'general',
    tools: ['research.read'],
    icon: Sparkles,
    avatar: { kind: 'builtin', key: 'general-bot' }
  },
  {
    key: 'research',
    name: '研究助手',
    purpose: '围绕课题检索、核对资料并整理有依据的结论。',
    category: 'research',
    tools: ['research.read', 'research.propose'],
    icon: BrainCircuit,
    avatar: { kind: 'builtin', key: 'research-rabbit' }
  },
  {
    key: 'data',
    name: '数据助手',
    purpose: '检查数据、解释变化并输出可核对的结果。',
    category: 'data',
    tools: ['research.read', 'workspace.read'],
    icon: Database,
    avatar: { kind: 'builtin', key: 'data-octopus' }
  },
  {
    key: 'patrol',
    name: '例行巡检',
    purpose: '定期查看需要关注的变化，整理风险与下一步。',
    category: 'patrol',
    tools: ['research.read', 'workspace.read'],
    icon: Search,
    avatar: { kind: 'builtin', key: 'patrol-owl' }
  }
]

const dialogueStarters = [
  {
    name: '例行巡检',
    description: '定期整理变化、风险与下一步',
    prompt: '帮我创建一个常驻 Bot：定期查看需要我跟进的变化，列出风险和下一步。'
  },
  {
    name: '资料研究',
    description: '检索资料并形成有依据的结论',
    prompt: '帮我创建一个常驻 Bot：围绕指定主题检索资料、核对证据并整理结论。'
  },
  {
    name: '内容整理',
    description: '把材料整理成清晰、可核对的稿件',
    prompt: '帮我创建一个常驻 Bot：整理给定材料，保留依据并输出可核对的稿件。'
  }
]

const sourceOptions = [
  {
    key: 'template',
    label: '模板',
    description: '使用已验证的能力与规则',
    icon: LayoutTemplate
  },
  {
    key: 'agent',
    label: '现有智能体',
    description: '复制能力，不修改原智能体',
    icon: MessagesSquare
  },
  {
    key: 'dedicated',
    label: '专用智能体',
    description: '从常用职责或空白开始',
    icon: Sparkles
  }
]

const sections = [
  { key: 'profile', label: '基本资料与能力', icon: CircleUserRound },
  { key: 'access', label: '使用权限', icon: ShieldCheck },
  { key: 'automation', label: '自动化与记忆', icon: CalendarClock },
  { key: 'limits', label: '运行限额', icon: Gauge },
  { key: 'notifications', label: '通知与升级', icon: Bell },
  { key: 'advanced', label: '高级运行', icon: SlidersHorizontal }
]

const stage = ref('method')
const sourceMode = ref('template')
const optionsLoading = ref(false)
const optionsError = ref('')
const scopeOptionsError = ref('')
const workspaceOptionsError = ref('')
const optionsLoaded = ref(false)
const templates = ref([])
const importableAgents = ref([])
const manageableWorkspaces = ref([])
const workspaceMembers = ref([])
const avatarOpen = ref(false)
const createDialogRef = ref(null)
const selectedTemplate = ref(null)
const sourceAgentId = ref('')
const sourceAgentName = ref('')
const activeDraftId = ref('')
const validationError = ref('')
const submitError = ref('')
const submitting = ref(false)
const preparedDraftId = ref('')
const submitRequestId = ref('')
const submitFingerprint = ref('')
const sourceContextBaseline = ref(null)
const expandedSections = reactive({
  profile: true,
  access: false,
  automation: false,
  limits: false,
  notifications: false,
  advanced: false
})
const scopeOptions = reactive({
  units: [],
  requestableUnits: [],
  allWorkspaceAllowed: false,
  isAdministrative: false
})

const initialForm = () => ({
  name: '',
  purpose: '',
  avatar: { kind: 'builtin', key: 'general-bot' },
  category: 'general',
  tools: ['research.read'],
  resultKind: 'report',
  approvalMode: 'always_trust',
  visibility: 'personal',
  scope: { orgUnitIds: [], allWorkspace: false, reason: '' },
  workspaceId: '',
  workspaceScope: 'members',
  workspaceUserIds: [],
  memoryEnabled: false,
  memoryUpkeepEnabled: false,
  lookAroundEnabled: false,
  concurrencyLimit: 2,
  dailyUnattendedLimit: 20,
  notification: cloneBotNotification(),
  context: {
    model: '',
    max_execution_steps: 300,
    summary_threshold: 100,
    summary_keep_messages: 10,
    tool_token_limit: 3,
    model_retry_times: 2
  }
})

const form = reactive(initialForm())

const progressSteps = [
  { key: 'method', label: '创建方式', index: 1 },
  { key: 'source', label: '起点', index: 2 },
  { key: 'configure', label: '配置', index: 3 },
  { key: 'review', label: '确认', index: 4 }
]
const progressOrder = { method: 0, source: 1, configure: 2, review: 3 }
const progressIndex = computed(() => progressOrder[stage.value] ?? 0)

const canJumpTo = (key) => {
  if (stage.value === 'method') return false
  return progressOrder[key] <= progressIndex.value && key !== 'method'
}

const definitionLocked = computed(() => sourceMode.value === 'template')
const canEditAdvanced = computed(() => userStore.isAdmin)
const adminOnlyContextKeys = [
  'max_execution_steps',
  'summary_threshold',
  'summary_keep_messages',
  'tool_token_limit',
  'model_retry_times'
]
const approvalLocked = computed(() =>
  (selectedTemplate.value?.bot?.capabilities?.roles || []).includes('research.weekly_report')
)
const templateAutomationState = computed(() => selectedTemplate.value?.automation_state || 'none')
const automationBlocked = computed(() =>
  sourceMode.value === 'template' ? templateAutomationState.value !== 'approved' : true
)
const templateNeedsPlane = computed(
  () => (selectedTemplate.value?.bot?.capabilities?.roles || []).length > 0
)
const lookAroundBlocked = computed(
  () =>
    automationBlocked.value ||
    (sourceMode.value === 'template' &&
      form.visibility !== 'workspace' &&
      templateNeedsPlane.value &&
      !botsStore.planeAccountLinked)
)
const canCreateInWorkspace = computed(
  () => sourceMode.value === 'template' && manageableWorkspaces.value.length > 0
)
const sourceLabel = computed(() => {
  if (activeDraftId.value) return '对话创建的草稿'
  if (sourceMode.value === 'template') return '从模板创建'
  if (sourceMode.value === 'agent') return '从现有智能体创建'
  return '新建专用智能体'
})

const templateCapabilities = (template) =>
  (template?.bot?.capabilities?.requires_tools || [])
    .map((tier) => toolTiers.find((item) => item.value === tier)?.label || tier)
    .slice(0, 3)

const reset = () => {
  Object.assign(form, initialForm())
  stage.value = 'method'
  sourceMode.value = 'template'
  selectedTemplate.value = null
  sourceAgentId.value = ''
  sourceAgentName.value = ''
  activeDraftId.value = ''
  sourceContextBaseline.value = null
  validationError.value = ''
  submitError.value = ''
  preparedDraftId.value = ''
  submitRequestId.value = ''
  submitFingerprint.value = ''
  Object.keys(expandedSections).forEach((key) => {
    expandedSections[key] = key === 'profile'
  })
}

const loadScopeOptions = async () => {
  try {
    const response = await botApi.listScopeOptions()
    scopeOptions.units = Array.isArray(response?.units) ? response.units : []
    scopeOptions.requestableUnits = Array.isArray(response?.requestable_units)
      ? response.requestable_units
      : []
    scopeOptions.allWorkspaceAllowed = Boolean(response?.all_workspace_allowed)
    scopeOptions.isAdministrative = Boolean(response?.is_administrative)
    scopeOptionsError.value = ''
  } catch (error) {
    // 读取失败时不沿用上一次的候选项与身份判定，也不把空列表说成「小组为空」。
    scopeOptions.units = []
    scopeOptions.requestableUnits = []
    scopeOptions.allWorkspaceAllowed = false
    scopeOptions.isAdministrative = false
    scopeOptionsError.value =
      error?.response?.data?.detail?.message || error?.message || '可见范围候选项暂时无法读取'
    throw error
  }
}

/** 读取失败后的重试入口；错误已经落到 scopeOptionsError，这里只吞掉抛出。 */
const retryScopeOptions = () => loadScopeOptions().catch(() => undefined)

const loadOptions = async (force = false) => {
  if (optionsLoading.value || (optionsLoaded.value && !force)) return
  optionsLoading.value = true
  optionsError.value = ''
  workspaceOptionsError.value = ''
  try {
    const [templateResult, agentResult] = await Promise.allSettled([
      botApi.listTemplates(),
      agentApi.getAgents({ includeSubagents: false })
    ])
    const workspaceResponse = await botApi.listManageableWorkspaces().catch((error) => {
      workspaceOptionsError.value =
        error?.response?.data?.detail?.message || error?.message || '可管理工作区暂时无法读取'
      return { workspaces: [] }
    })
    await loadScopeOptions().catch(() => undefined)
    let sourceError = ''
    if (templateResult.status === 'fulfilled') {
      templates.value = Array.isArray(templateResult.value?.templates)
        ? templateResult.value.templates
        : []
    } else {
      templates.value = []
      sourceError =
        templateResult.reason?.response?.data?.detail?.message ||
        templateResult.reason?.message ||
        '模板加载失败'
    }
    const templateSlugs = new Set(templates.value.map((template) => String(template.slug)))
    if (agentResult.status === 'fulfilled') {
      importableAgents.value = (agentResult.value?.agents || []).filter(
        (agent) =>
          agent.can_manage &&
          !agent.is_subagent &&
          !agent.bot &&
          !agent.bot_declaration &&
          !agent.published_bot &&
          !templateSlugs.has(String(agent.slug || agent.id))
      )
    } else {
      importableAgents.value = []
      sourceError ||=
        agentResult.reason?.response?.data?.detail?.message ||
        agentResult.reason?.message ||
        '对话智能体加载失败'
    }
    manageableWorkspaces.value = Array.isArray(workspaceResponse?.workspaces)
      ? workspaceResponse.workspaces
      : []
    optionsError.value = sourceError
    optionsLoaded.value = !sourceError
  } catch (error) {
    optionsError.value =
      error?.response?.data?.detail?.message || error?.message || '可选内容加载失败'
  } finally {
    optionsLoading.value = false
  }
}

const applyBase = ({ name, purpose, avatar, category, tools, resultKind = 'report' }) => {
  preparedDraftId.value = ''
  submitRequestId.value = ''
  submitFingerprint.value = ''
  sourceContextBaseline.value = null
  const defaults = initialForm()
  form.name = name
  form.purpose = purpose
  form.avatar = { ...(avatar || { kind: 'builtin', key: 'general-bot' }) }
  form.category = category || 'general'
  form.tools = Array.isArray(tools) ? [...tools] : []
  form.resultKind = resultKind
  form.approvalMode = defaults.approvalMode
  form.visibility = defaults.visibility
  form.scope = defaults.scope
  form.workspaceId = defaults.workspaceId
  form.workspaceScope = defaults.workspaceScope
  form.workspaceUserIds = defaults.workspaceUserIds
  form.memoryEnabled = defaults.memoryEnabled
  form.memoryUpkeepEnabled = defaults.memoryUpkeepEnabled
  form.lookAroundEnabled = defaults.lookAroundEnabled
  form.concurrencyLimit = defaults.concurrencyLimit
  form.dailyUnattendedLimit = defaults.dailyUnattendedLimit
  form.notification = cloneBotNotification(defaults.notification)
  form.context = { ...defaults.context }
}

const openConfigure = () => {
  Object.keys(expandedSections).forEach((key) => {
    expandedSections[key] = key === 'profile'
  })
  stage.value = 'configure'
}

const loadInitialDraft = async (draftId) => {
  const storedDraft = await botApi.getDraft(draftId)
  if (storedDraft?.applied_instance_id) {
    // 草稿已应用成实例：侧栏只读 store，跳转前先刷新列表。
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    await router.push(`/bots/${storedDraft.applied_instance_id}`)
    return true
  }
  const overridesKey = `bot:draft-overrides:${storedDraft.draft_id}`
  let overrides = {}
  try {
    const raw = sessionStorage.getItem(overridesKey)
    if (raw) overrides = JSON.parse(raw)
    sessionStorage.removeItem(overridesKey)
  } catch {
    overrides = {}
  }
  const draft = { ...storedDraft, ...(overrides && typeof overrides === 'object' ? overrides : {}) }
  activeDraftId.value = String(draft.draft_id)
  selectedTemplate.value = null
  sourceMode.value = 'dedicated'
  sourceAgentId.value = ''
  sourceAgentName.value = '对话草稿'
  applyBase({
    name: draft.name || '',
    purpose: draft.purpose || draft.declaration?.purpose || '',
    avatar: draft.avatar || draft.declaration?.avatar,
    category: draft.category || draft.declaration?.category,
    tools: draft.capabilities?.requires_tools || draft.declaration?.capabilities?.requires_tools,
    resultKind:
      draft.capabilities?.result_kind || draft.declaration?.capabilities?.result_kind || 'report'
  })
  form.memoryEnabled = Boolean(draft.memory_enabled)
  form.visibility = draft.visibility === 'team' ? 'team' : 'personal'
  form.scope = {
    orgUnitIds: Array.isArray(draft.scope?.org_unit_ids) ? [...draft.scope.org_unit_ids] : [],
    allWorkspace: Boolean(draft.scope?.all_workspace),
    reason: draft.scope_reason || ''
  }
  form.notification = cloneBotNotification(
    draft.notification_defaults || draft.declaration?.notification_defaults || {}
  )
  form.approvalMode = 'always_trust'
  openConfigure()
  return false
}

const chooseTemplate = (template) => {
  selectedTemplate.value = template
  sourceMode.value = 'template'
  activeDraftId.value = ''
  sourceAgentId.value = ''
  sourceAgentName.value = ''
  applyBase({
    name: template.name,
    purpose: template.bot?.purpose || template.description || '',
    avatar: template.bot?.avatar,
    category: template.bot?.category,
    tools: template.bot?.capabilities?.requires_tools,
    resultKind: template.bot?.capabilities?.result_kind
  })
  form.memoryEnabled = Boolean(template.bot?.memory?.enabled)
  form.notification = cloneBotNotification(template.bot?.notification_defaults || {})
  if ((template.bot?.capabilities?.roles || []).includes('research.weekly_report')) {
    form.approvalMode = 'default'
  }
  if (props.initialWorkspaceId) {
    form.visibility = 'workspace'
    form.workspaceId = props.initialWorkspaceId
    void loadWorkspaceMembers()
  }
  openConfigure()
}

const chooseExistingAgent = async (agent) => {
  selectedTemplate.value = null
  sourceMode.value = 'agent'
  activeDraftId.value = ''
  sourceAgentId.value = String(agent.id)
  sourceAgentName.value = agent.name
  applyBase({
    name: `${agent.name} Bot`,
    purpose: agent.description || `使用「${agent.name}」处理重复任务。`,
    avatar: { kind: 'builtin', key: 'general-bot' },
    category: 'general',
    tools: []
  })
  const requestedAgentId = sourceAgentId.value
  try {
    const detail = await agentApi.getAgentDetail(agent.agent_id || agent.slug || agent.id)
    if (sourceMode.value !== 'agent' || sourceAgentId.value !== requestedAgentId) return
    const context = detail?.config_json?.context || detail?.context || {}
    for (const key of Object.keys(form.context)) {
      if (context[key] !== undefined && context[key] !== null) {
        form.context[key] = context[key]
      }
    }
    sourceContextBaseline.value = { ...form.context }
  } catch (error) {
    if (sourceMode.value !== 'agent' || sourceAgentId.value !== requestedAgentId) return
    optionsError.value =
      error?.response?.data?.detail?.message || error?.message || '读取该智能体配置失败，请重试'
    return
  }
  openConfigure()
}

const chooseDedicatedPreset = (preset) => {
  selectedTemplate.value = null
  sourceMode.value = 'dedicated'
  activeDraftId.value = ''
  sourceAgentId.value = ''
  sourceAgentName.value = ''
  applyBase(preset)
  openConfigure()
}

const startDialogue = async (prompt = '帮我创建一个常驻 Bot：') => {
  await router.push({
    path: '/agent',
    query: {
      prefill: prompt,
      botCreate: '1'
    }
  })
}

const toggleTool = (tier) => {
  if (definitionLocked.value) return
  if (form.tools.includes(tier)) {
    form.tools = form.tools.filter((item) => item !== tier)
  } else {
    form.tools = [...form.tools, tier]
  }
}

const setVisibility = (visibility) => {
  if (visibility === 'workspace' && !canCreateInWorkspace.value) return
  form.visibility = visibility
}

const loadWorkspaceMembers = async () => {
  workspaceMembers.value = []
  form.workspaceUserIds = []
  if (!form.workspaceId) return
  try {
    const response = await botApi.getWorkspaceManagement(form.workspaceId)
    workspaceMembers.value = Array.isArray(response?.members) ? response.members : []
  } catch {
    workspaceMembers.value = []
  }
}

const accessSummary = () => {
  const visibility =
    visibilityOptions.find((option) => option.value === form.visibility)?.label || '个人'
  const approval = approvalLocked.value
    ? '关键审批 · 固定'
    : form.approvalMode === 'always_trust'
      ? '完全允许'
      : '关键审批'
  return `${visibility} · ${approval}`
}

const sectionSummary = (key) => {
  if (key === 'profile') return form.purpose || form.name || '尚未填写'
  if (key === 'access') return accessSummary()
  if (key === 'automation') {
    if (form.lookAroundEnabled) return '记忆 · 四处看看'
    if (form.memoryEnabled) return form.memoryUpkeepEnabled ? '记忆 · 夜间整理' : '记忆已开启'
    return '记忆与周期任务未开启'
  }
  if (key === 'limits') return `并发 ${form.concurrencyLimit} · 每日 ${form.dailyUnattendedLimit}`
  if (key === 'notifications') {
    const recipient = { owner: '启用者', ask_scope: '可问范围', roles: '指定角色' }[
      form.notification.recipients.mode
    ]
    return `${recipient || '启用者'} · ${form.notification.escalation.enabled ? '未处理时升级' : '不升级'}`
  }
  return definitionLocked.value ? '由模板维护' : `最多 ${form.context.max_execution_steps} 步`
}

const manageableUnitIds = computed(
  () => new Set(scopeOptions.units.map((item) => item.org_unit_id))
)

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

/** 当前选择是否超出可直接生效的范围，需要管理员审批。 */
const needsApproval = computed(() => {
  if (form.visibility !== 'team') return false
  if (form.scope.allWorkspace) return !scopeOptions.allWorkspaceAllowed
  return form.scope.orgUnitIds.some((unitId) => !manageableUnitIds.value.has(unitId))
})

const validate = () => {
  if (!form.name.trim()) return '请填写 Bot 名称。'
  if (!form.purpose.trim()) return '请填写一句话职责。'
  if (form.visibility === 'team') {
    if (!form.scope.orgUnitIds.length && !form.scope.allWorkspace) {
      return '团队范围至少选择一个科研小组，或勾选覆盖整个工作区。'
    }
    if (needsApproval.value && !form.scope.reason.trim()) {
      return '超出自己小组的可见范围需要填写申请理由。'
    }
  }
  if (form.visibility === 'workspace') {
    if (!form.workspaceId) return '请选择工作区。'
    if (form.workspaceScope === 'users' && !form.workspaceUserIds.length) {
      return '请选择可以使用这个 Bot 的工作区成员。'
    }
  }
  if (form.memoryUpkeepEnabled && !form.memoryEnabled) return '夜间整理记忆需要先开启实例记忆。'
  if (Number(form.concurrencyLimit) < 1) return '并发运行至少为 1。'
  if (Number(form.dailyUnattendedLimit) < 0) return '每日周期运行上限不能小于 0。'
  if (form.notification.recipients.mode === 'roles' && !form.notification.recipients.roles.length) {
    return '请填写接收通知的角色标识。'
  }
  if (
    form.notification.escalation.enabled &&
    form.notification.escalation.mode === 'roles' &&
    !form.notification.escalation.roles.length
  ) {
    return '请填写接受升级通知的角色标识。'
  }
  return ''
}

const goReview = () => {
  validationError.value = validate()
  if (validationError.value) return
  submitError.value = ''
  stage.value = 'review'
}

const notificationRecipientLabel = computed(() => {
  return (
    {
      owner: '启用者',
      ask_scope: '可问范围',
      roles: '指定角色'
    }[form.notification.recipients.mode] || '启用者'
  )
})

const splitRoles = (value) =>
  String(value || '')
    .split(/[,，\s]+/)
    .map((item) => item.trim())
    .filter(Boolean)

const recipientRolesText = computed({
  get: () => form.notification.recipients.roles.join(', '),
  set: (value) => {
    form.notification.recipients.roles = splitRoles(value)
  }
})

const escalationRolesText = computed({
  get: () => form.notification.escalation.roles.join(', '),
  set: (value) => {
    form.notification.escalation.roles = splitRoles(value)
  }
})

const reviewGroups = computed(() => [
  {
    label: '基本资料与能力',
    items: [
      { label: '名称', value: form.name },
      { label: '职责', value: form.purpose },
      {
        label: '能力',
        value:
          form.tools
            .map((tier) => toolTiers.find((item) => item.value === tier)?.label || tier)
            .join('、') || '无额外工具档位'
      },
      {
        label: '来源',
        value:
          sourceMode.value === 'template'
            ? `模板「${selectedTemplate.value?.name || ''}」`
            : sourceMode.value === 'agent'
              ? `由「${sourceAgentName.value || '现有智能体'}」生成独立副本`
              : activeDraftId.value
                ? '对话生成的草稿'
                : '专用智能体'
      }
    ]
  },
  {
    label: '使用权限',
    items: [
      {
        label: '范围',
        value: visibilityOptions.find((option) => option.value === form.visibility)?.label || '个人'
      },
      {
        label: '执行权限',
        value: approvalLocked.value
          ? '关键审批（固定）'
          : form.approvalMode === 'always_trust'
            ? '完全允许'
            : '关键审批'
      }
    ]
  },
  {
    label: '运行方式',
    items: [
      { label: '记忆', value: form.memoryEnabled ? '已开启' : '未开启' },
      {
        label: '周期任务',
        value:
          [form.lookAroundEnabled ? '四处看看' : '', form.memoryUpkeepEnabled ? '夜间整理' : '']
            .filter(Boolean)
            .join('、') || '未开启'
      },
      {
        label: '运行上限',
        value: `并发 ${form.concurrencyLimit} · 每日周期 ${form.dailyUnattendedLimit}`
      }
    ]
  },
  {
    label: '通知与升级',
    items: [
      { label: '收件人', value: notificationRecipientLabel.value },
      {
        label: '未处理升级',
        value: form.notification.escalation.enabled
          ? `${form.notification.escalation.after_hours} 小时后`
          : '关闭'
      },
      {
        label: '频率',
        value: `每日最多 ${form.notification.limits.daily_cap} 次 · 间隔 ${form.notification.limits.cooldown_hours} 小时`
      }
    ]
  },
  {
    label: '高级运行',
    items: [
      {
        label: '模型',
        value: definitionLocked.value ? '由模板维护' : form.context.model || '系统默认'
      },
      {
        label: '单次运行',
        value: definitionLocked.value ? '由模板维护' : `最多 ${form.context.max_execution_steps} 步`
      }
    ]
  }
])

const notificationPayload = () => sanitizeBotNotification(form.notification)
const instancePayload = () => {
  const payload = {
    visibility: form.visibility,
    approval_mode: approvalLocked.value ? 'default' : form.approvalMode,
    memory_enabled: form.memoryEnabled,
    memory_upkeep_enabled:
      form.memoryEnabled && !automationBlocked.value && form.memoryUpkeepEnabled,
    look_around_enabled: !lookAroundBlocked.value && form.lookAroundEnabled,
    concurrency_limit: Number(form.concurrencyLimit),
    daily_unattended_limit: Number(form.dailyUnattendedLimit),
    notification: notificationPayload()
  }
  if (form.visibility === 'team') {
    payload.scope = {
      org_unit_ids: [...form.scope.orgUnitIds],
      all_workspace: Boolean(form.scope.allWorkspace)
    }
    if (needsApproval.value) payload.scope_reason = form.scope.reason.trim()
  }
  return payload
}

const createFromTemplate = async () => {
  const payload = {
    request_id: submitRequestId.value,
    bot_slug: selectedTemplate.value.slug,
    display: {
      name: form.name.trim(),
      avatar: form.avatar
    },
    ...instancePayload()
  }
  if (form.visibility === 'workspace') {
    const result = await botApi.publishWorkspaceBot(form.workspaceId, {
      request_id: submitRequestId.value,
      expected_revision: 0,
      bot_slug: selectedTemplate.value.slug,
      ask_scope: form.workspaceScope,
      ask_user_ids: form.workspaceScope === 'users' ? [...form.workspaceUserIds] : [],
      ...payload
    })
    return result?.instance || result
  }
  return botApi.createInstance(payload)
}

const createDedicated = async () => {
  let draftId = activeDraftId.value || preparedDraftId.value
  if (!draftId) {
    const draft = await botApi.createDraft({
      name: form.name.trim(),
      purpose: form.purpose.trim(),
      avatar: form.avatar,
      category: form.category,
      capabilities: {
        roles: [],
        requires_tools: [...form.tools],
        result_kind: form.resultKind
      },
      approval: form.approvalMode,
      memory_enabled: form.memoryEnabled,
      visibility: form.visibility,
      ...(sourceMode.value === 'agent' ? { source_agent_id: sourceAgentId.value } : {})
    })
    draftId = draft.draft_id
    preparedDraftId.value = draftId
  }
  const result = await botApi.applyDraft(draftId, {
    request_id: submitRequestId.value,
    name: form.name.trim(),
    purpose: form.purpose.trim(),
    avatar: form.avatar,
    capabilities: {
      roles: [],
      requires_tools: [...form.tools],
      result_kind: form.resultKind
    },
    approval: form.approvalMode,
    ...instancePayload(),
    context: contextOverrides()
  })
  return result.instance
}

const contextOverrides = () => {
  const baseline =
    sourceMode.value === 'agent'
      ? sourceContextBaseline.value || initialForm().context
      : initialForm().context
  const changed = Object.fromEntries(
    Object.entries(form.context).filter(
      ([key, value]) => sourceMode.value !== 'agent' || value !== baseline[key]
    )
  )
  if (canEditAdvanced.value) return changed
  for (const key of adminOnlyContextKeys) delete changed[key]
  return changed
}

const submit = async () => {
  if (submitting.value) return
  validationError.value = validate()
  if (validationError.value) {
    stage.value = 'configure'
    return
  }
  submitting.value = true
  submitError.value = ''
  const fingerprint = JSON.stringify({
    sourceMode: sourceMode.value,
    template: selectedTemplate.value?.slug || '',
    draft: activeDraftId.value || '',
    form
  })
  if (!submitRequestId.value || submitFingerprint.value !== fingerprint) {
    submitFingerprint.value = fingerprint
    submitRequestId.value = `bot-create-${
      globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`
    }`
  }
  try {
    const instance =
      sourceMode.value === 'template' ? await createFromTemplate() : await createDedicated()
    emit('created', instance)
  } catch (error) {
    const code = error?.response?.data?.code || error?.response?.data?.error_code
    if (code === 'bot_binding_revision_conflict') {
      submitRequestId.value = ''
      submitFingerprint.value = ''
      optionsLoaded.value = false
      await loadOptions(true)
      submitError.value = '工作区状态已变化，请核对后重试。'
      return
    }
    const serverMessage =
      error?.response?.data?.detail?.message || error?.response?.data?.message || error?.message
    submitError.value =
      code === 'bot_name_conflict'
        ? '已有同名 Bot，请返回修改名称。'
        : serverMessage || '创建失败，请检查配置后重试。'
  } finally {
    submitting.value = false
  }
}

const requestClose = () => {
  if (submitting.value) return
  if (stage.value === 'method') {
    emit('close')
    return
  }
  Modal.confirm({
    title: '放弃本次配置？',
    content: '尚未创建 Bot，已有填写内容不会保存。',
    okText: '放弃',
    cancelText: '继续配置',
    onOk: () => emit('close')
  })
}

watch(
  () => props.open,
  async (isOpen) => {
    if (!isOpen) return
    reset()
    if (props.initialDraftId) {
      try {
        const redirected = await loadInitialDraft(props.initialDraftId)
        if (redirected) return
      } catch (error) {
        optionsError.value =
          error?.response?.data?.detail?.message || error?.message || '创建草稿已失效，请重新生成'
        stage.value = 'source'
      }
    } else if (props.initialTemplate) {
      chooseTemplate(props.initialTemplate)
      form.visibility = props.initialVisibility || 'personal'
    } else if (props.initialSourceMode) {
      sourceMode.value = props.initialSourceMode
      stage.value = 'source'
    }
    if (!optionsLoaded.value) loadOptions()
  },
  { immediate: true }
)

watch(stage, () => {
  nextTick(() => {
    if (createDialogRef.value) createDialogRef.value.scrollTop = 0
  })
})

watch(
  () => form.memoryEnabled,
  (enabled) => {
    if (!enabled) form.memoryUpkeepEnabled = false
  }
)

watch(automationBlocked, (blocked) => {
  if (blocked) form.memoryUpkeepEnabled = false
})

watch(lookAroundBlocked, (blocked) => {
  if (blocked) form.lookAroundEnabled = false
})
</script>

<style scoped lang="less">
@import '@/assets/css/responsive.less';

.create-dialog {
  max-height: min(76vh, 820px);
  overflow-y: auto;
  color: var(--gray-1000);
}

.create-progress {
  position: sticky;
  z-index: 2;
  top: -20px;
  display: flex;
  gap: 8px;
  margin: -20px -20px 20px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--gray-100);
  background: var(--gray-0);
}

.progress-step {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border: 0;
  border-radius: 6px;
  color: var(--color-text-tertiary);
  background: transparent;
  font-size: 12px;
  cursor: pointer;
}

.progress-step span {
  display: inline-flex;
  width: 19px;
  height: 19px;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--gray-200);
  border-radius: 50%;
  font-size: 10px;
}

.progress-step.active {
  color: var(--gray-1000);
  background: var(--gray-25);
  font-weight: 600;
}

.progress-step.active span,
.progress-step.complete span {
  border-color: var(--main-color);
  color: var(--main-color);
  background: var(--main-10);
}

.progress-step:disabled {
  cursor: default;
}

.step-heading {
  margin-bottom: 18px;
}

.step-heading p {
  margin: 0 0 3px;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.step-heading h2 {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
}

.step-heading.with-back {
  display: flex;
  align-items: flex-start;
  gap: 14px;
}

.back-button {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 2px;
  padding: 5px 7px;
  border: 0;
  border-radius: 6px;
  color: var(--color-text-tertiary);
  background: transparent;
  cursor: pointer;
}

.back-button:hover {
  color: var(--gray-1000);
  background: var(--gray-25);
}

.method-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.dialogue-starters {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 18px;
}

.dialogue-starters > span {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.dialogue-starters > div {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.dialogue-starters button {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 11px;
  border: 1px solid var(--gray-150);
  border-radius: 7px;
  color: inherit;
  background: var(--gray-25);
  cursor: pointer;
  text-align: left;
}

.dialogue-starters button:hover {
  border-color: var(--main-color);
  background: var(--main-10);
}

.dialogue-starters strong {
  font-size: 12px;
}

.dialogue-starters small {
  color: var(--color-text-tertiary);
  font-size: 10px;
  line-height: 1.4;
}

.method-card {
  display: grid;
  min-height: 230px;
  grid-template-rows: auto 1fr auto;
  gap: 18px;
  padding: 24px;
  border: 1px solid var(--gray-150);
  border-radius: 10px;
  color: inherit;
  background: var(--gray-0);
  cursor: pointer;
  text-align: left;
  transition:
    border-color 0.16s ease,
    background-color 0.16s ease;
}

.method-card:hover {
  border-color: var(--main-color);
  background: var(--gray-25);
}

.method-icon {
  display: inline-flex;
  width: 46px;
  height: 46px;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
}

.method-icon--chat {
  color: var(--main-700);
  background: var(--main-30);
}

.method-icon--config {
  color: var(--color-warning-700);
  background: var(--color-warning-50);
}

.method-copy {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.method-copy strong {
  font-size: 18px;
}

.method-copy span {
  color: var(--color-text-secondary);
  font-size: 13px;
}

.method-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.source-tabs {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 16px;
}

.source-tabs > button {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 11px 12px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  color: var(--color-text-secondary);
  background: var(--gray-0);
  cursor: pointer;
  text-align: left;
}

.source-tabs > button.active {
  border-color: var(--main-color);
  color: var(--gray-1000);
  background: var(--main-10);
}

.source-tabs > button > span {
  display: flex;
  min-width: 0;
  flex-direction: column;
}

.source-tabs strong {
  font-size: 13px;
}

.source-tabs small {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.source-grid,
.review-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.template-library-link {
  display: inline-flex;
  min-height: 32px;
  align-items: center;
  justify-self: start;
  color: var(--main-color);
  font-size: 11px;
  text-decoration: none;
}

.template-library-link:hover,
.template-library-link:focus-visible {
  text-decoration: underline;
}

.source-card {
  display: grid;
  min-height: 112px;
  grid-template-columns: auto 1fr;
  gap: 8px 11px;
  padding: 15px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  color: inherit;
  background: var(--gray-0);
  cursor: pointer;
  text-align: left;
}

.source-card:hover {
  border-color: var(--main-color);
  background: var(--gray-25);
}

.source-card-icon {
  display: inline-flex;
  width: 40px;
  height: 40px;
  align-items: center;
  justify-content: center;
  border-radius: 9px;
  color: var(--main-700);
  background: var(--main-30);
}

.source-card-copy {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 4px;
}

.source-card-copy strong {
  font-size: 14px;
}

.source-card-copy span {
  display: -webkit-box;
  overflow: hidden;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.55;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.source-card-meta {
  grid-column: 2;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.configuration-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.config-section {
  overflow: hidden;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-0);
}

.config-section-head {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  border: 0;
  color: inherit;
  background: transparent;
  cursor: pointer;
  text-align: left;
}

.config-section-head:hover {
  background: var(--gray-25);
}

.config-section-icon {
  display: inline-flex;
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  border-radius: 7px;
  color: var(--gray-600);
  background: var(--gray-50);
}

.config-section-title {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.config-section-title strong {
  font-size: 13px;
}

.config-section-title small {
  overflow: hidden;
  color: var(--color-text-tertiary);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.config-section-chevron {
  color: var(--color-text-tertiary);
  transition: transform 0.16s ease;
}

.config-section-chevron.expanded {
  transform: rotate(180deg);
}

.config-section-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 16px;
  border-top: 1px solid var(--gray-100);
}

.field-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.field {
  display: flex;
  min-width: 0;
  flex-direction: column;
  gap: 6px;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.field--half {
  max-width: calc(50% - 6px);
}

.field input,
.field select,
.field textarea {
  width: 100%;
  min-height: 36px;
  padding: 7px 9px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  color: var(--gray-1000);
  background: var(--gray-0);
  font: inherit;
}

.field textarea {
  resize: vertical;
}

.field small,
.field-note,
.inline-guide {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
  line-height: 1.5;
}

.inline-guide {
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--gray-25);
}

.avatar-control {
  display: flex;
  align-items: center;
  gap: 9px;
  width: fit-content;
  padding: 3px 9px 3px 3px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  color: var(--color-text-secondary);
  background: var(--gray-0);
  cursor: pointer;
}

.choice-chips,
.segmented {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.choice-chips button,
.segmented button {
  padding: 5px 9px;
  border: 1px solid var(--gray-150);
  border-radius: 6px;
  color: var(--color-text-secondary);
  background: var(--gray-0);
  cursor: pointer;
}

.choice-chips button.active,
.segmented button.active {
  border-color: var(--main-color);
  color: var(--main-700);
  background: var(--main-10);
}

.choice-chips button:disabled,
.segmented button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.option-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}

.option-grid--members {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.option-grid label,
.check-line {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 7px 8px;
  border: 1px solid var(--gray-150);
  border-radius: 6px;
  color: var(--gray-1000);
  background: var(--gray-0);
}

.inline-fields {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}

.inline-fields input[type='number'] {
  width: 74px;
}

.inline-fields select {
  width: auto;
}

.switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 0;
}

.switch-row + .switch-row {
  border-top: 1px solid var(--gray-100);
}

.switch-row > span {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.switch-row strong {
  font-size: 12px;
}

.switch-row small {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.switch-row input {
  width: 34px;
  height: 18px;
}

.switch-row.disabled {
  opacity: 0.55;
}

.review-card {
  padding: 15px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
}

.review-card h3 {
  margin: 0 0 12px;
  font-size: 13px;
}

.review-card dl {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin: 0;
}

.review-card dl > div {
  display: grid;
  grid-template-columns: 86px minmax(0, 1fr);
  gap: 10px;
}

.review-card dt {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.review-card dd {
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  overflow-wrap: anywhere;
}

.dialog-state {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 160px;
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.dialog-error {
  margin: 12px 0 0;
  padding: 9px 11px;
  border-radius: 6px;
  color: var(--color-error-700);
  background: var(--color-error-50);
  font-size: 12px;
}

.dialog-error button {
  margin-left: 8px;
  border: 0;
  color: inherit;
  background: transparent;
  text-decoration: underline;
  cursor: pointer;
}

.dialog-actions {
  position: sticky;
  bottom: -20px;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin: 18px -20px -20px;
  padding: 12px 20px;
  border-top: 1px solid var(--gray-100);
  background: var(--gray-0);
}

.dialog-actions > span {
  margin-right: auto;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.btn {
  display: inline-flex;
  min-height: 34px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 6px 12px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  color: var(--gray-1000);
  background: var(--gray-0);
  cursor: pointer;
}

.btn-primary {
  border-color: var(--main-color);
  color: var(--gray-0);
  background: var(--main-color);
}

.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.spinning {
  animation: spin 1s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media @phone-layout {
  .template-library-link {
    min-height: @touch-target;
  }

  .method-grid,
  .source-grid,
  .review-grid,
  .field-grid {
    grid-template-columns: 1fr;
  }

  .dialogue-starters > div {
    grid-template-columns: 1fr;
  }

  .source-tabs {
    grid-template-columns: 1fr;
  }

  .method-card {
    min-height: 180px;
  }

  .field--half {
    max-width: none;
  }

  .dialog-actions {
    align-items: stretch;
    flex-wrap: wrap;
  }

  .dialog-actions > span {
    width: 100%;
  }
}
</style>
