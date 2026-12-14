<template>
  <div class="research-space">
    <div v-if="!configReady" class="research-space-empty">正在加载科研空间配置...</div>
    <div v-else-if="!enabled" class="research-space-empty">
      科研空间未启用，请联系管理员开启 PLANE_WORKSPACE_TREE_ENABLED。
    </div>
    <div v-else ref="bodyRef" class="research-space-body" :class="{ 'is-compact': isCompact }">
      <div ref="treeRef" class="research-space-tree" tabindex="-1" :inert="compactDetailOpen">
        <PlaneTreeComponent
          :uid="userStore.uid"
          @select-node="selectNode"
          @quote-node="quoteNode"
          @quote-nodes="quoteNodes"
          @preview-node="openPreviewModal"
        />
      </div>

      <aside
        v-if="selectedNode"
        class="research-space-detail"
        :class="{ 'is-resizing': isDetailResizing }"
        :style="detailStyle"
        @keydown.esc="isCompact && selectNode(null)"
      >
        <div
          v-if="!isCompact"
          class="detail-resizer"
          role="separator"
          aria-label="调整文档区宽度"
          aria-orientation="vertical"
          :aria-valuenow="detailWidthPercent"
          aria-valuemin="30"
          aria-valuemax="80"
          tabindex="0"
          @pointerdown="startDetailResize"
          @keydown="resizeDetailWithKeyboard"
        ></div>
        <template v-if="selectedNode">
          <header class="detail-header">
            <div class="detail-heading">
              <span class="detail-type">{{ nodeTypeLabel(selectedNode) }}</span>
              <span v-if="statusBadge" class="detail-badge" :class="`tone-${statusBadge.tone}`">
                {{ statusBadge.label }}
              </span>
              <span class="detail-actions">
                <a-button
                  v-if="isCompact"
                  ref="detailBack"
                  type="text"
                  aria-label="返回文件列表"
                  title="返回文件列表"
                  @click="selectNode(null)"
                >
                  <template #icon><ArrowLeft :size="18" /></template>
                </a-button>
                <a-button v-if="mention" type="primary" size="small" @click="copyReference">
                  <template #icon><Copy :size="13" /></template>
                  {{ isDataNode ? '复制引用' : '复制范围引用' }}
                </a-button>
                <a-button v-if="mention" size="small" @click="goToChat">
                  <template #icon><MessageSquare :size="13" /></template>
                  去对话引用
                </a-button>
                <a-button
                  v-if="previewEnabled && isPlanePreviewableNode(selectedNode)"
                  size="small"
                  title="放大预览"
                  @click="openPreviewModal(selectedNode)"
                >
                  <template #icon><Maximize2 :size="13" /></template>
                  放大
                </a-button>
                <a-button
                  v-if="planeUrl"
                  type="text"
                  size="small"
                  :href="planeUrl"
                  target="_blank"
                  title="在 Plane 中打开"
                >
                  <template #icon><ExternalLink :size="13" /></template>
                </a-button>
              </span>
            </div>
            <h3 class="detail-title" :title="selectedNode.label">{{ selectedNode.label }}</h3>
            <dl v-if="detailItems.length" class="detail-meta">
              <div v-for="item in detailItems" :key="item.label" class="detail-meta-item">
                <dt>{{ item.label }}</dt>
                <dd :title="item.value">{{ item.value }}</dd>
              </div>
            </dl>
          </header>
        </template>

        <div
          class="detail-body"
          :class="{ 'is-text': !(previewEnabled && isPlanePreviewableNode(selectedNode)) }"
        >
          <PlaneNodePreview
            v-if="previewEnabled && isPlanePreviewableNode(selectedNode)"
            :node="selectedNode"
            :file-name="selectedNode.label"
            :on-not-found="refreshTreeForInlinePreview"
            embedded
            @close="selectNode(null)"
          />
          <p v-else-if="!mention" class="detail-hint">{{ referenceHint }}</p>
          <p v-else class="detail-hint">展开左侧课题或阶段，选择数据文件查看内容。</p>
        </div>
        <details class="detail-technical">
          <summary>技术信息</summary>
          <dl class="detail-list">
            <template v-for="item in technicalItems" :key="item.label">
              <dt>{{ item.label }}</dt>
              <dd :title="item.value">
                <span>{{ item.value }}</span>
                <button
                  type="button"
                  class="detail-copy"
                  title="复制"
                  :aria-label="`复制${item.label}`"
                  @click="copyValue(item.value)"
                >
                  <Copy :size="12" />
                </button>
              </dd>
            </template>
          </dl>
        </details>
      </aside>
    </div>
    <PlaneNodePreviewModal
      :open="Boolean(previewModalNode)"
      :node="previewModalNode"
      :on-not-found="refreshTreeForPreview"
      @close="previewModalNode = null"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { ArrowLeft, Copy, ExternalLink, Maximize2, MessageSquare } from '@lucide/vue'
