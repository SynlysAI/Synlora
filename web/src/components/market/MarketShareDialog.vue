<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Loader2 } from '@lucide/vue'

import { marketApi } from '@/apis/market_api'
import ShareConfigForm from '@/components/ShareConfigForm.vue'
import { useUserStore } from '@/stores/user'

const props = defineProps({
  open: { type: Boolean, default: false },
  presetSource: { type: String, default: '' },
  presetType: { type: String, default: '' }
})

const emit = defineEmits(['update:open', 'published'])
const userStore = useUserStore()

const loading = ref(false)
const publishing = ref(false)
const loadError = ref('')
const submitError = ref('')
const sources = ref([])
const currentListing = ref(null)
const shareConfigFormRef = ref(null)

const form = reactive({
  source_slug: '',
  asset_type: 'agent',
  title: '',
  description: '',
  example_prompt: '',
  share_config: {
    version: 2,
    read_scope: {
      access_level: 'user',
      department_ids: [],
      user_uids: [userStore.uid || '']
    },
    manage_scope: null
  }
})

const activeSource = computed(
  () => sources.value.find((item) => item.slug === form.source_slug) || null
)
const assetTypes = computed(() => activeSource.value?.asset_types || [])
const requestedType = computed(() => {
  const value = String(props.presetType || '')
  return ['agent', 'bot'].includes(value) ? value : ''
})
const allowedAccessLevels = computed(() => {
  if (userStore.isAdmin) return ['global', 'department', 'user']
  if (userStore.departmentId) return ['department', 'user']
  return ['user']
})
const audienceLabel = computed(() => {
  const level = form.share_config.read_scope?.access_level
  if (level === 'global') return '当前工作区全部用户'
  if (level === 'department') return '所选部门的成员'
  return '所选成员'
})
const typeLabel = computed(() => (form.asset_type === 'bot' ? '常驻 Bot' : '智能体'))
const canSubmit = computed(
  () =>
    Boolean(form.source_slug && form.title.trim() && form.description.trim()) &&
    !loadError.value &&
    !publishing.value &&
    !loading.value
)

const cloneScope = (scope) => ({
  access_level: scope?.access_level || 'user',
  department_ids: Array.isArray(scope?.department_ids) ? [...scope.department_ids] : [],
  user_uids: Array.isArray(scope?.user_uids) ? [...scope.user_uids] : []
})

const defaultShareConfig = () => ({
  version: 2,
  read_scope: {
    access_level: userStore.departmentId && userStore.isAdmin ? 'department' : 'user',
    department_ids: userStore.departmentId ? [Number(userStore.departmentId)] : [],
    user_uids: [userStore.uid || ''].filter(Boolean)
  },
  manage_scope: null
})

const applySourceDefaults = () => {
  const source = activeSource.value
  if (!source) return
  if (!source.asset_types.includes(form.asset_type)) {
    form.asset_type = source.asset_types[0] || 'agent'
    return
  }
  const existing = source.listings?.[form.asset_type]
  currentListing.value = existing || null
  form.share_config = defaultShareConfig()
  if (existing) {
    form.title = existing.title || source.name
    form.description = existing.description || source.description || ''
    form.example_prompt = existing.example_prompt || ''
    form.share_config = {
      version: 2,
      read_scope: cloneScope(existing.read_scope),
      manage_scope: null
    }
  } else {
    form.title = source.name || ''
    form.description = source.description || ''
    form.example_prompt = ''
  }
  submitError.value = ''
}

const loadSources = async () => {
  loading.value = true
  loadError.value = ''
  try {
    const response = await marketApi.listShareableSources()
    sources.value = response.sources || []
    if (props.presetSource) {
      if (!sources.value.some((item) => item.slug === props.presetSource)) {
        form.source_slug = ''
        loadError.value = '这件作品当前不可分享，请返回市场选择其他作品。'
        return
      }
      form.source_slug = props.presetSource
      const source = sources.value.find((item) => item.slug === props.presetSource)
      form.asset_type =
        (requestedType.value && source?.asset_types?.includes(requestedType.value)
          ? requestedType.value
          : source?.asset_types?.[0]) || 'agent'
    } else if (!sources.value.some((item) => item.slug === form.source_slug)) {
      form.source_slug = sources.value[0]?.slug || ''
      form.asset_type = sources.value[0]?.asset_types?.[0] || 'agent'
    }
    applySourceDefaults()
  } catch (error) {
    loadError.value = error?.response?.data?.message || error?.message || '来源作品加载失败'
  } finally {
    loading.value = false
  }
}

