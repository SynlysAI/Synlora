<template>
  <div class="plane-tree" :class="{ 'is-compact': compact }">
    <div class="plane-tree-header">
      <div v-if="scopes.length > 1" class="plane-tree-scopes" role="tablist" aria-label="科研空间范围">
        <button
          v-for="option in scopes"
          :key="option.value"
          type="button"
          class="plane-tree-scope"
          :class="{ active: scope === option.value }"
          :title="planeScopeHint(option.value, option.label)"
          role="tab"
          :aria-selected="scope === option.value"
          @click="changeScope(option.value)"
        >
          {{ option.label }}
          <span v-if="option.count !== undefined" class="plane-tree-scope-count">{{ option.count }}</span>
        </button>
      </div>
      <div v-else class="plane-tree-heading">
        {{ scopes.length > 0 ? `${scopes[0].label}课题` : '科研空间' }}
        <span v-if="scopeCount !== null" class="plane-tree-heading-count">{{ scopeCount }}</span>
      </div>
      <div class="plane-tree-actions">
        <button
          v-if="referenceEnabled && hasReferenceableNodes"
          type="button"
          class="plane-tree-action"
          :class="{ 'is-active': batchMode }"
          :title="batchMode ? '退出批量引用' : '批量引用'"
          :aria-label="batchMode ? '退出批量引用' : '批量引用'"
          :aria-pressed="batchMode"
          @click="toggleBatchMode"
        >
          <ListChecks :size="14" />
        </button>
        <input
          v-if="searchable && searchOpen"
          ref="searchInputRef"
          v-model="query"
          type="search"
          class="plane-tree-search"
          placeholder="搜索课题、小组、负责人或文件"
          aria-label="搜索科研空间"
          @keyup.esc="clearSearch"
        />
        <button
          v-if="searchable"
          type="button"
          class="plane-tree-action"
          :class="{ 'is-active': searchOpen }"
          title="搜索科研空间"
          aria-label="搜索科研空间"
          :aria-expanded="searchOpen"
          @click="toggleSearch"
        >
          <Search :size="14" />
        </button>
        <button
          type="button"
          class="plane-tree-action"
          :title="syncTitle || '刷新科研空间'"
          aria-label="刷新科研空间"
          @click="store.refresh({ uid })"
        >
          <RefreshCw :size="14" :class="{ 'is-spinning': loading }" />
        </button>
      </div>
    </div>

    <div v-if="syncLine || activeScopeHint" class="plane-tree-subline">
      <span v-if="activeScopeHint" class="plane-tree-scope-hint">
        {{ activeScopeLabel }} · {{ activeScopeHint }}
      </span>
      <a-popover v-if="scopes.length" placement="bottomLeft" trigger="click">
        <template #content>
          <div class="plane-scope-help">
            <div class="plane-scope-help-title">范围说明</div>
            <div v-for="item in scopeHelpItems" :key="item.label" class="plane-scope-help-row">
              <b>{{ item.label }}</b>
              <span>{{ item.hint }}</span>
            </div>
          </div>
        </template>
        <button type="button" class="plane-tree-info" aria-label="查看范围说明">
          <Info :size="13" />
        </button>
      </a-popover>
      <span class="plane-tree-subline-spacer"></span>
      <span v-if="syncLine">{{ syncLine }}</span>
      <span v-if="stale" class="plane-tree-stale">已显示最新快照</span>
      <button
        v-if="pendingStageCount > 0"
        type="button"
        class="plane-tree-link"
        title="没有材料且状态为未开始的阶段"
        @click="togglePendingStages"
      >
        {{ store.showPendingStages ? '隐藏未开始阶段' : `显示未开始阶段 (${pendingStageCount})` }}
      </button>
      <button
        v-if="emptyChainCount > 0"
        type="button"
        class="plane-tree-link"
        title="没有已开始阶段或数据文件的课题"
        @click="toggleEmptyChains"
      >
        {{ store.showEmptyChains ? '隐藏空课题' : `显示空课题 (${emptyChainCount})` }}
      </button>
    </div>

    <div v-if="error && !hasData" class="plane-tree-empty plane-tree-error" role="alert">
      <div>{{ error }}</div>
      <a-button type="link" size="small" @click="store.refresh({ uid })">重试</a-button>
    </div>
    <div v-else-if="loading && !hasData" class="plane-tree-empty">正在加载科研空间...</div>
    <div v-else-if="!treeData.length" class="plane-tree-empty">
      <template v-if="!query && hiddenContentText">
        <div>{{ hiddenContentText }}</div>
        <a-button type="link" size="small" @click="showAllHidden">显示全部</a-button>
      </template>
      <template v-else>{{ query ? '没有匹配的课题或文件' : scopeEmptyText }}</template>
    </div>
    <div v-else class="plane-tree-body">
      <!-- 刷新失败时保留上一次的树，只在顶部提示，避免整棵树消失。 -->
      <div v-if="error" class="plane-tree-banner" role="alert">
        <span>{{ error }}</span>
        <a-button type="link" size="small" @click="store.refresh({ uid })">重试</a-button>
      </div>
      <FileTreeComponent
        v-model:selectedKeys="selectedKeys"
        v-model:expandedKeys="expandedKeys"
        :tree-data="treeData"
        :show-icon="true"
        :show-switcher="true"
        :use-file-icons="false"
        density="compact"
        @select="handleSelect"
      >
        <template #icon="{ node }">
          <component :is="nodeIcon(node)" :size="15" class="plane-node-icon" />
        </template>
        <template #title="{ node }">
          <div class="plane-node" :class="`plane-node--${node.kind || 'node'}`">
            <input
              v-if="batchMode && referenceEnabled && planeNodeMention(node.planeNode)"
              type="checkbox"
              class="plane-node-check"
              :checked="isChecked(node.key)"
              :aria-label="`选择 ${node.title}`"
              @click.stop
              @change.stop="toggleChecked(node)"
            />
            <span class="plane-node-name" :title="node.title">{{ node.title }}</span>
            <span
              v-if="planeNodeMeta(node, { compact })"
              class="plane-node-meta"
              :class="`tone-${planeNodeMeta(node, { compact }).tone}`"
              :title="planeNodeMeta(node, { compact }).title"
            >
              <i v-if="planeNodeMeta(node, { compact }).dot" class="plane-node-dot"></i>
              <span v-if="planeNodeMeta(node, { compact }).label">{{
                planeNodeMeta(node, { compact }).label
              }}</span>
            </span>
            <button
              v-if="referenceEnabled && !batchMode && planeNodeMention(node.planeNode)"
              type="button"
              class="plane-node-quote"
              title="带入对话"
              aria-label="带入对话"
              @click.stop="emit('quote-node', node.planeNode)"
            >
              <Quote :size="13" />
            </button>
            <button
              v-if="referenceEnabled && isPlanePreviewableNode(node.planeNode)"
              type="button"
              class="plane-node-preview-action"
              title="预览"
              :aria-label="`预览 ${node.title}`"
              @click.stop="emit('preview-node', node.planeNode)"
            >
              <Eye :size="13" />
            </button>
          </div>
        </template>
      </FileTreeComponent>
    </div>
    <div v-if="batchMode" class="plane-tree-batch-bar" role="toolbar" aria-label="批量引用操作">
      <span class="plane-tree-batch-count">已选 {{ count }} 项</span>
      <a-button type="primary" size="small" :disabled="count === 0" @click="quoteChecked">引用选中项</a-button>
      <a-button size="small" @click="exitBatch">取消</a-button>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, ref, watch } from 'vue'
