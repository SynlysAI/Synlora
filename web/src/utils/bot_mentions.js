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
