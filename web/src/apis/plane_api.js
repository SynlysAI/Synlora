import { apiGet, buildQuery } from './base'

const withQuery = (path, params) => {
  const query = buildQuery(params)
  return query ? `${path}?${query}` : path
}

/**
 * Plane 科研空间 API（Synlora 前端使用，不属于 Plane 兼容面）。
 */
export const planeApi = {
  /**
   * 读取当前线程可见的 Plane 科研空间树。
   * @param {Object} params
   * @param {string} params.threadId
   * @param {string} [params.scope]
   * @param {number} [params.treeVersion]
   * @param {number} [params.depth]
   * @param {boolean} [params.refresh]
   * @returns {Promise<Object>} research-workspace-tree.v1 数据
   */
  // `fetch` 不识别 `params` 选项：查询串必须在这里编进 URL，否则范围与版本参数会被静默丢弃。
  getWorkspaceTree: async ({ threadId, scope, treeVersion, depth, refresh }) =>
    apiGet(
      withQuery('/api/v1/plane/workspace-tree', {
        thread_id: threadId,
        scope,
        tree_version: treeVersion,
        depth,
        refresh: refresh ? 'true' : undefined
      })
    ),
  /**
   * 读取当前用户可见的 Plane 科研空间树（常驻入口，不依赖具体会话）。
   * @param {Object} params
   * @param {string} [params.scope]
   * @param {number} [params.treeVersion]
   * @param {number} [params.depth]
   * @param {boolean} [params.refresh]
   * @returns {Promise<Object>} research-workspace-tree.v1 数据
   */
  getResearchSpaceTree: async ({ scope, treeVersion, depth, refresh }) =>
    apiGet(
      withQuery('/api/v1/plane/research-space', {
        scope,
        tree_version: treeVersion,
        depth,
        refresh: refresh ? 'true' : undefined
      })
    ),
  /**
   * 读取一个 Plane 数据节点的预览内容（二进制或 JSON 文本）。
   * @param {Object} params
   * @param {string} params.nodeId
   * @param {number} [params.version]
   * @returns {Promise<Response>} 原始 Response，供 normalizePreviewResponse 解析
   */
  getDataNodePreview: async ({ nodeId, version }) =>
    apiGet(
      withQuery(`/api/v1/plane/data-nodes/${encodeURIComponent(nodeId)}/preview`, { version }),
      {},
      true,
      'blob'
    )
}
