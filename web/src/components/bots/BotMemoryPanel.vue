<template>
  <div class="memory-panel">
    <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
      {{ notice.text }}
    </p>

    <div v-if="loading && !loaded" class="state" role="status">
      <Loader2 :size="16" class="spinning" />
      正在读取记忆…
    </div>
    <div v-else-if="forbidden" class="state" role="status">
      <Lock :size="16" aria-hidden="true" />
      记忆只对启用者与管理员可见。
    </div>
    <div v-else-if="loadError" class="state state--error" role="alert">
      <span>{{ loadError }}</span>
      <button type="button" class="text-btn" @click="load">重试</button>
    </div>
    <template v-else>
      <section
        v-if="pendingReviewRevision"
        class="revision-card revision-card--pending"
        aria-label="待审记忆整理"
      >
        <div class="revision-head">
          <div>
            <div class="revision-title-row">
              <h3>{{ pendingApplied ? '已生效整理记录' : '整理建议' }} v{{ pendingViewRevision }}</h3>
              <span :class="pendingApplied ? 'chip' : 'chip chip--warn'">
                {{ pendingApplied ? '已生效 · 待确认' : '尚未生效' }}
              </span>
            </div>
            <p class="muted small">
              <template v-if="pendingDetail">
                {{ authorLabel(pendingDetail.author_kind) }} ·
                {{ formatTime(pendingDetail.created_at) }} ·
              </template>
              {{ pendingApplied ? '确认后关闭待审记录' : `对比当前生效 v${memory.revision}` }}
            </p>
          </div>
          <div v-if="canManage" class="revision-actions">
            <button
              type="button"
              class="primary-btn"
              :disabled="!canDecidePending"
              @click="applyPending"
            >
              <Loader2 v-if="busy === 'apply'" :size="14" class="spinning" />
              {{ pendingApplied ? '确认已生效' : '应用这次整理' }}
            </button>
            <button
              v-if="!pendingApplied"
              type="button"
              class="btn"
              :disabled="!canDecidePending"
              @click="dismissPending"
            >
              <Loader2 v-if="busy === 'dismiss'" :size="14" class="spinning" />
              保留当前正文
            </button>
          </div>
        </div>
        <p v-if="dirty" class="muted small" role="status">
          有未保存修改，请先保存或还原，再处理整理建议。
        </p>
        <p v-if="pendingDetailError" class="notice notice--error" role="alert">
          {{ pendingDetailError }}
          <button type="button" class="text-btn" @click="loadPendingDetail()">重试</button>
        </p>
        <p v-else-if="pendingApplied" class="muted small">
          这版整理已写入当前生效记忆。确认后可关闭待审记录，并在下方修订中撤销。
        </p>
        <div
          v-else-if="pendingDiffLines.length"
          class="diff"
          role="table"
          aria-label="整理建议与当前生效版本的差异"
        >
          <div
            v-for="(line, index) in pendingDiffLines"
            :key="`pending-${index}-${line.type}`"
            class="diff-line"
            :class="`diff-line--${line.type}`"
            role="row"
          >
            <span class="diff-sign" aria-hidden="true">
              {{ line.type === 'add' ? '+' : line.type === 'del' ? '-' : ' ' }}
            </span>
            <code>{{ line.text || ' ' }}</code>
          </div>
        </div>
        <p v-else-if="pendingDetail" class="muted">整理后的内容与当前生效版本相同。</p>
        <p v-else class="muted small" role="status">正在读取整理差异…</p>
      </section>

      <section
        v-if="revisionDetail && revisionDetail.revision !== pendingViewRevision"
        class="revision-card"
      >
        <div class="revision-head">
          <div>
            <h3>v{{ revisionDetail.revision }} · {{ revisionComparison }}</h3>
            <p class="muted small">
              {{ authorLabel(revisionDetail.author_kind) }} · {{ formatTime(revisionDetail.created_at) }}
            </p>
          </div>
          <div class="revision-actions">
            <button
              v-if="
                canManage &&
                revisionDetail.revision !== memory.revision &&
                !pendingReviewRevision
              "
              type="button"
              class="btn"
              :disabled="Boolean(busy)"
              @click="restore(revisionDetail.revision)"
            >
              撤销到此版本
            </button>
            <button type="button" class="text-btn" @click="revisionDetail = null">关闭</button>
          </div>
        </div>
        <div v-if="revisionDiffLines.length" class="diff" role="table" aria-label="记忆修订差异">
          <div
            v-for="(line, index) in revisionDiffLines"
            :key="`${index}-${line.type}`"
            class="diff-line"
            :class="`diff-line--${line.type}`"
            role="row"
          >
            <span class="diff-sign" aria-hidden="true">
              {{ line.type === 'add' ? '+' : line.type === 'del' ? '-' : ' ' }}
            </span>
            <code>{{ line.text || ' ' }}</code>
          </div>
        </div>
        <p v-else class="muted">这一版与上一版相同。</p>
      </section>

      <section class="editor">
        <div class="editor-head">
          <div>
            <h3>当前生效记忆 · v{{ memory.revision }}</h3>
            <p class="muted small">
              {{
                memory.updated_at
                  ? `更新于 ${formatTime(memory.updated_at)}`
                  : '还没有生效的记忆'
              }}
            </p>
          </div>
          <span v-if="dirty" class="chip chip--warn">有未保存修改</span>
        </div>
        <textarea
          v-model="draft"
          rows="10"
          :disabled="!canManage || Boolean(busy)"
          placeholder="写下对后续运行仍然有用的事实、偏好与约定。"
          aria-label="实例记忆正文"
        />
        <p v-if="pendingReviewRevision" class="muted small">
          保存新修订会直接生效，并关闭当前待审整理建议。
        </p>
        <div class="editor-actions">
          <button
            type="button"
            class="primary-btn"
            :disabled="!canManage || !dirty || Boolean(busy)"
            @click="save"
          >
            <Loader2 v-if="busy === 'save'" :size="14" class="spinning" />
            保存新修订
          </button>
          <button
            type="button"
            class="btn"
            :disabled="!dirty || Boolean(busy)"
            @click="draft = memory.content || ''"
          >
            还原
          </button>
          <span v-if="!canManage" class="muted small">只有启用者与管理员可以修改记忆。</span>
        </div>
      </section>

      <section class="revisions">
        <div class="revisions-head">
          <h3>修订</h3>
          <button
            type="button"
            class="text-btn"
            :disabled="
              memory.revision <= 1 ||
              Boolean(busy) ||
              !canManage ||
              Boolean(pendingReviewRevision)
            "
            @click="restore(memory.revision - 1)"
          >
            <Undo2 :size="13" />
            撤销到上一版
          </button>
        </div>
        <div v-if="!memory.revisions?.length" class="muted small">还没有修订记录。</div>
        <ol v-else class="revision-list">
          <li v-for="revision in orderedRevisions" :key="revision.revision">
            <button
              type="button"
              class="revision-row"
              :class="{ active: revisionDetail?.revision === revision.revision }"
              @click="openRevision(revision.revision)"
            >
              <span class="revision-no">v{{ revision.revision }}</span>
              <span class="revision-preview">{{ revision.preview || '（空）' }}</span>
              <span class="revision-meta">
                {{ authorLabel(revision.author_kind) }} · {{ formatTime(revision.created_at) }}
                <span v-if="revision.pending" class="chip chip--warn">待审</span>
                <span v-else-if="revision.revision === memory.revision" class="chip">当前生效</span>
              </span>
            </button>
          </li>
        </ol>
      </section>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { Loader2, Lock, Undo2 } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'

