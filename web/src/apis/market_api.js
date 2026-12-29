import { apiGet, apiPost } from './base'

const queryString = (params = {}) => {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '' && value !== false) {
      query.set(key, String(value))
    }
  })
  const text = query.toString()
  return text ? `?${text}` : ''
}

export const marketApi = {
  /** 列出当前用户可发现的作品，或自己分享过的作品。 */
  listListings: (params = {}) =>
    apiGet(
      `/api/market/listings${queryString({
        asset_type: params.asset_type,
        q: params.q,
        mine: params.mine
      })}`
    ),

  /** 列出当前用户可以直接分享的来源作品。 */
  listShareableSources: () => apiGet('/api/market/shareable'),

  /** 列出分享范围可选的部门与成员。 */
  listShareOptions: () => apiGet('/api/market/share-options'),

  /** 读取一个市场作品。 */
  getListing: (listingId) => apiGet(`/api/market/listings/${encodeURIComponent(listingId)}`),

  /** 分享来源作品，或更新已有分享。 */
  publishListing: (payload) => apiPost('/api/market/listings', payload),

  /** 取消自己的分享。 */
  unpublishListing: (listingId) =>
    apiPost(`/api/market/listings/${encodeURIComponent(listingId)}/unpublish`, {}),

  /** 从当前版本创建独立副本或启用常驻 Bot。 */
  useListing: (listingId) =>
    apiPost(`/api/market/listings/${encodeURIComponent(listingId)}/use`, {})
}
