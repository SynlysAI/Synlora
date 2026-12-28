<template>
  <main class="templates-view">
    <div class="templates-shell">
      <header class="templates-header">
        <div>
          <p class="eyebrow">常驻 Bot</p>
          <h1>模板库</h1>
          <p class="lead">
            Bot 常驻在侧栏，有自己的事项、自动化与记忆。启用是引用，不复制；模板详情不展示提示词。
          </p>
        </div>
        <span class="header-links">
          <RouterLink to="/agent-manage?tab=bots" class="back-link">返回智能体</RouterLink>
          <RouterLink to="/agent" class="back-link">回主对话</RouterLink>
        </span>
      </header>

      <div class="toolbar">
        <label class="search">
          <Search :size="14" aria-hidden="true" />
          <span class="sr-only">搜索模板</span>
          <input v-model="keyword" type="search" placeholder="搜索名称或职责" />
        </label>
        <span class="muted">共 {{ visibleTemplates.length }} 个模板</span>
      </div>

      <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
        {{ notice.text }}
      </p>

      <div v-if="loading" class="state" role="status">
        <Loader2 :size="16" class="spinning" />
        正在读取模板…
      </div>
      <div v-else-if="loadError" class="state state--error" role="alert">
        <span>{{ loadError }}</span>
        <button type="button" @click="load">重试</button>
      </div>
      <div v-else-if="!visibleTemplates.length" class="empty">
        <Search :size="24" aria-hidden="true" />
        <h2>{{ keyword ? '没有匹配的模板' : '暂无可用模板' }}</h2>
        <p>可以回主对话一句话创建一个自建 Bot。</p>
      </div>
      <div v-else class="grid">
        <article v-for="template in visibleTemplates" :key="template.slug" class="card">
          <div class="card-head">
            <BotAvatar :avatar="template.bot?.avatar" :name="template.name" :size="40" />
            <div class="card-title-wrap">
              <div class="card-title-row">
                <h2>{{ template.name }}</h2>
                <span v-if="botPurposePending({ bot: template.bot })" class="pending-chip"
                  >职责待补充</span
                >
              </div>
              <p>{{ template.description || template.bot?.purpose }}</p>
            </div>
          </div>
          <p class="capability">{{ capabilityLine(template) }}</p>
          <div class="chips">
            <span class="chip">{{ originLabel(template) }}</span>
            <span v-if="botTemplateVersion(template)" class="chip">
              v{{ botTemplateVersion(template) }}
            </span>
            <span class="chip" :class="`chip--${automationTone(template)}`">
              {{ automationLabel(template) }}
            </span>
            <span v-if="installedLabel(template)" class="chip chip--accent">
              {{ installedLabel(template) }}
            </span>
          </div>
          <div class="card-foot">
            <button type="button" class="btn btn-ghost" @click="detailTemplate = template">
              详情
            </button>
            <span class="spacer"></span>
            <RouterLink
              v-if="personalInstance(template)"
              :to="`/bots/${personalInstance(template).instance_id}`"
              class="btn"
            >
              查看实例
            </RouterLink>
            <button
              v-else
              type="button"
              class="btn btn-primary"
              @click="openEnable(template, 'personal')"
            >
              启用
            </button>
          </div>
        </article>
      </div>

      <section v-if="archivedInstances.length" class="archived-section" aria-label="已移除的 Bot">
        <button
          type="button"
          class="archived-toggle"
          :aria-expanded="showArchived"
          @click="showArchived = !showArchived"
        >
          <span>已移除的 Bot（{{ archivedInstances.length }}）</span>
          <span>{{ showArchived ? '收起' : '查看' }}</span>
        </button>
        <ul v-if="showArchived" class="archived-list">
          <li v-for="instance in archivedInstances" :key="instance.instance_id">
            <BotAvatar
              :avatar="instance.display?.avatar"
              :name="instanceName(instance)"
              :size="28"
            />
            <span class="archived-copy">
              <strong>{{ instanceName(instance) }}</strong>
              <small>
                {{ visibilityOf(instance) }} · 移除于
                {{ formatBotTimestamp(instance.archived_at) || '较早时间' }}
              </small>
            </span>
            <RouterLink :to="`/bots/${instance.instance_id}/settings/lifecycle`" class="btn">
              查看
            </RouterLink>
            <button
              type="button"
              class="btn btn-primary"
              :disabled="reactivatingId === instance.instance_id"
              @click="reactivateArchived(instance)"
            >
              重新启用
            </button>
          </li>
        </ul>
      </section>
    </div>

    <a-drawer
      v-if="detailTemplate"
      :open="true"
      title="模板详情"
      placement="right"
      :width="420"
      @close="detailTemplate = null"
    >
      <div class="drawer-head">
        <BotAvatar :avatar="detailTemplate.bot?.avatar" :name="detailTemplate.name" :size="56" />
        <div class="card-title-wrap">
          <div class="card-title-row">
            <h2>{{ detailTemplate.name }}</h2>
            <span v-if="botPurposePending({ bot: detailTemplate.bot })" class="pending-chip">
              职责待补充
            </span>
          </div>
          <p class="muted">
            {{ originLabel(detailTemplate) }}
            <template v-if="botTemplateVersion(detailTemplate)">
              · v{{ botTemplateVersion(detailTemplate) }}
            </template>
          </p>
        </div>
      </div>
      <section>
        <h3>职责</h3>
        <p>{{ detailTemplate.description || botPurpose({ bot: detailTemplate.bot }) }}</p>
        <p v-if="botPurposePending({ bot: detailTemplate.bot })" class="pending-note">
          当前职责由名称回填，启用后可由启用者补充。
        </p>
      </section>
      <section>
        <h3>能力</h3>
        <dl class="kv">
          <dt>工具档位</dt>
          <dd>{{ toolTiers(detailTemplate).join('、') || '无' }}</dd>
          <dt>能力摘要</dt>
          <dd>{{ capabilityLine(detailTemplate) }}</dd>
          <dt>默认自动化</dt>
          <dd>{{ automationLabel(detailTemplate) }}</dd>
          <dt>可以这样交给它</dt>
          <dd>
            <template v-if="templateHints(detailTemplate).length">
              <span v-for="hint in templateHints(detailTemplate)" :key="hint" class="hint-row">
                {{ hint }}
              </span>
            </template>
            <template v-else>交给它一件具体的事</template>
          </dd>
        </dl>
      </section>
      <section>
        <h3>模板规则</h3>
        <dl class="kv">
          <template v-for="item in botTemplatePolicy(detailTemplate)" :key="item.label">
            <dt>{{ item.label }}</dt>
            <dd>{{ item.value }}</dd>
          </template>
        </dl>
      </section>
      <p class="drawer-note">
        <Lock :size="13" aria-hidden="true" />
        详情不展示提示词与工具参数全文。
      </p>
      <div class="drawer-foot">
        <RouterLink
          v-if="personalInstance(detailTemplate)"
          :to="`/bots/${personalInstance(detailTemplate).instance_id}`"
          class="btn"
        >
          查看个人实例
        </RouterLink>
        <button
          v-else
          type="button"
          class="btn btn-primary"
          @click="openEnable(detailTemplate, 'personal')"
        >
          个人启用
        </button>
        <RouterLink
          v-if="teamInstance(detailTemplate)"
          :to="`/bots/${teamInstance(detailTemplate).instance_id}`"
          class="btn"
        >
          查看团队实例
        </RouterLink>
        <button v-else type="button" class="btn" @click="openEnable(detailTemplate, 'team')">
          团队启用
        </button>
      </div>
    </a-drawer>

    <a-modal
      v-if="enableState"
      :open="true"
      :title="
        enableState.visibility === 'workspace'
          ? `上架「${enableState.template.name}」到工作区`
          : enableState.visibility === 'team'
            ? `启用「${enableState.template.name}」作为团队实例`
            : `启用「${enableState.template.name}」作为个人实例`
      "
      :footer="null"
      :width="560"
      @cancel="closeEnable"
    >
      <div class="enable-body">
        <div class="field">
          <span class="field-label">谁能问</span>
          <div class="seg" role="group" aria-label="可见性">
            <button
              type="button"
              :class="{ 'is-on': enableState.visibility === 'personal' }"
              :aria-pressed="enableState.visibility === 'personal'"
              @click="enableState.visibility = 'personal'"
            >
              个人
            </button>
            <button
              type="button"
              :class="{ 'is-on': enableState.visibility === 'team' }"
              :aria-pressed="enableState.visibility === 'team'"
              @click="enableState.visibility = 'team'"
            >
              团队
            </button>
            <button
              type="button"
              :class="{ 'is-on': enableState.visibility === 'workspace' }"
              :aria-pressed="enableState.visibility === 'workspace'"
              :disabled="
                workspaceOptionsLoading ||
                !workspaceOptionsChecked ||
                (!manageableWorkspaces.length && !workspaceOptionsError)
              "
              @click="selectEnableVisibility('workspace')"
            >
              工作区
            </button>
          </div>
          <p class="muted small">
            上架到工作区会创建独立实例，不改写个人或团队实例；只有实时工作区管理员可以操作。
          </p>
          <p v-if="planeAccountLinked" class="muted small">
            个人/团队实例会接入你已绑定的 Plane 工作区，并出现在 Plane 助手里。
          </p>
          <p
            v-if="
              workspaceOptionsChecked &&
              !workspaceOptionsLoading &&
              !workspaceOptionsError &&
              !manageableWorkspaces.length
            "
            class="muted small"
          >
            当前账号没有可管理的 Plane 工作区；需要先成为工作区管理员并完成账号关联。
          </p>
          <p class="muted small">{{ enableBoundary }}</p>
        </div>

        <template v-if="enableState.visibility === 'workspace'">
          <p v-if="workspaceOptionsLoading" class="muted small" role="status">
            正在读取可管理的工作区…
          </p>
          <p v-else-if="workspaceOptionsError" class="notice notice--error" role="alert">
            {{ workspaceOptionsError }}
            <button type="button" class="text-btn" @click="loadWorkspaceOptions(true)">重试</button>
          </p>
          <p v-else-if="!manageableWorkspaces.length" class="notice notice--warning" role="status">
            当前账号没有可管理的 Plane 工作区；需要先成为工作区管理员并完成账号关联。
          </p>
          <template v-else>
            <div class="field">
              <span class="field-label">工作区</span>
              <select
                v-model="enableState.workspaceId"
                class="select"
                @change="loadWorkspaceMembers"
              >
                <option
                  v-for="workspace in manageableWorkspaces"
                  :key="workspace.workspace_id"
                  :value="workspace.workspace_id"
                >
                  {{ workspace.workspace_name || workspace.workspace_slug }}
                </option>
              </select>
            </div>
            <div class="field">
              <span class="field-label">谁能问</span>
              <div class="seg" role="group" aria-label="工作区提问范围">
                <button
                  type="button"
                  :class="{ 'is-on': enableState.workspaceScope === 'members' }"
                  :aria-pressed="enableState.workspaceScope === 'members'"
                  @click="enableState.workspaceScope = 'members'"
                >
                  全部可提问成员
                </button>
                <button
                  type="button"
                  :class="{ 'is-on': enableState.workspaceScope === 'users' }"
                  :aria-pressed="enableState.workspaceScope === 'users'"
                  @click="enableState.workspaceScope = 'users'"
                >
                  指定成员
                </button>
              </div>
            </div>
            <template v-if="enableState.workspaceScope === 'users'">
              <p v-if="enableState.workspaceLoading" class="muted small" role="status">
                正在读取工作区成员…
              </p>
              <p v-else-if="enableState.workspaceError" class="notice notice--error" role="alert">
                {{ enableState.workspaceError }}
                <button type="button" class="text-btn" @click="loadWorkspaceMembers">重试</button>
              </p>
              <template v-else>
                <input v-model="enableState.memberQuery" type="search" placeholder="搜索成员" />
                <div class="option-grid option-grid--members workspace-members">
                  <label v-for="member in filteredMembers" :key="member.id" class="option">
                    <input
                      v-model="enableState.workspaceUserIds"
                      type="checkbox"
                      :value="member.id"
                    />
                    <span>{{ member.display_name || member.email || member.username }}</span>
                  </label>
                </div>
                <p v-if="!filteredMembers.length" class="muted small">没有匹配的有效成员。</p>
              </template>
            </template>
          </template>
        </template>

        <template v-if="enableState.visibility === 'team'">
          <p v-if="teamOptionsLoading" class="muted small" role="status">正在加载团队候选项…</p>
          <p v-else-if="teamOptionsError" class="notice notice--error" role="alert">
            {{ teamOptionsError }}
            <button type="button" class="text-btn" @click="loadTeamOptions(true)">重试</button>
          </p>
          <div class="field">
            <span class="field-label">部门</span>
            <div class="option-grid">
              <label
                v-for="department in teamOptions.departments"
                :key="department.id"
                class="option"
              >
                <input v-model="enableState.departmentIds" type="checkbox" :value="department.id" />
                <span>{{ department.name }}</span>
              </label>
            </div>
          </div>
          <div class="field">
            <span class="field-label">成员</span>
            <input v-model="enableState.memberQuery" type="search" placeholder="搜索成员" />
            <div class="option-grid option-grid--members">
              <label v-for="member in filteredMembers" :key="member.uid" class="option">
                <input v-model="enableState.userUids" type="checkbox" :value="member.uid" />
                <span>{{ member.name }}</span>
              </label>
            </div>
            <p v-if="!filteredMembers.length" class="muted small">没有匹配的成员。</p>
          </div>
        </template>

        <label class="check-row">
          <input v-model="enableState.memoryEnabled" type="checkbox" />
          <span>启用实例记忆</span>
        </label>

        <p v-if="enableState.error" class="notice notice--error" role="alert">
          {{ enableState.error }}
        </p>
        <div class="modal-foot">
          <button type="button" class="btn btn-ghost" @click="closeEnable">取消</button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="enableState.saving || !enableStateValid"
            @click="confirmEnable"
          >
            <Loader2 v-if="enableState.saving" :size="14" class="spinning" />
            {{ enableState.visibility === 'workspace' ? '确认上架' : '确认启用' }}
          </button>
        </div>
      </div>
    </a-modal>
  </main>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { Loader2, Lock, Search } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import { botApi } from '@/apis/bot_api'