const props = defineProps({
  instance: { type: Object, required: true },
  canManage: { type: Boolean, default: false }
})
const emit = defineEmits(['changed'])

const memory = ref({
  content: '',
  revision: 0,
  pending_review_revision: 0,
  updated_at: null,
  revisions: []
})
const draft = ref('')
const loading = ref(false)
const loaded = ref(false)
const forbidden = ref(false)
const loadError = ref('')
const notice = ref(null)
const busy = ref('')
const revisionDetail = ref(null)
const pendingDetail = ref(null)
const pendingDetailError = ref('')

const dirty = computed(() => draft.value !== (memory.value.content || ''))
const pendingReviewRevision = computed(() => Number(memory.value.pending_review_revision || 0))
const pendingViewRevision = computed(
  () => Number(pendingDetail.value?.revision || pendingReviewRevision.value || 0)
)
const pendingApplied = computed(
  () =>
    pendingReviewRevision.value > 0 &&
    pendingReviewRevision.value <= Number(memory.value.revision || 0)
)
const canDecidePending = computed(
  () => props.canManage && !busy.value && !dirty.value && pendingReviewRevision.value > 0
)

const orderedRevisions = computed(() =>
  [...(memory.value.revisions || [])].sort((left, right) => right.revision - left.revision)
)

