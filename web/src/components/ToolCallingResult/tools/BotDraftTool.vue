<template>
  <div class="bot-draft-tool">
    <div v-if="parsingError" class="draft-error" role="alert">{{ parsingError }}</div>
    <div v-else-if="!draft" class="draft-loading" role="status">
      <Loader2 :size="14" class="spinning" />
      正在试跑并生成草稿卡…
    </div>
    <div v-else-if="createdInstance" class="draft-created" role="status">
      <CheckCircle2 :size="16" aria-hidden="true" />
      <div class="created-copy">
        <strong>已创建「{{ createdInstance.display?.name || createdInstance.bot_slug }}」</strong>
        <span>实例已启用，可以开始派发事项。</span>
      </div>
      <RouterLink :to="`/bots/${createdInstance.instance_id}`" class="primary-btn">
        进入 Bot 首页
      </RouterLink>
    </div>
    <article v-else class="draft-card">
      <header class="draft-head">
        <BotAvatar :avatar="form.avatar" :name="form.name || 'Bot'" :size="40" />
        <div class="draft-title">
          <span class="eyebrow">常驻 Bot 草稿</span>
          <input
            v-model="form.name"
            type="text"
            maxlength="100"
            aria-label="Bot 名称"
            :disabled="creating"
          />
        </div>
        <span v-if="draft.template_slug" class="chip">来自模板 {{ draft.template_slug }}</span>
      </header>

      <label class="field">
        <span>一句话职责</span>
        <textarea
          v-model="form.purpose"
          rows="2"
          maxlength="200"
          :disabled="creating"
        />
      </label>

      <div class="field">
        <span>头像与能力</span>
        <div class="row">
          <button type="button" class="btn" :disabled="creating" @click="avatarOpen = true">
            换头像
          </button>
          <span class="muted small">
            {{ capabilityText }}
          </span>
        </div>
      </div>

      <div class="field">
        <span>谁能问</span>
        <div class="seg" role="group" aria-label="可见性">
          <button
            type="button"
            :class="{ 'is-on': form.visibility === 'personal' }"
            :aria-pressed="form.visibility === 'personal'"
            :disabled="creating"
            @click="form.visibility = 'personal'"
          >
            个人
          </button>
          <button
            type="button"
            :class="{ 'is-on': form.visibility === 'team' }"
            :aria-pressed="form.visibility === 'team'"
            :disabled="creating"
            @click="form.visibility = 'team'"
          >
            团队
          </button>
        </div>
        <p class="muted small">工作区实例请在 Plane「工作区设置 › Bot」上架。</p>
      </div>

      <div v-if="form.visibility === 'team'" class="field">
        <span>团队成员</span>
        <div v-if="teamOptions.departments.length" class="member-list">
          <label v-for="department in teamOptions.departments" :key="department.id" class="option">
            <input
              v-model="form.team.department_ids"
              type="checkbox"
              :value="department.id"
              :disabled="creating"
            />
            <span>{{ department.name }}</span>
          </label>
        </div>
        <input
          v-if="teamOptions.users.length"
          v-model="memberQuery"
          type="search"
          placeholder="搜索成员"
          :disabled="creating"
          aria-label="搜索团队成员"
        />
        <div v-if="filteredTeamMembers.length" class="member-list">
          <label v-for="member in filteredTeamMembers" :key="member.uid" class="option">
            <input
              v-model="form.team.user_uids"
              type="checkbox"
              :value="member.uid"
              :disabled="creating"
            />
            <span>{{ member.name }}</span>
          </label>
        </div>
        <p v-else-if="!teamOptions.users.length" class="muted small">没有可选成员，可先用个人可见性创建。</p>
        <p v-else class="muted small">没有匹配的成员。</p>
      </div>

      <label class="check-row">
        <input v-model="form.memory_enabled" type="checkbox" :disabled="creating" />
        <span>启用实例记忆</span>
      </label>

      <div class="trial">
        <div class="trial-head">
          <Sparkles :size="14" aria-hidden="true" />
          <strong>试跑结果</strong>
          <span class="chip" :class="draft.trial?.name_conflict ? 'chip--warn' : 'chip--accent'">
            {{ draft.trial?.name_conflict ? '名称冲突' : '可创建' }}
          </span>
        </div>
        <p>{{ draft.trial?.summary || '声明校验通过。' }}</p>
        <ul v-if="draft.trial?.checks?.length">
          <li v-for="check in draft.trial.checks" :key="check">{{ check }}</li>
        </ul>
        <p v-if="draft.notes?.length" class="muted small">{{ draft.notes.join('；') }}</p>
      </div>

      <p v-if="error" class="draft-error" role="alert">{{ error }}</p>
      <footer class="draft-foot">
        <span class="muted small">草稿不落库；点击创建才会真正创建 Bot。</span>
        <button
          type="button"
          class="primary-btn"
          :disabled="creating || !form.name.trim() || !form.purpose.trim()"
          @click="create"
        >
          <Loader2 v-if="creating" :size="14" class="spinning" />
          创建
        </button>
      </footer>
    </article>

    <BotAvatarPicker
      :open="avatarOpen"
      :model-value="form.avatar"
      :name="form.name || 'Bot'"
      @update:model-value="form.avatar = $event"
      @close="avatarOpen = false"
    />
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { CheckCircle2, Loader2, Sparkles } from '@lucide/vue'
import BotAvatar from '@/components/BotAvatar.vue'
import BotAvatarPicker from '@/components/bots/BotAvatarPicker.vue'
import { botApi } from '@/apis/bot_api'