import { useMediaQuery } from '@vueuse/core'
import { COMPACT_VIEWPORT } from '@/composables/useResponsiveLayout'
import PlaneTreeComponent from '@/components/PlaneTreeComponent.vue'
import PlaneNodePreview from '@/components/workspace/PlaneNodePreview.vue'
import PlaneNodePreviewModal from '@/components/workspace/PlaneNodePreviewModal.vue'
import { useConfigStore } from '@/stores/config'
import { useResearchSpaceStore } from '@/stores/researchSpace'
import { useUserStore } from '@/stores/user'
import { copyTextToClipboard } from '@/utils/clipboard'
import { formatFileSize } from '@/utils/file_utils'
import {
  PLANE_NODE_TYPE_LABELS,
  isPlanePreviewableNode,
  isPlaneAssetNode,
  planeChainUrl,
  planeNodeMention,
  planeNodeTitle,
  planeReadiness,
  planeStageStatus
} from '@/utils/planeTree'

const route = useRoute()
const router = useRouter()
const configStore = useConfigStore()
const userStore = useUserStore()
const researchStore = useResearchSpaceStore()

const enabled = computed(() => Boolean(configStore.config?.plane_workspace_tree_enabled))
const configReady = computed(() => Object.keys(configStore.config || {}).length > 0)
const referenceEnabled = computed(() => Boolean(configStore.config?.plane_data_reference_enabled))
const previewEnabled = referenceEnabled

const selectedNode = ref(null)
const isCompact = useMediaQuery(COMPACT_VIEWPORT)
const compactDetailOpen = computed(() => isCompact.value && Boolean(selectedNode.value))
const treeRef = ref(null)
const detailBack = ref(null)
let detailTrigger = null

watch(compactDetailOpen, (open) => {
  if (open) {
    const focused = document.activeElement
    detailTrigger = treeRef.value?.contains(focused) ? focused : null
  }
  void nextTick(() => {
    if (open !== compactDetailOpen.value) return
    if (open) {
      detailBack.value?.$el?.focus({ preventScroll: true })
    } else {
      if (isCompact.value) {
        const target = detailTrigger?.isConnected ? detailTrigger : treeRef.value
        target?.focus({ preventScroll: true })
      }
      detailTrigger = null
    }
  })
})
const previewModalNode = ref(null)

const bodyRef = ref(null)
const DETAIL_WIDTH_KEY = 'yuxi_plane_detail_width'
const DETAIL_DEFAULT_PERCENT = 50
const DETAIL_MIN_PERCENT = 30
const DETAIL_MAX_PERCENT = 80
const clampDetailWidth = (value) =>
  Math.min(DETAIL_MAX_PERCENT, Math.max(DETAIL_MIN_PERCENT, value))