const authorLabel = (kind) =>
  ({ owner: '启用者', upkeep: '夜间整理', bot: 'Bot' })[kind] || kind || '未知'

const formatTime = (value) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleString()
}

const lineDiff = (before, after) => {
  const left = String(before || '').split('\n')
  const right = String(after || '').split('\n')
  if (left.length * right.length > 200000) {
    return [
      ...left.map((text) => ({ type: 'del', text })),
      ...right.map((text) => ({ type: 'add', text }))
    ]
  }
  const rows = left.length + 1
  const cols = right.length + 1
  const table = Array.from({ length: rows }, () => new Uint32Array(cols))
  for (let i = left.length - 1; i >= 0; i -= 1) {
    for (let j = right.length - 1; j >= 0; j -= 1) {
      table[i][j] =
        left[i] === right[j] ? table[i + 1][j + 1] + 1 : Math.max(table[i + 1][j], table[i][j + 1])
    }
  }
  const result = []
  let i = 0
  let j = 0
  while (i < left.length && j < right.length) {
    if (left[i] === right[j]) {
      result.push({ type: 'same', text: left[i] })
      i += 1
      j += 1
    } else if (table[i + 1][j] >= table[i][j + 1]) {
      result.push({ type: 'del', text: left[i] })
      i += 1
    } else {
      result.push({ type: 'add', text: right[j] })
      j += 1
    }
  }
  while (i < left.length) result.push({ type: 'del', text: left[i++] })
  while (j < right.length) result.push({ type: 'add', text: right[j++] })
  return result
}

const pendingDiffLines = computed(() =>
  pendingDetail.value && !pendingApplied.value
    ? lineDiff(
        pendingDetail.value.previous_content ?? memory.value.content ?? '',
        pendingDetail.value.content || ''
      )
    : []
)

const revisionDiffLines = computed(() =>
  revisionDetail.value
    ? lineDiff(
        revisionDetail.value.previous_content ?? '',
        revisionDetail.value.content || ''
      )
    : []
)

const revisionComparison = computed(() => {
  const detail = revisionDetail.value
  if (!detail || detail.previous_revision == null) return '相对上一版的改动'
  const previous = Number(detail.previous_revision || 0)
  return previous > 0 ? `相对 v${previous} 的改动` : '相对空白的改动'
})

const errorDetail = (failure) =>
  failure?.response?.data?.detail || { code: '', message: failure?.message || '' }

const loadPendingDetail = async (expectedRevision = pendingReviewRevision.value) => {
  const requestedId = props.instance.instance_id
  const revision = Number(expectedRevision || 0)
  if (!revision) {
    pendingDetail.value = null
    pendingDetailError.value = ''
    return
  }
  pendingDetailError.value = ''
  try {
    const response = await botApi.getMemoryRevision(requestedId, revision)
    if (
      requestedId !== props.instance.instance_id ||
      Number(memory.value.pending_review_revision || 0) !== revision
    ) {
      return
    }
    pendingDetail.value = response
  } catch (failure) {
    if (
      requestedId !== props.instance.instance_id ||
      Number(memory.value.pending_review_revision || 0) !== revision
    ) {
      return
    }
    pendingDetail.value = null
    pendingDetailError.value = errorDetail(failure).message || '无法读取整理差异'
  }
}

