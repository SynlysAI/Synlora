<template>
  <div
    class="file-tree-wrapper"
    :class="[treeClass, { 'show-switcher': showSwitcher, 'is-compact': density === 'compact' }]"
  >
    <a-tree
      :selected-keys="selectedKeys"
      :expanded-keys="expandedKeys"
      :tree-data="treeData"
      :load-data="loadData ? internalLoadData : undefined"
      :show-icon="showIcon"
      :block-node="blockNode"
      :show-line="showLine"
      class="custom-file-tree"
      @update:selected-keys="handleSelectedUpdate"
      @update:expanded-keys="handleExpandedUpdate"
      @select="handleSelect"
    >
      <!-- Custom Icon Slot -->
      <template #icon="{ data, expanded }">
        <slot name="icon" :node="data" :expanded="expanded">
          <template v-if="data.isLeaf">
            <FileTypeIcon v-if="useFileIcons" :name="data.key" :size="16" />
            <FileText v-else :size="16" class="file-icon" />
          </template>
          <template v-else>
            <span
              v-if="isNodeLoading(data.key)"
              class="folder-loading-icon"
              aria-label="正在加载"
            ></span>
            <FileTypeIcon v-else is-dir :size="18" />
          </template>
        </slot>
      </template>

      <!-- Custom Title Slot -->
      <template #title="{ data }">
        <div class="tree-node-wrapper" @click="handleNodeClick(data)">
          <div class="tree-node-content">
            <slot name="title" :node="data">
              <span class="node-title-text" :title="data.title">{{ data.title }}</span>
            </slot>
          </div>
          <div class="node-actions" @click.stop v-if="$slots.actions">
            <slot name="actions" :node="data"></slot>
          </div>
        </div>
      </template>
    </a-tree>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import { FileText } from '@lucide/vue'
import FileTypeIcon from '@/components/common/FileTypeIcon.vue'

const props = defineProps({
  treeData: {
    type: Array,
    required: true,
    default: () => []
  },
  loadData: {
    type: Function,
    default: undefined
  },
  selectedKeys: {
    type: Array,
    default: () => []
  },
  expandedKeys: {
    type: Array,
    default: () => []
  },
  showIcon: {
    type: Boolean,
    default: true
  },
  showSwitcher: {
    type: Boolean,
    default: false
  },
  /** 行高、缩进与切换器宽度：紧凑密度用于科研空间树，默认密度保持对话目录不变。 */
  density: {
    type: String,
    default: 'regular'
  },
  blockNode: {
    type: Boolean,
    default: true
  },
  showLine: {
    type: Boolean,
    default: false
  },
  treeClass: {
    type: String,
    default: ''
  },
  useFileIcons: {
    type: Boolean,
    default: true
  }
})

const emit = defineEmits([
  'update:selectedKeys',
  'update:expandedKeys',
  'select',
  'nodeClick',
  'toggleFolder'
])

const loadingKeys = ref(new Set())

const setNodeLoading = (key, isLoading) => {
  const nextLoadingKeys = new Set(loadingKeys.value)
  if (isLoading) {
    nextLoadingKeys.add(key)
  } else {
    nextLoadingKeys.delete(key)
  }
  loadingKeys.value = nextLoadingKeys
}

const isNodeLoading = (key) => loadingKeys.value.has(key)

const internalLoadData = async (treeNode) => {
  if (!props.loadData) return

  const key = treeNode?.key
  if (key) setNodeLoading(key, true)
  try {
    await props.loadData(treeNode)
  } finally {
    if (key) setNodeLoading(key, false)
  }
}

const handleSelectedUpdate = (keys) => {
  emit('update:selectedKeys', keys)
}

const handleExpandedUpdate = (keys) => {
  emit('update:expandedKeys', keys)
}

const handleSelect = (selectedKeys, info) => {
  emit('select', selectedKeys, info)
}

