

import { reactive, watch } from 'vue'

export const UPNEXT_STORAGE_KEY = 'bilidock.upnext'
const STORAGE_VERSION = 1
const MAX_QUEUE = 200

export const upNext = reactive({
  queue: [],
  current: '',
  autoplay: true,
  repeatMode: typeof window !== 'undefined' ? (window.localStorage.getItem('bilidock.repeat-mode') || 'all') : 'all',
  context: null
})

function normalizeItem(raw) {
  if (!raw || !raw.bvid) return null
  const owner = raw.owner || {}
  return {
    bvid: String(raw.bvid),
    title: String(raw.title || ''),
    cover: String(raw.cover || ''),
    duration: Number(raw.duration) || 0,
    owner_name: String(owner.name || raw.owner_name || ''),
    owner_mid: Number(owner.mid || raw.owner_mid) || 0,
    page: Number(raw.page) || 1
  }
}

function dedupe(items) {
  const seen = new Set()
  const out = []
  for (const item of items) {
    if (!item || seen.has(item.bvid)) continue
    seen.add(item.bvid)
    out.push(item)
    if (out.length >= MAX_QUEUE) break
  }
  return out
}

function normalizeContext(raw) {
  if (!raw || !raw.id) return null
  return {
    kind: String(raw.kind || ''),
    id: String(raw.id),
    mid: Number(raw.mid) || 0,
    title: String(raw.title || '')
  }
}

function readStorage() {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return null
    const raw = window.localStorage.getItem(UPNEXT_STORAGE_KEY)
    if (!raw) return null
    const data = JSON.parse(raw)
    return data && typeof data === 'object' ? data : null
  } catch {
    return null
  }
}

const saved = readStorage()
if (saved) {
  upNext.queue = dedupe((Array.isArray(saved.queue) ? saved.queue : []).map(normalizeItem).filter(Boolean))
  upNext.current = upNext.queue.some((item) => item.bvid === saved.current) ? String(saved.current) : ''
  upNext.autoplay = saved.autoplay !== false
  upNext.repeatMode = ['off', 'all', 'one'].includes(saved.repeatMode) ? saved.repeatMode : upNext.repeatMode
  upNext.context = normalizeContext(saved.context)
}

function persist() {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return
    window.localStorage.setItem(
      UPNEXT_STORAGE_KEY,
      JSON.stringify({
        version: STORAGE_VERSION,
        queue: upNext.queue,
        current: upNext.current,
        autoplay: upNext.autoplay,
        repeatMode: upNext.repeatMode,
        context: upNext.context,
        updatedAt: Date.now()
      })
    )
  } catch {

  }
}

watch(upNext, persist, { deep: true })

export function currentIndex() {
  if (!upNext.current) return -1
  return upNext.queue.findIndex((item) => item.bvid === upNext.current)
}

export function findNext() {
  if (!upNext.queue.length || upNext.repeatMode === 'off') return null
  const index = currentIndex()
  if (upNext.repeatMode === 'one' && index >= 0) return upNext.queue[index]
  if (index >= 0) return upNext.queue[index + 1] || (upNext.repeatMode === 'all' ? upNext.queue[0] : null)
  return upNext.queue[0]
}

export function setCurrent(bvid) {
  const value = String(bvid || '')
  upNext.current = value && upNext.queue.some((item) => item.bvid === value) ? value : ''
}

export function seedFromPlaylist({ kind, id, mid = 0, title = '', items = [], bvid = '' } = {}) {
  const list = dedupe((Array.isArray(items) ? items : []).map(normalizeItem).filter(Boolean))
  const idText = String(id)
  const same = Boolean(upNext.context) && upNext.context.kind === String(kind) && upNext.context.id === idText
  const hasCurrent = Boolean(bvid) && upNext.queue.some((item) => item.bvid === bvid)

  if (same && hasCurrent) {
    if (title) upNext.context.title = title
    upNext.current = String(bvid)
    return
  }

  if (same) {
    const seen = new Set(upNext.queue.map((item) => item.bvid))
    for (const item of list) {
      if (seen.has(item.bvid)) continue
      upNext.queue.push(item)
      seen.add(item.bvid)
      if (upNext.queue.length >= MAX_QUEUE) break
    }
    if (title) upNext.context.title = title
  } else {
    upNext.queue = list
    upNext.context = { kind: String(kind), id: idText, mid: Number(mid) || 0, title: String(title || '') }
    upNext.current = ''
  }

  if (bvid) {
    upNext.current = upNext.queue.some((item) => item.bvid === String(bvid)) ? String(bvid) : upNext.current
  }
}

export function appendToQueue(items = []) {
  const list = dedupe((Array.isArray(items) ? items : []).map(normalizeItem).filter(Boolean))
  const seen = new Set(upNext.queue.map((item) => item.bvid))
  for (const item of list) {
    if (seen.has(item.bvid)) continue
    upNext.queue.push(item)
    seen.add(item.bvid)
    if (upNext.queue.length >= MAX_QUEUE) break
  }
}

export function removeAt(index) {
  const item = upNext.queue[index]
  if (!item) return
  upNext.queue.splice(index, 1)
  if (upNext.current === item.bvid) upNext.current = ''
}

export function moveUp(index) {
  if (index <= 0 || index >= upNext.queue.length) return false
  const list = upNext.queue
  const temp = list[index - 1]
  list[index - 1] = list[index]
  list[index] = temp
  return true
}

export function moveDown(index) {
  if (index < 0 || index >= upNext.queue.length - 1) return false
  const list = upNext.queue
  const temp = list[index + 1]
  list[index + 1] = list[index]
  list[index] = temp
  return true
}

export function clearQueue() {
  upNext.queue = []
  upNext.current = ''
  upNext.context = null
}

export function setAutoplay(value) {
  upNext.autoplay = Boolean(value)
}

export function setRepeatMode(value) {
  const mode = ['off', 'all', 'one'].includes(value) ? value : 'all'
  upNext.repeatMode = mode
  try { localStorage.setItem('bilidock.repeat-mode', mode) } catch {}
  upNext.autoplay = mode !== 'off'
}

export const KIND_LABELS = { season: '合集', series: '系列', fav: '收藏夹' }