const props = defineProps({
  toolCall: { type: Object, required: true }
})

const draft = ref(null)
const parsingError = ref('')
const createdInstance = ref(null)
const error = ref('')
const creating = ref(false)
const applyRetry = ref(null)
const avatarOpen = ref(false)
const memberQuery = ref('')
const teamOptions = reactive({ departments: [], users: [] })
const form = reactive({
  name: '',
  purpose: '',
  avatar: { kind: 'builtin', key: 'general-bot' },
  visibility: 'personal',
  memory_enabled: false,
  team: { department_ids: [], user_uids: [] }
})

const rawResult = computed(
  () => props.toolCall?.tool_call_result?.content ?? props.toolCall?.result ?? null
)

const capabilityText = computed(() => {
  const capabilities = draft.value?.declaration?.capabilities || draft.value?.capabilities || {}
  const tiers = Array.isArray(capabilities.requires_tools) ? capabilities.requires_tools : []
  const parts = []
  if (tiers.length) parts.push(`档位 ${tiers.join('、')}`)
  if ((draft.value?.declaration?.surfaces || draft.value?.surfaces || []).includes('automation')) {
    parts.push('声明自动化（需平台批准）')
  } else {
    parts.push('仅派发')
  }
  return parts.join(' · ')
})

const filteredTeamMembers = computed(() => {
  const query = memberQuery.value.trim().toLowerCase()
  if (!query) return teamOptions.users
  return teamOptions.users.filter((member) =>
    `${member.name || ''} ${member.uid || ''}`.toLowerCase().includes(query)
  )
})