import { useBotsStore } from '@/stores/bots'
import {
  formatBotTimestamp,
  botPurpose,
  botPurposePending,
  botTemplatePolicy,
  botTemplateVersion
} from '@/utils/botPresentation'

const router = useRouter()
const botsStore = useBotsStore()
const planeAccountLinked = computed(() => botsStore.planeAccountLinked)

const templates = ref([])
const archivedInstances = ref([])
const showArchived = ref(false)
const reactivatingId = ref('')
const loading = ref(false)
const loadError = ref('')
const keyword = ref('')
const notice = ref(null)
const detailTemplate = ref(null)
const enableState = ref(null)
const teamOptions = reactive({ departments: [], users: [] })
const teamOptionsLoading = ref(false)
const teamOptionsError = ref('')
const manageableWorkspaces = ref([])
const workspaceOptionsLoading = ref(false)
const workspaceOptionsChecked = ref(false)
const workspaceOptionsError = ref('')
const workspaceMembers = ref([])

const filteredTemplates = computed(() => {
  const needle = keyword.value.trim().toLowerCase()
  if (!needle) return templates.value
  return templates.value.filter((template) =>
    `${template.name} ${template.description || ''} ${template.bot?.purpose || ''}`
      .toLowerCase()
      .includes(needle)
  )
})

