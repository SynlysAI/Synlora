<template>
  <div class="research-space">
    <div v-if="!configReady" class="research-space-empty">正在加载科研空间配置...</div>
    <div v-else-if="!enabled" class="research-space-empty">
      科研空间未启用，请联系管理员开启 PLANE_WORKSPACE_TREE_ENABLED。
    </div>
    <div v-else class="research-space-body">
      <div class="research-space-tree">
        <PlaneTreeComponent
          :tree-data="treeData"
          :loading="loading"
          :error="error"
          :version="raw?.tree_version"
          :generated-at="raw?.generated_at"
          :stale="stale"
          :scope="scope"
          @refresh="loadTree({ force: true })"
          @update:scope="setScope"
          @select-node="selectNode"
        />
      </div>

      <aside class="research-space-detail">
        <template v-if="selectedNode">
          <div class="detail-heading">
            <span class="detail-type">{{ nodeTypeLabel(selectedNode) || '节点' }}</span>
            <span v-if="nodeReadiness(selectedNode)" class="detail-readiness">
              {{ nodeReadiness(selectedNode) }}
            </span>
          </div>
          <h3 class="detail-title" :title="selectedNode.label">{{ selectedNode.label }}</h3>
          <dl class="detail-list">
            <template v-for="item in detailItems" :key="item.label">
              <dt>{{ item.label }}</dt>
              <dd :title="item.value">{{ item.value || '—' }}</dd>
            </template>
          </dl>
          <div v-if="isAssetNode" class="detail-actions">
            <a-button type="primary" size="small" @click="copyReference">
              <template #icon><Copy :size="13" /></template>
              复制引用
            </a-button>
            <a-button size="small" @click="goToChat">
              <template #icon><MessageSquare :size="13" /></template>
              去对话引用
            </a-button>
          </div>
          <p v-else class="detail-hint">该节点不是数据资产，无法作为数据引用。</p>
        </template>
        <div v-else class="detail-empty">
          <Database :size="22" />
          <p>在左侧选择节点，查看详情或复制数据引用。</p>
        </div>
      </aside>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { Copy, Database, MessageSquare } from '@lucide/vue'
import PlaneTreeComponent from '@/components/PlaneTreeComponent.vue'
import { planeApi } from '@/apis/plane_api'
import { useConfigStore } from '@/stores/config'
import { copyTextToClipboard } from '@/utils/clipboard'
import {
  PLANE_NODE_TYPE_LABELS,
  buildPlaneTree,
  formatPlaneDataMention,
  isPlaneAssetNode
} from '@/utils/planeTree'

const route = useRoute()
const router = useRouter()
const configStore = useConfigStore()

const enabled = computed(() => Boolean(configStore.config?.plane_workspace_tree_enabled))
const configReady = computed(() => Object.keys(configStore.config || {}).length > 0)

const treeData = ref([])
const raw = ref(null)
const loading = ref(false)
const error = ref('')
const stale = ref(false)
const scope = ref('mine')
const selectedNode = ref(null)
let generation = 0

const nodeTypeLabel = (node) =>
  PLANE_NODE_TYPE_LABELS[String(node?.type || '').toUpperCase()] || ''
const nodeReadiness = (node) => String(node?.data?.readiness || '')
const isAssetNode = computed(() => isPlaneAssetNode(selectedNode.value))

const detailItems = computed(() => {
  const node = selectedNode.value
  if (!node) return []
  const data = node.data || {}
  return [
    { label: '节点 ID', value: node.node_id || '' },
    { label: '资产 ID', value: data.asset_id || data.logical_asset_id || '' },
    { label: '版本', value: data.version ?? data.revision_number ?? '' },
    { label: '就绪度', value: nodeReadiness(node) },
    { label: '对象 ID', value: node.plane_object?.id || '' }
  ].filter((item) => item.value !== '' || ['节点 ID', '资产 ID', '版本'].includes(item.label))
})

const loadTree = async ({ force = false } = {}) => {
  if (!enabled.value) return
  const current = ++generation
  loading.value = true
  error.value = ''
  try {
    const payload = await planeApi.getResearchSpaceTree({
      scope: scope.value,
      treeVersion: force ? null : raw.value?.tree_version || null,
      refresh: force
    })
    if (current !== generation) return
    raw.value = payload
    treeData.value = buildPlaneTree(payload?.nodes || [])
    stale.value = Boolean(payload?.stale)
    selectedNode.value = null
  } catch (err) {
    if (current !== generation) return
    error.value = err?.detail?.message || err?.message || '科研空间加载失败'
  } finally {
    if (current === generation) loading.value = false
  }
}

const setScope = (nextScope) => {
  if (!['mine', 'mentoring', 'group'].includes(nextScope) || nextScope === scope.value) return
  scope.value = nextScope
  treeData.value = []
  raw.value = null
  stale.value = false
  selectedNode.value = null
  void loadTree({ force: true })
}

const selectNode = (node) => {
  selectedNode.value = node || null
}

const copyReference = async () => {
  if (!isAssetNode.value) return
  await copyTextToClipboard(formatPlaneDataMention(selectedNode.value))
  message.success('已复制数据引用')
}

const goToChat = () => {
  if (!isAssetNode.value) return
  const mention = formatPlaneDataMention(selectedNode.value)
  const query = { ...route.query, prefill: mention }
  void router.push({ name: 'AgentComp', query })
}

onMounted(() => {
  if (!configReady.value) void configStore.refreshConfig()
  void loadTree({ force: true })
})

watch([configReady, enabled], ([ready, isEnabled]) => {
  if (ready && isEnabled && !treeData.value.length && !loading.value) {
    void loadTree({ force: true })
  }
})
</script>

<style scoped lang="less">
.research-space {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.research-space-body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.research-space-tree {
  flex: 1;
  min-width: 0;
  min-height: 0;
}

.research-space-detail {
  flex: none;
  width: 320px;
  padding: 16px;
  border-left: 1px solid var(--gray-200);
  overflow: auto;
}

.research-space-empty,
.detail-empty {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  color: var(--gray-500);
  font-size: 13px;
  text-align: center;
}

.detail-heading {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.detail-type,
.detail-readiness {
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--gray-600);
  font-size: 11px;
}

.detail-readiness {
  background: var(--color-info-10);
  color: var(--color-info-700);
}

.detail-title {
  margin: 0 0 12px;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  word-break: break-word;
}

.detail-list {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr);
  gap: 6px 10px;
  margin: 0 0 16px;
  font-size: 12px;
}

.detail-list dt {
  color: var(--gray-500);
}

.detail-list dd {
  margin: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--gray-800);
}

.detail-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.detail-hint {
  margin: 0;
  color: var(--gray-500);
  font-size: 12px;
}
</style>
