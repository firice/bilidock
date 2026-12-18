import { computed, reactive, ref, watch } from 'vue'
import { api, initializeAuth, isAborted } from './api'

export const lightbox = ref(null)

export function openLightbox(src, alt = '') {
  if (!src) return
  lightbox.value = { src, alt: alt || '图片预览' }
}

export function closeLightbox() {
  lightbox.value = null
}

export const DEFAULT_PREFS = {
  quality: 120,
  audioQuality: 0,
  danmaku: true,
  danmakuOpacity: 0.85,
  danmakuFontSize: 25,
  danmakuSpeed: 1.0,
  danmakuArea: 0.5,
  autoplay: true,
  skipSponsor: true,
  sponsorCategories: ['sponsor', 'selfpromo', 'interaction', 'intro', 'outro', 'preview', 'filler', 'music_offtopic', 'poi_highlight', 'exclusive_access', 'chapter'],
  sponsorServers: ['https://bsb.wuyuan.dev/api/skipSegments'],
  playbackSpeed: 1,
  skipSilence: false,
  silenceDb: -32,
  silenceMin: 0.8,
  preferCodec: 'avc',
  theme: 'dark',
  defaultTab: 'comments',
  asrLanguage: 'auto',
  asrModel: '',
  asrTranslateTo: '',
  asrTranslateModel: ''
}

export const QUALITY_CHOICES = [
  { value: 127, label: '8K 超高清' },
  { value: 126, label: '杜比视界' },
  { value: 125, label: 'HDR 真彩' },
  { value: 120, label: '4K 超清' },
  { value: 116, label: '1080P 60帧' },
  { value: 112, label: '1080P 高码率' },
  { value: 80, label: '1080P 高清' },
  { value: 74, label: '720P 60帧' },
  { value: 64, label: '720P 高清' },
  { value: 32, label: '480P 清晰' },
  { value: 16, label: '360P 流畅' }
]

export const PROVIDER_LABELS = {
  xfyun: '讯飞听写',
  local: '本地 Whisper',
  openai: 'OpenAI 兼容'
}

let toastSeed = 0

export const store = reactive({
  ready: false,
  settings: null,
  prefs: { ...DEFAULT_PREFS },
  user: null,
  loggedIn: false,
  asrMeta: null,
  features: {},
  health: null,
  history: [],
  historyTotal: 0,
  favorites: [],
  asrJobs: [],
  historyLoading: false,
  favoritesLoading: false,
  asrLoading: false,
  toasts: []
})

export const favoriteSet = computed(() => new Set(store.favorites.map((item) => item.bvid)))

export function toast(message, type = 'info', duration = 3200, action = null) {
  if (!message) return null
  const id = ++toastSeed
  store.toasts.push({ id, message, type, action })
  if (duration > 0) {
    setTimeout(() => removeToast(id), duration)
  }
  return id
}

export function removeToast(id) {
  const index = store.toasts.findIndex((item) => item.id === id)
  if (index >= 0) store.toasts.splice(index, 1)
}

function reportError(err, fallback) {
  if (!err || isAborted(err)) return
  toast(err.message || fallback, 'error')
}

export async function bootstrap() {
  try {
    await initializeAuth()
  } catch (err) {
    reportError(err, '初始化应用认证失败')
    store.ready = true
    return false
  }
  await Promise.allSettled([loadSettings(), loadHealth(), loadHistory(), loadFavorites()])
  store.ready = true
  return true
}

export async function loadSettings() {
  try {
    const data = await api.getSettings()
    store.settings = data
    store.prefs = { ...DEFAULT_PREFS, ...(data.prefs || {}) }
    store.loggedIn = Boolean(data.loggedIn)
    store.user = data.user && data.user.mid ? data.user : null
    store.asrMeta = data.asr || null
    store.features = data.features || {}
  } catch (err) {
    reportError(err, '加载设置失败')
  }
}

export async function loadHealth() {
  try {
    store.health = await api.health()
  } catch {
    store.health = null
  }
}

export async function savePrefs(patch, { silent = false } = {}) {
  const previous = { ...store.prefs }
  Object.assign(store.prefs, patch)
  try {
    const data = await api.savePrefs(patch)
    if (data && data.prefs) store.prefs = { ...DEFAULT_PREFS, ...data.prefs }
    if (!silent) toast('设置已保存', 'success')
    return true
  } catch (err) {
    store.prefs = previous
    reportError(err, '保存设置失败')
    return false
  }
}