const visibleTemplates = computed(() =>
  filteredTemplates.value.filter((template) => {
    if (template.origin !== 'custom' || !botsStore.hasLoaded) return true
    const archived = archivedInstances.value.some((instance) => instance.bot_slug === template.slug)
    return !archived || instancesFor(template).length > 0
  })
)

const filteredMembers = computed(() => {
  const needle = String(enableState.value?.memberQuery || '')
    .trim()
    .toLowerCase()
  const members =
    enableState.value?.visibility === 'workspace' ? workspaceMembers.value : teamOptions.users
  if (!needle) return members
  return members.filter((member) =>
    `${member.name || ''} ${member.display_name || ''} ${member.email || ''} ${member.uid || ''}`
      .toLowerCase()
      .includes(needle)
  )
})

const enableStateValid = computed(() => {
  if (!enableState.value) return false
  if (enableState.value.visibility === 'workspace') {
    if (!enableState.value.workspaceId) return false
    if (enableState.value.workspaceScope === 'users')
      return enableState.value.workspaceUserIds.length > 0
    return true
  }
  if (enableState.value.visibility !== 'team') return true
  return enableState.value.departmentIds.length > 0 || enableState.value.userUids.length > 0
})

const enableBoundary = computed(() => {
  const template = enableState.value?.template
  if (!template) return ''
  const automation = botTemplatePolicy(template).find((item) => item.label === '无人值守')?.value
  return `启用只创建实例，不会自动运行。${automation || ''}。`
})