import {
  Building2,
  Calendar,
  Database,
  Eye,
  FileOutput,
  FileText,
  FlaskConical,
  FolderOpen,
  GitBranch,
  Info,
  Link,
  ListChecks,
  Quote,
  RefreshCw,
  Search,
  Upload,
  Users
} from '@lucide/vue'
import FileTreeComponent from '@/components/FileTreeComponent.vue'
import { useConfigStore } from '@/stores/config'
import { useResearchSpaceStore } from '@/stores/researchSpace'
import { usePlaneTreeBatch } from '@/composables/usePlaneTreeBatch'
import {
  countEmptyChains,
  countPendingStages,
  buildResearchTree,
  filterResearchTree,
  isPlanePreviewableNode,
  planeNodeMention,
  planeNodeMeta,
  planeScopeHint,
  planeScopeShortHint
} from '@/utils/planeTree'

const props = defineProps({
  /** 用于记住该用户上次选择的范围。 */
  uid: { type: String, default: '' },
  /** 对话右侧栏等窄容器：隐藏文件行的就绪度文字，只留状态点。 */
  compact: { type: Boolean, default: false },
  searchable: { type: Boolean, default: true }
})

// 选中行只用于查看详情；只有明确的「带入对话」按钮才把引用写进输入框。
const emit = defineEmits(['select-node', 'quote-node', 'quote-nodes', 'preview-node'])

