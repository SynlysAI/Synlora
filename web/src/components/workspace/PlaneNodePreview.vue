<template>
  <div class="plane-node-preview" :class="{ 'is-expanded': expanded, 'is-embedded': embedded }">
    <div class="preview-toolbar">
      <span v-if="!embedded" class="preview-name" :title="displayName">{{ displayName }}</span>
      <span class="preview-actions">
        <a-button v-if="referenceText && !embedded" type="text" size="small" @click="copyReference">复制引用</a-button>
        <a-button v-if="canDownload" type="text" size="small" @click="download">下载</a-button>
        <a-button v-if="status === 'error'" type="text" size="small" @click="load">重试</a-button>
        <a-button v-if="embedded" type="text" size="small" @click="emit('close')">关闭</a-button>
        <a-button v-else-if="expanded" type="text" size="small" @click="emit('close')">关闭</a-button>
        <a-button v-else type="text" size="small" @click="emit('expand')">放大</a-button>
      </span>
    </div>
    <div class="preview-body">
      <AgentFilePreview
        :file="preview"
        :file-path="displayName"
        :status="status"
        loading-message="正在加载预览..."
        :error-message="errorMessage"
        :show-header="false"
        :show-download="false"
        :show-close="false"
        :show-fullscreen="false"
        :full-height="expanded || embedded"
      />
    </div>
  </div>
</template>

<script setup>
import { computed, toRef } from 'vue'
import { message } from 'ant-design-vue'
import AgentFilePreview from '@/components/AgentFilePreview.vue'
import { usePlaneNodePreview } from '@/composables/usePlaneNodePreview'
import { copyTextToClipboard } from '@/utils/clipboard'
import { canDownloadPreview } from '@/utils/file_preview'
import { planeNodeMention } from '@/utils/planeTree'

const props = defineProps({
  node: { type: Object, required: true },
  fileName: { type: String, default: '' },
  expanded: { type: Boolean, default: false },
  /** 嵌入 /workspace 文档区：填满高度，标题/引用/放大由外层头部提供。 */
  embedded: { type: Boolean, default: false },
  /** 404 时刷新树并重试一次。 */
  onNotFound: { type: Function, default: null }
})

const emit = defineEmits(['expand', 'close'])

const { status, preview, errorMessage, load } = usePlaneNodePreview({
  node: toRef(props, 'node'),
  fileName: toRef(props, 'fileName'),
  onNotFound: toRef(props, 'onNotFound')
})

const displayName = computed(
  () => preview.value?.previewFileName || props.fileName || props.node?.label || ''
)
const referenceText = computed(() => planeNodeMention(props.node))
const canDownload = computed(() => canDownloadPreview(preview.value))

const copyReference = async () => {
  if (!referenceText.value) return
  await copyTextToClipboard(referenceText.value)
  message.success('已复制引用')
}

const download = () => {
  const name = displayName.value || 'preview'
  if (preview.value?.previewUrl) {
    const link = document.createElement('a')
    link.href = preview.value.previewUrl
    link.download = name
    link.click()
    return
  }
  if (typeof preview.value?.content === 'string') {
    const blob = new Blob([preview.value.content], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = name
    link.click()
    URL.revokeObjectURL(url)
  }
}
</script>

<style scoped lang="less">
.plane-node-preview {
  display: flex;
  flex-direction: column;
  min-height: 0;
  border: 1px solid var(--gray-200);
  border-radius: 8px;
  background: var(--gray-0);
  overflow: hidden;
}

.preview-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-bottom: 1px solid var(--gray-100);
  background: var(--gray-50);
}

.preview-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  color: var(--gray-800);
  font-size: 12px;
  font-weight: 500;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-actions {
  display: inline-flex;
  flex: none;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 2px;
}

// 紧凑布局下这些按钮是主要触控入口（放大弹窗只靠这里的「关闭」），不小于 40px。
@media (max-width: 1023.98px) {
  .preview-actions :deep(.ant-btn) {
    min-height: 40px;
    padding-inline: 10px;
  }
}

.preview-body {
  height: 320px;
  min-height: 0;
  overflow: hidden;
}

.plane-node-preview.is-expanded {
  height: 100%;
}

.plane-node-preview.is-expanded .preview-body,
.plane-node-preview.is-embedded .preview-body {
  flex: 1;
  height: auto;
}

.plane-node-preview.is-embedded {
  height: 100%;
  border: 0;
  border-radius: 0;
}
</style>