const originLabel = (template) => (template.origin === 'preset' ? '官方模板' : '自建模板')
const instanceName = (instance) => instance.display?.name || instance.bot_slug || 'Bot'
const visibilityOf = (instance) => {
  if (instance.visibility === 'workspace') return '工作区'
  if (instance.visibility === 'team') return '团队'
  return '个人'
}

const toolTiers = (template) =>
  Array.isArray(template.bot?.capabilities?.requires_tools)
    ? template.bot.capabilities.requires_tools
    : []

const capabilityLine = (template) => {
  const summary = template.capability_summary || {}
  const parts = []
  const tools = Array.isArray(summary.tools) ? summary.tools.length : 0
  const skills = Array.isArray(summary.skills) ? summary.skills.length : 0
  const subagents = Array.isArray(summary.subagents) ? summary.subagents.length : 0
  if (summary.readonly) parts.push('只读')
  if (tools) parts.push(`工具 ${tools}`)
  if (skills) parts.push(`技能 ${skills}`)
  if (subagents) parts.push(`子任务 ${subagents}`)
  if (summary.knowledges) parts.push(`知识库 ${summary.knowledges}`)
  const tiers = toolTiers(template)
  if (tiers.length) parts.push(`档位 ${tiers.join('、')}`)
  return parts.join(' · ') || '零内置能力'
}

