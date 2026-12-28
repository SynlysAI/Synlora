/** 运行页只在可由后端重跑的终态展示重跑入口。 */
export const canRerunBotRun = (run) =>
  Boolean(run) &&
  ['completed', 'failed', 'cancelled'].includes(run.status) &&
  !(run.kind === 'look_around' && run.status === 'completed')

const PLANE_ROLE_PREFIXES = [
  'research_alert.',
  'reagent.',
  'research.topic_patrol',
  'research.experiment_watch',
  'research.weekly_report'
]

const hasPlaneRole = (instance) => {
  const roles = instance?.bot?.capabilities?.roles || []
  return roles.some((role) => PLANE_ROLE_PREFIXES.some((prefix) => String(role).startsWith(prefix)))
}

/** 声明依赖 Plane 角色或工具档位的 Bot 才需要接入工作区。 */
export const botUsesPlane = (instance) => {
  if (hasPlaneRole(instance)) return true
  const tools = instance?.bot?.capabilities?.requires_tools
  return Array.isArray(tools) && tools.length > 0
}

/** 内置 Plane 角色没有工作区时，相关自动化只能等待绑定。 */
export const botAutomationNeedsPlane = (instance, automation) => {
  if (automation?.kind === 'MEMORY_UPKEEP') return false
  if (instance?.plane_workspace?.workspace_id || instance?.plane_workspace_id) {
    return false
  }
  return hasPlaneRole(instance)
}

const runSchema = (run) => String(run?.result?.schema || run?.result?.envelope?.schema || '')

const isPlaneRun = (run, instance) =>
  Boolean(run?.plane_workspace_id) ||
  runSchema(run).startsWith('plane-agent-') ||
  Boolean(instance && botUsesPlane(instance))

/** 已完成但没有 Plane 范围的内置巡检是无效记录，不是“无变化”。 */
export const isInvalidBotLookAround = (run, instance = null) =>
  run?.kind === 'look_around' &&
  run?.status === 'completed' &&
  !run?.plane_workspace_id &&
  isPlaneRun(run, instance)

/** 把无变化的四处看看归为简短运行结论，避免把空 findings 当成完整回复。 */
export const botRunResultView = (run, instance = null) => {
  if (!run) return null
  if (isInvalidBotLookAround(run, instance)) {
    return {
      label: '巡检无效',
      text: '未接入 Plane 工作区，本次没有有效检查范围。',
      tone: 'warning'
    }
  }
  const findings = run.result?.findings || run.result?.envelope?.findings
  if (
    run.kind === 'look_around' &&
    run.status === 'completed' &&
    Array.isArray(findings) &&
    findings.length === 0
  ) {
    return {
      label: '无变化',
      text: isPlaneRun(run, instance)
        ? '本次回看窗口内没有发生变化的科研链。'
        : '本次巡检没有发现需要处理的内容。',
      tone: 'neutral'
    }
  }
  const summary =
    run.result?.summary ||
    run.result?.envelope?.summary ||
    (run.result && typeof run.result === 'object'
      ? JSON.stringify(run.result).slice(0, 400)
      : String(run.result || ''))
  return summary ? { label: '结果摘要', text: summary, tone: 'neutral' } : null
}
