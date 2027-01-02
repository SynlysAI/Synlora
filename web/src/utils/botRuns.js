import { botSafeResultText } from './botChat.js'
import {
  botResultArtifacts,
  botResultEnvelope,
  botResultSchema,
  botResultUnverifiedPaths
} from './botResultAdapter.js'

/** 运行页只在可由后端重跑的终态展示重跑入口。 */
export const canRerunBotRun = (run) =>
  Boolean(run) &&
  ['completed', 'failed', 'cancelled'].includes(run.status) &&
  !(run.kind === 'look_around' && run.status === 'completed') &&
  run.kind !== 'memory_upkeep'

/** 内置 Plane 角色没有工作区时，相关自动化只能等待绑定。 */
export const botAutomationNeedsPlane = (instance, projection = null) => {
  if (instance?.plane_workspace?.workspace_id || instance?.plane_workspace_id) {
    return false
  }
  return projection?.identity?.requires_plane_workspace === true
}

/** 解释自动化当前为何不能生效；无阻塞时返回空串。 */
export const botAutomationBoundary = (instance, automation, projection = null) => {
  if (!instance || !automation) return ''
  const blocked = projection?.automation?.run_block
  if (blocked?.available === false) return blocked.reason || '当前不可运行'
  if (automation.kind === 'LOOK_AROUND' && !instance.look_around_enabled) {
    return '未开启四处看看'
  }
  return ''
}

/** 按自动化种类给出可核对的运行边界，不暴露工具参数或内部提示词。 */
export const botAutomationBoundaryNote = (kind) => {
  if (kind === 'LOOK_AROUND') {
    return '只读检查授权范围，只产出带依据的发现，不直接修改业务对象。'
  }
  if (kind === 'EVENT') {
    return '事件命中后在授权范围内只读运行，结果进入事项与站内收件箱。'
  }
  return '按计划在授权范围内只读运行，结果进入事项与站内收件箱。'
}

const runSchema = (run) => botResultSchema(run)

const isPlaneRun = (run, instance, projection = null) =>
  Boolean(run?.plane_workspace_id) ||
  runSchema(run).startsWith('plane-agent-') ||
  projection?.identity?.has_plane_capabilities === true

/** 已完成但没有 Plane 范围的内置巡检是无效记录，不是“无变化”。 */
export const isInvalidBotLookAround = (run, instance = null, projection = null) =>
  run?.kind === 'look_around' &&
  run?.status === 'completed' &&
  !run?.plane_workspace_id &&
  isPlaneRun(run, instance, projection)

/** 把无变化的四处看看归为简短运行结论，避免把空 findings 当成完整回复。 */
export const botRunResultView = (run, instance = null, projection = null) => {
  if (!run) return null
  const artifacts = botResultArtifacts(run)
  if (isInvalidBotLookAround(run, instance, projection)) {
    return {
      label: '巡检无效',
      text: '未接入 Plane 工作区，本次没有有效检查范围。',
      tone: 'warning',
      ...(artifacts.length ? { artifacts } : {})
    }
  }
  const findings = run.result?.findings || botResultEnvelope(run)?.findings
  if (
    run.kind === 'look_around' &&
    run.status === 'completed' &&
    Array.isArray(findings) &&
    findings.length === 0
  ) {
    return {
      label: '无变化',
      text: isPlaneRun(run, instance, projection)
        ? '本次回看窗口内没有发生变化的科研链。'
        : '本次巡检没有发现需要处理的内容。',
      tone: 'neutral',
      ...(artifacts.length ? { artifacts } : {})
    }
  }
  const result = run.result
  const envelope = botResultEnvelope(run)
  const readable =
    botSafeResultText(envelope) ||
    botSafeResultText(result?.report) ||
    botSafeResultText(result?.answer) ||
    botSafeResultText(result?.summary) ||
    botSafeResultText(result)
  const unverifiedPaths = botResultUnverifiedPaths(run)
  const view = readable
    ? {
        label: '结果摘要',
        text: readable.slice(0, 400),
        tone: 'neutral',
        ...(artifacts.length ? { artifacts } : {})
      }
    : artifacts.length
      ? { label: '结果摘要', text: '', tone: 'neutral', artifacts }
      : null
  if (!unverifiedPaths.length) return view
  return {
    ...(view || {
      label: '结果摘要',
      text: '',
      tone: 'neutral',
      ...(artifacts.length ? { artifacts } : {})
    }),
    unverifiedPaths
  }
}

const RUN_TO_ITEM_STATUS = {
  pending: 'PLANNED',
  running: 'IN_PROGRESS',
  interrupted: 'NEEDS_YOU',
  completed: 'CLOSED',
  failed: 'CLOSED',
  cancelled: 'CLOSED'
}

/**
 * 把运行事实映射成事项时间线所需的最小视图；未知运行状态不臆测成某个事项状态。
 *
 * Args:
 *   run: `bot-run.v1` 运行对象。
 *
 * Returns:
 *   时间线组件可读的事项形状；没有运行时返回 null。
 */
export const botRunItemView = (run) => {
  if (!run) return null
  return {
    item_id: String(run.item_id || ''),
    status: RUN_TO_ITEM_STATUS[String(run.status || '')] || '',
    result: run.result ?? null,
    error_code: run.error?.code || null,
    run: { run_id: String(run.run_id || '') }
  }
}

/**
 * 运行失败的展示文案：后端说明在前，稳定错误码在后。
 *
 * Args:
 *   run: `bot-run.v1` 运行对象。
 *
 * Returns:
 *   `{ message, code }`；没有失败信息时返回 null。
 */
export const botRunErrorView = (run) => {
  const error = run?.error
  if (!error || typeof error !== 'object') return null
  return {
    message: String(error.message || '').trim() || '本次运行没有完成',
    code: String(error.code || '').trim()
  }
}

/**
 * 运行标识：排障需要的原始运行事实，只保留有值的条目。
 *
 * Args:
 *   run: `bot-run.v1` 运行对象。
 *
 * Returns:
 *   `{ label, value }` 数组；没有运行时返回空数组。
 */
export const botRunFacts = (run) => {
  if (!run) return []
  return [
    { label: '运行 ID', value: String(run.run_id || '') },
    { label: '线程 ID', value: String(run.thread_id || '') },
    { label: '运行状态', value: String(run.status || '') },
    { label: '事项 ID', value: String(run.item_id || '') }
  ].filter((fact) => fact.value)
}
