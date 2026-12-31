export const WEEKLY_REPORT_ACTIONS = [
  { value: 'save_draft', label: '保存草稿' },
  { value: 'submit', label: '正式提交（需审批）' },
  { value: 'change_period', label: '纠正周期（需审批）' },
  { value: 'void', label: '申请作废（需审批）' },
  { value: 'read', label: '只读查看' }
]

const PERIOD_RE = /^\d{4}-W\d{2}$/
const CHANGE_ACTIONS = new Set(['change_period', 'void'])

/** 周报实例在 Dock 对话中才显示动作与周期参数。 */
export const isWeeklyReportBot = (instance) =>
  (instance?.bot?.capabilities?.roles || []).includes('research.weekly_report')

/** 新建一次派发的默认周报参数；默认保持保存草稿。 */
export const weeklyReportDispatchDefaults = () => ({
  action: 'save_draft',
  source_period_key: '',
  target_period_key: '',
  reason: ''
})

/** 校验并构造 /dispatch 的 params；错误信息直接显示在发送按钮旁。 */
export const buildWeeklyReportDispatch = (state) => {
  const action = String(state?.action || 'save_draft')
  if (!WEEKLY_REPORT_ACTIONS.some((item) => item.value === action)) {
    return { params: null, error: '请选择有效的周报动作。' }
  }
  const params = { action }
  if (!CHANGE_ACTIONS.has(action)) return { params, error: '' }

  const source = String(state?.source_period_key || '')
    .trim()
    .toUpperCase()
  if (!PERIOD_RE.test(source)) {
    return { params: null, error: '来源周期请填写 YYYY-Www，例如 2026-W52。' }
  }
  params.source_period_key = source
  if (action === 'change_period') {
    const target = String(state?.target_period_key || '')
      .trim()
      .toUpperCase()
    if (!PERIOD_RE.test(target)) {
      return { params: null, error: '目标周期请填写 YYYY-Www，例如 2026-W51。' }
    }
    if (target === source) {
      return { params: null, error: '目标周期不能与来源周期相同。' }
    }
    params.target_period_key = target
    params.reason_code = 'WRONG_PERIOD'
  } else {
    params.reason_code = 'OTHER'
  }
  const reason = String(state?.reason || '').trim()
  if (reason.length > 500) {
    return { params: null, error: '变更说明不能超过 500 字。' }
  }
  if (reason) params.reason = reason
  return { params, error: '' }
}

/** 发送成功后清空一次性的周期输入，动作选择保持用户当前选择。 */
export const resetWeeklyReportDispatch = (state) => {
  if (!state || typeof state !== 'object') return
  state.source_period_key = ''
  state.target_period_key = ''
  state.reason = ''
}
