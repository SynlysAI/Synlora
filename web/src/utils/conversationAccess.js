/** 归档只认服务端事实；非主助手不等于旧会话。 */
export const isArchivedThread = (thread) => thread?.archived === true || thread?.read_only === true

/** 把 Bot 执行线程送到所属实例的事项页，不留在普通聊天路由。 */
export const botRunDestination = (thread) => {
  const metadata = thread?.metadata || {}
  const instanceId = String(metadata.bot_instance_id || '')
  if (metadata.source !== 'bot' || !instanceId) return null
  const itemId = String(metadata.bot_item_id || '')
  return {
    path: `/bots/${encodeURIComponent(instanceId)}`,
    query: itemId ? { panel: 'items', item: itemId } : { panel: 'runs' }
  }
}