const readDetailWidth = () => {
  try {
    const savedWidth = localStorage.getItem(DETAIL_WIDTH_KEY)
    if (savedWidth === null) return DETAIL_DEFAULT_PERCENT
    const value = Number(savedWidth)
    return Number.isFinite(value) ? clampDetailWidth(value) : DETAIL_DEFAULT_PERCENT
  } catch {
    return DETAIL_DEFAULT_PERCENT
  }
}
const detailWidthPercent = ref(readDetailWidth())
const isDetailResizing = ref(false)
const detailStyle = computed(() => ({ width: `${detailWidthPercent.value}%` }))
let resizePointerId = null

const persistDetailWidth = () => {
  try {
    localStorage.setItem(DETAIL_WIDTH_KEY, String(detailWidthPercent.value))
  } catch {
    /* 隐私模式下不可写：宽度记忆是体验优化，不阻断 */
  }
}

const resizeDetail = (event) => {
  if (!bodyRef.value || resizePointerId === null || event.pointerId !== resizePointerId) return
  const rect = bodyRef.value.getBoundingClientRect()
  const width = rect.width - (event.clientX - rect.left)
  detailWidthPercent.value = clampDetailWidth(Math.round((width / rect.width) * 100))
}

const stopDetailResize = () => {
  isDetailResizing.value = false
  resizePointerId = null
  document.body.style.cursor = ''
  document.body.style.userSelect = ''
  window.removeEventListener('pointermove', resizeDetail)
  window.removeEventListener('pointerup', stopDetailResize)
  window.removeEventListener('pointercancel', stopDetailResize)
  persistDetailWidth()
}

const startDetailResize = (event) => {
  event.preventDefault()
  event.currentTarget?.focus?.()
  isDetailResizing.value = true
  resizePointerId = event.pointerId
  document.body.style.cursor = 'col-resize'
  document.body.style.userSelect = 'none'
  window.addEventListener('pointermove', resizeDetail)
  window.addEventListener('pointerup', stopDetailResize)
  window.addEventListener('pointercancel', stopDetailResize)
}

const resizeDetailWithKeyboard = (event) => {
  if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  if (event.key === 'ArrowLeft') {
    detailWidthPercent.value = clampDetailWidth(detailWidthPercent.value + 2)
  } else if (event.key === 'ArrowRight') {
    detailWidthPercent.value = clampDetailWidth(detailWidthPercent.value - 2)
  } else if (event.key === 'Home') {
    detailWidthPercent.value = DETAIL_MIN_PERCENT
  } else {
    detailWidthPercent.value = DETAIL_MAX_PERCENT
  }
  persistDetailWidth()
}

const refreshTreeForPreview = async () => {
  const current = previewModalNode.value
  await researchStore.refresh({ uid: userStore.uid })
  if (current && previewModalNode.value === current) {
    const refreshed = nodeById.value.get(String(current.node_id))
    if (refreshed) previewModalNode.value = refreshed
  }
}

const refreshTreeForInlinePreview = async () => {
  const current = selectedNode.value
  const refreshed = await researchStore.refresh({ uid: userStore.uid })
  if (refreshed && current && !selectedNode.value && !nodeById.value.has(String(current.node_id))) {
    message.warning('该文件已删除或你已无权访问，请刷新科研空间。')
  }
}

onBeforeUnmount(stopDetailResize)

const typeOf = (node) => String(node?.type || '').toUpperCase()
const nodeTypeLabel = (node) => PLANE_NODE_TYPE_LABELS[typeOf(node)] || '节点'
const isDataNode = computed(() => isPlaneAssetNode(selectedNode.value))
const mention = computed(() => (referenceEnabled.value ? planeNodeMention(selectedNode.value) : ''))

const referenceHint = computed(() => {
  if (!referenceEnabled.value) return '科研空间引用未启用，请联系管理员。'
  const type = typeOf(selectedNode.value)
  if (type === 'WORKSPACE') return '请选择具体课题、阶段或数据文件后带入对话。'
  if (type === 'EXPERIMENT') return '实验记录本身不是数据文件，请展开后引用其中的数据或附件。'
  if (type === 'RESERVATION') return '仪器预约只是时间记录，不能作为数据引用。'
  return '该节点不能作为引用，请选择课题、阶段或数据文件。'
})

