import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { botApi } from '@/apis/bot_api'

export const useBotsStore = defineStore('bots', () => {
  const instances = ref([])
  const planeAccountLinked = ref(false)
  const planeWorkspaces = ref([])
  const isLoading = ref(false)
  const hasLoaded = ref(false)
  const error = ref('')
  let requestVersion = 0

  const activeInstances = computed(() =>
    instances.value.filter((instance) => instance.status === 'ACTIVE')
  )

  const loadInstances = async ({ force = false } = {}) => {
    // 非强制调用保留在途与已加载去重；强制刷新必须发出新请求，
    // 并发结果由 requestVersion 仲裁，最新请求决定 instances、error 与 isLoading。
    if (!force && (isLoading.value || hasLoaded.value)) return instances.value
    const currentVersion = ++requestVersion
    isLoading.value = true
    error.value = ''
    try {
      const response = await botApi.listInstances()
      if (currentVersion === requestVersion) {
        instances.value = Array.isArray(response?.instances) ? response.instances : []
        planeAccountLinked.value = Boolean(response?.plane_account_linked)
        hasLoaded.value = true
      }
      return instances.value
    } catch (loadError) {
      if (currentVersion === requestVersion) error.value = '常驻 Bot 加载失败'
      throw loadError
    } finally {
      if (currentVersion === requestVersion) isLoading.value = false
    }
  }

  const getInstance = (instanceId) =>
    instances.value.find((instance) => instance.instance_id === instanceId) || null

  const loadPlaneWorkspaces = async ({ force = false } = {}) => {
    if (planeWorkspaces.value.length && !force) return planeWorkspaces.value
    const response = await botApi.listPlaneWorkspaces()
    planeWorkspaces.value = Array.isArray(response?.workspaces) ? response.workspaces : []
    return planeWorkspaces.value
  }

  const refreshCounts = async () => loadInstances({ force: true })

  const reset = () => {
    requestVersion += 1
    instances.value = []
    planeAccountLinked.value = false
    planeWorkspaces.value = []
    isLoading.value = false
    hasLoaded.value = false
    error.value = ''
  }

  return {
    instances,
    activeInstances,
    planeAccountLinked,
    planeWorkspaces,
    isLoading,
    hasLoaded,
    error,
    loadInstances,
    getInstance,
    loadPlaneWorkspaces,
    refreshCounts,
    reset
  }
})