const close = () => emit('update:open', false)

const submit = async () => {
  if (!canSubmit.value) return
  const scopeResult = shareConfigFormRef.value?.validate?.()
  if (scopeResult && !scopeResult.valid) {
    submitError.value = scopeResult.message
    return
  }
  publishing.value = true
  submitError.value = ''
  try {
    const response = await marketApi.publishListing({
      source_slug: form.source_slug,
      asset_type: form.asset_type,
      title: form.title,
      description: form.description,
      example_prompt: form.example_prompt,
      read_scope: form.share_config.read_scope
    })
    emit('published', response.listing)
  } catch (error) {
    submitError.value = error?.response?.data?.message || error?.message || '分享失败，请重试'
  } finally {
    publishing.value = false
  }
}

watch(
  () => [props.open, props.presetSource, props.presetType],
  ([open]) => {
    if (!open) return
    form.source_slug = props.presetSource || ''
    form.asset_type = requestedType.value || 'agent'
    submitError.value = ''
    void loadSources()
  },
  { immediate: true }
)

watch(
  () => [form.source_slug, form.asset_type],
  ([sourceSlug, assetType], previous = []) => {
    if (!props.open || !sourceSlug) return
    const sourceChanged = sourceSlug !== previous[0]
    const typeChanged = assetType !== previous[1]
    if (sourceChanged || typeChanged) applySourceDefaults()
  }
)
</script>

<template>
  <a-modal
    :open="open"
    title="分享到市场"
    width="880px"
    :footer="null"
    :destroy-on-close="true"
    @cancel="close"
  >
    <div class="share-dialog">
      <div class="share-form">
        <div v-if="loading" class="state" role="status">
          <Loader2 :size="16" class="spinning" aria-hidden="true" />
          正在读取可分享作品…
        </div>
        <div v-else-if="loadError" class="state state--error" role="alert">
          <span>{{ loadError }}</span>
          <button type="button" class="text-button" @click="loadSources">重试</button>
        </div>
        <div v-else-if="!sources.length" class="state">还没有可以分享的智能体或常驻 Bot。</div>
        <template v-else>
          <label class="field">
            <span>分享哪个作品</span>
            <select v-model="form.source_slug" :disabled="Boolean(presetSource)">
              <option v-for="source in sources" :key="source.slug" :value="source.slug">
                {{ source.name }}
              </option>
            </select>
          </label>

          <div v-if="assetTypes.length > 1" class="field">
            <span>别人会得到什么</span>
            <div class="type-options" role="radiogroup" aria-label="作品类型">
              <button
                v-for="type in assetTypes"
                :key="type"
                type="button"
                class="type-option"
                :class="{ active: form.asset_type === type }"
                role="radio"
                :aria-checked="form.asset_type === type"
                @click="form.asset_type = type"
              >
                {{ type === 'bot' ? '常驻 Bot' : '智能体' }}
              </button>
            </div>
          </div>

          <label class="field">
            <span>名称</span>
            <input v-model="form.title" maxlength="120" placeholder="让同事一眼知道它做什么" />
          </label>

          <label class="field">
            <span>一句职责</span>
            <textarea
              v-model="form.description"
              maxlength="280"
              rows="3"
              placeholder="说明它替谁完成什么，不写配置参数"
            />
          </label>

          <label class="field">
            <span>使用示例 <small>可选</small></span>
            <textarea
              v-model="form.example_prompt"
              maxlength="600"
              rows="2"
              placeholder="例如：把本周的三条研究记录整理成提纲"
            />
          </label>

          <div class="field">
            <span>谁能发现和使用</span>
            <ShareConfigForm
              ref="shareConfigFormRef"
              v-model="form.share_config"
              :scope-keys="['read_scope']"
              :allowed-access-levels="allowedAccessLevels"
              :auto-select-user-dept="true"
              :require-read-scope="true"
              global-share-title="工作区共享"
              global-share-description="当前 Synlora 工作区的所有人都能发现和使用"
            />
          </div>

          <p class="boundary-note">
            只分享可复用的定义。会话、事项、记忆、运行记录和登录凭证不会随作品复制；对方使用时仍会重新检查资源权限。取消分享只会停止新的发现和使用，已经创建的副本和实例不会被收回。
          </p>
          <p v-if="submitError" class="error-note" role="alert">{{ submitError }}</p>
        </template>
      </div>

      <aside class="preview" aria-label="分享预览">
        <span class="preview-label">同事会看到</span>
        <div class="preview-card">
          <span class="type-chip">{{ typeLabel }}</span>
          <h3>{{ form.title || '作品名称' }}</h3>
          <p>{{ form.description || '用一句话说明它能完成什么。' }}</p>
          <blockquote v-if="form.example_prompt">{{ form.example_prompt }}</blockquote>
          <small>由你分享 · {{ audienceLabel }}</small>
        </div>
        <p class="preview-hint">发布后，修改原作品不会直接影响已发布版本；需要明确更新分享。</p>
      </aside>
    </div>

    <footer class="dialog-actions">
      <button type="button" class="secondary-button" @click="close">取消</button>
      <button type="button" class="primary-button" :disabled="!canSubmit" @click="submit">
        <Loader2 v-if="publishing" :size="14" class="spinning" aria-hidden="true" />
        {{ currentListing ? '更新分享' : '发布' }}
      </button>
    </footer>
  </a-modal>