const nodeById = computed(() => new Map(researchStore.nodes.map((node) => [String(node.node_id), node])))
const chainNode = computed(() => {
  const node = selectedNode.value
  if (!node) return null
  if (typeOf(node) === 'CHAIN') return node
  return nodeById.value.get(String(node.parent_id || '')) || null
})
const stageNode = computed(() => {
  const stageId = String(selectedNode.value?.data?.stage_id || '')
  return researchStore.nodes.find((node) => String(node.plane_object?.id || '') === stageId && typeOf(node) === 'STAGE')
})
const experimentNode = computed(() =>
  researchStore.nodes.find(
    (node) =>
      typeOf(node) === 'EXPERIMENT' &&
      String(node.plane_object?.id || '') === String(selectedNode.value?.data?.experiment_id || '')
  )
)

const stageProgress = computed(() => {
  const chain = chainNode.value
  if (!chain) return null
  const stages = researchStore.nodes.filter(
    (node) => typeOf(node) === 'STAGE' && String(node.parent_id) === String(chain.node_id)
  )
  if (stages.length === 0) return null
  const approved = stages.filter((node) => node.data?.status === 'APPROVED').length
  return `${approved} / ${stages.length}`
})

const chainDataCount = computed(() => {
  const chainId = String(chainNode.value?.node_id || '')
  if (!chainId) return 0
  return researchStore.nodes.filter(
    (node) => isPlaneAssetNode(node) && String(node.parent_id) === chainId
  ).length
})

const materialCount = computed(() =>
  researchStore.nodes.filter(
    (node) =>
      typeOf(node) === 'STAGE_MATERIAL' &&
      String(node.data?.stage_id || '') === String(selectedNode.value?.plane_object?.id || '')
  ).length
)

const statusBadge = computed(() => {
  const node = selectedNode.value
  if (!node) return null
  if (typeOf(node) === 'STAGE') return planeStageStatus(node.data?.status)
  if (isPlaneAssetNode(node)) return planeReadiness(node.data?.readiness)
  if (typeOf(node) === 'CHAIN') {
    const labels = { ACTIVE: '进行中', COMPLETED: '已完成', ARCHIVED: '已归档' }
    const key = String(node.data?.status || '')
    return labels[key] ? { label: labels[key], tone: key === 'ACTIVE' ? 'blue' : 'gray' } : null
  }
  return null
})

const detailItems = computed(() => {
  const node = selectedNode.value
  if (!node) return []
  return detailRows(node).filter((item) => item.value !== '')
})

const detailRows = (node) => {
  const data = node.data || {}
  const type = typeOf(node)
  const chainLabel = chainNode.value?.label || ''
  const stageLabel = stageNode.value ? planeNodeTitle(stageNode.value) : ''
  const text = (value) => (value === undefined || value === null || value === '' ? '' : String(value))
  if (type === 'CHAIN') {
    return [
      { label: '负责人', value: text(data.owner_name) },
      { label: '阶段进度', value: text(stageProgress.value) },
      { label: '数据文件', value: chainDataCount.value > 0 ? `${chainDataCount.value} 个` : '' }
    ]
  }
  if (type === 'STAGE') {
    return [
      { label: '所属课题', value: chainLabel },
      { label: '材料', value: materialCount.value > 0 ? `${materialCount.value} 份` : '' },
      { label: '阶段序号', value: text(data.sort_order) }
    ]
  }
  if (isPlaneAssetNode(node)) {
    return [
      { label: '所属课题', value: chainLabel },
      { label: '所属阶段', value: stageLabel },
      { label: '实验记录', value: experimentNode.value?.label || '' },
      { label: '大小', value: data.size_bytes || data.file_size ? formatFileSize(data.size_bytes ?? data.file_size) : '' },
      { label: '版本', value: text(data.version ?? data.revision_number) }
    ]
  }
  if (type === 'EXPERIMENT') {
    return [
      { label: '所属课题', value: chainLabel },
      { label: '状态', value: text(data.status) },
      { label: '开始时间', value: text(formatDateTime(data.started_at)) },
      { label: '完成时间', value: text(formatDateTime(data.completed_at)) }
    ]
  }
  if (type === 'RESERVATION') {
    return [
      { label: '所属课题', value: chainLabel },
      { label: '开始时间', value: text(formatDateTime(data.start_at)) },
      { label: '结束时间', value: text(formatDateTime(data.end_at)) }
    ]
  }
  if (type === 'WORKSPACE') {
    return [{ label: '课题数', value: String(researchStore.nodes.filter((item) => typeOf(item) === 'CHAIN').length) }]
  }
  return []
}

