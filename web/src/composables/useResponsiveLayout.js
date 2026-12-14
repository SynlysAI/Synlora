import { shallowRef, watchEffect } from 'vue'
import { useEventListener, useMediaQuery } from '@vueuse/core'

export const COMPACT_VIEWPORT = '(max-width: 1023.98px)'
export const PHONE_VIEWPORT =
  '(max-width: 767.98px), (orientation: landscape) and (max-width: 1023.98px) and (max-height: 500px)'

/** 跟随可见视口高度，保留浏览器的双指缩放。 */
export function useResponsiveLayout() {
  const isPhone = useMediaQuery(PHONE_VIEWPORT)
  const isCompact = useMediaQuery(COMPACT_VIEWPORT)
  const viewportStyle = shallowRef(null)
  const viewport = globalThis.window?.visualViewport
  const measure = () => {
    viewportStyle.value =
      isPhone.value && viewport?.scale === 1
        ? { '--app-viewport-height': viewport.height + 'px', top: viewport.offsetTop + 'px' }
        : null
  }

  useEventListener(viewport, ['resize', 'scroll'], measure)
  watchEffect(measure)

  return { isPhone, isCompact, viewportStyle }
}
