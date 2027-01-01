import dayjs from './time.js'

const BOT_TIMESTAMP_TIMEZONE = 'Asia/Shanghai'

export const BOT_ITEM_GROUPS = [
  { status: 'NEEDS_YOU', label: '待你处理' },
  { status: 'IN_PROGRESS', label: '进行中' },
  { status: 'SUGGESTED', label: '历史发现' },
  { status: 'PLANNED', label: '计划' },
  { status: 'CLOSED', label: '已关闭' }
]

const TOOL_TIER_LABELS = {
  'research.read': '科研只读',
  'research.experiment_read': '实验只读',
  'workspace.read': '工作区只读',
  'workspace.propose': '工作区写提案',
  'research.propose': '科研写提案'
}

const ROLE_LABELS = {
  'research.topic_patrol': '课题巡检',
  'research.experiment_watch': '实验记录巡检',
  'research.alert_judge': '预警判定',
  'research.weekly_report': '周报'
}

const SOURCE_LABELS = {
  DISPATCH: '派发',
  SCHEDULE: '定时',
  EVENT: '事件',
  LOOK_AROUND: '四处看看',
  MEMORY_UPKEEP: '夜间整理'
}

const CLOSED_REASON_LABELS = {
  completed: '已完成',
  failed: '运行失败',
  cancelled: '已取消',
  dismissed: '已忽略',
  expired: '决策已过期',
  superseded: '已合并'
}

const SENSITIVE_TECHNICAL_KEY =
  /^(prompt|prompts|system_prompt|reasoning|thinking|hidden_reasoning|token|tokens|access_token|refresh_token|secret|password|authorization|credential|credentials|api_key|cookie|cookies|session|session_id|private_key|tool_args|arguments|args)$/i

const EVIDENCE_TYPE_LABELS = {
  chainstage: '科研链阶段',
  stage: '科研链阶段',
  researchchainstage: '科研链阶段',
  chain: '研究链',
  researchchain: '研究链',
  task: '科研任务',
  researchchainnodetask: '科研任务',
  issue: '工作项',
  workitem: '工作项',
  project: '项目',
  reagent: '试剂',
  experiment: '实验记录',
  reservation: '仪器预约',
  asset: '数据资产',
  material: '材料',
  report: '报告'
}

/** 读取实例当前的一句话职责。 */
export const botPurpose = (instance) => String(instance?.bot?.purpose || '').trim()

/** 是否为回填时按名称兜底的待补充职责。 */
export const botPurposePending = (instance) => instance?.bot?.purpose_pending === true

/** 将可见性转为界面用语。 */
export const botVisibilityLabel = (instance) => {
  if (instance?.visibility === 'workspace') return '工作区'
  if (instance?.visibility === 'team') return '团队'
  return '个人'
}

/** 将自动化批准状态转为可核对的界面用语。 */
export const botAutomationLabel = (state) => {
  if (state === 'approved') return '可自动化'
  if (state === 'pending_approval') return '自动化待批准'
  if (state === 'blocked') return '自动化不可用'
  return '仅人工派发'
}

/** 读取模板声明的语义化版本；没有显式版本时返回空串。 */
export const botTemplateVersion = (template) => {
  const version = template?.bot?.template?.version
  return typeof version === 'string' ? version.trim() : ''
}

/** 汇总模板库可见的治理边界，不暴露提示词、工具参数或内部批准标记。 */
export const botTemplatePolicy = (template) => {
  const state = template?.automation_state
  const automation =
    state === 'approved'
      ? '已获批准；按需启用，无值守只读运行'
      : state === 'pending_approval'
        ? '未获批；启用后也不提供自动化入口'
        : state === 'blocked'
          ? '当前配置不满足无人值守约束'
          : '仅人工派发'
  return [
    { label: '启用方式', value: '创建独立实例，不复制或改写模板定义' },
    { label: '无人值守', value: automation },
    { label: '能力边界', value: '按当前用户与工作区授权收窄' },
    {
      label: '记忆',
      value: template?.bot?.memory?.enabled
        ? '默认开启；整理修订需人工确认后生效'
        : '默认关闭；可在启用时开启'
    }
  ]
}

