<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowLeft, Loader2 } from '@lucide/vue'

import { botApi } from '@/apis/bot_api'
import BotAvatar from '@/components/BotAvatar.vue'
import { useBotsStore } from '@/stores/bots'

const router = useRouter()
const botsStore = useBotsStore()
const instances = ref([])
const loading = ref(true)
const error = ref('')
const restoringId = ref('')

const nameOf = (instance) =>
  instance.display?.name || instance.manifest_snapshot?.purpose || instance.bot_slug

const load = async () => {
  loading.value = true
  error.value = ''
  try {
    const response = await botApi.listInstances({ archived: 'only' })
    instances.value = response.instances || []
  } catch (reason) {
    error.value = reason?.response?.data?.message || reason?.message || '已移除的 Bot 加载失败'
  } finally {
    loading.value = false
  }
}

const restore = async (instance) => {
  restoringId.value = instance.instance_id
  error.value = ''
  try {
    const restored = await botApi.reactivateInstance(instance.instance_id, instance.revision)
    await botsStore.loadInstances({ force: true }).catch(() => undefined)
    await router.push(`/bots/${restored.instance_id}`)
  } catch (reason) {
    error.value = reason?.response?.data?.message || reason?.message || '重新启用失败，请稍后重试'
  } finally {
    restoringId.value = ''
  }
}

onMounted(load)
</script>

<template>
  <main class="archive-view">
    <div class="archive-shell">
      <RouterLink to="/agent-manage?tab=bots" class="back-link">
        <ArrowLeft :size="15" aria-hidden="true" />
        返回常驻 Bot
      </RouterLink>
      <header>
        <p>常驻 Bot</p>
        <h1>已移除的 Bot</h1>
        <span>移除只会停止运行并保留历史。重新启用原实例后，事项与记忆继续存在。</span>
      </header>

      <div v-if="loading" class="state" role="status">
        <Loader2 :size="16" class="spinning" aria-hidden="true" />
        正在读取…
      </div>
      <div v-else-if="error && !instances.length" class="state state--error" role="alert">
        <span>{{ error }}</span>
        <button type="button" @click="load">重试</button>
      </div>
      <div v-else-if="!instances.length" class="state">没有已移除的 Bot。</div>
      <template v-else>
        <p v-if="error" class="error-note" role="alert">{{ error }}</p>
        <ul class="archive-list">
          <li v-for="instance in instances" :key="instance.instance_id">
            <BotAvatar :avatar="instance.display?.avatar" :name="nameOf(instance)" :size="36" />
            <div class="copy">
              <strong>{{ nameOf(instance) }}</strong>
              <span>{{ instance.bot_slug }} · 历史仍保留</span>
            </div>
            <button
              type="button"
              :disabled="restoringId === instance.instance_id"
              @click="restore(instance)"
            >
              <Loader2
                v-if="restoringId === instance.instance_id"
                :size="14"
                class="spinning"
                aria-hidden="true"
              />
              重新启用
            </button>
          </li>
        </ul>
      </template>
    </div>
  </main>
</template>

<style scoped>
.archive-view {
  min-height: 100%;
  background: var(--gray-0);
  color: var(--gray-1000);
}

.archive-shell {
  width: min(820px, calc(100% - 40px));
  margin: 0 auto;
  padding: 28px 0 72px;
}

.back-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--color-text-secondary);
  font-size: 13px;
  text-decoration: none;
}

header {
  margin: 34px 0 28px;
}

header p {
  margin: 0 0 8px;
  color: var(--color-text-tertiary);
  font-size: 11px;
  letter-spacing: 0.1em;
}

header h1 {
  margin: 0;
  font-size: 24px;
  font-weight: 600;
  line-height: 1.3;
}

header span {
  display: block;
  margin-top: 12px;
  color: var(--color-text-secondary);
  font-size: 13px;
  line-height: 1.7;
}

.archive-list {
  display: grid;
  gap: 10px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.archive-list li {
  display: flex;
  align-items: center;
  gap: 12px;
  border: 1px solid var(--gray-200);
  border-radius: 10px;
  padding: 14px;
}

.copy {
  display: grid;
  flex: 1;
  gap: 3px;
}

.copy strong {
  font-size: 14px;
}

.copy span {
  color: var(--color-text-tertiary);
  font-size: 12px;
}

.archive-list button,
.state button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--gray-300);
  border-radius: 8px;
  background: var(--gray-0);
  color: var(--gray-800);
  cursor: pointer;
  font: inherit;
  padding: 7px 12px;
}

.state {
  display: flex;
  min-height: 220px;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--color-text-secondary);
  font-size: 13px;
}

.state--error,
.error-note {
  color: var(--color-error-700);
}

.error-note {
  font-size: 12px;
}

.spinning {
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
