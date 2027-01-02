import WeeklyReportDispatchFields from './WeeklyReportDispatchFields.vue'
import {
  buildWeeklyReportDispatch,
  resetWeeklyReportDispatch,
  weeklyReportDispatchDefaults
} from '@/utils/weeklyReportDispatch'

const WEEKLY_REPORT_DISPATCH = {
  kind: 'weekly_report',
  component: WeeklyReportDispatchFields,
  defaults: weeklyReportDispatchDefaults,
  build: buildWeeklyReportDispatch,
  reset: resetWeeklyReportDispatch
}

/** 只按服务端投影声明选择领域派发表单，不读取 Bot 角色。 */
export const dispatchFormForProjection = (projection) =>
  projection?.chat?.dispatch_form?.kind === WEEKLY_REPORT_DISPATCH.kind
    ? WEEKLY_REPORT_DISPATCH
    : null