const load = async () => {
  const requestedId = props.instance.instance_id
  loading.value = true
  loadError.value = ''
  forbidden.value = false
  try {
    const response = await botApi.getMemory(requestedId)
    if (requestedId !== props.instance.instance_id) return
    memory.value = {
      content: String(response?.content || ''),
      revision: Number(response?.revision || 0),
      pending_review_revision: Number(response?.pending_review_revision || 0),
      updated_at: response?.updated_at || null,
      revisions: Array.isArray(response?.revisions) ? response.revisions : []
    }
    draft.value = memory.value.content
    revisionDetail.value = null
    loaded.value = true
    if (memory.value.pending_review_revision) {
      if (Number(pendingDetail.value?.revision || 0) !== memory.value.pending_review_revision) {
        pendingDetail.value = null
      }
      await loadPendingDetail(memory.value.pending_review_revision)
    } else {
      pendingDetail.value = null
      pendingDetailError.value = ''
    }
  } catch (failure) {
    if (requestedId !== props.instance.instance_id) return
    const detail = errorDetail(failure)
    if (detail.code === 'bot_memory_forbidden' || failure?.status === 403) {
      forbidden.value = true
      loaded.value = true
    } else {
      loadError.value = detail.message || '无法读取记忆'
    }
  } finally {
    if (requestedId === props.instance.instance_id) loading.value = false
  }
}

const save = async () => {
  if (busy.value || !dirty.value) return
  busy.value = 'save'
  notice.value = null
  const hadPending = Boolean(pendingReviewRevision.value)
  try {
    await botApi.saveMemory(props.instance.instance_id, draft.value)
    notice.value = {
      kind: 'success',
      text: hadPending ? '已保存新修订，并关闭待审整理建议。' : '已保存新修订。'
    }
    await load()
    emit('changed')
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: errorDetail(failure).message || '记忆保存失败'
    }
  } finally {
    busy.value = ''
  }
}

const openRevision = async (revision) => {
  if (busy.value) return
  if (Number(revision) === pendingReviewRevision.value) {
    if (!pendingDetail.value) await loadPendingDetail(revision)
    return
  }
  busy.value = `load-${revision}`
  notice.value = null
  const requestedId = props.instance.instance_id
  try {
    const response = await botApi.getMemoryRevision(requestedId, revision)
    if (requestedId === props.instance.instance_id) revisionDetail.value = response
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: errorDetail(failure).message || '无法读取该修订'
    }
  } finally {
    busy.value = ''
  }
}

const restore = async (revision) => {
  if (busy.value || revision < 0) return
  const message =
    revision === memory.value.revision - 1
      ? `撤销到 v${revision}？之后的修订仍会保留在历史中。`
      : `撤销到 v${revision}？当前正文会写成新修订。`
  if (!window.confirm(message)) return
  busy.value = `restore-${revision}`
  notice.value = null
  try {
    await botApi.restoreMemory(props.instance.instance_id, revision)
    notice.value = { kind: 'success', text: `已撤销到 v${revision}。` }
    await load()
    emit('changed')
  } catch (failure) {
    notice.value = {
      kind: 'error',
      text: errorDetail(failure).message || '撤销失败'
    }
  } finally {
    busy.value = ''
  }
}

