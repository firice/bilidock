

export function formatCount(value) {
  const n = Number(value) || 0
  if (n >= 100000000) return trimZero((n / 100000000).toFixed(1)) + '亿'
  if (n >= 10000) return trimZero((n / 10000).toFixed(1)) + '万'
  return String(n)
}

function trimZero(text) {
  return text.replace(/\.0$/, '')
}

export function formatDuration(seconds, { padHours = false } = {}) {
  const total = Math.max(0, Math.round(Number(seconds) || 0))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(s).padStart(2, '0')
  if (h > 0 || padHours) return `${String(h).padStart(2, '0')}:${mm}:${ss}`
  return `${mm}:${ss}`
}

export function formatDate(timestamp) {
  if (!timestamp) return ''
  const date = new Date(Number(timestamp) * 1000)
  if (Number.isNaN(date.getTime())) return ''
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

export function formatDateTime(timestamp) {
  if (!timestamp) return ''
  const date = new Date(Number(timestamp) * 1000)
  if (Number.isNaN(date.getTime())) return ''
  const hh = String(date.getHours()).padStart(2, '0')
  const mm = String(date.getMinutes()).padStart(2, '0')
  return `${formatDate(timestamp)} ${hh}:${mm}`
}

export function relativeTime(timestamp) {
  const seconds = Number(timestamp) || 0
  if (!seconds) return ''
  const diff = Date.now() / 1000 - seconds
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)} 天前`
  return formatDate(seconds)
}

export function formatBytes(bytes) {
  const n = Number(bytes) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`
}

export function formatBitrate(bandwidth) {
  const n = Number(bandwidth) || 0
  if (!n) return ''
  if (n >= 1000000) return `${(n / 1000000).toFixed(1)} Mbps`
  return `${Math.round(n / 1000)} Kbps`
}

export function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value))
}