const automationTone = (template) => {
  if (template.automation_state === 'approved') return 'accent'
  if (template.automation_state === 'pending_approval' || template.automation_state === 'blocked') {
    return 'warn'
  }
  return 'neutral'
}

const automationLabel = (template) => {
  if (template.automation_state === 'approved') return '可自动化'
  if (template.automation_state === 'pending_approval') return '自动化未批准'
  if (template.automation_state === 'blocked') return '自动化不可用'
  return '仅派发'
}

const templateHints = (template) => {
  const hints = Array.isArray(template.bot?.entry_hints) ? template.bot.entry_hints : []
  return hints
    .map((hint) => (typeof hint?.label === 'string' ? hint.label.trim() : ''))
    .filter(Boolean)
    .slice(0, 2)
}

const instancesFor = (template) =>
  botsStore.instances.filter((instance) => instance.bot_slug === template.slug)

const personalInstance = (template) =>
  instancesFor(template).find(
    (instance) => instance.visibility === 'personal' && instance.can_manage
  )

const teamInstance = (template) =>
  instancesFor(template).find((instance) => instance.visibility === 'team' && instance.can_manage)

const installedLabel = (template) => {
  const instances = instancesFor(template)
  if (!instances.length) return ''
  const layers = [...new Set(instances.map((instance) => instance.visibility))]
  const label = layers
    .map((layer) => ({ personal: '个人', team: '团队', workspace: '工作区' })[layer] || layer)
    .join('、')
  return `已启用 · ${label}`
}

const load = async () => {
  loading.value = true
  loadError.value = ''
  try {
    const templateResponse = await botApi.listTemplates()
    templates.value = Array.isArray(templateResponse?.templates) ? templateResponse.templates : []
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    const archivedResponse = await botApi
      .listInstances({ archived: 'only' })
      .catch(() => ({ instances: [] }))
    archivedInstances.value = Array.isArray(archivedResponse?.instances)
      ? archivedResponse.instances
      : []
  } catch (error) {
    loadError.value = error?.response?.data?.detail?.message || error?.message || '模板加载失败'
  } finally {
    loading.value = false
  }
}

