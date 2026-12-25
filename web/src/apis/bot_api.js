import { apiGet, apiPost } from './base'

const requestId = (prefix) => {
  const suffix =
    globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`
  return `${prefix}-${suffix}`
}

export const botApi = {
  /** 列出当前用户可问的常驻 Bot 实例。 */
  listInstances: (params = {}) => {
    const query = new URLSearchParams({ limit: '100' })
    if (params.plane_workspace_id) query.set('plane_workspace_id', params.plane_workspace_id)
    if (params.cursor) query.set('cursor', params.cursor)
    return apiGet(`/api/bots?${query.toString()}`)
  },

  /** 读取一个实例的事项。 */
  listItems: (instanceId, params = {}) => {
    const query = new URLSearchParams({ limit: String(params.limit || 100) })
    if (params.status) query.set('status', params.status)
    if (params.cursor) query.set('cursor', params.cursor)
    return apiGet(`/api/bots/${encodeURIComponent(instanceId)}/items?${query.toString()}`)
  },

  getItem: (itemId) => apiGet(`/api/bots/items/${encodeURIComponent(itemId)}`),

  itemEvents: (itemId, params = {}) => {
    const query = new URLSearchParams({
      limit: String(params.limit || 200),
      tail: params.tail === false ? 'false' : 'true'
    })
    if (params.after_seq) query.set('after_seq', String(params.after_seq))
    return apiGet(`/api/bots/items/${encodeURIComponent(itemId)}/events?${query.toString()}`)
  },

  dispatch: (instanceId, intent, params = null) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/dispatch`, {
      request_id: requestId('bot'),
      intent,
      ...(params ? { params } : {})
    }),

  answer: (itemId, payload) =>
    apiPost(`/api/bots/items/${encodeURIComponent(itemId)}/answer`, {
      request_id: requestId('bot-answer'),
      payload
    }),

  rerun: (itemId, intent) =>
    apiPost(`/api/bots/items/${encodeURIComponent(itemId)}/rerun`, {
      request_id: requestId('bot-rerun'),
      ...(intent ? { intent } : {})
    }),

  runEvents: (runId) => apiGet(`/api/bots/runs/${encodeURIComponent(runId)}/events`)
}