/** 解析并压缩证据引用，供用户先读类型与短标识，完整引用留在技术详情。 */
export const buildBotEvidence = (refs = [], { limit = 6 } = {}) => {
  const source = Array.isArray(refs) ? refs.slice(0, 50) : []
  const seen = new Set()
  const items = []
  for (const raw of source) {
    const ref = String(raw ?? '').trim()
    if (!ref || ref.length > 500 || seen.has(ref)) continue
    seen.add(ref)
    if (/^https?:\/\//i.test(ref)) {
      try {
        const url = new URL(ref)
        const tail = url.pathname.split('/').filter(Boolean).pop() || ''
        items.push({
          key: ref,
          ref,
          label: '链接引用',
          shortId: [url.hostname, tail.slice(0, 10)].filter(Boolean).join('/')
        })
        continue
      } catch {
        items.push({ key: ref, ref, label: '链接引用', shortId: '' })
        continue
      }
    }
    const separator = ref.indexOf(':')
    if (separator > 0) {
      const rawType = ref.slice(0, separator)
      const typeKey = rawType.toLowerCase().replace(/[^a-z0-9]/g, '')
      const rawId = ref.slice(separator + 1)
      items.push({
        key: ref,
        ref,
        label: EVIDENCE_TYPE_LABELS[typeKey] || '引用',
        shortId: clipText(rawId, 12)
      })
    } else {
      items.push({ key: ref, ref, label: '引用', shortId: clipText(ref, 12) })
    }
  }
  const boundedLimit = Math.max(1, Number(limit || 6))
  return {
    items: items.slice(0, boundedLimit),
    total: items.length,
    hiddenCount: Math.max(0, items.length - boundedLimit)
  }
}

/** 把目录角色与工具档位转成不泄露内部配置的能力说明。 */
export const botCapabilityLabel = (instance) => {
  const declaration = instance?.bot || {}
  const rawTools = declaration.capabilities?.requires_tools
  const rawRoles = declaration.capabilities?.roles
  const tools = Array.isArray(rawTools)
    ? rawTools.filter((item) => typeof item === 'string' && item.trim())
    : []
  const roles = Array.isArray(rawRoles)
    ? rawRoles.filter((item) => typeof item === 'string' && item.trim())
    : []
  const parts = tools.map((item) => TOOL_TIER_LABELS[item] || item)
  if (!parts.length) parts.push(...roles.map((item) => ROLE_LABELS[item] || item))
  return [...new Set(parts)].join(' · ') || '无额外工具档位'
}

/** 当前生效的普通工具确认方式；强制规则独立于该开关。 */
export const botApprovalLabel = (instance) => {
  const mode = instance?.approval_mode || instance?.bot?.approval || 'default'
  return mode === 'always_trust' ? '完全允许' : '关键审批'
}

/** 解释谁能向这个实例交代任务。 */
export const botScopeLabel = (instance) => {
  if (instance?.visibility === 'personal') return '仅自己'
  // 团队实例既可能是科研小组范围，也可能是仍在生效的存量部门与成员名单。
  if (instance?.visibility === 'team') return '团队内指定成员'
  if (instance?.plane_workspace?.ask_scope === 'users') {
    const count = Number(instance?.plane_workspace?.ask_user_ids?.length || 0)
    return count ? `指定 ${count} 位成员` : '指定成员'
  }
  return '当前工作区成员'
}