const store = useResearchSpaceStore()
const configStore = useConfigStore()
const referenceEnabled = computed(() => Boolean(configStore.config?.plane_data_reference_enabled))
const { batchMode, count, isChecked, toggle, enter, exit, collect } = usePlaneTreeBatch()

const query = ref('')
const searchOpen = ref(false)
const searchInputRef = ref(null)
const selectedKeys = ref([])
const expandedKeys = ref([])

const scopes = computed(() => store.scopes)
const scope = computed(() => store.scope || 'mine')
const loading = computed(() => store.loading)
const error = computed(() => store.error)
const stale = computed(() => store.stale)
const hasData = computed(() => store.hasData)
const hasReferenceableNodes = computed(() => store.nodes.some((node) => planeNodeMention(node)))

// 搜索时临时包含已隐藏内容，避免搜不到空课题或未开始阶段。
const fullTree = computed(() =>
  buildResearchTree(store.nodes, {
    scope: scope.value,
    showPendingStages: store.showPendingStages || Boolean(query.value),
    showEmptyChains: store.showEmptyChains || Boolean(query.value)
  })
)
const filtered = computed(() => (query.value ? filterResearchTree(fullTree.value, query.value) : { tree: fullTree.value, expandKeys: [] }))
const treeData = computed(() => filtered.value.tree)

const activeScope = computed(
  () => scopes.value.find((item) => item.value === scope.value) || scopes.value[0] || null
)
const activeScopeLabel = computed(() => activeScope.value?.label || '科研空间')
const activeScopeHint = computed(() => (scopes.value.length ? planeScopeShortHint(scope.value) : ''))
const scopeHelpItems = computed(() =>
  scopes.value.map((item) => ({ label: item.label, hint: planeScopeHint(item.value, item.label) }))
)

const chainCount = computed(() => {
  const count = (list) =>
    (list || []).reduce(
      (total, node) => total + (node.kind === 'chain' ? 1 : 0) + count(node.children),
      0
    )
  return count(fullTree.value)
})
const scopeCount = computed(() => activeScope.value?.count ?? chainCount.value)

// 从原始节点计数：开关打开后树里的包装节点会消失，但计数必须保持稳定。
const pendingStageCount = computed(() => countPendingStages(store.nodes))
const emptyChainCount = computed(() => countEmptyChains(store.nodes))
const hiddenContentText = computed(() => {
  const parts = []
  if (!store.showPendingStages && pendingStageCount.value > 0) {
    parts.push(`${pendingStageCount.value} 个未开始阶段`)
  }
  if (!store.showEmptyChains && emptyChainCount.value > 0) parts.push(`${emptyChainCount.value} 个空课题`)
  return parts.length ? `已隐藏 ${parts.join('、')}` : ''
})

const syncTime = computed(() => {
  const raw = store.raw?.generated_at
  if (!raw) return ''
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return ''
  return `已同步 ${date.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}`
})
const syncLine = computed(() => (hasData.value ? syncTime.value || '已同步' : ''))
const syncTitle = computed(() => {
  const version = store.raw?.tree_version
  return [version ? `快照 v${version}` : '', store.raw?.generated_at || ''].filter(Boolean).join(' · ')
})

const scopeEmptyText = computed(() => {
  const label = scopes.value.find((item) => item.value === scope.value)?.label || '当前范围'
  if (scope.value === 'mentoring') return `${label}：还没有学生课题`
  if (scope.value === 'group') return `${label}：还没有可见课题`
  return `${label}：你名下还没有课题`
})

const nodeIcon = (node) => {
  switch (String(node?.planeNode?.type || '').toUpperCase()) {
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
    case 'EXPERIMENT_ATTACHMENT':
      return FileText
    case 'EXTERNAL_ASSET':
      return Link
    case 'ASSET':
      return Database
    case 'WORKSPACE':
    case 'ORG_UNIT':
      return Building2
    default:
      switch (node?.kind) {
        case 'division':
          return Building2
        case 'team':
          return Users
        case 'group':
          return node.groupType === 'experiments' ? FlaskConical : FolderOpen
        default:
          return Upload
      }
  }
}

const rootKeys = (tree) => (tree || []).map((node) => node.key)
/** 默认展开板块与小组；没有分组时退回展开根节点。 */
const defaultExpandedKeys = (tree) => {
  const keys = []
  const walk = (list) => {
    for (const node of list || []) {
      if (node.kind === 'division' || node.kind === 'team') {
        keys.push(node.key)
        walk(node.children)
      }
    }
  }
  walk(tree)
  return keys.length ? keys : rootKeys(tree)
}

