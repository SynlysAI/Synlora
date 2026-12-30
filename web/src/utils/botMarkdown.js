/** Bot 回复正文的渲染前处理与信任边界；模型输出只当作数据，不当作可信导航地址。 */

export const BOT_BODY_MAX_LENGTH = 20000

const PREVIEW_FENCE_RE =
  /(^|\n)[ \t]{0,3}(```|~~~)[ \t]*(html|svg)[ \t]*\n[\s\S]*?\n[ \t]{0,3}\2[ \t]*(?=\n|$)/g
const UNTERMINATED_PREVIEW_FENCE_RE = /(^|\n)[ \t]{0,3}(```|~~~)[ \t]*(html|svg)[ \t]*\n[\s\S]*$/
const PREVIEW_NOTE = '> 已省略可执行预览内容。'
const UNSAFE_SCHEME_RE = /^(data|blob|javascript|file|about):/i

/**
 * 渲染前收敛 Bot 正文：去掉可执行预览围栏并按上限截断。
 *
 * Args:
 *   source: 模型输出的 markdown 原文。
 * Returns:
 *   `{ text, truncated }`；`truncated` 为真时界面需要提示完整正文另见事项详情。
 */
export const prepareBotMarkdown = (source) => {
  const raw = String(source ?? '')
  const withoutPreviews = raw
    .replace(PREVIEW_FENCE_RE, (match, lead) => `${lead}${PREVIEW_NOTE}`)
    .replace(UNTERMINATED_PREVIEW_FENCE_RE, (match, lead) => `${lead}${PREVIEW_NOTE}`)
  const truncated = withoutPreviews.length > BOT_BODY_MAX_LENGTH
  return {
    text: truncated ? withoutPreviews.slice(0, BOT_BODY_MAX_LENGTH) : withoutPreviews,
    truncated
  }
}

/**
 * 判断链接或图片地址是否同源；非同源内容不自动加载、不生成外链。
 *
 * Args:
 *   value: markdown 里的地址，可以是相对路径。
 *   base: 基准地址，缺省时使用当前页面地址。
 * Returns:
 *   同源返回 true；`data:`、`blob:`、`javascript:` 等一律视为非同源。
 */
export const isSameOriginUrl = (value, base) => {
  const raw = String(value ?? '').trim()
  if (!raw || UNSAFE_SCHEME_RE.test(raw)) return false
  const baseHref = base || (typeof window === 'undefined' ? '' : window.location.href)
  if (!baseHref) return false
  try {
    return new URL(raw, baseHref).origin === new URL(baseHref).origin
  } catch {
    return false
  }
}

/** 非同源图片的降级文案，保留地址便于用户自行判断。 */
export const botImageFallbackText = (src) => `图片：${src}（未加载）`

/** 非同源链接的降级文案：保留可读文本与地址，不生成可点击外链。 */
export const botLinkFallbackText = (href) => `（${href}）`

/** 被省略的可执行预览内容提示。 */
export const BOT_PREVIEW_OMITTED_TEXT = '已省略可执行预览内容。'
