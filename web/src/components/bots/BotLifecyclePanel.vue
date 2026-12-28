<template>
  <div class="lifecycle-panel">
    <p v-if="notice" class="notice" role="status" :class="`notice--${notice.kind}`">
      {{ notice.text }}
    </p>
    <p v-if="!canManage" class="blocked-note" role="status">
      只有启用者可以暂停、恢复或移除 Bot；当前页面保留只读查看。
    </p>

    <section class="summary">
      <div>
        <p class="eyebrow">当前状态</p>
        <h3>{{ botStatusLabel(instance) }}</h3>
        <p>{{ botStatusDetail(instance) }}</p>
      </div>
      <span class="state-chip" :class="`state-chip--${stateTone}`">
        {{ visibilityLabel }}
      </span>
    </section>

    <section v-if="instance.visibility === 'workspace'" class="section">
      <div class="section-head">
        <h3>由 Plane 管理</h3>
        <p>工作区实例的上架、下架与谁能问在 Plane「工作区设置 › Bot」中调整。</p>
      </div>
    </section>

    <template v-else>
      <section class="section">
        <div class="section-head">
          <h3>{{ actionHeading }}</h3>
          <p>暂停只停止新派发和自动运行；移除还会撤销 Plane 接入并从列表隐藏。</p>
        </div>
        <div class="actions">
          <button
            v-if="instance.status === 'ACTIVE'"
            type="button"
            class="btn"
            :disabled="!canManage || savingAction !== ''"
            @click="setStatus('PAUSED')"
          >
            <Pause :size="14" aria-hidden="true" />
            暂停 Bot
          </button>
          <button
            v-else-if="instance.status === 'PAUSED' && !botIsArchived(instance)"
            type="button"
            class="btn"
            :disabled="!canManage || savingAction !== ''"
            @click="setStatus('ACTIVE')"
          >
            <Play :size="14" aria-hidden="true" />
            恢复 Bot
          </button>
          <button
            v-else-if="instance.status === 'PENDING_BINDING' && instance.binding_error"
            type="button"
            class="btn"
            :disabled="!canManage || savingAction !== ''"
            @click="retryBinding"
          >
            <RotateCcw :size="14" aria-hidden="true" />
            重试接入
          </button>
          <button
            v-else-if="canReactivate"
            type="button"
            class="btn btn-primary"
            :disabled="!canManage || savingAction !== ''"
            @click="reactivate"
          >
            <RotateCcw :size="14" aria-hidden="true" />
            {{ botIsArchived(instance) ? '重新启用' : '重新接入' }}
          </button>
          <button
            v-if="!botIsArchived(instance)"
            type="button"
            class="btn btn-danger"
            :disabled="!canManage || savingAction !== ''"
            @click="archive"
          >
            <Trash2 :size="14" aria-hidden="true" />
            移除 Bot
          </button>
        </div>
      </section>
    </template>

    <p class="boundary">
      移除不会删除事项、运行、记忆或审计；再次启用会恢复原实例与历史。
    </p>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Pause, Play, RotateCcw, Trash2 } from '@lucide/vue'
import { botApi } from '@/apis/bot_api'
import {
  botIsArchived,
  botStatusDetail,
  botStatusLabel
} from '@/utils/botPresentation'

const props = defineProps({
  instance: { type: Object, required: true },
  canManage: { type: Boolean, default: false }
})
const emit = defineEmits(['updated', 'archived'])

const savingAction = ref('')
const notice = ref(null)

const visibilityLabel = computed(() => {
  if (props.instance.visibility === 'workspace') return '工作区'
  if (props.instance.visibility === 'team') return '团队'
  return '个人'
})

const stateTone = computed(() => {
  if (botIsArchived(props.instance)) return 'muted'
  if (props.instance.status === 'ACTIVE') return 'active'
  if (props.instance.status === 'INVALID' || props.instance.binding_error) return 'danger'
  return 'warning'
})

