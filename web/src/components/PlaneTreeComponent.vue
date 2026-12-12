<template>
  <div class="plane-tree">
    <div class="plane-tree-header">
      <div class="plane-tree-scopes" role="tablist" aria-label="科研空间范围">
        <button
          v-for="option in PLANE_SCOPE_OPTIONS"
          :key="option.value"
          type="button"
          class="plane-tree-scope"
          :class="{ active: scope === option.value }"
          role="tab"
          :aria-selected="scope === option.value"
          @click="emit('update:scope', option.value)"
        >
          {{ option.label }}
        </button>
      </div>
      <button
        type="button"
        class="plane-tree-refresh"
        title="刷新科研空间"
        aria-label="刷新科研空间"
        @click="emit('refresh')"
      >
        <RefreshCw :size="14" />
      </button>
    </div>

    <div class="plane-tree-meta">
      <span v-if="version">版本 v{{ version }}</span>
      <span v-if="syncTime">同步 {{ syncTime }}</span>
      <span v-if="stale" class="plane-tree-stale">数据已更新，已显示最新快照</span>
    </div>

    <div v-if="loading" class="plane-tree-empty">正在加载科研空间...</div>
    <div v-else-if="error" class="plane-tree-empty plane-tree-error">
      <div>{{ error }}</div>
      <a-button type="link" size="small" @click="emit('refresh')">重试</a-button>
    </div>
    <div v-else-if="!treeData.length" class="plane-tree-empty">当前范围没有可见课题</div>
    <div v-else class="plane-tree-body">
      <FileTreeComponent
        v-model:selectedKeys="selectedKeys"
        v-model:expandedKeys="expandedKeys"
        :tree-data="treeData"
        :show-icon="true"
        :show-switcher="true"
        :use-file-icons="false"
        @select="handleSelect"
      >
        <template #icon="{ node }">
          <component :is="nodeIcon(node.planeNode)" :size="15" class="plane-node-icon" />
        </template>
        <template #title="{ node }">
          <div class="plane-node-title">
            <span class="plane-node-name" :title="node.title">{{ node.title }}</span>
            <span v-if="nodeTypeLabel(node.planeNode)" class="plane-node-type">
              {{ nodeTypeLabel(node.planeNode) }}
            </span>
            <span v-if="readiness(node.planeNode)" class="plane-node-readiness">
              {{ readiness(node.planeNode) }}
            </span>
            <button
              v-if="isPlaneAssetNode(node.planeNode)"
              type="button"
              class="plane-node-quote"
              title="带入对话"
              aria-label="带入对话"
              @click.stop="emit('select-node', node.planeNode)"
            >
              <Quote :size="14" />
            </button>
          </div>
        </template>
      </FileTreeComponent>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import {
  Building2,
  Calendar,
  Database,
  FileOutput,
  FileText,
  FlaskConical,
  GitBranch,
  Link,
  ListChecks,
  Quote,
  RefreshCw,
  Upload,
  Users
} from '@lucide/vue'
import FileTreeComponent from '@/components/FileTreeComponent.vue'
import {
  PLANE_NODE_TYPE_LABELS,
  PLANE_SCOPE_OPTIONS,
  isPlaneAssetNode
} from '@/utils/planeTree'

const props = defineProps({
  treeData: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  version: { type: [Number, String], default: null },
  generatedAt: { type: String, default: '' },
  stale: { type: Boolean, default: false },
  scope: { type: String, default: 'mine' },
  resetKey: { type: String, default: '' }
})

const emit = defineEmits(['refresh', 'update:scope', 'select-node'])

const selectedKeys = ref([])
const expandedKeys = ref([])

watch(
  () => props.scope,
  () => {
    selectedKeys.value = []
    expandedKeys.value = []
  }
)

watch(
  () => props.resetKey,
  () => {
    selectedKeys.value = []
    expandedKeys.value = []
  }
)

const syncTime = computed(() => {
  if (!props.generatedAt) return ''
  const date = new Date(props.generatedAt)
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString()
})

const nodeIcon = (node) => {
  switch (String(node?.type || '').toUpperCase()) {
    case 'STUDENT':
      return Users
    case 'CHAIN':
      return GitBranch
    case 'STAGE':
      return ListChecks
    case 'EXPERIMENT':
      return FlaskConical
    case 'RESERVATION':
      return Calendar
    case 'DATA_PRODUCT':
      return FileOutput
    case 'STAGE_MATERIAL':
    case 'CHAIN_UPLOAD':
      return FileText
    case 'EXTERNAL_ASSET':
      return Link
    case 'ASSET':
      return Database
    case 'WORKSPACE':
    case 'ORG_UNIT':
      return Building2
    default:
      return Upload
  }
}

const nodeTypeLabel = (node) =>
  PLANE_NODE_TYPE_LABELS[String(node?.type || '').toUpperCase()] || ''

const readiness = (node) => String(node?.data?.readiness || '')

const handleSelect = (_keys, info) => {
  const data = info?.node?.data || info?.node
  const node = data?.planeNode || data
  if (node) emit('select-node', node)
}
</script>

<style scoped lang="less">
.plane-tree {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.plane-tree-header {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 2px;
}

.plane-tree-scopes {
  display: flex;
  gap: 2px;
  padding: 2px;
  border-radius: 6px;
  background: var(--gray-50);
}

.plane-tree-scope {
  border: 0;
  background: transparent;
  color: var(--gray-700);
  font-size: 12px;
  line-height: 22px;
  padding: 0 8px;
  border-radius: 4px;
  cursor: pointer;
}

.plane-tree-scope.active {
  background: var(--surface-1);
  color: var(--color-primary-700);
  font-weight: 600;
}

.plane-tree-refresh {
  margin-left: auto;
  border: 0;
  background: transparent;
  color: var(--gray-700);
  cursor: pointer;
  padding: 4px;
  border-radius: 4px;
}

.plane-tree-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 0 10px 4px;
  color: var(--gray-500);
  font-size: 11px;
}

.plane-tree-stale {
  color: var(--color-warning-700);
}

.plane-tree-empty {
  padding: 24px 12px;
  color: var(--gray-500);
  font-size: 12px;
  text-align: center;
}

.plane-tree-error {
  color: var(--color-error-700);
}

.plane-tree-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}

.plane-node-title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.plane-node-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plane-node-type,
.plane-node-readiness {
  flex: none;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--gray-600);
  font-size: 10px;
  line-height: 16px;
}

.plane-node-readiness {
  background: var(--color-info-10);
  color: var(--color-info-700);
}

.plane-node-icon {
  color: var(--gray-600);
}

.plane-node-quote {
  border: 0;
  background: transparent;
  color: var(--gray-600);
  cursor: pointer;
  padding: 2px;
  border-radius: 4px;
}
</style>
