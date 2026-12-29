<template>
  <div class="agent-view">
    <div v-if="isBotCreation" class="creation-context" role="status">
      <span>
        <Bot :size="15" aria-hidden="true" />
        正在创建常驻 Bot，确认前不会创建。
      </span>
      <button type="button" @click="exitBotCreation">退出创建</button>
    </div>
    <div class="agent-view-body">
      <div class="content">
        <AgentChatComponent
          ref="chatComponentRef"
          :single-mode="false"
          :initial-project-id="routeDraftProjectId"
          :is-new-conversation="!getRouteThreadId()"
          @thread-change="handleThreadChange"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Bot } from '@lucide/vue'
import AgentChatComponent from '@/components/AgentChatComponent.vue'
import { BUILTIN_AGENT_ID, useAgentStore } from '@/stores/agent'
import { handleChatError } from '@/utils/errorHandler'

const chatComponentRef = ref(null)
const agentStore = useAgentStore()
const route = useRoute()
const router = useRouter()

const syncingRouteThread = ref(false)

const getRouteThreadId = () => {
  const value = route.params.thread_id
  return typeof value === 'string' ? value : ''
}

const routeDraftProjectId = computed(() => {
  if (getRouteThreadId()) return ''
  const value = route.query.project_id
  return typeof value === 'string' ? value : ''
})
const isBotCreation = computed(() => route.query.botCreate === '1')

const ensureMainAssistant = async () => {
  if (!agentStore.isInitialized) await agentStore.initialize()
  if (agentStore.selectedAgentId !== BUILTIN_AGENT_ID) {
    await agentStore.selectAgent(BUILTIN_AGENT_ID)
  }
}

const syncSelectedThreadFromRoute = async () => {
  const chatComponent = chatComponentRef.value
  if (!chatComponent?.selectThreadFromRoute) return

  const threadId = getRouteThreadId()
  syncingRouteThread.value = true
  try {
    await ensureMainAssistant()
    const ok = await chatComponent.selectThreadFromRoute(threadId)
    if (ok === null) return
    if (threadId && !ok) {
      await router.replace({ name: 'AgentComp' })
    }
  } catch (error) {
    handleChatError(error, 'load')
  } finally {
    syncingRouteThread.value = false
  }
}

let prefillInFlight = false
const consumeRoutePrefill = async () => {
  if (prefillInFlight) return
  const prefill = route.query.prefill
  if (typeof prefill !== 'string' || !prefill.trim()) return
  prefillInFlight = true
  try {
    await nextTick()
    const chat = chatComponentRef.value
    if (!chat?.applyPrefill) return
    chat.applyPrefill(prefill)
    const nextQuery = { ...route.query }
    delete nextQuery.prefill
    await router.replace({ query: nextQuery })
  } finally {
    prefillInFlight = false
  }
}

const stripRetiredAgentQuery = async () => {
  if (!route.query.agent_id) return
  const nextQuery = { ...route.query }
  delete nextQuery.agent_id
  await router.replace({ query: nextQuery })
}

watch(
  () => route.params.thread_id,
  () => {
    void syncSelectedThreadFromRoute()
  },
  { immediate: true }
)

watch(
  () => route.query.prefill,
  () => {
    void consumeRoutePrefill()
  },
  { immediate: true }
)

watch(
  () => route.query.agent_id,
  () => {
    void stripRetiredAgentQuery()
  },
  { immediate: true }
)

watch(chatComponentRef, (instance) => {
  if (!instance) return
  void syncSelectedThreadFromRoute()
  void consumeRoutePrefill()
})

const handleThreadChange = (threadId) => {
  if (syncingRouteThread.value) return
  const currentRouteThreadId = getRouteThreadId()
  const nextThreadId = threadId || ''
  if (currentRouteThreadId === nextThreadId) return

  if (nextThreadId) {
    router.replace({
      name: 'AgentCompWithThreadId',
      params: { thread_id: nextThreadId },
      query: isBotCreation.value ? { botCreate: '1' } : {}
    })
  } else {
    router.replace({
      name: 'AgentComp',
      query: isBotCreation.value ? { botCreate: '1' } : {}
    })
  }
}

const exitBotCreation = () => {
  const nextQuery = { ...route.query }
  delete nextQuery.botCreate
  router.replace({ query: nextQuery })
}

onMounted(() => {
  void ensureMainAssistant().catch((error) => handleChatError(error, 'load'))
})
</script>

<style lang="less" scoped>
.agent-view {
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.agent-view-body {
  --gap-radius: 6px;
  display: flex;
  flex-direction: row;
  width: 100%;
  flex: 1;
  height: 100%;
  overflow: hidden;
  position: relative;

  .content {
    flex: 1;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
}

.creation-context {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 18px;
  border-bottom: 1px solid var(--main-100);
  color: var(--main-700);
  background: var(--main-10);
  font-size: 12px;
}

.creation-context span {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}

.creation-context button {
  padding: 4px 7px;
  border: 0;
  border-radius: 5px;
  color: inherit;
  background: transparent;
  cursor: pointer;
}

.creation-context button:hover {
  background: var(--main-30);
}
</style>
