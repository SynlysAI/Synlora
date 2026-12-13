import { computed, ref } from 'vue'

/** 科研空间树的批量引用选择状态。 */
export function usePlaneTreeBatch() {
  const batchMode = ref(false)
  const checkedKeys = ref(new Set())
  const selectedNodes = ref(new Map())
  const count = computed(() => checkedKeys.value.size)

  const isChecked = (key) => checkedKeys.value.has(String(key))

  const toggle = (node) => {
    const key = String(node?.node_id || '')
    if (!key) return
    if (checkedKeys.value.has(key)) {
      checkedKeys.value.delete(key)
      selectedNodes.value.delete(key)
    } else {
      checkedKeys.value.add(key)
      selectedNodes.value.set(key, node)
    }
  }

  const clear = () => {
    checkedKeys.value = new Set()
    selectedNodes.value = new Map()
  }

  const enter = () => {
    batchMode.value = true
  }

  const exit = () => {
    batchMode.value = false
    clear()
  }

  const collect = () => [...selectedNodes.value.values()]

  return { batchMode, checkedKeys, selectedNodes, count, isChecked, toggle, clear, enter, exit, collect }
}
