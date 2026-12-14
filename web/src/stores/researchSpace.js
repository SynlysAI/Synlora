import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { PLANE_SCOPE_OPTIONS } from '@/utils/planeTree'

// 服务端缓存 5 分钟；前端复用窗口留出余量，避免拿到临近过期的快照。
const FRESH_WINDOW_MS = 240_000
const STORAGE_PREFIX = 'yuxi_plane_scope:'
const EMPTY_VIEWER = { scopes: [], default_scope: '' }

const readStorage = (key) => {
  try {
    return localStorage.getItem(key) || ''
  } catch {
    return ''
  }
}

const writeStorage = (key, value) => {
  try {
    if (value) localStorage.setItem(key, value)
    else localStorage.removeItem(key)
  } catch {
    /* 隐私模式下不可写：范围记忆是体验优化，不阻断 */
  }
}

/** 旧版本 Plane 不返回 `viewer` 时回落为三个固定范围；返回了范围就以 Plane 为准。 */
const normalizeViewer = (viewer) => {
  if (viewer === undefined || viewer === null) return { scopes: PLANE_SCOPE_OPTIONS, default_scope: 'mine' }
  const scopes = Array.isArray(viewer.scopes) ? viewer.scopes.filter((scope) => scope?.value) : []
  const values = scopes.map((scope) => scope.value)
  const defaultScope = values.includes(viewer.default_scope) ? viewer.default_scope : values[values.length - 1] || ''
  return { scopes, default_scope: defaultScope }
}

/**
 * 科研空间树的共享状态：`/workspace` 与对话右侧栏复用同一份快照，避免每次挂载都重拉。
 * 快照属于加载它的那个用户；换号时必须重置，不能让下一个账号看到上一个人的树。
 */
export const useResearchSpaceStore = defineStore('researchSpace', () => {
  const scope = ref('')
  const raw = ref(null)
  const loading = ref(false)
  const error = ref('')
  const stale = ref(false)
  const fetchedAt = ref(0)
  const ownerUid = ref('')
  const showPendingStages = ref(false)
  const showEmptyChains = ref(false)
  // 从 /workspace 批量引用跳到对话时，用共享 store 传递多条引用，避免 URL 过长。
  const pendingReferences = ref([])
  let generation = 0

  // 首次拿到数据前不猜测范围，避免先闪出固定的三个 tab 再被 Plane 的结果替换。
  const viewer = computed(() => (raw.value ? normalizeViewer(raw.value.viewer) : EMPTY_VIEWER))
  const scopes = computed(() => viewer.value.scopes)
  const nodes = computed(() => (Array.isArray(raw.value?.nodes) ? raw.value.nodes : []))
  const workspace = computed(() => raw.value?.workspace || {})
  const hasData = computed(() => Boolean(raw.value))

  const storageKey = (uid) => `${STORAGE_PREFIX}${uid || 'anonymous'}`

  /** 首次进入的范围：上次手动选择 → 上次见到的默认范围 → 交给服务端取默认。 */
  const initialScope = (uid) => scope.value || readStorage(storageKey(uid)) || ''

  const reset = () => {
    generation += 1
    scope.value = ''
    raw.value = null
    loading.value = false
    error.value = ''
    stale.value = false
    fetchedAt.value = 0
    ownerUid.value = ''
    showPendingStages.value = false
    showEmptyChains.value = false
    pendingReferences.value = []
  }

  const load = async ({ uid = '', force = false, target = '', allowFallback = true }) => {
    const current = ++generation
    loading.value = true
    error.value = ''
    try {
      // 惰性引入：用户 store 在登录/退出时重置本 store，顶层互相引入会形成模块环。
      const { planeApi } = await import('@/apis/plane_api')
      const payload = await planeApi.getResearchSpaceTree({
        scope: target || undefined,
        treeVersion: force || target !== raw.value?.scope ? null : raw.value?.tree_version || null,
        refresh: force
      })
      if (current !== generation) return false
      const next = normalizeViewer(payload?.viewer)
      // 服务端没收到范围时按默认范围返回；带上范围时以返回值为准。
      const resolved = target || payload?.scope || next.default_scope
      const offered = Array.isArray(payload?.viewer?.scopes) ? next.scopes : null
      // 首次进入没有偏好：跟随 Plane 给的默认范围。记住的范围已不可用（角色或数据变化）时，
      // 同样回到默认范围。只回退一次，避免服务端忽略范围参数时无限重取。
      let preferred = target || next.default_scope || resolved
      if (offered?.length > 0 && !offered.some((item) => item.value === preferred)) {
        preferred = next.default_scope
      }
      if (allowFallback && preferred !== resolved) {
        return await load({ uid, force: true, target: preferred, allowFallback: false })
      }
      raw.value = payload || null
      scope.value = resolved
      stale.value = Boolean(payload?.stale)
      fetchedAt.value = Date.now()
      ownerUid.value = uid
      writeStorage(storageKey(uid), resolved)
      return true
    } catch (err) {
      if (current !== generation) return false
      error.value = err?.detail?.message || err?.message || '科研空间加载失败'
      return false
    } finally {
      if (current === generation) loading.value = false
    }
  }

  /** 挂载时调用：快照仍在有效期内、范围与用户都没变则直接复用。 */
  const ensureLoaded = async ({ uid = '', force = false } = {}) => {
    if (ownerUid.value !== uid && hasData.value) reset()
    const target = initialScope(uid)
    const fresh = !force && hasData.value && Date.now() - fetchedAt.value < FRESH_WINDOW_MS
    if (fresh && (target === scope.value || (!target && scope.value))) return true
    return await load({ uid, force, target })
  }

  const setScope = async (value, { uid = '' } = {}) => {
    if (!scopes.value.some((item) => item.value === value) || value === scope.value) return false
    writeStorage(storageKey(uid), value)
    raw.value = null
    stale.value = false
    return await load({ uid, force: true, target: value })
  }

  const refresh = async ({ uid = '' } = {}) => await load({ uid, force: true, target: scope.value })

  const setPendingReferences = (raws) => {
    pendingReferences.value = Array.isArray(raws) ? raws.filter(Boolean) : []
  }

  const clearPendingReferences = () => {
    pendingReferences.value = []
  }

  return {
    scope,
    raw,
    loading,
    error,
    stale,
    fetchedAt,
    ownerUid,
    showPendingStages,
    showEmptyChains,
    pendingReferences,
    viewer,
    scopes,
    nodes,
    workspace,
    hasData,
    ensureLoaded,
    setScope,
    refresh,
    setPendingReferences,
    clearPendingReferences,
    reset
  }
})