const handleNodeClick = (data) => {
  emit('nodeClick', data)

  const isFolder = data.isLeaf === false || (data.children && Array.isArray(data.children))

  if (isFolder) {
    const key = data.key
    const newExpandedKeys = [...props.expandedKeys]
    const index = newExpandedKeys.indexOf(key)

    if (index > -1) {
      newExpandedKeys.splice(index, 1)
    } else {
      newExpandedKeys.push(key)
    }

    emit('update:expandedKeys', newExpandedKeys)
    emit('toggleFolder', data, newExpandedKeys.indexOf(key) > -1)
  }
}
</script>

<style scoped lang="less">
.file-tree-wrapper {
  --tree-row-height: 32px;
  --tree-indent-unit: 14px;
  --tree-switcher-width: 24px;
  --tree-icon-gap: 4px;

  width: 100%;

  &.is-compact {
    --tree-row-height: 28px;
    --tree-indent-unit: 12px;
    --tree-switcher-width: 18px;
    --tree-icon-gap: 6px;
  }

  /* 统一节点容器 */
  :deep(.ant-tree-treenode) {
    display: flex;
    align-items: center;
    width: 100%;
    padding: 0 4px;
    height: var(--tree-row-height);
    border-radius: 6px;
    cursor: pointer;
    transition: background-color 0.15s ease;

    /* 隐藏切换器 */
    .ant-tree-switcher {
      display: none;
    }

    /* 缩进单元 */
    .ant-tree-indent {
      display: flex;
      align-items: center;
      align-self: stretch;
      &-unit {
        width: var(--tree-indent-unit);
      }
    }

    /* 内容区域容器 */
    .ant-tree-node-content-wrapper {
      display: flex;
      align-items: center;
      flex: 1;
      min-width: 0;
      height: var(--tree-row-height);
      line-height: var(--tree-row-height);
      padding: 0 2px;
      border-radius: 0;
      background-color: transparent !important;
      transition: none;

      /* 图标容器：与切换器同宽，文件夹与叶子节点的图标因此落在同一列 */
      .ant-tree-iconEle {
        display: flex;
        align-items: center;
        justify-content: center;
        width: var(--tree-switcher-width);
        height: 100%;
        margin-right: var(--tree-icon-gap);
        flex-shrink: 0;

        .anticon {
          display: flex;
          align-items: center;
        }
      }

      /* 标题文字容器 */
      .ant-tree-title {
        display: flex;
        align-items: center;
        flex: 1;
        min-width: 0;
        height: 100%;
      }

      &:hover,
      &.ant-tree-node-selected {
        background-color: transparent !important;
      }
    }

    &:hover {
      background-color: var(--gray-50);
    }

    &.ant-tree-treenode-selected {
      background-color: var(--gray-100);

      &:hover {
        background-color: var(--gray-150);
      }
    }
  }
}

.tree-node-wrapper {
  display: flex;
  align-items: center;
  width: 100%;
  height: 100%;
  min-width: 0;
}

.tree-node-content {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
}

.node-title-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: var(--gray-800);
}

.folder-icon {
  color: var(--main-500);
  fill: var(--main-500);
  fill-opacity: 0.2;
}

.folder-loading-icon {
  width: 15px;
  height: 15px;
  border: 2px solid var(--gray-200);
  border-top-color: var(--main-500);
  border-radius: 50%;
  animation: file-tree-folder-loading 0.8s linear infinite;
}

@keyframes file-tree-folder-loading {
  to {
    transform: rotate(360deg);
  }
}

.node-actions {
  display: none;
  align-items: center;
  padding-left: 8px;
  flex-shrink: 0;
}

:deep(.ant-tree-treenode:hover) .node-actions {
  display: flex;
}

.file-tree-wrapper.show-switcher {
  :deep(.ant-tree-treenode) {
    .ant-tree-switcher {
      display: inline-flex;
      flex: 0 0 var(--tree-switcher-width);
      align-items: center;
      justify-content: center;
      width: var(--tree-switcher-width);

      .ant-tree-switcher-icon {
        font-size: 10px;
      }
    }
  }
}
</style>
