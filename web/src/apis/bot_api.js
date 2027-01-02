import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from './base'
import { buildClosePayload, buildDispatchPayload } from '../utils/botPayloads'

export const requestId = (prefix) => {
  const suffix =
    globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(16).slice(2)}`
  return `${prefix}-${suffix}`
}

const queryString = (params = {}) => {
  const query = new URLSearchParams()
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') query.set(key, String(value))
  })
  const text = query.toString()
  return text ? `?${text}` : ''
}

const workbenchProjectionQuery = (instanceIds = []) =>
  queryString({ instance_ids: instanceIds.length ? instanceIds.join(',') : undefined })

export const botApi = {
  /** 列出当前用户可问的常驻 Bot 实例。 */
  listInstances: async (params = {}) => {
    const response = await apiGet(
      `/api/bots${queryString({
        limit: 100,
        archived: params.archived,
        plane_workspace_id: params.plane_workspace_id,
        cursor: params.cursor
      })}`
    )
    const ids = (Array.isArray(response?.instances) ? response.instances : [])
      .map((instance) => String(instance?.instance_id || ''))
      .filter(Boolean)
    const projectionResponse = ids.length
      ? await apiGet(`/api/bots/workbench-projection${workbenchProjectionQuery(ids)}`)
      : { projections: [] }
    return {
      ...response,
      projections: Array.isArray(projectionResponse?.projections)
        ? projectionResponse.projections
        : []
    }
  },

  /** 读取单个实例的工作台投影；管理上下文由调用方显式声明。 */
  getWorkbenchProjection: (instanceId, params = {}) =>
    apiGet(
      `/api/bots/workbench-projection${queryString({
        instance_id: instanceId,
        manage: params.manage ? 'true' : ''
      })}`
    ),

  /** 读取任务简报表单目录与当前适用性。 */
  getTaskBriefForm: (instanceId, params = {}) =>
    apiGet(
      `/api/bots/${encodeURIComponent(instanceId)}/task-brief-form${queryString({
        surface: params.surface || 'dispatch',
        automation_id: params.automation_id
      })}`
    ),

  /** 只读预览任务简报表单当前选择，不创建运行或自动化。 */
  resolveTaskBriefForm: (instanceId, payload, params = {}) =>
    apiPost(
      `/api/bots/${encodeURIComponent(instanceId)}/task-brief-form/resolve${queryString({
        surface: params.surface || 'dispatch',
        automation_id: params.automation_id
      })}`,
      payload
    ),

  /** 读取通知目录、当前收件人与资格跳过原因。 */
  getNotificationSettings: (instanceId) =>
    apiGet(`/api/bots/${encodeURIComponent(instanceId)}/notification-settings`),

  /** 只读预览待保存的通知成员或角色选择。 */
  resolveNotificationSelection: (instanceId, payload) =>
    apiPost(
      `/api/bots/${encodeURIComponent(instanceId)}/notification-settings/resolve`,
      payload
    ),

  /** 读取当前事项的通知命中与跳过原因；仅管理者可用。 */
  getItemNotificationSettings: (itemId) =>
    apiGet(`/api/bots/items/${encodeURIComponent(itemId)}/notification-settings`),

  /** 读取实例等待启动的运行队列。 */
  getExecutionQueue: (instanceId, limit = 100) =>
    apiGet(
      `/api/bots/${encodeURIComponent(instanceId)}/execution-queue${queryString({ limit })}`
    ),

  /** 读取事项的待启动队列、Run 与 Worker attempt 技术详情。 */
  getItemExecutionDetail: (itemId) =>
    apiGet(`/api/bots/items/${encodeURIComponent(itemId)}/execution-detail`),

  /** 聚合当前用户可问实例的待处理 / 进行中事项。 */
  listOverviewItems: (params = {}) =>
    apiGet(
      `/api/bots/overview/items${queryString({
        status: params.status,
        limit: params.limit || 20,
        cursor: params.cursor
      })}`
    ),

  createInstance: (payload) =>
    apiPost('/api/bots', { request_id: requestId('bot-create'), ...payload }),

  getInstance: (instanceId, params = {}) =>
    apiGet(
      `/api/bots/${encodeURIComponent(instanceId)}${queryString({
        manage: params.manage ? 'true' : ''
      })}`
    ),

  /** 把未接入的个人/团队实例接入当前用户的 Plane 工作区。 */
  attachWorkspace: (instanceId, workspaceId = '') =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/attach-workspace`, {
      request_id: requestId('bot-attach-workspace'),
      ...(workspaceId ? { workspace_id: workspaceId } : {})
    }),

  /** 当前用户可接入的 Plane 工作区。 */
  listPlaneWorkspaces: () => apiGet('/api/bots/plane-workspaces'),

  /** 当前账号在 Plane 中可管理的工作区。 */
  listManageableWorkspaces: () => apiGet('/api/bots/workspace-management/workspaces'),

  /** 一个工作区的实时 Bot 管理视图。 */
  getWorkspaceManagement: (workspaceId, instanceId = '') =>
    apiGet(
      `/api/bots/workspace-management/workspaces/${encodeURIComponent(workspaceId)}${queryString({
        instance_id: instanceId
      })}`
    ),

  /** 新建或复用原实例上架到工作区；调用方负责保持 request_id 稳定。 */
  publishWorkspaceBot: (workspaceId, payload) =>
    apiPost(
      `/api/bots/workspace-management/workspaces/${encodeURIComponent(workspaceId)}/publish`,
      payload
    ),

  updateWorkspaceScope: (instanceId, payload) =>
    apiPost(
      `/api/bots/workspace-management/bindings/${encodeURIComponent(instanceId)}/scope`,
      payload
    ),

  pauseWorkspaceBot: (instanceId, payload) =>
    apiPost(
      `/api/bots/workspace-management/bindings/${encodeURIComponent(instanceId)}/pause`,
      payload
    ),

  resumeWorkspaceBot: (instanceId, payload) =>
    apiPost(
      `/api/bots/workspace-management/bindings/${encodeURIComponent(instanceId)}/resume`,
      payload
    ),

  unpublishWorkspaceBot: (instanceId, payload) =>
    apiPost(
      `/api/bots/workspace-management/bindings/${encodeURIComponent(instanceId)}/unpublish`,
      payload
    ),

  updateInstance: (instanceId, payload) =>
    apiPatch(`/api/bots/${encodeURIComponent(instanceId)}`, {
      request_id: requestId('bot-update'),
      ...payload
    }),

  /** 停止并移除个人或团队实例；历史、运行与记忆保留。 */
  archiveInstance: (instanceId, revision) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/archive`, {
      request_id: requestId('bot-archive'),
      revision
    }),

  /** 重新启用已移除或旧接入失败的实例，保留原历史。 */
  reactivateInstance: (instanceId, revision) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/reactivate`, {
      request_id: requestId('bot-reactivate'),
      revision
    }),

  /** 模板库：目录里发布 Bot 声明的主智能体。 */
  listTemplates: () => apiGet('/api/bots/templates'),

  /** 内置头像目录与分类。 */
  listAvatars: () => apiGet('/api/bots/avatars'),

  uploadAvatar: (file) => {
    const formData = new FormData()
    formData.append('file', file)
    return apiPost('/api/bots/avatar', formData)
  },

  listTeamOptions: () => apiGet('/api/bots/team-options'),

  /** 可见范围候选项：可直接生效的小组、需审批的小组与全员可见资格。 */
  listScopeOptions: (workspaceId = '') =>
    apiGet(`/api/bots/scope-options${queryString({ workspace_id: workspaceId })}`),

  /** 待裁决的可见范围申请；只有主 PI、管理员与超级管理员可读。 */
  listScopeApprovals: (workspaceId = '', limit = 200) =>
    apiGet(`/api/bots/scope-approvals${queryString({ workspace_id: workspaceId, limit })}`),

  /** 实例的范围治理事实：生效范围、最近申请与最近一次代归档。 */
  getGovernance: (instanceId) => apiGet(`/api/bots/${encodeURIComponent(instanceId)}/governance`),

  /** 按当前 Plane 组织成员显式刷新范围快照。 */
  refreshScope: (instanceId) => apiPost(`/api/bots/${encodeURIComponent(instanceId)}/scope/refresh`, {}),

  /** 批准或驳回一条可见范围申请。 */
  decideScopeApproval: (instanceId, payload) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/scope-approval/decide`, payload),

  /** 主 PI 与管理员按显式实例标识代 owner 归档。 */
  adminArchiveInstance: (instanceId, payload) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/admin-archive`, payload),

  /** 无人值守写入批准：启用者只读状态，平台权限持有者读取完整记录。 */
  listUnattendedApprovals: (instanceId) =>
    apiGet(`/api/bots/${encodeURIComponent(instanceId)}/unattended-approvals`),

  /** 实例所在工作区的精确能力目录；用于选择要批准的无人值守命令。 */
  getCapabilityCatalog: (instanceId) =>
    apiGet(`/api/bots/${encodeURIComponent(instanceId)}/capability-catalog`),

  /** 平台管理员创建绑定确切能力版本与约束的无人值守写入批准。 */
  createUnattendedApproval: (instanceId, payload) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/unattended-approvals`, {
      ...payload,
      request_id: payload.request_id || requestId('bot-unattended-approval')
    }),

  /** 平台管理员立即撤销一项无人值守写入批准。 */
  revokeUnattendedApproval: (instanceId, approvalId, payload = {}) =>
    apiPost(
      `/api/bots/${encodeURIComponent(instanceId)}/unattended-approvals/${encodeURIComponent(approvalId)}/revoke`,
      payload
    ),

  createDraft: (payload) => apiPost('/api/bots/drafts', payload),

  getDraft: (draftId) => apiGet(`/api/bots/drafts/${encodeURIComponent(draftId)}`),

  applyDraft: (draftId, payload) =>
    apiPost(`/api/bots/drafts/${encodeURIComponent(draftId)}/apply`, {
      request_id: requestId('bot-apply'),
      ...payload
    }),

  getDefinition: (instanceId) => apiGet(`/api/bots/${encodeURIComponent(instanceId)}/definition`),

  updateDefinition: (instanceId, payload) =>
    apiPatch(`/api/bots/${encodeURIComponent(instanceId)}/definition`, {
      request_id: requestId('bot-definition'),
      ...payload
    }),

  /** 读取一个实例的事项。 */
  listItems: (instanceId, params = {}) =>
    apiGet(
      `/api/bots/${encodeURIComponent(instanceId)}/items${queryString({
        limit: params.limit || 100,
        status: params.status,
        cursor: params.cursor
      })}`
    ),

  /** 读取当前用户与实例的私密主对话。 */
  listChat: (instanceId, limit = 50) =>
    apiGet(`/api/bots/${encodeURIComponent(instanceId)}/chat${queryString({ limit })}`),

  /** 读取当前用户在该实例内可处理的提案引用。 */
  listProposals: (instanceId, limit = 100) =>
    apiGet(`/api/bots/${encodeURIComponent(instanceId)}/proposals${queryString({ limit })}`),

  /** 接受精确提案并排入持久执行队列。 */
  acceptProposal: (proposalId, payload = {}) =>
    apiPost(`/api/bots/proposals/${encodeURIComponent(proposalId)}/accept`, {
      request_id: requestId('bot-proposal-accept'),
      ...payload
    }),

  /** 拒绝提案并取消尚未执行的尝试。 */
  rejectProposal: (proposalId) =>
    apiPost(`/api/bots/proposals/${encodeURIComponent(proposalId)}/reject`, {
      request_id: requestId('bot-proposal-reject')
    }),

  getItem: (itemId) => apiGet(`/api/bots/items/${encodeURIComponent(itemId)}`),

  itemEvents: (itemId, params = {}) =>
    apiGet(
      `/api/bots/items/${encodeURIComponent(itemId)}/events${queryString({
        limit: params.limit || 200,
        tail: params.tail === false ? 'false' : 'true',
        after_seq: params.after_seq
      })}`
    ),

  dispatch: (instanceId, intent, params = null, doneMeans = '', collaboration = null) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/dispatch`, {
      ...buildDispatchPayload(intent, params, doneMeans, collaboration)
    }),

  answer: (itemId, payload) =>
    apiPost(`/api/bots/items/${encodeURIComponent(itemId)}/answer`, {
      request_id: requestId('bot-answer'),
      payload
    }),

  acceptItem: (itemId) =>
    apiPost(`/api/bots/items/${encodeURIComponent(itemId)}/accept`, {
      request_id: requestId('bot-accept')
    }),

  closeItem: (itemId, reason = 'cancelled', closeNote = '') =>
    apiPost(`/api/bots/items/${encodeURIComponent(itemId)}/close`, {
      ...buildClosePayload(reason, closeNote)
    }),

  rerun: (itemId, intent) =>
    apiPost(`/api/bots/items/${encodeURIComponent(itemId)}/rerun`, {
      request_id: requestId('bot-rerun'),
      ...(intent ? { intent } : {})
    }),

  listAutomations: (instanceId) =>
    apiGet(`/api/bots/${encodeURIComponent(instanceId)}/automations`),

  createAutomation: (instanceId, payload) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/automations`, {
      request_id: requestId('bot-automation'),
      ...payload
    }),

  updateAutomation: (instanceId, automationId, payload) =>
    apiPatch(
      `/api/bots/${encodeURIComponent(instanceId)}/automations/${encodeURIComponent(automationId)}`,
      { request_id: requestId('bot-automation-update'), ...payload }
    ),

  deleteAutomation: (instanceId, automationId) =>
    apiDelete(
      `/api/bots/${encodeURIComponent(instanceId)}/automations/${encodeURIComponent(automationId)}`
    ),

  runAutomationNow: (instanceId, automationId) =>
    apiPost(
      `/api/bots/${encodeURIComponent(instanceId)}/automations/${encodeURIComponent(automationId)}/run-now`,
      { request_id: requestId('bot-automation-run') }
    ),

  getMemory: (instanceId) => apiGet(`/api/bots/${encodeURIComponent(instanceId)}/memory`),

  getMemoryRevision: (instanceId, revision) =>
    apiGet(`/api/bots/${encodeURIComponent(instanceId)}/memory/revisions/${revision}`),

  saveMemory: (instanceId, content) =>
    apiPut(`/api/bots/${encodeURIComponent(instanceId)}/memory`, {
      request_id: requestId('bot-memory'),
      content
    }),

  restoreMemory: (instanceId, revision) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/memory/restore`, {
      request_id: requestId('bot-memory-restore'),
      revision
    }),

  reviewMemory: (instanceId, revision, accepted = true) =>
    apiPost(`/api/bots/${encodeURIComponent(instanceId)}/memory/review`, {
      request_id: requestId('bot-memory-review'),
      revision,
      accepted
    }),

  listRuns: (instanceId, params = {}) =>
    apiGet(
      `/api/bots/runs${queryString({
        instance_id: instanceId,
        status: params.status,
        limit: params.limit || 50,
        cursor: params.cursor
      })}`
    ),

  getRun: (runId) => apiGet(`/api/bots/runs/${encodeURIComponent(runId)}`),

  runEvents: (runId) => apiGet(`/api/bots/runs/${encodeURIComponent(runId)}/events`),

  cancelRun: (runId) =>
    apiPost(`/api/bots/runs/${encodeURIComponent(runId)}/cancel`, {
      request_id: requestId('bot-run-cancel')
    })
}
