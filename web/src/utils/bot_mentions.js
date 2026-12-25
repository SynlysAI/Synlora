/** Bot 的展示名；协议未带 display 时退回稳定标识。 */
export const botDisplayName = (instance) =>
  String(instance?.display?.name || instance?.bot_slug || 'Bot')

const visibilityLabel = (instance) => {
  if (instance?.visibility === 'workspace') return '工作区'
  if (instance?.visibility === 'team') return '团队'
  return '个人'
}

/** 同名多实例用可见性/短 ID 生成可直接派发的唯一 @ 名称。 */
export const botMentionName = (instance, instances = []) => {
  const name = botDisplayName(instance)
  const sameName = instances.filter(
    (candidate) => botDisplayName(candidate).toLowerCase() === name.toLowerCase()
  )
  if (sameName.length <= 1) return name
  const visibility = visibilityLabel(instance)
  const sameVisibility = sameName.filter(
    (candidate) => visibilityLabel(candidate) === visibility
  )
  return sameVisibility.length > 1
    ? `${name}（${visibility}·${String(instance.instance_id || '').slice(0, 6)}）`
    : `${name}（${visibility}）`
}

/**
 * 从主会话文本中解析首个 `@Bot` 派发标记。
 * 返回实例与真正交给 Bot 的意图；没有匹配或意图为空时 intent 为空串。
 */
export const parseBotDispatch = (value, instances = [], preferredInstanceId = '') => {
  const text = String(value || '')
  if (!text.includes('@')) return null
  const preferred =
    instances.find((instance) => instance.instance_id === preferredInstanceId) || null
  const ordered = [...instances].sort((left, right) => {
    const activeDelta = Number(right.status === 'ACTIVE') - Number(left.status === 'ACTIVE')
    if (activeDelta) return activeDelta
    const leftName = botMentionName(left, instances)
    const rightName = botMentionName(right, instances)
    return rightName.length - leftName.length
  })
  const candidates = preferred
    ? [preferred, ...ordered.filter((instance) => instance !== preferred)]
    : ordered
  for (const instance of candidates) {
    const sameName = instances.filter(
      (candidate) =>
        botDisplayName(candidate).toLowerCase() ===
        botDisplayName(instance).toLowerCase()
    )
    const names = [
      botMentionName(instance, instances),
      ...(sameName.length === 1 || preferred === instance ? [botDisplayName(instance)] : []),
      instance.bot_slug
    ]
      .filter(Boolean)
      .sort((left, right) => right.length - left.length)
    for (const name of names) {
      const marker = `@${name}`
      let offset = 0
      while (offset < text.length) {
        const index = text.toLowerCase().indexOf(marker.toLowerCase(), offset)
        if (index < 0) break
        offset = index + 1
        const before = text[index - 1] || ''
        const following = text[index + marker.length] || ''
        if ((before && !/\s/.test(before)) || (following && !/\s/.test(following))) continue
        return {
          instance,
          intent: `${text.slice(0, index)} ${text.slice(index + marker.length)}`
            .replace(/\s+/g, ' ')
            .trim()
        }
      }
    }
  }
  return null
}