/** 汇总页头展示的工作约定，每项都直接来自真实实例字段。 */
export const botWorkAgreement = (instance) => [
  {
    label: '谁能问',
    value: botScopeLabel(instance),
    description:
      instance?.visibility === 'personal'
        ? '其他人看不到这个 Bot。'
        : '范围外的人不会出现在候选列表中。'
  },
  {
    label: '审批',
    value: botApprovalLabel(instance),
    description:
      (instance?.approval_mode || instance?.bot?.approval) === 'always_trust'
        ? '普通可选工具默认不逐次确认；强制规则与资源权限仍独立生效。'
        : '产生影响的普通工具会先确认；强制规则与资源权限仍独立生效。'
  },
  {
    label: '能力',
    value: botCapabilityLabel(instance),
    description: '实际可用范围会在执行时按当前权限收窄。'
  },
  {
    label: '自动化',
    value: botAutomationLabel(instance?.automation_state),
    description:
      instance?.automation_state === 'approved'
        ? '可按已配置的周期运行。'
        : '当前只接收人工派发。'
  },
  {
    label: '记忆',
    value: instance?.memory_enabled ? '已开启 · 修订需审阅' : '未开启',
    description: instance?.memory_enabled
      ? '整理出的修改需要确认后才会生效。'
      : '后续运行不会使用历史记忆。'
  }
]

/** 是否已经从用户的常驻 Bot 列表移除并归档。 */
export const botIsArchived = (instance) => Boolean(instance?.archived_at)

/** 实例状态的用户语言；失效绑定的旧记录按接入失败说明。 */
export const botStatusLabel = (value) => {
  const instance = value && typeof value === 'object' ? value : null
  if (botIsArchived(instance)) return '已移除'
  const status = instance?.status || value
  if (status === 'INVALID') {
    return instance?.invalid_reason === 'binding_revoked' ? '接入失败' : '实例不可用'
  }
  if (status === 'PENDING_BINDING' && instance?.binding_error) return '等待重试'
  return (
    {
      ACTIVE: '可派发',
      PENDING_BINDING: '等待接入 Plane',
      PAUSED: '已暂停'
    }[status] || status
  )
}

/** 解释实例为什么不能派发，以及当前可做的动作。 */
export const botStatusDetail = (instance) => {
  if (botIsArchived(instance)) return '已移除，历史与记忆仍保留'
  if (instance?.binding_error === 'plane_account_not_linked') {
    return '当前账号尚未关联该 Plane 工作区'
  }
  if (instance?.binding_error === 'binding_failed') return '上次接入失败，可以重新接入'
  if (instance?.status === 'INVALID') {
    if (instance?.invalid_reason === 'binding_revoked') return 'Plane 接入未完成'
    if (instance?.invalid_reason === 'owner_inactive') return '启用者账号已不可用'
    if (instance?.invalid_reason === 'unattended_revoked') return '无人值守授权已撤销'
    return 'Bot 定义或目录状态不可用'
  }
  if (instance?.status === 'ACTIVE') return '可按当前授权派发和处理事项'
  if (instance?.status === 'PENDING_BINDING') return '正在接入 Plane 工作区'
  if (instance?.status === 'PAUSED') return '已暂停，可恢复使用'
  return botStatusLabel(instance)
}

/** 将时间格式化为紧凑的上海时间。 */
export const formatBotTimestamp = (value, now = Date.now()) => {
  if (!value) return ''
  const parsed = dayjs(value)
  if (!parsed.isValid()) return ''
  const date = parsed.utc().tz(BOT_TIMESTAMP_TIMEZONE)
  const current = dayjs(now).utc().tz(BOT_TIMESTAMP_TIMEZONE)
  const time = date.format('HH:mm')
  if (date.year() !== current.year()) {
    return `${date.format('YYYY年M月D日')} ${time}`
  }
  if (date.isSame(current, 'day')) return time
  if (date.isSame(current.subtract(1, 'day'), 'day')) return `昨天 ${time}`
  return `${date.format('M月D日')} ${time}`
}

/** 页头的最近活动说明。 */
export const botLastActivityLabel = (instance, now = Date.now()) => {
  const timestamp = formatBotTimestamp(instance?.last_activity_at, now)
  return timestamp ? `最近活动 ${timestamp}` : '尚无事项'
}