const reactivateArchived = async (instance) => {
  if (reactivatingId.value) return
  reactivatingId.value = instance.instance_id
  notice.value = null
  try {
    const restored = await botApi.reactivateInstance(instance.instance_id, instance.revision)
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    archivedInstances.value = archivedInstances.value.filter(
      (entry) => entry.instance_id !== instance.instance_id
    )
    notice.value = { kind: 'success', text: '已恢复原实例，历史与记忆继续保留。' }
    if (restored?.instance_id) await router.push(`/bots/${restored.instance_id}`)
  } catch (error) {
    notice.value = {
      kind: 'error',
      text:
        error?.response?.data?.detail?.message ||
        error?.message ||
        '重新启用失败，请先在 Plane 完成账号关联后重试'
    }
  } finally {
    reactivatingId.value = ''
  }
}

const loadTeamOptions = async (force = false) => {
  if (!force && (teamOptions.users.length || teamOptions.departments.length)) return
  teamOptionsLoading.value = true
  teamOptionsError.value = ''
  try {
    const response = await botApi.listTeamOptions()
    teamOptions.departments = Array.isArray(response?.departments) ? response.departments : []
    teamOptions.users = Array.isArray(response?.users) ? response.users : []
  } catch (error) {
    teamOptions.departments = []
    teamOptions.users = []
    teamOptionsError.value =
      error?.response?.data?.detail?.message || error?.message || '团队候选项加载失败'
  } finally {
    teamOptionsLoading.value = false
  }
}

const selectDefaultWorkspace = () => {
  const state = enableState.value
  if (
    !state ||
    state.visibility !== 'workspace' ||
    state.workspaceId ||
    !manageableWorkspaces.value.length
  )
    return false
  state.workspaceId = manageableWorkspaces.value[0].workspace_id
  return true
}

const loadWorkspaceOptions = async (force = false) => {
  if (!force && workspaceOptionsChecked.value) return selectDefaultWorkspace()
  workspaceOptionsLoading.value = true
  workspaceOptionsError.value = ''
  try {
    const response = await botApi.listManageableWorkspaces()
    manageableWorkspaces.value = Array.isArray(response?.workspaces) ? response.workspaces : []
    return selectDefaultWorkspace()
  } catch (error) {
    manageableWorkspaces.value = []
    workspaceOptionsError.value =
      error?.response?.data?.detail?.message ||
      error?.response?.data?.message ||
      error?.message ||
      '可管理工作区加载失败'
    return false
  } finally {
    workspaceOptionsLoading.value = false
    workspaceOptionsChecked.value = true
  }
}

const loadWorkspaceMembers = async () => {
  const state = enableState.value
  if (!state?.workspaceId) {
    workspaceMembers.value = []
    return
  }
  state.workspaceLoading = true
  state.workspaceError = ''
  try {
    const view = await botApi.getWorkspaceManagement(state.workspaceId)
    workspaceMembers.value = Array.isArray(view?.members) ? view.members : []
  } catch (error) {
    workspaceMembers.value = []
    state.workspaceError =
      error?.response?.data?.detail?.message ||
      error?.response?.data?.message ||
      error?.message ||
      '工作区成员加载失败'
  } finally {
    state.workspaceLoading = false
  }
}

const selectEnableVisibility = (visibility) => {
  if (!enableState.value) return
  enableState.value.visibility = visibility
}

const openEnable = async (template, visibility) => {
  detailTemplate.value = null
  notice.value = null
  enableState.value = {
    template,
    visibility,
    departmentIds: [],
    userUids: [],
    memberQuery: '',
    memoryEnabled: Boolean(template.bot?.memory?.enabled),
    workspaceId: '',
    workspaceScope: 'members',
    workspaceUserIds: [],
    workspaceLoading: false,
    workspaceError: '',
    requestId: '',
    saving: false,
    error: ''
  }
  if (visibility === 'team') await loadTeamOptions()
  if (visibility === 'workspace') {
    await loadWorkspaceOptions()
    if (enableState.value?.workspaceId) await loadWorkspaceMembers()
  }
}

const closeEnable = () => {
  enableState.value = null
}