const review = async () => {
  const revision = pendingReviewRevision.value
  if (busy.value || !revision || !canDecidePending.value) return
  busy.value = 'apply'
  notice.value = null
  try {
    await botApi.reviewMemory(props.instance.instance_id, revision)
    notice.value = {
      kind: 'success',
      text: pendingApplied.value
        ? `已确认整理记录 v${revision}。`
        : `已应用整理修订 v${revision}。`
    }
    await load()
    emit('changed')
  } catch (failure) {
    const detail = errorDetail(failure)
    notice.value = {
      kind: 'error',
      text: detail.message || '应用整理修订失败'
    }
    if (detail.code === 'bot_revision_conflict') await load()
  } finally {
    busy.value = ''
  }
}

const applyPending = () => review()

const dismissPending = async () => {
  const revision = pendingReviewRevision.value
  if (busy.value || !revision || pendingApplied.value || !canDecidePending.value) return
  const message = `保留当前生效记忆 v${memory.value.revision}，并关闭待审整理建议 v${revision}？`
  if (!window.confirm(message)) return
  busy.value = 'dismiss'
  notice.value = null
  try {
    await botApi.reviewMemory(props.instance.instance_id, revision, false)
    notice.value = {
      kind: 'success',
      text: `已退回整理建议 v${revision}，当前正文保持不变。`
    }
    await load()
    emit('changed')
  } catch (failure) {
    const detail = errorDetail(failure)
    notice.value = {
      kind: 'error',
      text: detail.message || '保留当前正文失败'
    }
    if (detail.code === 'bot_revision_conflict') await load()
  } finally {
    busy.value = ''
  }
}

watch(
  () => props.instance.instance_id,
  () => {
    loaded.value = false
    memory.value = {
      content: '',
      revision: 0,
      pending_review_revision: 0,
      updated_at: null,
      revisions: []
    }
    draft.value = ''
    revisionDetail.value = null
    pendingDetail.value = null
    pendingDetailError.value = ''
    notice.value = null
    void load()
  }
)

onMounted(load)

defineExpose({ reload: load })
</script>

<style scoped>
.memory-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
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

.editor,
.revisions,
.revision-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--gray-150);
}

.revision-card--pending {
  padding: 12px;
  border: 1px solid var(--gray-200);
  border-radius: 9px;
  background: var(--gray-50);
}

.editor-head,
.revisions-head,
.revision-head,
.revision-title-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.revision-title-row {
  align-items: center;
  justify-content: flex-start;
  flex-wrap: wrap;
  gap: 6px;
}

.editor h3,
.revisions h3,
.revision-card h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 500;
}

.editor textarea {
  width: 100%;
  min-height: 180px;
  padding: 10px;
  border: 1px solid var(--gray-200);
  border-radius: 9px;
  background: var(--gray-0);
  color: var(--color-text);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  line-height: 1.6;
  resize: vertical;
}

.editor-actions,
.revision-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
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

.text-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--main-color);
  font-size: 11px;
  cursor: pointer;
}

.text-btn:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}

.chip {
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 10px;
}

.chip--warn {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.chip:not(.chip--warn) {
  background: var(--gray-100);
  color: var(--color-text-secondary);
}

.revision-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.revision-row {
  display: grid;
  width: 100%;
  grid-template-columns: 44px 1fr;
  gap: 2px 8px;
  padding: 7px 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--color-text);
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}

.revision-row:hover,
.revision-row.active {
  background: var(--gray-100);
}

.revision-no {
  color: var(--color-text-tertiary);
  font-size: 11px;
}

.revision-preview {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.revision-meta {
  grid-column: 2;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.revision-meta .chip {
  margin-left: 4px;
  font-size: 9px;
}

.diff {
  max-height: 260px;
  overflow: auto;
  border: 1px solid var(--gray-150);
  border-radius: 8px;
  background: var(--gray-0);
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  line-height: 1.55;
}

.diff-line {
  display: flex;
  gap: 6px;
  padding: 1px 7px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.diff-line--add {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.diff-line--del {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.diff-sign {
  flex: 0 0 10px;
  color: var(--color-text-tertiary);
}

.diff-line code {
  min-width: 0;
  flex: 1;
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
</style>
