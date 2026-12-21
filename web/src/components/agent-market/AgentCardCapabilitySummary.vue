<script setup>
/**
 * 智能体卡片上的能力摘要：一行计数 + 可派发的子智能体头像链。
 * 市场页和「我的」页共用；只读预置只显示「只读」。
 */
import { computed } from 'vue'
import { Wrench, Zap, Users, Library, ShieldCheck } from '@lucide/vue'
import { capabilityCounts } from '@/utils/agentMarket'

const props = defineProps({
  summary: { type: Object, default: null }
})

const ICONS = { tools: Wrench, skills: Zap, subagents: Users, knowledges: Library, readonly: ShieldCheck }
const counts = computed(() => capabilityCounts(props.summary))
const subagents = computed(() => props.summary?.subagents || [])
const shownSubs = computed(() => subagents.value.slice(0, 4))
const subNames = computed(() => subagents.value.map((item) => item.name).join('、'))
</script>

<template>
  <div v-if="counts.length || subagents.length" class="capability-summary">
    <div v-if="counts.length" class="capability-counts">
      <template v-for="(item, index) in counts" :key="item.key">
        <span v-if="index" class="capability-sep" aria-hidden="true"></span>
        <span class="capability-item" :title="`${item.label}${item.value === null ? '' : ` ${item.value}`}`">
          <component :is="ICONS[item.key]" :size="13" />
          <span>{{ item.label }}</span>
          <span v-if="item.value !== null">{{ item.value }}</span>
        </span>
      </template>
    </div>
    <div v-if="subagents.length" class="subagent-chain" :title="subNames">
      <span class="subagent-chain-label">可派发</span>
      <span class="subagent-stack">
        <span
          v-for="sub in shownSubs"
          :key="sub.slug"
          class="subagent-avatar"
          :title="sub.name"
          aria-hidden="true"
        >
          {{ (sub.name || sub.slug).slice(0, 1) }}
        </span>
      </span>
      <span class="subagent-names">
        {{ subagents.slice(0, 2).map((item) => item.name).join('、') }}
        <template v-if="subagents.length > 2">等 {{ subagents.length }} 个</template>
      </span>
      <span v-if="subagents.length > 4" class="subagent-more">+{{ subagents.length - 4 }}</span>
    </div>
  </div>
</template>

<style lang="less" scoped>
.capability-summary {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.capability-counts {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  color: var(--gray-600);
  font-size: 12px;
}

.capability-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;

  svg {
    color: var(--gray-500);
  }
}

.capability-sep {
  width: 1px;
  height: 12px;
  background: var(--gray-200);
}

.subagent-chain {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  color: var(--gray-500);
  font-size: 12px;
}

.subagent-chain-label {
  flex: 0 0 auto;
}

.subagent-stack {
  display: inline-flex;
  flex: 0 0 auto;
}

.subagent-avatar {
  display: inline-flex;
  width: 18px;
  height: 18px;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--gray-150);
  border-radius: 4px;
  background: var(--gray-100);
  color: var(--gray-700);
  font-size: 10px;

  & + & {
    margin-left: -6px;
    box-shadow: 0 0 0 2px var(--gray-0);
  }
}

.subagent-names {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.subagent-more {
  flex: 0 0 auto;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--gray-600);
  font-size: 11px;
}
</style>