export async function login(payload) {
  const data = await api.login(payload)
  store.user = data.user || null
  store.loggedIn = Boolean(data.user && data.user.loggedIn !== false)
  await loadSettings()
  await loadFavFoldersIfNeeded()
  return data.user
}

export async function logout() {
  await api.logout()
  store.user = null
  store.loggedIn = false
  await loadSettings()
}

export async function loadHistory() {
  store.historyLoading = true
  try {
    const data = await api.history()
    store.history = data.items || []
    store.historyTotal = Number(data.total) || store.history.length
  } catch (err) {
    reportError(err, '加载观看历史失败')
  } finally {
    store.historyLoading = false
  }
}

export async function saveHistory(entry, { silent = true } = {}) {
  try {
    await api.addHistory(entry)
    const index = store.history.findIndex((item) => item.bvid === entry.bvid && item.cid === entry.cid)
    const merged = { ...entry, updated_at: Date.now() / 1000 }
    if (index >= 0) store.history.splice(index, 1)
    store.history.unshift(merged)
    return true
  } catch (err) {
    if (!silent) reportError(err, '保存观看进度失败')
    return false
  }
}

export async function removeHistory(bvid) {
  try {
    await api.removeHistory(bvid)
    store.history = store.history.filter((item) => item.bvid !== bvid)
    toast('已从历史记录中移除', 'success')
  } catch (err) {
    reportError(err, '删除历史记录失败')
  }
}

export async function clearHistory() {
  try {
    await api.clearHistory()
    store.history = []
    toast('观看历史已清空', 'success')
  } catch (err) {
    reportError(err, '清空历史失败')
  }
}

export async function loadFavorites() {
  store.favoritesLoading = true
  try {
    const data = await api.favorites()
    store.favorites = data.items || []
  } catch (err) {
    reportError(err, '加载收藏失败')
  } finally {
    store.favoritesLoading = false
  }
}

export function isFavorite(bvid) {
  return favoriteSet.value.has(bvid)
}

export async function toggleFavorite(video) {
  const exists = favoriteSet.value.has(video.bvid)
  try {
    if (exists) {
      await api.removeFavorite(video.bvid)
      store.favorites = store.favorites.filter((item) => item.bvid !== video.bvid)
      toast('已取消收藏', 'success')
      return false
    }
    await api.addFavorite({
      bvid: video.bvid,
      title: video.title || '',
      cover: video.cover || '',
      duration: video.duration || 0,
      owner: video.owner || { name: video.owner_name || '', mid: video.owner_mid || 0 }
    })
    store.favorites.unshift({
      bvid: video.bvid,
      title: video.title || '',
      cover: video.cover || '',
      owner_name: (video.owner && video.owner.name) || video.owner_name || '',
      duration: video.duration || 0,
      added_at: Date.now() / 1000
    })
    toast('已加入收藏', 'success')
    return true
  } catch (err) {
    reportError(err, '收藏操作失败')
    return exists
  }
}

export function findHistory(bvid, cid) {
  return store.history.find((item) => item.bvid === bvid && (!cid || item.cid === cid)) || null
}

export async function loadAsrJobs() {
  store.asrLoading = true
  try {
    const data = await api.asrJobs()
    store.asrJobs = data.items || []
  } catch (err) {
    reportError(err, '加载转写任务失败')
  } finally {
    store.asrLoading = false
  }
}

export function upsertAsrJob(job) {
  if (!job || !job.id) return
  const index = store.asrJobs.findIndex((item) => item.id === job.id)
  if (index >= 0) store.asrJobs.splice(index, 1, { ...store.asrJobs[index], ...job })
  else store.asrJobs.unshift(job)
}

export function removeAsrJob(id) {
  store.asrJobs = store.asrJobs.filter((item) => item.id !== id)
}

let favFoldersLoaded = false
export async function loadFavFoldersIfNeeded() {
  if (favFoldersLoaded) return
  favFoldersLoaded = true
}

watch(
  () => store.prefs.theme,
  (theme) => {
    const value = theme === 'light' ? 'light' : 'dark'
    document.documentElement.dataset.theme = value
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', value === 'light' ? '#f6f7f9' : '#0f1115')
  },
  { immediate: true }
)

export const actions = {
  bootstrap,
  loadSettings,
  loadHealth,
  savePrefs,
  login,
  logout,
  loadHistory,
  saveHistory,
  removeHistory,
  clearHistory,
  loadFavorites,
  toggleFavorite,
  loadAsrJobs,
  upsertAsrJob,
  removeAsrJob,
  findHistory,
  isFavorite,
  toast
}
