import { onMounted, onUnmounted, watch } from 'vue'

/**
 * 在页面可见时按固定间隔静默执行任务；隐藏时暂停，恢复可见时立即补一次。
 *
 * @param {() => Promise<void> | void} task 单次刷新任务
 * @param {{ intervalMs?: number, enabled?: () => boolean }} options 轮询配置
 */
export const useVisiblePolling = (task, { intervalMs = 15000, enabled = () => true } = {}) => {
  let timer = null
  let running = false
  let disposed = false

  const isEnabled = () => Boolean(enabled())
  const isVisible = () => typeof document === 'undefined' || document.visibilityState === 'visible'

  const schedule = (delay = intervalMs) => {
    if (disposed || !isEnabled() || !isVisible()) {
      if (timer) clearTimeout(timer)
      timer = null
      return
    }
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => void run(), delay)
  }

  const run = async () => {
    if (disposed || running || !isEnabled() || !isVisible()) {
      schedule()
      return
    }
    running = true
    try {
      await task()
    } catch {
      // 刷新失败由任务自身保留现有内容并给出重试入口，不停止后续轮询。
    } finally {
      running = false
      schedule()
    }
  }

  const handleVisibility = () => {
    if (isVisible() && isEnabled()) void run()
    else schedule()
  }

  watch(
    () => isEnabled(),
    (active) => {
      if (active) schedule()
      else {
        if (timer) clearTimeout(timer)
        timer = null
      }
    }
  )

  onMounted(() => {
    if (typeof document === 'undefined') return
    document.addEventListener('visibilitychange', handleVisibility)
    schedule()
  })

  onUnmounted(() => {
    disposed = true
    if (timer) clearTimeout(timer)
    timer = null
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', handleVisibility)
    }
  })

  return {
    refreshNow: run,
    restart: () => schedule()
  }
}