const parseResult = (raw) => {
  if (raw == null || raw === '') return null
  if (typeof raw === 'object') return raw
  if (typeof raw !== 'string') return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

const applyDraft = (value) => {
  parsingError.value = ''
  applyRetry.value = null
  if (!value) {
    draft.value = null
    return
  }
  if (value.status === 'error') {
    parsingError.value = value.message || value.code || '草稿试跑失败'
    draft.value = null
    return
  }
  const payload = value.draft || value
  if (!payload || typeof payload !== 'object' || !payload.draft_id) {
    parsingError.value = '草稿返回格式不完整'
    draft.value = null
    return
  }
  draft.value = payload
  form.name = payload.name || ''
  form.purpose = payload.purpose || payload.declaration?.purpose || ''
  form.avatar = { ...(payload.avatar || payload.declaration?.avatar || { kind: 'builtin', key: 'general-bot' }) }
  form.visibility = payload.visibility === 'team' ? 'team' : 'personal'
  form.memory_enabled = Boolean(payload.memory_enabled)
  form.team = { department_ids: [], user_uids: [] }
}

watch(
  rawResult,
  (raw) => {
    applyDraft(parseResult(raw))
  },
  { immediate: true }
)

watch(
  () => form.visibility,
  async (visibility) => {
    if (visibility !== 'team' || teamOptions.users.length) return
    try {
      const response = await botApi.listTeamOptions()
      teamOptions.departments = Array.isArray(response?.departments) ? response.departments : []
      teamOptions.users = Array.isArray(response?.users) ? response.users : []
    } catch {
      teamOptions.users = []
      teamOptions.departments = []
    }
  }
)

const create = async () => {
  if (!draft.value || creating.value) return
  if (form.visibility === 'team' && !form.team.user_uids.length && !form.team.department_ids.length) {
    error.value = '团队可见性至少选择一个部门或成员'
    return
  }
  creating.value = true
  error.value = ''
  try {
    const payload = {
      name: form.name.trim(),
      purpose: form.purpose.trim(),
      avatar: { ...form.avatar },
      visibility: form.visibility,
      memory_enabled: form.memory_enabled
    }
    if (form.visibility === 'team') payload.team = { ...form.team }
    const fingerprint = JSON.stringify({
      draft_id: draft.value.draft_id,
      ...payload,
      team: form.visibility === 'team' ? form.team : null
    })
    if (applyRetry.value?.fingerprint !== fingerprint) {
      applyRetry.value = {
        fingerprint,
        requestId:
          globalThis.crypto?.randomUUID?.() || `bot-apply-${Date.now()}-${Math.random().toString(16).slice(2)}`
      }
    }
    const response = await botApi.applyDraft(draft.value.draft_id, {
      ...payload,
      request_id: applyRetry.value.requestId
    })
    createdInstance.value = response?.instance || null
  } catch (failure) {
    const detail = failure?.response?.data?.detail
    error.value =
      detail?.message ||
      failure?.message ||
      (failure?.status === 404 ? '草稿已过期，请让主助手重新生成' : '创建失败，请留在原地重试')
  } finally {
    creating.value = false
  }
}
</script>

<style scoped>
.bot-draft-tool {
  margin: 6px 0;
}

.draft-loading,
.draft-created {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 10px 12px;
  border: 1px solid var(--gray-150);
  border-radius: 10px;
  background: var(--main-30);
  font-size: 12px;
}

.draft-created {
  border-color: var(--main-200);
}

.created-copy {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.created-copy span {
  color: var(--color-text-secondary);
  font-size: 11px;
}

.draft-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-width: 640px;
  padding: 14px;
  border: 1px solid var(--main-200);
  border-radius: 10px;
  background: var(--main-30);
}

.draft-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.draft-title {
  display: flex;
  min-width: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
}

.eyebrow {
  color: var(--color-text-tertiary);
  font-size: 10px;
  font-weight: 500;
}

.draft-title input {
  height: 28px;
  padding: 0 7px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 13px;
  font-weight: 600;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.field > span {
  color: var(--color-text-secondary);
  font-size: 11px;
  font-weight: 500;
}

.field textarea {
  width: 100%;
  padding: 7px 8px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  resize: vertical;
}

.row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.seg {
  display: inline-flex;
  align-self: flex-start;
  padding: 2px;
  border-radius: 8px;
  background: var(--gray-100);
}

.seg button {
  min-width: 56px;
  padding: 4px 9px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--color-text-secondary);
  font-size: 11px;
  cursor: pointer;
}

.seg button.is-on {
  background: var(--gray-0);
  color: var(--color-text);
  font-weight: 600;
}

.member-list {
  display: grid;
  max-height: 120px;
  grid-template-columns: repeat(auto-fill, minmax(110px, 1fr));
  gap: 4px;
  overflow-y: auto;
}

.option,
.check-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.trial {
  padding: 9px 10px;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-0);
  font-size: 11px;
}

.trial-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}

.trial p {
  margin: 0 0 4px;
  color: var(--color-text-secondary);
  line-height: 1.5;
}

.trial ul {
  margin: 0;
  padding-left: 16px;
  color: var(--color-text-secondary);
  line-height: 1.55;
}

.chip {
  padding: 1px 6px;
  border: 1px solid var(--gray-150);
  border-radius: 999px;
  font-size: 9px;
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

.draft-error {
  padding: 7px 9px;
  border-radius: 7px;
  background: var(--color-error-50);
  color: var(--color-error-700);
  font-size: 12px;
}

.draft-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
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
  text-decoration: none;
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

.muted {
  color: var(--color-text-tertiary);
}

.small {
  font-size: 10px;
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