watch(
  () => store.scope,
  () => {
    selectedKeys.value = []
    expandedKeys.value = defaultExpandedKeys(fullTree.value)
    exit()
  }
)

// 首次拿到数据时展开板块与小组；日常刷新保留用户展开状态。
const initialized = ref(false)
watch(
  fullTree,
  (tree) => {
    if (initialized.value || !tree.length) return
    expandedKeys.value = defaultExpandedKeys(tree)
    initialized.value = true
  },
  { immediate: true }
)

// 刷新后原选中可能已不在可见范围：清空并退出批量模式。
watch(
  () => store.fetchedAt,
  () => exit()
)

// 搜索时展开所有命中路径；清空搜索后回到只展开根节点。日常刷新不重置用户的展开状态。
watch(query, (value, previous) => {
  if (value) {
    expandedKeys.value = [...new Set([...rootKeys(treeData.value), ...filtered.value.expandKeys])]
  } else if (previous) {
    expandedKeys.value = defaultExpandedKeys(fullTree.value)
  }
})
watch(
  () => filtered.value.expandKeys,
  (keys) => {
    if (query.value) expandedKeys.value = [...new Set([...rootKeys(treeData.value), ...keys])]
  }
)

const changeScope = (value) => {
  if (value === scope.value) return
  query.value = ''
  void store.setScope(value, { uid: props.uid })
}

const toggleSearch = async () => {
  searchOpen.value = !searchOpen.value
  if (searchOpen.value) {
    await nextTick()
    searchInputRef.value?.focus?.()
  } else {
    clearSearch()
  }
}

const clearSearch = () => {
  query.value = ''
}

const togglePendingStages = () => {
  store.showPendingStages = !store.showPendingStages
}

const toggleEmptyChains = () => {
  store.showEmptyChains = !store.showEmptyChains
}

const showAllHidden = () => {
  if (pendingStageCount.value > 0) store.showPendingStages = true
  if (emptyChainCount.value > 0) store.showEmptyChains = true
}

const toggleBatchMode = () => {
  if (batchMode.value) exit()
  else enter()
}

const toggleChecked = (node) => {
  toggle(node.planeNode)
}

const quoteChecked = () => {
  const nodes = collect()
  if (!nodes.length) return
  emit('quote-nodes', nodes)
  exit()
}

const exitBatch = () => exit()

const handleSelect = (_keys, info) => {
  // 板块、小组与空内容是展示用的包装节点，没有详情，也不触发选中。
  const data = info?.node?.data || info?.node
  if (data?.planeNode) {
    emit('select-node', data.planeNode)
    return
  }
  selectedKeys.value = []
}
</script>

<style scoped lang="less">
.plane-tree {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  font-size: 13px;
}

.plane-tree-header {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 30px;
  padding: 4px 8px 2px;
}

.plane-tree-scopes {
  display: flex;
  gap: 2px;
  min-width: 0;
  overflow-x: auto;
  padding: 2px;
  border-radius: 6px;
  background: var(--gray-50);
  scrollbar-width: none;
}

.plane-tree-scopes::-webkit-scrollbar {
  display: none;
}

.plane-tree-scope {
  padding: 0 8px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--gray-700);
  font-size: 12px;
  line-height: 22px;
  white-space: nowrap;
  cursor: pointer;

  &:hover {
    color: var(--gray-2000);
  }

  &.active {
    background: var(--surface-1);
    color: var(--color-primary-700);
    font-weight: 600;
  }
}

.plane-tree-scope-count {
  margin-left: 4px;
  color: var(--gray-500);
  font-size: 11px;
  font-weight: 400;
}

.plane-tree-scope.active .plane-tree-scope-count {
  color: var(--color-primary-700);
}

.plane-tree-heading {
  min-width: 0;
  overflow: hidden;
  color: var(--gray-900);
  font-size: 13px;
  font-weight: 600;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plane-tree-heading-count {
  margin-left: 6px;
  color: var(--gray-500);
  font-size: 12px;
  font-weight: 400;
}

.plane-tree-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  margin-left: auto;
}

.plane-tree-search {
  width: 168px;
  height: 24px;
  padding: 0 8px;
  border: 1px solid var(--gray-200);
  border-radius: 6px;
  background: var(--gray-0);
  color: var(--gray-900);
  font-size: 12px;
  outline: none;

  &:focus {
    border-color: var(--color-primary-500);
  }
}

