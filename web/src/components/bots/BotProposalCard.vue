<template>
  <section class="proposal-card" :aria-label="`提案 ${title}`" aria-live="polite">
    <header class="proposal-head">
      <div class="proposal-title-copy">
        <p class="proposal-eyebrow">操作提案</p>
        <h4>{{ title }}</h4>
      </div>
      <span class="proposal-status" :class="`proposal-status--${statusTone}`">
        {{ statusLabel }}
      </span>
    </header>

    <p v-if="bindingSummary" class="proposal-meta">{{ bindingSummary }}</p>
    <ul v-if="diffLines.length" class="proposal-diff">
      <li v-for="(line, index) in diffLines" :key="`${index}-${line}`">{{ line }}</li>
    </ul>
    <p v-if="riskText" class="proposal-meta">{{ riskText }}</p>

    <div v-if="rules.length" class="proposal-rules">
      <span>强制确认规则</span>
      <code v-for="rule in rules" :key="rule">{{ rule }}</code>
    </div>

    <label v-if="needsConfirmation && actionable && canAct" class="proposal-confirm">
      <input v-model="confirmed" type="checkbox" :disabled="busy" />
      <span>我已确认以上变化、风险及执行结果。</span>
    </label>

    <p v-if="resultText" class="proposal-result" :class="{ 'is-error': isFailure }">
      {{ resultText }}
    </p>
    <div v-if="unverifiedPaths.length" class="unverified-paths" role="status">
      <strong>以下路径尚未由文件服务确认，不能作为已交付产物打开：</strong>
      <code v-for="path in unverifiedPaths" :key="path">{{ path }}</code>
    </div>
    <BotArtifactList :artifacts="artifacts" />

    <p v-if="actionable && !canAct" class="proposal-meta">
      该提案由其他成员发起，只有发起者本人可以确认。
    </p>

    <div v-if="actionable && canAct" class="proposal-actions">
      <button type="button" class="btn" :disabled="busy" @click="emit('reject')">拒绝</button>
      <button
        type="button"
        class="primary-btn"
        :disabled="busy || (needsConfirmation && !confirmed)"
        @click="emit('accept', proposalConfirmationPayload(proposal))"
      >
        <Loader2 v-if="busy" :size="14" class="spinning" />
        {{ needsConfirmation ? '确认并执行' : '接受并执行' }}
      </button>
    </div>
  </section>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { Loader2 } from '@lucide/vue'
import BotArtifactList from '@/components/bots/BotArtifactList.vue'
import {
  proposalActionable,
  proposalArtifacts,
  proposalBindingSummary,
  proposalConfirmationPayload,
  proposalDiffLines,
  proposalNeedsConfirmation,
  proposalResultText,
  proposalStatusLabel,
  proposalUnverifiedPaths
} from '@/utils/botProposal'

const props = defineProps({
  proposal: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  canAct: { type: Boolean, default: true }
})
const emit = defineEmits(['accept', 'reject'])

const confirmed = ref(false)
const capability = computed(() =>
  props.proposal.capability && typeof props.proposal.capability === 'object'
    ? props.proposal.capability
    : {}
)
const title = computed(
  () =>
    String(
      props.proposal.action_key ||
        capability.value.capability_id ||
        props.proposal.proposal_id ||
        '未命名提案'
    )
)
const statusLabel = computed(() => proposalStatusLabel(props.proposal.status))
const statusTone = computed(() => {
  const status = String(props.proposal.status || '')
  if (status === 'COMMITTED') return 'success'
  if (['FAILED', 'INVALID', 'EXPIRED', 'REJECTED'].includes(status)) return 'danger'
  if (['ACCEPTED', 'EXECUTING'].includes(status)) return 'active'
  return 'warning'
})
const actionable = computed(() => proposalActionable(props.proposal))
const needsConfirmation = computed(() => proposalNeedsConfirmation(props.proposal))
const rules = computed(() =>
  Array.isArray(props.proposal.required_confirmation_rules)
    ? props.proposal.required_confirmation_rules.map(String)
    : []
)
const diffLines = computed(() => proposalDiffLines(props.proposal))
const bindingSummary = computed(() => proposalBindingSummary(props.proposal))
const riskText = computed(() => {
  const risk = String(props.proposal.risk || '').trim()
  const reversible = props.proposal.reversible === true ? '可撤销' : '不可撤销'
  if (!risk) return reversible
  return `风险：${risk} · ${reversible}`
})
const resultText = computed(() => proposalResultText(props.proposal))
const artifacts = computed(() => proposalArtifacts(props.proposal))
const unverifiedPaths = computed(() => proposalUnverifiedPaths(props.proposal))
const isFailure = computed(() =>
  ['FAILED', 'INVALID', 'EXPIRED', 'CANCELLED', 'REJECTED'].includes(
    String(props.proposal.status || '')
  ) || Boolean(props.proposal.failure)
)

watch(
  () => [props.proposal.proposal_id, props.proposal.proposal_version, props.proposal.confirmation_digest],
  () => {
    confirmed.value = false
  }
)
</script>

<style scoped>
.proposal-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--gray-150);
  border-radius: 9px;
  background: var(--gray-50);
}

.proposal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.proposal-title-copy {
  min-width: 0;
}

.proposal-eyebrow {
  margin: 0 0 2px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.proposal-head h4 {
  margin: 0;
  color: var(--color-text);
  font-size: 12px;
  font-weight: 500;
  overflow-wrap: anywhere;
}

.proposal-status {
  flex: 0 0 auto;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  line-height: 18px;
}

.proposal-status--success {
  background: var(--color-success-50);
  color: var(--color-success-700);
}

.proposal-status--warning {
  background: var(--color-warning-50);
  color: var(--color-warning-700);
}

.proposal-status--danger {
  background: var(--color-error-50);
  color: var(--color-error-700);
}

.proposal-status--active {
  background: var(--main-50);
  color: var(--main-700);
}

.proposal-meta,
.proposal-result {
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.proposal-result.is-error {
  color: var(--color-error-700);
}

.unverified-paths {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--color-warning-50);
  color: var(--color-warning-700);
  font-size: 11px;
  line-height: 1.5;
}

.unverified-paths strong {
  flex-basis: 100%;
  font-weight: 500;
}

.unverified-paths code {
  overflow-wrap: anywhere;
}

.proposal-diff {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0;
  padding: 7px 9px;
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.55;
  list-style: none;
  overflow-wrap: anywhere;
}

.proposal-rules {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  color: var(--color-text-tertiary);
  font-size: 10px;
}

.proposal-rules code {
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--gray-100);
  color: var(--color-text-secondary);
  font-size: 10px;
  overflow-wrap: anywhere;
}

.proposal-confirm {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  color: var(--color-text-secondary);
  font-size: 11px;
  line-height: 1.5;
}

.proposal-confirm input {
  margin-top: 2px;
}

.proposal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