/** 按待你处理、可派发、最近活动排序；名称作为稳定兜底。 */
export const sortBotInstances = (instances = []) =>
  [...instances].sort((left, right) => {
    const leftPriority =
      Number(left.counts?.needs_you || 0) > 0 ? 0 : left.status === 'ACTIVE' ? 1 : 2
    const rightPriority =
      Number(right.counts?.needs_you || 0) > 0 ? 0 : right.status === 'ACTIVE' ? 1 : 2
    if (leftPriority !== rightPriority) return leftPriority - rightPriority
    const activityDelta = String(right.last_activity_at || '').localeCompare(
      String(left.last_activity_at || '')
    )
    if (activityDelta) return activityDelta
    const nameDelta = String(left.display?.name || left.bot_slug).localeCompare(
      String(right.display?.name || right.bot_slug),
      'zh-CN'
    )
    return nameDelta || String(left.instance_id).localeCompare(String(right.instance_id))
  })

/** 选出最多两条真实建议：当前页面优先，其次通用建议，最后回退首条。 */
export const botEntryHints = (target, pageKind = '', limit = 2) => {
  const raw = Array.isArray(target?.bot?.entry_hints) ? target.bot.entry_hints : []
  const hints = raw.flatMap((hint) => {
    if (!hint || typeof hint !== 'object') return []
    const label = typeof hint.label === 'string' ? hint.label.trim() : ''
    if (!label) return []
    const pageKinds = Array.isArray(hint.page_kinds)
      ? hint.page_kinds.filter((item) => typeof item === 'string')
      : []
    return [{ label, pageKinds }]
  })
  if (!hints.length) return []
  const kind = String(pageKind || '').trim()
  const matching = kind ? hints.filter((hint) => hint.pageKinds.includes(kind)) : []
  const general = hints.filter((hint) => !hint.pageKinds.length || hint.pageKinds.includes('*'))
  const seen = new Set()
  const result = []
  for (const hint of [...matching, ...general, ...hints]) {
    if (seen.has(hint.label)) continue
    seen.add(hint.label)
    result.push(hint.label)
    if (result.length >= Math.max(1, limit)) break
  }
  return result
}

/** 事项来源的中文名称。 */
export const itemSourceLabel = (source) => SOURCE_LABELS[String(source || '')] || 'Bot'

const isCompletedFinding = (item) =>
  item?.status === 'CLOSED' &&
  item?.closed_reason === 'completed' &&
  (item?.result?.kind === 'finding' ||
    (item?.source === 'LOOK_AROUND' &&
      Array.isArray(item?.result?.envelope?.findings) &&
      item.result.envelope.findings.length > 0))

/** 显示状态的用户语言；失败起跑优先显示“运行未能启动”。 */
export const itemStatusLabel = (item) => {
  if (item?.start_failed) return '运行未能启动'
  if (item?.status === 'NEEDS_YOU') {
    return item.decision?.can_answer === false ? '等待发起人处理' : '待你处理'
  }
  if (item?.status === 'IN_PROGRESS') return '进行中'
  if (item?.status === 'SUGGESTED') return '历史发现'
  if (item?.status === 'PLANNED') return '排队中'
  if (isCompletedFinding(item)) return '发现'
  if (item?.status === 'CLOSED') return CLOSED_REASON_LABELS[item.closed_reason] || '已关闭'
  return String(item?.status || '未知状态')
}

/** 状态的视觉语气。 */
export const itemStatusTone = (item) => {
  if (item?.start_failed || item?.closed_reason === 'failed') return 'danger'
  if (item?.status === 'NEEDS_YOU') return 'warning'
  if (item?.status === 'IN_PROGRESS') return 'active'
  if (item?.status === 'SUGGESTED' || item?.status === 'PLANNED') return 'muted'
  if (item?.closed_reason === 'completed') return 'success'
  return 'muted'
}

/** 事项卡片上的来源、发起人与更新时间。 */
export const itemMetaLabel = (item, now = Date.now()) => {
  const requester =
    item?.requester &&
    typeof item.requester === 'object' &&
    typeof item.requester.label === 'string'
      ? item.requester.label.trim()
      : ''
  const timestamp = formatBotTimestamp(item?.updated_at || item?.created_at, now)
  return [
    itemSourceLabel(item?.source),
    requester && item?.source === 'DISPATCH' ? requester : '',
    timestamp ? `更新于 ${timestamp}` : ''
  ]
    .filter(Boolean)
    .join(' · ')
}