.plane-tree-action {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--gray-600);
  cursor: pointer;

  &:hover,
  &.is-active {
    background: var(--gray-100);
    color: var(--gray-900);
  }
}

.plane-tree-subline {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
  padding: 0 10px 2px;
  color: var(--gray-500);
  font-size: 11px;
  line-height: 18px;
}

.plane-tree-scope-hint {
  min-width: 0;
  line-height: 18px;
}

.plane-tree-subline-spacer {
  flex: 1;
}

.plane-tree-info {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  padding: 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--gray-500);
  cursor: pointer;

  &:hover {
    background: var(--gray-100);
    color: var(--color-primary-700);
  }
}

.plane-tree-stale {
  color: var(--color-warning-700);
}

.plane-tree-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--color-primary-700);
  font-size: 11px;
  line-height: 18px;
  cursor: pointer;

  &:hover {
    text-decoration: underline;
  }
}

.plane-tree-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin: 0 8px 4px;
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--color-error-10, var(--gray-100));
  color: var(--color-error-700);
  font-size: 12px;
}

/* 窄面板：搜索框更短，标题与范围 tab 同字号。 */
.plane-tree.is-compact .plane-tree-search {
  width: 128px;
}

.plane-tree.is-compact .plane-tree-heading {
  font-size: 12.5px;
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

.is-spinning {
  animation: plane-tree-spin 0.9s linear infinite;
}

@keyframes plane-tree-spin {
  to {
    transform: rotate(360deg);
  }
}

.plane-node {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  width: 100%;
  font-size: 13px;
  line-height: 20px;
}

.plane-node-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--gray-800);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plane-node--chain .plane-node-name,
.plane-node--workspace .plane-node-name,
.plane-node--division .plane-node-name {
  color: var(--gray-900);
  font-weight: 600;
}

.plane-node--team .plane-node-name {
  color: var(--gray-800);
  font-weight: 500;
}

.plane-node--group .plane-node-name {
  color: var(--gray-700);
}

.plane-node--team .plane-node-icon,
.plane-node--group .plane-node-icon {
  color: var(--gray-500);
}

.plane-node-meta {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 4px;
  max-width: 50%;
  overflow: hidden;
  color: var(--gray-500);
  font-size: 11px;
  line-height: 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.plane-node-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}

.plane-node-meta.tone-blue {
  color: var(--color-info-700);
}

.plane-node-meta.tone-teal {
  color: var(--color-success-700);
}

.plane-node-meta.tone-amber {
  color: var(--color-warning-700);
}

.plane-node-meta.tone-red {
  color: var(--color-error-700);
}

.plane-node-meta.tone-green {
  color: var(--color-success-700);
}

.plane-node-quote {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--gray-600);
  opacity: 0;
  cursor: pointer;
  transition: opacity 0.12s ease;

  &:hover {
    background: var(--gray-100);
    color: var(--color-primary-700);
  }
}

.plane-node-preview-action {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--gray-600);
  opacity: 0;
  cursor: pointer;
  transition: opacity 0.12s ease;

  &:hover {
    background: var(--gray-100);
    color: var(--color-primary-700);
  }
}

.plane-node-check {
  flex: none;
  width: 14px;
  height: 14px;
  margin: 0;
  accent-color: var(--color-primary-600);
  cursor: pointer;
}

.plane-tree :deep(.ant-tree-treenode:hover) .plane-node-quote,
.plane-tree :deep(.ant-tree-treenode-selected) .plane-node-quote,
.plane-tree :deep(.ant-tree-treenode:hover) .plane-node-preview-action,
.plane-tree :deep(.ant-tree-treenode-selected) .plane-node-preview-action,
.plane-node-quote:focus-visible,
.plane-node-preview-action:focus-visible {
  opacity: 1;
}

.plane-tree-batch-bar {
  display: flex;
  flex: none;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-top: 1px solid var(--gray-100);
  background: var(--gray-50);
}

.plane-tree-batch-count {
  flex: 1;
  color: var(--gray-600);
  font-size: 12px;
}
</style>

<style lang="less">
/* 弹层渲染在 body 下，scoped 样式作用不到。 */
.plane-scope-help {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 260px;
  font-size: 12px;
  line-height: 18px;
}

.plane-scope-help-title {
  color: var(--gray-900);
  font-weight: 600;
}

.plane-scope-help-row {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  gap: 8px;
}

.plane-scope-help-row b {
  color: var(--gray-800);
  font-weight: 500;
}

.plane-scope-help-row span {
  color: var(--gray-600);
}
</style>
