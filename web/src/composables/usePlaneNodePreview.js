import { onScopeDispose, ref, unref, watch } from 'vue'
import { planeApi } from '@/apis/plane_api'
import { normalizePreviewResponse } from '@/utils/file_preview'

/**
 * 加载一个 Plane 数据节点的预览内容。
 * `fetchPreview` / `normalize` 可注入，便于单元测试。
 */
export function usePlaneNodePreview({ node, fileName, fetchPreview, normalize, onNotFound } = {}) {
  const status = ref('idle')
  const preview = ref(null)
  const errorMessage = ref('')
  let requestSeq = 0
  let objectUrl = ''
  let notFoundRetried = false

  const revoke = () => {
    if (objectUrl && typeof window !== 'undefined') window.URL.revokeObjectURL(objectUrl)
    objectUrl = ''
  }

  const load = async () => {
    const current = unref(node)
    const currentName = unref(fileName) || current?.label || ''
    if (!current?.node_id) return
    const seq = ++requestSeq
    status.value = 'loading'
    errorMessage.value = ''
    revoke()
    preview.value = null
    try {
      const fetcher = fetchPreview || planeApi.getDataNodePreview
      const normalizeFn = normalize || normalizePreviewResponse
      const response = await fetcher({
        nodeId: current.node_id,
        version: current.data?.version ?? current.data?.revision_number
      })
      const result = await normalizeFn(response, { path: currentName })
      if (seq !== requestSeq) {
        if (result.previewUrl && typeof window !== 'undefined') window.URL.revokeObjectURL(result.previewUrl)
        return
      }
      objectUrl = result.previewUrl || ''
      preview.value = result
      status.value = result.supported === false ? 'unsupported' : 'ready'
    } catch (error) {
      if (seq !== requestSeq) return
      const notFound = error?.response?.data?.detail?.code === 'plane_data_node_not_found'
      // 树快照可能过期：先刷新树再重试一次，避免把「已删除/无权限」误报成加载失败。
      const notify = unref(onNotFound)
      if (notFound && !notFoundRetried && typeof notify === 'function') {
        notFoundRetried = true
        try {
          await notify()
        } catch {
          /* 刷新失败不改变预览结果，继续按原错误处理 */
        }
        if (seq !== requestSeq) return
        return await load()
      }
      errorMessage.value = notFound
        ? '该文件已删除或你已无权访问，请刷新科研空间。'
        : error?.message || '加载预览失败'
      status.value = 'error'
    }
  }

  onScopeDispose(() => {
    requestSeq += 1
    revoke()
  })

  watch(
    // 同一节点的版本更新需要重新加载，但共享一次自动重试。
    [
      () => unref(node)?.node_id,
      () => unref(node)?.data?.version ?? unref(node)?.data?.revision_number
    ],
    ([id], [previousId]) => {
      if (id !== previousId) notFoundRetried = false
      void load()
    },
    { immediate: true }
  )

  return { status, preview, errorMessage, load }
}
