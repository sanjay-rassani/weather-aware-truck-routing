// Shared colours and formatting. Risk colours are used by the map, heatmap legend and panels alike.

export const RISK_LEVELS = ['Low', 'Moderate', 'High', 'Severe', 'No Travel']

export const RISK_COLORS = {
  Low: '#2f9e44',
  Moderate: '#f2c200',
  High: '#f76707',
  Severe: '#e03131',
  'No Travel': '#862e9c',
  Unknown: '#868e96',
}

// Route identity colours are deliberately not risk colours, so a line never reads as a risk level.
export const ROUTE_COLORS = { A: '#1c7ed6', B: '#7048e8', C: '#0c8599' }

export function riskColor(label) {
  return RISK_COLORS[label] ?? RISK_COLORS.Unknown
}

const timeFormat = new Intl.DateTimeFormat(undefined, {
  weekday: 'short',
  hour: 'numeric',
  minute: '2-digit',
})
const zoneFormat = new Intl.DateTimeFormat(undefined, { timeZoneName: 'short' })

export function formatTime(iso) {
  return timeFormat.format(new Date(iso))
}

export function timeZoneName() {
  return zoneFormat.formatToParts(new Date()).find((part) => part.type === 'timeZoneName')?.value ?? ''
}

export function formatDuration(hours) {
  const total = Math.round(hours * 60)
  return `${Math.floor(total / 60)} h ${String(total % 60).padStart(2, '0')} min`
}

export function formatMiles(miles) {
  return `${miles.toLocaleString(undefined, { maximumFractionDigits: miles < 10 ? 1 : 0 })} mi`
}

export function formatNumber(value, unit, digits = 1) {
  return value == null ? '—' : `${value.toFixed(digits)} ${unit}`
}

// Value for <input type="datetime-local">: local time, minutes precision.
export function toLocalInputValue(date) {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return local.toISOString().slice(0, 16)
}