/** 根据派发返回的真实状态生成回执，并判断是否保留尚未成功提交的草稿。 */
export const botDispatchReceipt = (item, botLabel) => {
  if (item?.start_failed) {
    return {
      tone: 'danger',
      message: `运行未能启动：${item.error_code || '未知错误'}。已有输入和材料未改动。`,
      keepDraft: true
    }
  }
  if (item?.status === 'PLANNED') {
    return {
      tone: 'success',
      message: `已交给 ${botLabel}，已加入计划，等待开始。`,
      keepDraft: false
    }
  }
  if (item?.status === 'NEEDS_YOU') {
    return {
      tone: 'warning',
      message: `已交给 ${botLabel}，现在需要你处理一项决定。`,
      keepDraft: false
    }
  }
  if (item?.status === 'SUGGESTED') {
    return {
      tone: 'success',
      message: `已交给 ${botLabel}，已生成只读发现，可查看依据或继续追问。`,
      keepDraft: false
    }
  }
  if (item?.status === 'CLOSED') {
    return {
      tone: 'warning',
      message: `已交给 ${botLabel}，事项已关闭，详情见事项记录。`,
      keepDraft: false
    }
  }
  return {
    tone: 'success',
    message: `已交给 ${botLabel}，事项已创建并开始处理。`,
    keepDraft: false
  }
}

const clipText = (value, max = 240) => {
  const text = String(value ?? '')
    .replace(/\s+/g, ' ')
    .trim()
  if (!text) return ''
  return text.length > max ? `${text.slice(0, max - 1)}…` : text
}

const decisionLabel = (decision) => {
  if (!decision || typeof decision !== 'object') return '等待你的选择'
  if (decision.kind === 'question') return '需要你回答一个问题'
  if (decision.kind === 'approval') return '需要你批准一项操作'
  if (decision.kind === 'proposal') return '需要你确认一项提案'
  return '需要你处理一项决定'
}

const closedReasonLabel = (reason) => {
  if (reason === 'completed') return '事项已完成'
  if (reason === 'failed') return '事项未完成'
  if (reason === 'cancelled') return '事项已取消'
  if (reason === 'dismissed') return '发现已忽略'
  if (reason === 'expired') return '决策已过期'
  if (reason === 'superseded') return '发现已合并'
  return '事项已关闭'
}

const isRedundantStatusChange = (events, index) => {
  const current = events[index]
  const next = events[index + 1]
  if (!current || !next || current.type !== 'item.status_changed') return false
  const to = String(current.payload?.to || '')
  if (to === 'IN_PROGRESS' && ['run.started', 'item.answered'].includes(next.type)) return true
  if (to === 'NEEDS_YOU' && next.type === 'item.needs_you') return true
  return to === 'CLOSED' && next.type === 'item.closed'
}