const technicalItems = computed(() => {
  const node = selectedNode.value
  if (!node) return []
  const data = node.data || {}
  return [
    { label: '节点 ID', value: node.node_id },
    { label: '对象 ID', value: node.plane_object?.id },
    { label: '资产 ID', value: data.asset_id || data.logical_asset_id },
    { label: '版本', value: data.version ?? data.revision_number },
    { label: 'SHA-256', value: data.sha256 }
  ].filter((item) => item.value !== undefined && item.value !== null && item.value !== '')
})

const planeUrl = computed(() => {
  const chain = chainNode.value
  if (!chain || typeOf(selectedNode.value) === 'WORKSPACE') return ''
  return planeChainUrl(
    configStore.config?.plane_web_url,
    researchStore.workspace?.slug,
    String(chain.plane_object?.id || '')
  )
})

const formatDateTime = (value) => {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString('zh-CN', { hour12: false })
}

const selectNode = (node) => {
  selectedNode.value = node || null
}

// 切换范围或重新拉取后，原选中节点可能已不在可见范围：以同一 node_id 重新定位，找不到则清空。
watch(
  () => researchStore.fetchedAt,
  () => {
    const current = selectedNode.value
    if (!current) return
    const refreshed = nodeById.value.get(String(current.node_id))
    selectedNode.value = refreshed || null
  }
)

// 树内的「带入对话」：记住选中节点，并带着引用跳到对话；引用文本与详情面板共用同一份。
const quoteNode = (node) => {
  selectNode(node)
  const mention = planeNodeMention(node)
  if (mention) void router.push({ name: 'AgentComp', query: { ...route.query, prefill: mention } })
}

const quoteNodes = (nodes) => {
  const raws = (Array.isArray(nodes) ? nodes : []).map(planeNodeMention).filter(Boolean)
  if (!raws.length) return
  researchStore.setPendingReferences(raws)
  message.success(`已加入 ${raws.length} 个引用`)
  const nextQuery = { ...route.query }
  delete nextQuery.prefill
  void router.push({ name: 'AgentComp', query: nextQuery })
}

const openPreviewModal = (node) => {
  previewModalNode.value = node || selectedNode.value
}

const copyValue = async (value) => {
  await copyTextToClipboard(String(value))
  message.success('已复制')
}

const copyReference = async () => {
  if (!mention.value) return
  await copyTextToClipboard(mention.value)
  message.success(isDataNode.value ? '已复制数据引用' : '已复制范围引用')
}

const goToChat = () => {
  if (!mention.value) return
  void router.push({ name: 'AgentComp', query: { ...route.query, prefill: mention.value } })
}

onMounted(() => {
  if (!configReady.value) void configStore.refreshConfig()
  void researchStore.ensureLoaded({ uid: userStore.uid })
})
</script>

<style scoped lang="less">
.research-space {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
}

.research-space-body {
  position: relative;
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
  position: relative;
  display: flex;
  flex: none;
  flex-direction: column;
  width: 50%;
  min-width: 360px;
  max-width: 80%;
  height: 100%;
  border-left: 1px solid var(--gray-200);
  background: var(--gray-0);
  overflow: hidden;
  animation: detail-pane-in 0.18s ease;
}