const actionHeading = computed(() => {
  if (botIsArchived(props.instance)) return '重新启用'
  if (props.instance.status === 'ACTIVE') return '暂停或移除'
  if (props.instance.status === 'PENDING_BINDING' && !props.instance.binding_error) {
    return '当前处于接入流程'
  }
  return '重新启用或移除'
})

const canReactivate = computed(
  () =>
    botIsArchived(props.instance) ||
    props.instance.status === 'PAUSED' ||
    (props.instance.status === 'INVALID' && props.instance.invalid_reason === 'binding_revoked')
)

const errorText = (failure, fallback) =>
  failure?.response?.data?.detail?.message || failure?.response?.data?.message || failure?.message || fallback

const runAction = async (action, request, successText) => {
  if (!props.canManage || savingAction.value) return
  savingAction.value = action
  notice.value = null
  try {
    const updated = await request()
    notice.value = { kind: 'success', text: successText }
    emit('updated', updated)
    return updated
  } catch (failure) {
    notice.value = { kind: 'error', text: errorText(failure, '操作失败，请重试') }
    return null
  } finally {
    savingAction.value = ''
  }
}

const setStatus = (status) =>
  runAction(
    status === 'ACTIVE' ? 'resume' : 'pause',
    () =>
      botApi.updateInstance(props.instance.instance_id, {
        revision: props.instance.revision,
        status
      }),
    status === 'ACTIVE' ? '正在恢复 Bot。' : 'Bot 已暂停，新派发和自动运行已停止。'
  )

const retryBinding = () =>
  runAction(
    'retry',
    () =>
      botApi.updateInstance(props.instance.instance_id, {
        revision: props.instance.revision,
        status: 'ACTIVE'
      }),
    '已重新发起 Plane 接入。'
  )

const reactivate = () =>
  runAction(
    'reactivate',
    () => botApi.reactivateInstance(props.instance.instance_id, props.instance.revision),
    '已重新启用原实例。'
  )

const archive = async () => {
  if (!props.canManage || savingAction.value) return
  if (
    !window.confirm(
      `移除「${props.instance.display?.name || props.instance.bot_slug}」？自动运行会停止并撤销 Plane 接入，历史与记忆会保留。`
    )
  ) {
    return
  }
  const updated = await runAction(
    'archive',
    () => botApi.archiveInstance(props.instance.instance_id, props.instance.revision),
    'Bot 已移除。'
  )
  if (updated) emit('archived', updated)
}
</script>

<style scoped>
.lifecycle-panel {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.summary {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 14px 0 18px;
  border-bottom: 1px solid var(--gray-150);
}

.summary h3,
.section h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.summary p,
.section p {
  margin: 5px 0 0;
  color: var(--color-text-secondary);
  font-size: 12px;
  line-height: 1.6;
}

.summary .eyebrow {
  margin: 0 0 3px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.state-chip {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
}

.state-chip--active {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.state-chip--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.state-chip--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.section {
  padding-bottom: 18px;
  border-bottom: 1px solid var(--gray-150);
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}

.btn {
  display: inline-flex;
  min-height: 32px;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 12px;
  border: 1px solid var(--gray-200);
  border-radius: 7px;
  background: var(--gray-0);
  color: var(--color-text);
  font-size: 12px;
  cursor: pointer;
}

.btn:hover:not(:disabled) {
  border-color: var(--gray-300);
  background: var(--gray-25);
}

.btn-primary {
  border-color: var(--main-color);
  background: var(--main-color);
  color: var(--main-0);
}

.btn-danger {
  border-color: var(--color-error-200);
  color: var(--color-error-700);
}

.btn-danger:hover:not(:disabled) {
  border-color: var(--color-error-300);
  background: var(--color-error-50);
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.48;
}

.boundary {
  margin: 0;
  color: var(--color-text-tertiary);
  font-size: 11px;
  line-height: 1.6;
}

.notice {
  margin: 0;
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--gray-50);
  color: var(--color-text-secondary);
  font-size: 12px;
}

.notice--success {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.notice--error {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.blocked-note {
  margin: 0;
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 12px;
}

@media (max-width: 620px) {
  .summary {
    flex-direction: column;
  }
}
</style>