const confirmEnable = async () => {
  const state = enableState.value
  if (!state || state.saving || !enableStateValid.value) return
  state.saving = true
  state.error = ''
  try {
    let instance
    if (state.visibility === 'workspace') {
      if (!state.requestId) {
        state.requestId = `bot-publish-${globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`}`
      }
      const result = await botApi.publishWorkspaceBot(state.workspaceId, {
        request_id: state.requestId,
        expected_revision: 0,
        bot_slug: state.template.slug,
        ask_scope: state.workspaceScope,
        ask_user_ids: state.workspaceScope === 'users' ? [...state.workspaceUserIds] : [],
        memory_enabled: state.memoryEnabled
      })
      instance = result?.instance
    } else {
      const payload = {
        bot_slug: state.template.slug,
        visibility: state.visibility,
        memory_enabled: state.memoryEnabled
      }
      if (state.visibility === 'team') {
        payload.team = {
          department_ids: state.departmentIds,
          user_uids: state.userUids
        }
      }
      instance = await botApi.createInstance(payload)
    }
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    enableState.value = null
    if (instance?.instance_id) {
      const suffix = state.visibility === 'workspace' ? '/settings/workspace?manage=1' : ''
      await router.push(`/bots/${instance.instance_id}${suffix}`)
    }
  } catch (error) {
    const code = error?.response?.data?.code || error?.response?.data?.error_code || ''
    if (code === 'bot_binding_revision_conflict') {
      state.requestId = ''
      state.error = '内容已变化，请核对工作区状态后重新确认。'
      await loadWorkspaceOptions(true)
      if (state.workspaceId) await loadWorkspaceMembers()
    } else {
      state.error =
        error?.response?.data?.detail?.message || error?.message || '启用失败，请稍后重试'
    }
  } finally {
    state.saving = false
  }
}

onMounted(() => {
  void load()
  void loadWorkspaceOptions()
})

watch(
  () => enableState.value?.visibility,
  (visibility) => {
    if (visibility === 'team') void loadTeamOptions()
    if (visibility === 'workspace') {
      void loadWorkspaceOptions().then((selected) => {
        if (
          selected &&
          enableState.value?.workspaceId &&
          !workspaceMembers.value.length &&
          !enableState.value.workspaceLoading
        ) {
          void loadWorkspaceMembers()
        }
      })
    }
  }
)
</script>

<style scoped>
.templates-view {
  min-height: 100%;
  background: var(--gray-0);
  color: var(--color-text);
}

.templates-shell {
  display: flex;
  max-width: 1080px;
  flex-direction: column;
  gap: 16px;
  margin: 0 auto;
  padding: 28px 24px 48px;
}

.templates-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.eyebrow {
  margin: 0 0 4px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  font-weight: 500;
}

h1 {
  margin: 0;
  font-family: var(--font-editorial);
  font-size: 26px;
  font-weight: 500;
  letter-spacing: -0.015em;
  line-height: 1.35;
}

.lead {
  max-width: 640px;
  margin: 8px 0 0;
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.6;
}

.back-link {
  flex: 0 0 auto;
  color: var(--main-color);
  font-size: 12px;
  text-decoration: none;
}

.header-links {
  display: flex;
  flex: 0 0 auto;
  gap: 12px;
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.search {
  display: flex;
  width: min(360px, 100%);
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  border: 1px solid var(--gray-200);
  border-radius: 8px;
  background: var(--gray-0);
  color: var(--color-text-tertiary);
}

.search input {
  width: 100%;
  height: 34px;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--color-text);
  font-size: 12px;
}

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 11px;
}

.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 12px;
}

.archived-section {
  margin-top: 8px;
  border-top: 1px solid var(--gray-150);
}

.archived-toggle {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  padding: 14px 0 8px;
  border: 0;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 12px;
  cursor: pointer;
}

.archived-toggle:hover {
  color: var(--color-text);
}

.archived-list {
  display: flex;
  flex-direction: column;
  margin: 0;
  padding: 0;
  list-style: none;
}

.archived-list li {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  border-bottom: 1px solid var(--gray-150);
}

.archived-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.archived-copy strong {
  overflow: hidden;
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.archived-copy small {
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--gray-150);
  border-radius: 12px;
  background: var(--gray-0);
}

.card-head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.card-title-wrap {
  min-width: 0;
  flex: 1;
}

.card-title-wrap h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.card-title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.pending-chip {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 10px;
  line-height: 17px;
  white-space: nowrap;
}

.drawer .pending-note {
  margin: 5px 0 0;
  color: var(--color-warning-700);
  font-size: 11px;
}

.hint-row {
  display: block;
  margin-bottom: 4px;
  padding: 4px 7px;
  border-radius: 6px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.45;
}

.card-title-wrap p {
  display: -webkit-box;
  overflow: hidden;
  margin: 4px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.5;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
}

.capability {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  padding: 2px 7px;
  border: 1px solid var(--gray-150);
  border-radius: 999px;
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 18px;
}

.chip--accent {
  border-color: var(--main-200);
  background: var(--main-30);
  color: var(--main-700);
}

.chip--warn {
  border-color: var(--color-warning-100);
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.card-foot,
.drawer-foot,
.modal-foot {
  display: flex;
  align-items: center;
  gap: 8px;
}

.spacer {
  flex: 1;
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 32px;
  padding: 0 12px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  text-decoration: none;
  cursor: pointer;
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.btn-primary {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn-ghost {
  border-color: transparent;
  background: transparent;
  color: var(--color-text-secondary);
}

.btn-ghost:hover {
  background: var(--gray-100);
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
  color: var(--color-text);
}

.state,
.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 48px 16px;
  color: var(--color-text-secondary);
  font-size: 13px;
  text-align: center;
}

.state {
  flex-direction: row;
  justify-content: center;
}

.state--error {
  color: var(--color-error-700);
}

.state button {
  border: 0;
  background: transparent;
  color: var(--main-color);
  cursor: pointer;
}

.empty h2 {
  margin: 0;
  font-size: 15px;
}

.empty p {
  margin: 0;
  font-size: 12px;
}

.notice {
  margin: 0;
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--gray-50);
  font-size: 12px;
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.drawer {
  position: fixed;
  top: 0;
  right: 0;
  z-index: 50;
  display: flex;
  width: min(420px, 100vw);
  height: 100%;
  flex-direction: column;
  gap: 16px;
  padding: 20px;
  overflow-y: auto;
  border-left: 1px solid var(--gray-150);
  background: var(--gray-0);
}

.drawer-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.drawer-head .card-title-wrap h2 {
  font-family: var(--font-editorial);
  font-size: 21px;
  font-weight: 500;
  line-height: 1.35;
}

.drawer h3 {
  margin: 0 0 6px;
  font-size: 12px;
  font-weight: 600;
}

.drawer p {
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.kv {
  display: grid;
  grid-template-columns: 92px 1fr;
  gap: 6px 10px;
  margin: 0;
  font-size: 12px;
}

.kv dt {
  color: var(--color-text-tertiary);
}

.kv dd {
  margin: 0;
  color: var(--color-text);
  word-break: break-word;
}

.drawer-note {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--gray-50);
}

.drawer-foot {
  margin-top: auto;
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
  width: min(520px, 100%);
  max-height: 90vh;
  flex-direction: column;
  gap: 14px;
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

.modal-head h2 {
  margin: 0;
  font-size: 16px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  color: var(--color-text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.field input[type='search'] {
  height: 32px;
  padding: 0 9px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  font-size: 12px;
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

.option-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(140px, 1fr));
  gap: 6px;
}

.option-grid--members {
  max-height: 160px;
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
  padding: 6px 8px;
  border: 1px solid var(--gray-150);
  border-radius: 7px;
}

.check-row {
  padding: 6px 0;
}

.modal-foot {
  justify-content: flex-end;
  margin-top: 4px;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.spinning {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 640px) {
  .templates-shell {
    padding: 20px 14px 36px;
  }

  .templates-header {
    flex-direction: column;
  }

  .toolbar {
    align-items: flex-start;
    flex-direction: column;
  }

  .archived-list li {
    flex-wrap: wrap;
  }

  .archived-copy {
    flex-basis: calc(100% - 40px);
  }
}
</style>
