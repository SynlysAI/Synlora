<template>
  <div class="archive-preview">
    <ul v-if="entries.length" class="archive-list">
      <li v-for="(entry, index) in entries" :key="`${entry.name}-${index}`" class="archive-entry">
        <FileTypeIcon :name="entry.name" :is-dir="entry.is_dir" :size="14" />
        <span class="archive-name" :title="entry.name">{{ entry.name }}</span>
        <span v-if="!entry.is_dir" class="archive-size">{{ formatFileSize(entry.size) }}</span>
      </li>
    </ul>
    <p v-else class="archive-note">压缩包内没有文件</p>
    <p v-if="truncated" class="archive-note">
      仅显示前 {{ limit ?? entries.length }} 项，完整内容请下载后查看
    </p>
  </div>
</template>

<script setup>
import FileTypeIcon from '@/components/common/FileTypeIcon.vue'
import { formatFileSize } from '@/utils/file_utils'

defineProps({
  /** 后端 archive 预览返回的条目：`{ name, size, is_dir }`。 */
  entries: { type: Array, default: () => [] },
  truncated: { type: Boolean, default: false },
  limit: { type: Number, default: null }
})
</script>

<style scoped lang="less">
.archive-preview {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 0;
  height: 100%;
  padding: 8px 12px;
  overflow: auto;
  color: var(--gray-1000);
}

.archive-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.archive-entry {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 28px;
  padding: 0 4px;
  border-radius: 6px;
  font-size: 13px;
}

.archive-entry:hover {
  background: var(--gray-50);
}

.archive-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.archive-size {
  flex: none;
  color: var(--gray-600);
  font-variant-numeric: tabular-nums;
}

.archive-note {
  margin: 0;
  color: var(--gray-600);
  font-size: 12px;
}
</style>