.research-space-detail.is-resizing {
  transition: none;
}

.research-space-body.is-compact .research-space-detail {
  position: absolute;
  inset: 0;
  z-index: 1;
  width: 100% !important;
  min-width: 0;
  max-width: none;
  border: 0;

  .detail-actions {
    width: 100%;
    min-width: 0;
    margin-left: 0;
  }

  .detail-actions :deep(.ant-btn) {
    min-height: 44px;
  }
}

@keyframes detail-pane-in {
  from {
    opacity: 0;
    transform: translateX(8px);
  }

  to {
    opacity: 1;
    transform: translateX(0);
  }
}

.detail-resizer {
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  z-index: 2;
  width: 3px;
  cursor: col-resize;
  background: transparent;
  touch-action: none;

  &:hover,
  &:active {
    background: var(--main-400);
  }
}

.research-space-empty {
  display: flex;
  flex: 1;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px;
  color: var(--gray-500);
  font-size: 13px;
  text-align: center;
}

.detail-header {
  flex: none;
  padding: 12px 14px 8px;
  border-bottom: 1px solid var(--gray-100);
}

.detail-heading {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  margin-bottom: 8px;
}

.detail-type,
.detail-badge {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--gray-100);
  color: var(--gray-600);
  font-size: 11px;
  line-height: 18px;
}

.detail-badge.tone-blue {
  background: var(--color-info-10);
  color: var(--color-info-700);
}

.detail-badge.tone-teal,
.detail-badge.tone-green {
  background: var(--color-success-10, var(--gray-100));
  color: var(--color-success-700);
}

.detail-badge.tone-amber {
  background: var(--color-warning-10, var(--gray-100));
  color: var(--color-warning-700);
}

.detail-badge.tone-red {
  background: var(--color-error-10, var(--gray-100));
  color: var(--color-error-700);
}

.detail-title {
  margin: 0 0 8px;
  color: var(--gray-900);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.4;
  word-break: break-word;
}

.detail-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin: 0;
  font-size: 12px;
  line-height: 18px;
}

.detail-meta-item {
  display: inline-flex;
  min-width: 0;
  max-width: 100%;
  gap: 4px;
}

.detail-meta-item dt {
  color: var(--gray-500);
}

.detail-meta-item dd {
  min-width: 0;
  max-width: 260px;
  margin: 0;
  overflow: hidden;
  color: var(--gray-800);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail-list {
  display: grid;
  grid-template-columns: 68px minmax(0, 1fr);
  gap: 6px 10px;
  margin: 0 0 16px;
  font-size: 12px;
  line-height: 18px;
}

.detail-list dt {
  color: var(--gray-500);
}

.detail-list dd {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  margin: 0;
  overflow: hidden;
  color: var(--gray-800);
  text-overflow: ellipsis;
  white-space: nowrap;

  > span {
    overflow: hidden;
    text-overflow: ellipsis;
  }
}

.detail-copy {
  display: inline-flex;
  flex: none;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--gray-500);
  cursor: pointer;

  &:hover {
    color: var(--gray-900);
  }
}

.detail-actions {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
  margin-left: auto;
}

.detail-hint {
  margin: 0;
  color: var(--gray-500);
  font-size: 12px;
  line-height: 1.6;
}

.detail-body {
  display: flex;
  flex: 1;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;

  &.is-text {
    align-items: center;
    justify-content: center;
    padding: 24px;
    overflow: auto;
    text-align: center;
  }
}

.detail-technical {
  flex: none;
  padding: 6px 14px 8px;
  border-top: 1px solid var(--gray-100);
  color: var(--gray-500);
  font-size: 11px;

  summary {
    cursor: pointer;
    user-select: none;
  }

  .detail-list {
    margin: 8px 0 0;
  }
}
</style>
