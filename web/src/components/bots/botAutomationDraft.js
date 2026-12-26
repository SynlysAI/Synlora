export const parseCommaList = (value) =>
  String(value || '')
    .split(',')
    .map((item) => item.trim())
    .filter(Boolean)

export const normalizeTimes = (values, at) =>
  [...new Set([at, ...values].filter(Boolean))].sort()

export const applyScheduleAt = (schedule, value) => {
  if (!value) return schedule
  const current = Array.isArray(schedule.times) ? schedule.times : []
  if (!current.length) return { ...schedule, at: value }
  const times = [value, ...current.filter((item) => item > value)]
  return { ...schedule, at: value, times }
}

export const applyScheduleTimes = (schedule, value) => {
  const raw = parseCommaList(value)
  if (!raw.length) return { ...schedule, times: [] }
  const times = normalizeTimes(raw, schedule.at)
  return { ...schedule, at: times[0] || schedule.at, times }
}

export const eventFilterFieldsFor = (eventKey, eventKeys, eventFilterFields) => {
  const allowed = eventKeys.find((item) => item.key === eventKey)?.filters
  return Array.isArray(allowed)
    ? eventFilterFields.filter((field) => allowed.includes(field.key))
    : eventFilterFields
}