const mapTimelineEvent = (event, summary) => {
  const payload = event.payload || {}
  if (event.type === 'item.created') {
    const doneMeans = clipText(payload.done_means)
    return {
      label: '事项已创建',
      detail: doneMeans ? `完成标准：${doneMeans}` : '未填写完成标准',
      tone: 'muted'
    }
  }
  if (event.type === 'item.status_changed') {
    const to = String(payload.to || '')
    if (to === 'PLANNED') return { label: '已加入计划', detail: '等待开始处理', tone: 'muted' }
    if (to === 'IN_PROGRESS')
      return { label: '开始处理', detail: 'Bot 已接手这件事', tone: 'active' }
    if (to === 'NEEDS_YOU') return { label: '需要你决定', detail: '等待你的选择', tone: 'warning' }
    if (to === 'SUGGESTED')
      return { label: '历史建议', detail: '已转为只读发现，不再提供执行入口', tone: 'muted' }
    if (to === 'CLOSED')
      return { label: '事项已关闭', detail: '可查看结果或关闭说明', tone: 'muted' }
    return { label: '状态已更新', detail: to || '处理阶段发生变化', tone: 'muted' }
  }
  if (event.type === 'run.started') {
    return { label: '开始处理', detail: '已创建运行并开始执行', tone: 'active' }
  }
  if (event.type === 'item.progress') {
    return {
      label: '正在处理',
      detail: clipText(payload.text || payload.summary || payload.message, 220) || '等待下一步进展',
      tone: 'active'
    }
  }
  if (event.type === 'item.needs_you') {
    return { label: decisionLabel(payload.decision), detail: '处理后会继续运行', tone: 'warning' }
  }
  if (event.type === 'item.answered') {
    return { label: '已记录你的回答', detail: 'Bot 正在继续处理', tone: 'active' }
  }
  if (event.type === 'item.proposal') {
    const action = clipText(payload.action_key || payload.capability?.capability_id, 80)
    const summary = clipText(payload.diff?.summary, 180)
    const parts = [action, summary].filter(Boolean)
    if (payload.auto_execute) parts.push('已获无人值守批准，将自动执行')
    return {
      label: '已生成操作提案',
      detail: parts.join(' · ') || '等待用户确认后执行',
      tone: 'warning'
    }
  }
  if (event.type === 'item.proposal.accepted') {
    if (payload.auto_execute) {
      return { label: '操作提案已自动进入执行', detail: '按平台管理员批准执行，无需用户确认', tone: 'active' }
    }
    return { label: '已接受操作提案', detail: '等待执行容量，系统会自动继续', tone: 'active' }
  }
  if (event.type === 'item.proposal.executed') {
    return { label: '操作提案已执行', detail: '已由领域命令提交并回读结果', tone: 'success' }
  }
  if (event.type === 'item.proposal.failed' || event.type === 'item.proposal.invalidated') {
    const failure = payload.failure && typeof payload.failure === 'object' ? payload.failure : {}
    return {
      label: event.type.endsWith('invalidated') ? '操作提案已失效' : '操作提案未执行',
      detail: clipText(failure.message || failure.code || payload.reason) || '需要重新查看最新变化',
      tone: 'danger'
    }
  }
  if (event.type === 'item.proposal.expired' || event.type === 'item.proposal.cancelled' || event.type === 'item.proposal.rejected') {
    return {
      label: event.type.endsWith('expired')
        ? '操作提案已过期'
        : event.type.endsWith('cancelled')
          ? '操作提案已取消'
          : '操作提案已拒绝',
      detail: '当前变化不会继续执行',
      tone: 'muted'
    }
  }
  if (event.type === 'run.completed') {
    return { label: '运行完成', detail: '正在整理结果', tone: 'success' }
  }
  if (event.type === 'item.result') {
    const result = payload.result && typeof payload.result === 'object' ? payload.result : {}
    const envelope =
      result.envelope && typeof result.envelope === 'object' ? result.envelope : result
    const evidenceCount = Array.isArray(payload.evidence_refs) ? payload.evidence_refs.length : 0
    const detail = clipText(envelope.summary || summary) || '已生成结构化结果'
    return {
      label: '已生成结果',
      detail: evidenceCount ? `${detail}（附 ${evidenceCount} 项证据）` : detail,
      tone: 'success'
    }
  }
  if (event.type === 'run.failed') {
    return {
      label: '运行失败',
      detail: clipText(payload.message || payload.code) || '本次运行没有完成',
      tone: 'danger'
    }
  }
  if (event.type === 'run.cancelled') {
    return { label: '已取消', detail: '本次运行已停止', tone: 'muted' }
  }
  if (event.type === 'item.closed') {
    const note = clipText(payload.close_note)
    return {
      label: closedReasonLabel(payload.closed_reason),
      detail: note || '已保留关闭记录',
      tone:
        payload.closed_reason === 'failed'
          ? 'danger'
          : payload.closed_reason === 'completed'
            ? 'success'
            : 'muted'
    }
  }
  if (event.type === 'memory.updated') {
    if (payload.author_kind === 'upkeep' || payload.pending === true) {
      const revision = Number(payload.revision || 0)
      return {
        label: revision ? `记忆整理 v${revision} 待审` : '记忆整理待审',
        detail: '确认前不会改变当前生效记忆',
        tone: 'warning'
      }
    }
    return {
      label: '记忆已更新',
      detail: clipText(payload.diff_summary) || '已生成新的记忆修订',
      tone: 'muted'
    }
  }
  if (event.type === 'memory.reviewed') {
    const revision = Number(payload.revision || 0)
    if (payload.accepted === false) {
      return {
        label: revision ? `记忆整理 v${revision} 已退回` : '记忆整理已退回',
        detail: '当前生效记忆保持不变',
        tone: 'muted'
      }
    }
    return {
      label: revision ? `记忆整理 v${revision} 已生效` : '记忆整理已审阅',
      detail: '修订已由人工确认并应用到当前记忆',
      tone: 'success'
    }
  }
  const fallback = clipText(
    payload.summary || payload.message || payload.text || payload.title,
    220
  )
  return fallback ? { label: '运行更新', detail: fallback, tone: 'muted' } : null
}