</template>

<style scoped>
.share-dialog {
  display: grid;
  grid-template-columns: minmax(0, 1.25fr) minmax(220px, 0.75fr);
  gap: 28px;
  padding-top: 8px;
}

.share-form {
  display: grid;
  gap: 18px;
}

.field {
  display: grid;
  gap: 8px;
  color: var(--gray-900);
  font-size: 13px;
  font-weight: 600;
}

.field > span small {
  color: var(--color-text-tertiary);
  font-weight: 400;
}

.field input,
.field textarea,
.field select {
  width: 100%;
  border: 1px solid var(--gray-300);
  border-radius: 8px;
  background: var(--gray-0);
  color: var(--gray-1000);
  font: inherit;
  font-weight: 400;
  padding: 9px 11px;
  resize: vertical;
}

.field input:focus,
.field textarea:focus,
.field select:focus {
  border-color: var(--gray-600);
  outline: 2px solid color-mix(in srgb, var(--gray-600) 18%, transparent);
  outline-offset: 1px;
}

.type-options {
  display: flex;
  gap: 8px;
}

.type-option {
  border: 1px solid var(--gray-300);
  border-radius: 999px;
  background: transparent;
  color: var(--gray-800);
  cursor: pointer;
  font: inherit;
  padding: 7px 12px;
}

.type-option.active {
  border-color: var(--gray-900);
  background: var(--gray-900);
  color: var(--gray-0);
}

.boundary-note,
.error-note {
  margin: 0;
  border-radius: 8px;
  font-size: 12px;
  line-height: 1.65;
  padding: 10px 12px;
}

.boundary-note {
  background: var(--gray-100);
  color: var(--color-text-secondary);
}

.error-note {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.preview {
  align-self: start;
  display: grid;
  gap: 12px;
  padding: 18px;
  border: 1px solid var(--gray-200);
  border-radius: 14px;
  background: var(--gray-50);
}

.preview-label {
  color: var(--color-text-tertiary);
  font-size: 11px;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.preview-card {
  display: grid;
  gap: 10px;
  border: 1px solid var(--gray-200);
  border-radius: 10px;
  background: var(--gray-0);
  padding: 16px;
}

.type-chip {
  width: fit-content;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--gray-700);
  font-size: 11px;
  padding: 3px 8px;
}

.preview-card h3 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
}

.preview-card p,
.preview-card blockquote,
.preview-card small,
.preview-hint {
  margin: 0;
}

.preview-card p {
  color: var(--gray-700);
  font-size: 13px;
  line-height: 1.65;
}

.preview-card blockquote {
  border-left: 2px solid var(--gray-300);
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.55;
  padding-left: 10px;
}

.preview-card small,
.preview-hint {
  color: var(--color-text-tertiary);
  font-size: 11px;
  line-height: 1.6;
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 18px;
}

.primary-button,
.secondary-button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border-radius: 8px;
  cursor: pointer;
  font: inherit;
  padding: 8px 16px;
}

.primary-button {
  border: 1px solid var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.primary-button:hover:not(:disabled) {
  border-color: var(--main-600);
  background: var(--main-600);
}

.primary-button:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.secondary-button {
  border: 1px solid var(--gray-300);
  background: var(--gray-0);
  color: var(--gray-800);
}

.state {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 180px;
  color: var(--color-text-secondary);
  font-size: 13px;
}

.state--error {
  flex-wrap: wrap;
  color: var(--color-error-700);
}

.text-button {
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  text-decoration: underline;
}

.spinning {
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (max-width: 760px) {
  .share-dialog {
    grid-template-columns: 1fr;
  }

  .preview {
    order: -1;
  }
}
</style>
