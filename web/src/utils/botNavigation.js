/**
 * 为工作区实例附带显式管理上下文，由设置页按服务端授权决定是否只读降级。
 *
 * @param {object | null | undefined} instance
 * @returns {{ manage?: string }}
 */
export const botManageQuery = (instance) =>
  instance?.visibility === 'workspace' ? { manage: '1' } : {}

/**
 * 生成 Bot 设置地址，并复用工作区显式管理上下文。
 *
 * @param {string} instanceId
 * @param {object | null | undefined} instance
 * @param {string} section
 * @returns {{ path: string, query: { manage?: string } }}
 */
export const botSettingsHref = (instanceId, instance, section = 'profile') => ({
  path: `/bots/${instanceId}/settings/${section}`,
  query: botManageQuery(instance)
})

/**
 * 把旧 `?panel=` 值归一到新的主入口；运行是技术详情，不是主入口。
 *
 * @param {unknown} value
 * @returns {'conversation' | 'tasks' | 'automations' | 'memory'}
 */
export const botPanelFromQuery = (value) => {
  if (value === 'items') return 'tasks'
  if (value === 'automations' || value === 'memory') return value
  return 'conversation'
}

/**
 * 把服务端入口声明映射为路由目标，并由同一份声明保留总览页签上下文。
 *
 * @param {object} instance
 * @param {object | null | undefined} projection
 * @param {{ tab?: string }} options
 * @returns {Array<object>}
 */
export const botWorkbenchLinks = (instance, projection, { tab = '' } = {}) => {
  const instanceId = String(instance?.instance_id || '')
  const context = tab ? { tab: String(tab) } : {}
  const settingsSection = String(projection?.settings?.default_module || 'profile')
  return (Array.isArray(projection?.navigation) ? projection.navigation : []).map((entry) => {
    const id = String(entry?.id || '')
    if (id === 'settings') {
      const target = botSettingsHref(instanceId, instance, settingsSection)
      return { ...entry, href: { ...target, query: { ...target.query, ...context } } }
    }
    if (id === 'tasks') {
      return {
        ...entry,
        href: { path: `/bots/${instanceId}`, query: { ...context, panel: 'items' } }
      }
    }
    if (id === 'automations' || id === 'memory') {
      return {
        ...entry,
        href: { path: `/bots/${instanceId}`, query: { ...context, panel: id } }
      }
    }
    return { ...entry, href: { path: `/bots/${instanceId}`, query: context } }
  })
}

/**
 * 只有显式管理上下文收到 403 时，才允许设置页回退到只读读取。
 *
 * @param {object | null | undefined} failure
 * @param {boolean} manageContext
 * @returns {boolean}
 */
export const shouldRetryBotSettingsReadOnly = (failure, manageContext) => {
  if (!manageContext) return false
  const status = failure?.status ?? failure?.response?.status
  return status === 403
}

/**
 * 读取设置实例；只有显式管理上下文收到 403 时才移除查询并重读只读数据。
 *
 * @param {object} options
 * @param {string} options.instanceId
 * @param {boolean} options.manageContext
 * @param {(instanceId: string, params?: { manage: boolean }) => Promise<object>} options.getInstance
 * @param {() => Promise<void>} options.removeManageContext
 * @returns {Promise<object>}
 */
export const loadBotSettingsInstance = async ({
  instanceId,
  manageContext,
  getInstance,
  removeManageContext
}) => {
  try {
    return await getInstance(instanceId, { manage: manageContext })
  } catch (failure) {
    if (!shouldRetryBotSettingsReadOnly(failure, manageContext)) throw failure
    await removeManageContext()
    return getInstance(instanceId)
  }
}

/**
 * 读取设置页工作台投影；显式管理上下文收到 403 时移除查询并只读重试。
 *
 * @param {object} options
 * @param {string} options.instanceId
 * @param {boolean} options.manageContext
 * @param {(instanceId: string, params?: { manage: boolean }) => Promise<object>} options.getProjection
 * @param {() => Promise<void>} options.removeManageContext
 * @returns {Promise<object>}
 */
export const loadBotSettingsProjection = async ({
  instanceId,
  manageContext,
  getProjection,
  removeManageContext
}) => {
  const read = async (manage) => {
    const response = await getProjection(instanceId, { manage })
    const projection = Array.isArray(response?.projections) ? response.projections[0] : null
    if (!projection?.instance_id) throw new Error('Bot 工作台投影为空')
    return projection
  }
  try {
    return await read(manageContext)
  } catch (failure) {
    if (!shouldRetryBotSettingsReadOnly(failure, manageContext)) throw failure
    await removeManageContext()
    return read(false)
  }
}

/**
 * 为已选择的工作区生成模板创建地址，缺少工作区时不提供无上下文的入口。
 *
 * @param {string | null | undefined} workspaceId
 * @returns {{ path: string, query: Record<string, string> } | null}
 */
export const workspaceBotCreateHref = (workspaceId) => {
  const id = String(workspaceId || '').trim()
  if (!id) return null
  return {
    path: '/agent-manage',
    query: {
      tab: 'bots',
      create: '1',
      source: 'template',
      workspace_id: id
    }
  }
}