/** 把协议事项事件转成用户语言，合并连续同阶段进度，并默认只展示最近 12 条。 */
export const buildBotTimeline = (events = [], { limit = 12, summary = '' } = {}) => {
  const boundedLimit = Math.max(1, Number(limit || 12))
  const ordered = [...events].sort((left, right) => {
    const leftSeq = Number(left.seq)
    const rightSeq = Number(right.seq)
    if (Number.isFinite(leftSeq) && Number.isFinite(rightSeq) && leftSeq !== rightSeq) {
      return leftSeq - rightSeq
    }
    return String(left.seq).localeCompare(String(right.seq))
  })
  const entries = []
  ordered.forEach((event, index) => {
    if (isRedundantStatusChange(ordered, index)) return
    const mapped = mapTimelineEvent(event, String(summary || ''))
    if (!mapped) return
    const time = formatBotTimestamp(event.created_at)
    const phase =
      event.type === 'item.progress' ? String(event.payload?.phase || 'tool') : undefined
    const previous = entries[entries.length - 1]
    if (
      event.type === 'item.progress' &&
      previous?.type === 'item.progress' &&
      previous.phase === phase
    ) {
      previous.repeat += 1
      if (mapped.detail) previous.detail = mapped.detail
      if (time) previous.time = time
      previous.tone = 'active'
      return
    }
    entries.push({
      key: `${String(event.seq)}-${event.type}-${index}`,
      seq: String(event.seq),
      type: event.type,
      label: mapped.label,
      detail: mapped.detail,
      time,
      tone: mapped.tone,
      repeat: 1,
      phase
    })
  })
  const visibleEntries = entries.slice(-boundedLimit)
  return {
    entries,
    visibleEntries,
    hiddenCount: Math.max(0, entries.length - visibleEntries.length)
  }
}

/** 递归移除提示词、隐藏推理、Token 与工具参数全文，并限制技术字段长度。 */
export const redactTechnicalValue = (value, depth = 0) => {
  if (depth > 8) return '[已截断]'
  if (typeof value === 'string') return value.length > 2000 ? `${value.slice(0, 1999)}…` : value
  if (Array.isArray(value)) return value.map((item) => redactTechnicalValue(item, depth + 1))
  if (!value || typeof value !== 'object') return value
  const result = {}
  Object.entries(value).forEach(([key, item]) => {
    if (SENSITIVE_TECHNICAL_KEY.test(key)) return
    result[key] = redactTechnicalValue(item, depth + 1)
  })
  return result
}

/** 组装技术详情：运行 ID、证据 ID、结构化结果与脱敏后的原始事件。 */
export const buildTechnicalDetails = (item, events = []) => ({
  item_id: item?.item_id ?? null,
  run_id: item?.run?.run_id ?? null,
  status: item?.status ?? null,
  closed_reason: item?.closed_reason ?? null,
  start_failed: item?.start_failed === true,
  error_code: item?.error_code ?? null,
  evidence_refs: Array.isArray(item?.evidence_refs) ? item.evidence_refs : [],
  result: redactTechnicalValue(item?.result ?? null),
  events: events.map((event) => ({
    seq: event.seq,
    type: event.type,
    created_at: event.created_at ?? null,
    payload: redactTechnicalValue(event.payload || {})
  }))
})
