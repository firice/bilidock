

export function splitBlockList(raw) {
  if (!raw) return []
  return String(raw)
    .split(/[,，;；\n\r]+/)
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean)
}

export function makeContentFilter(prefs) {
  const keywords = splitBlockList(prefs && prefs.blockKeywords)
  const uploaders = splitBlockList(prefs && prefs.blockUploaders)
  if (!keywords.length && !uploaders.length) return null
  return (item) => {
    if (!item) return false
    const title = String(item.title || '').toLowerCase()
    if (keywords.some((word) => title.includes(word))) return false
    const owner = String((item.owner && item.owner.name) || item.uploader || '').toLowerCase()
    if (uploaders.some((word) => owner.includes(word))) return false
    return true
  }
}

export function filterItems(items, prefs) {
  const filter = makeContentFilter(prefs)
  if (!filter) return items || []
  return (items || []).filter(filter)
}
