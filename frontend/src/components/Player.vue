<script setup>

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
import CastDialog from './CastDialog.vue'
import PlayerSettings from './PlayerSettings.vue'
import { danmakuMarginBottom, danmakuSpeedToDuration, useArtplayer } from '../composables/useArtplayer'
import { api, isAborted } from '../api'
import { findNext, setCurrent, upNext } from '../composables/useUpNext'
import { saveHistory, savePrefs, store, toast } from '../store'
import { formatDuration } from '../utils/format'
import { shouldLoopMedia } from '../utils/playback.js'

const props = defineProps({
  detail: { type: Object, required: true },
  cid: { type: Number, default: 0 },
  epId: { type: Number, default: 0 },
  bangumi: { type: Boolean, default: false },
  subtitles: { type: Array, default: () => [] },
  activeSubtitle: { type: String, default: '' },
  startTime: { type: Number, default: 0 },
  autoplay: { type: Boolean, default: true }
})
const emit = defineEmits(['subtitle-change', 'request-asr', 'switching'])

const player = useArtplayer()
const router = useRouter()
const stage = ref(null)
const danmakuMount = ref(null)
const play = ref(null)
const loading = ref(true)
const error = ref('')
const settingsOpen = ref(false)
const currentQn = ref(0)
const currentAudio = ref(0)
const audioOnly = ref(typeof window !== 'undefined' && window.localStorage.getItem('bilidock.playback-mode') === 'audio')
const compat = ref({ active: false, progress: 0, message: '' })
const sourceMode = ref('')
const danmakuCount = ref(0)
const danmakuLoaded = ref(false)
const timeLabel = ref('00:00')
const durationLabel = ref('00:00')
const repeatCurrent = ref(typeof window !== 'undefined' && window.localStorage.getItem('bilidock.loop-current') === 'true')
const sponsorSegments = ref([])
const sponsorState = ref('idle')
const sponsorSkipped = ref(0)
const silenceSegments = ref([])
const silenceLoading = ref(false)
const subtitleKey = ref(props.activeSubtitle || '')

const AUTO_NEXT_SECONDS = 5
const autoNext = ref(null)
const autoNextLeft = ref(0)
let autoNextTimer = null
let audioRefreshTimer = null

let art = null
let danmakuItems = []
let saveTimer = null
let resumeTime = props.startTime || 0
let pendingSeek = resumeTime
let lastSaved = 0
let unmounted = false
let cancelled = false
let loadGeneration = 0
let sponsorLoadGeneration = 0
let sourceRequestGeneration = 0
let fallbackAttemptGeneration = -1
let hlsStallTimer = null
let hlsStallActive = false
let lastHlsProgress = 0
let dashStartupTimer = null
const HLS_STALL_TIMEOUT_MS = 13000
const DASH_STARTUP_TIMEOUT_MS = 8000
const COMPAT_WAIT_TIMEOUT_MS = 15 * 60 * 1000
const DASH_MAX_CANDIDATES = 3
let dashCandidateState = null

const prefs = computed(() => store.prefs)
const qualities = computed(() => (play.value && play.value.qualities) || [])
const audios = computed(() => (play.value && play.value.audios) || [])
const isDash = computed(() => Boolean(play.value && play.value.dash))
const modeLabel = computed(() => {
  if (audioOnly.value) return '仅音频'
  if (sourceMode.value === 'hls') return 'HLS'
  if (sourceMode.value === 'dash') return 'DASH'
  if (sourceMode.value === 'compat') return '兼容模式'
  return '单流直连'
})
const settingsSourceMode = computed(() => {
  if (audioOnly.value) return ''
  // PlayerSettings currently groups HLS with its single-stream direct mode.
  return sourceMode.value || 'direct'
})
const danmakuAvailable = computed(() => danmakuCount.value > 0)
const sponsorStatus = computed(() => {
  if (!prefs.value.skipSponsor || sponsorState.value === 'idle') return ''
  if (sponsorState.value === 'loading') return '标记加载中'
  if (sponsorState.value === 'error') return '标记服务不可用'
  if (!sponsorSegments.value.length) return '暂无标记'
  return `${sponsorSegments.value.length} 个标记片段${sponsorSkipped.value ? ` · 已跳过 ${sponsorSkipped.value}` : ''}`
})

function bvid() {
  return props.detail.bvid
}

function appendQuery(url, params) {
  const entries = Object.entries(params || {}).filter(([, value]) => value !== undefined && value !== null && value !== '')
  if (!entries.length) return url
  const query = entries.map(([key, value]) => `${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`).join('&')
  return url + (url.includes('?') ? '&' : '?') + query
}

function mpdUrl({ videoIndex = 0, audioIndex = 0 } = {}) {
  const url = api.mpd(bvid(), {
    cid: props.cid,
    qn: currentQn.value || undefined,
    audio: currentAudio.value || undefined,
    epId: props.epId,
    bangumi: props.bangumi
  })
  return appendQuery(url, { video_index: videoIndex, audio_index: audioIndex })
}

function audioStream() {
  const list = audios.value
  if (!list.length) return null
  return list.find((item) => item.id === currentAudio.value) || list[0]
}

function audioStreamUrl(audioIndex = 0) {
  const stream = audioStream()
  if (!stream) return ''
  return appendQuery(
    api.streamUrl(bvid(), { cid: props.cid, type: 'audio', audioQn: stream.id, epId: props.epId, bangumi: props.bangumi }),
    { audio_index: audioIndex }
  )
}

function scheduleAudioRefresh() {
  if (audioRefreshTimer) clearTimeout(audioRefreshTimer)
  if (!audioOnly.value) return
  audioRefreshTimer = setTimeout(() => {
    audioRefreshTimer = null
    applySource().catch(() => {})
  }, 18 * 60 * 1000)
}

async function applySource({ resume = true } = {}) {
  if (!play.value) return
  sourceRequestGeneration += 1
  resetDashCandidates()
  clearHlsStallWatchdog()
  hlsStallActive = false
  compat.value = { active: false, progress: 0, message: '' }
  const time = resume ? currentTime() : 0
  if (time > 0) pendingSeek = time
  emit('switching', true)
  try {
    if (audioOnly.value) {
      const stream = audioStream()
      const url = audioStreamUrl(dashCandidateState.audioIndex)
      if (!stream || !url) throw new Error('该视频没有独立音轨，无法仅音频播放')
      mount(url, 'audio')
      scheduleAudioRefresh()
    } else if (isDash.value) {
      if (shouldUseDashCompat()) await fallbackCompat('当前 Safari 不支持稳定的 DASH 播放')
      else mount(mpdUrl(), 'mpd')
    } else {
      const durl = (play.value.durl || [])[0]
      if (!durl) throw new Error('没有可用的播放地址')
      mount(durl.url, isHlsUrl(durl.url) ? 'm3u8' : '')
    }
  } catch (err) {
    handleFatal(err)
  } finally {
    emit('switching', false)
  }
}

const SPEEDS = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 3.5, 4]
const SPEED_BOOST = 3
const speed = ref(Number(prefs.value.playbackSpeed) || 1)
const speedMenu = ref(false)
const boosting = ref(false)
const speedBtn = ref(null)
const speedPos = ref({})
let speedHoldTimer = null
let boostPrev = 1

function applySpeed(rate, { persist = true } = {}) {
  const value = Math.min(4, Math.max(0.25, Number(rate) || 1))
  speed.value = value
  if (art && art.video) {
    try {
      art.video.playbackRate = value
      art.video.preservesPitch = true
    } catch {

    }
  }
  if (persist) savePrefs({ playbackSpeed: value }, { silent: true })
}

function pickSpeed(value) {
  applySpeed(value)
  speedMenu.value = false
  toast(value === 1 ? '已恢复 1× 速度' : `播放速度 ${value}×`, 'info', 1200)
}

function placeSpeedMenu() {
  const el = speedBtn.value
  if (!el) return
  const rect = el.getBoundingClientRect()
  const width = 236
  const left = Math.max(8, Math.min(rect.right - width, window.innerWidth - width - 8))
  speedPos.value = {
    position: 'fixed',
    left: left + 'px',
    bottom: window.innerHeight - rect.top + 8 + 'px',
    width: width + 'px'
  }
}

function toggleSpeedMenu() {
  if (speedMenu.value) {
    speedMenu.value = false
    return
  }
  placeSpeedMenu()
  speedMenu.value = true
}

function closeSpeedMenu(event) {
  if (!speedMenu.value) return
  const el = speedBtn.value
  if (event && el && el.contains(event.target)) return
  speedMenu.value = false
}

function stepSpeed(delta) {
  const index = SPEEDS.findIndex((item) => item === speed.value)
  const next = index < 0 ? 0 : Math.min(SPEEDS.length - 1, Math.max(0, index + delta))
  pickSpeed(SPEEDS[next])
}

function onSpeedDown() {
  speedHoldTimer = setTimeout(() => {
    speedHoldTimer = null
    boostPrev = speed.value
    boosting.value = true
    applySpeed(SPEED_BOOST, { persist: false })
  }, 320)
}

function onSpeedUp() {
  if (speedHoldTimer) {
    clearTimeout(speedHoldTimer)
    speedHoldTimer = null
    toggleSpeedMenu()
    return
  }
  if (boosting.value) {
    boosting.value = false
    applySpeed(boostPrev, { persist: false })
  }
}

function onSpeedLeave() {
  if (speedHoldTimer) {
    clearTimeout(speedHoldTimer)
    speedHoldTimer = null
  }
  if (boosting.value) {
    boosting.value = false
    applySpeed(boostPrev, { persist: false })
  }
}

function mount(url, type, explicitMode = '') {
  destroyArt()
  if (!stage.value) return
  sourceMode.value = resolveSourceMode(url, type, explicitMode)
  hlsStallActive = false
  lastHlsProgress = 0
  art = player.mount(stage.value, {
    url,
    type,
    poster: props.detail.cover || '',
    autoplay: props.autoplay,
    danmaku: {
      enabled: prefs.value.danmaku !== false,
      opacity: prefs.value.danmakuOpacity,
      fontSize: prefs.value.danmakuFontSize,
      speed: prefs.value.danmakuSpeed,
      area: prefs.value.danmakuArea,
      mount: danmakuMount.value
    }
  })
  syncCurrentLoop()
  bindEvents()
  applySpeed(speed.value, { persist: false })
  if (danmakuItems.length) pushDanmaku(danmakuItems)
  if (subtitleKey.value) applySubtitle(subtitleKey.value)
  lastHlsProgress = Number(art.currentTime) || 0
  if (!type && art.video) {
    try { art.video.load() } catch {}
  }
  if (type === 'mpd') armDashStartupWatchdog()
}

function destroyArt() {
  clearHlsStallWatchdog()
  clearDashStartupWatchdog()
  hlsStallActive = false
  if (audioRefreshTimer) { clearTimeout(audioRefreshTimer); audioRefreshTimer = null }
  if (!art) return
  art = null
  player.destroy()
}

function syncCurrentLoop() {
  if (!art || !art.video) return
  art.video.loop = shouldLoopMedia(repeatCurrent.value, sleepMinutes.value)
}

function toggleRepeatCurrent() {
  repeatCurrent.value = !repeatCurrent.value
  try { window.localStorage.setItem('bilidock.loop-current', String(repeatCurrent.value)) } catch {}
  syncCurrentLoop()
  toast(repeatCurrent.value ? '单曲循环已开启' : '单曲循环已关闭', 'info', 1500)
}

function currentTime() {
  if (!art) return pendingSeek || 0
  const value = Number(art.currentTime) || 0
  return Number.isFinite(value) ? value : 0
}

function isHlsUrl(url) {
  return /\.m3u8(?:[?#]|$)/i.test(String(url || ''))
}

function shouldUseDashCompat() {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') return false
  const ua = String(navigator.userAgent || '').toLowerCase()
  return /safari/.test(ua) && !/(chrome|crios|android|firefox|fxios|edgios)/.test(ua) && 'ManagedMediaSource' in window
}

function resolveSourceMode(url, type, explicitMode = '') {
  if (explicitMode) return explicitMode
  if (type === 'mpd') return 'dash'
  if (type === 'm3u8' || isHlsUrl(url)) return 'hls'
  if (compat.value.active) return 'compat'
  return 'direct'
}

function resetDashCandidates() {
  dashCandidateState = { generation: sourceRequestGeneration, videoIndex: 0, audioIndex: 0 }
}

function candidateUrls(stream) {
  if (!stream) return []
  const backups = Array.isArray(stream.backupUrls) && stream.backupUrls.length
    ? stream.backupUrls
    : Array.isArray(stream.rawBackupUrls) ? stream.rawBackupUrls : []
  const values = [stream.url || stream.rawUrl || '', ...backups]
  return values
    .map((value) => String(value || '').trim())
    .filter((value, index, list) => value && list.indexOf(value) === index)
}

function dashStream(kind) {
  const list = kind === 'audio' ? audios.value : qualities.value
  if (!list.length) return null
  const wanted = kind === 'audio' ? currentAudio.value : currentQn.value
  return list.find((item) => Number(item.id) === Number(wanted)) || list[0]
}

function dashCandidateCount(kind) {
  return Math.min(DASH_MAX_CANDIDATES, candidateUrls(dashStream(kind)).length)
}

function dashFailureStatus(event) {
  const values = [
    event && event.status,
    event && event.statusCode,
    event && event.error && event.error.status,
    event && event.error && event.error.statusCode,
    event && event.error && event.error.data && event.error.data.status,
    event && event.error && event.error.data && event.error.data.statusCode,
    event && event.error && event.error.data && event.error.data.responseStatus,
    event && event.error && event.error.data && event.error.data.response && event.error.data.response.status,
    event && event.data && event.data.status,
    event && event.data && event.data.responseStatus
  ]
  for (const value of values) {
    const status = Number(value)
    if (Number.isInteger(status) && status >= 100 && status <= 599) return status
  }
  return 0
}

function dashFailureText(event) {
  try {
    return JSON.stringify(event || '').toLowerCase()
  } catch {
    return String(event || '').toLowerCase()
  }
}

function dashFailureKind(event) {
  const explicit = event && (event.mediaType || event.kind || (event.error && event.error.mediaType))
  if (String(explicit || '').toLowerCase().includes('audio')) return 'audio'
  if (String(explicit || '').toLowerCase().includes('video')) return 'video'
  const request = event && event.error && event.error.data && event.error.data.request
  const requestType = request && (request.mediaType || request.type || request.contentType)
  if (String(requestType || '').toLowerCase().includes('audio')) return 'audio'
  if (String(requestType || '').toLowerCase().includes('video')) return 'video'
  const requestUrl = request && request.url
  if (requestUrl) {
    const audio = candidateUrls(dashStream('audio'))
    const video = candidateUrls(dashStream('video'))
    if (audio.includes(requestUrl) && !video.includes(requestUrl)) return 'audio'
    if (video.includes(requestUrl) && !audio.includes(requestUrl)) return 'video'
  }
  const text = dashFailureText(event)
  if (text.includes('audio') || text.includes('mp4a')) return 'audio'
  if (text.includes('video') || text.includes('avc') || text.includes('hev')) return 'video'
  return 'auto'
}

function dashFailureIsRetryable(event) {
  const status = dashFailureStatus(event)
  if ([401, 403, 408, 425, 429].includes(status) || status >= 500) return true
  if (status >= 400 && status < 500) return status === 404
  const text = dashFailureText(event)
  if (/(network|timeout|failed|loading|segment|manifest|http)/.test(text)) return true
  if (/(unsupported|codec|mediasource|sourcebuffer)/.test(text)) return false
  return true
}

function rotateDashCandidate(reason, kind = 'auto') {
  if (sourceMode.value !== 'dash' || audioOnly.value || cancelled || !art) return false
  if (!dashCandidateState || dashCandidateState.generation !== sourceRequestGeneration) resetDashCandidates()
  const state = dashCandidateState
  const kinds = kind === 'video' || kind === 'audio' ? [kind] : ['video', 'audio']
  const nextKind = kinds.find((candidateKind) => state[`${candidateKind}Index`] + 1 < dashCandidateCount(candidateKind))
  if (!nextKind) return false
  state[`${nextKind}Index`] += 1
  const resumeAt = currentTime()
  if (resumeAt > 0) pendingSeek = resumeAt
  clearHlsStallWatchdog()
  hlsStallActive = false
  mount(mpdUrl({ videoIndex: state.videoIndex, audioIndex: state.audioIndex }), 'mpd')
  return true
}

function rotateAudioOnlyCandidate() {
  if (!audioOnly.value || cancelled || !art) return false
  if (!dashCandidateState || dashCandidateState.generation !== sourceRequestGeneration) resetDashCandidates()
  const state = dashCandidateState
  if (state.audioIndex + 1 >= dashCandidateCount('audio')) return false
  state.audioIndex += 1
  const resumeAt = currentTime()
  if (resumeAt > 0) pendingSeek = resumeAt
  mount(audioStreamUrl(state.audioIndex), 'audio')
  return true
}

function updateDurationLabel() {
  const mediaDuration = art ? Number(art.duration) : NaN
  const detailDuration = Number(props.detail.duration)
  const duration = Number.isFinite(mediaDuration) && mediaDuration > 0
    ? mediaDuration
    : Number.isFinite(detailDuration) && detailDuration > 0 ? detailDuration : 0
  durationLabel.value = formatDuration(duration)
}

function clearHlsStallWatchdog() {
  if (hlsStallTimer !== null) clearTimeout(hlsStallTimer)
  hlsStallTimer = null
}

function clearDashStartupWatchdog() {
  if (dashStartupTimer !== null) clearTimeout(dashStartupTimer)
  dashStartupTimer = null
}

function armDashStartupWatchdog() {
  clearDashStartupWatchdog()
  if (!art || sourceMode.value !== 'dash') return
  const generation = sourceRequestGeneration
  dashStartupTimer = setTimeout(() => {
    dashStartupTimer = null
    if (generation !== sourceRequestGeneration || cancelled || !art || sourceMode.value !== 'dash' || compat.value.active) return
    const video = art.video
    if (!video || video.readyState > 0 || Number.isFinite(video.duration)) return
    fallbackCompat('DASH 初始化超时').catch(() => {})
  }, DASH_STARTUP_TIMEOUT_MS)
}

function armHlsStallWatchdog() {
  if (hlsStallTimer !== null || !art || !art.video || art.video.paused || !['hls', 'dash'].includes(sourceMode.value)) return
  const generation = sourceRequestGeneration
  hlsStallTimer = setTimeout(() => {
    hlsStallTimer = null
    if (generation !== sourceRequestGeneration || !hlsStallActive || !art || !art.video || art.video.paused || !['hls', 'dash'].includes(sourceMode.value) || cancelled) return
    if (sourceMode.value === 'dash') {
      if (!rotateDashCandidate('DASH 播放等待超时')) fallbackCompat('DASH 播放等待超时').catch(() => {})
    } else {
      fallbackCompat('HLS 播放等待超时').catch(() => {})
    }
  }, HLS_STALL_TIMEOUT_MS)
}

function onHlsWaiting() {
  if (!['hls', 'dash'].includes(sourceMode.value) || !art || !art.video) return
  if (art.video.paused) {
    clearHlsStallWatchdog()
    hlsStallActive = false
    return
  }
  hlsStallActive = true
  armHlsStallWatchdog()
}

function onHlsPlaying() {
  hlsStallActive = false
  clearHlsStallWatchdog()
  if (art) lastHlsProgress = Number(art.currentTime) || lastHlsProgress
}

function noteHlsProgress(time) {
  if (!['hls', 'dash'].includes(sourceMode.value)) return
  if (!art || !art.video || art.video.paused) {
    hlsStallActive = false
    clearHlsStallWatchdog()
    lastHlsProgress = time
    return
  }
  if (time > lastHlsProgress + 0.05) {
    lastHlsProgress = time
    clearHlsStallWatchdog()
    if (hlsStallActive) armHlsStallWatchdog()
  }
}

function seekTo(seconds) {
  pendingSeek = Math.max(0, Number(seconds) || 0)
  if (art && art.duration) {
    art.currentTime = Math.min(pendingSeek, Math.max(0, art.duration - 0.4))
    if (!audioOnly.value) art.play().catch(() => {})
  }
}

function bindEvents() {
  if (!art) return
  const boundArt = art
  const boundGeneration = sourceRequestGeneration
  const isCurrent = () => art === boundArt && boundGeneration === sourceRequestGeneration && !cancelled
  art.on('ready', () => {
    if (!isCurrent()) return
    syncCurrentLoop()
    if (pendingSeek > 1) {
      try {
        art.currentTime = Math.min(pendingSeek, Math.max(0, (art.duration || pendingSeek) - 0.4))
      } catch {

      }
    }
    const target = pendingSeek
    pendingSeek = 0
    updateDurationLabel()
    if (target > 0) {
      try { art.currentTime = Math.min(target, Math.max(0, (art.duration || target) - 0.4)) } catch {}
    }
    if (props.autoplay) art.play().catch(() => {})
  })
  art.on('video:timeupdate', () => { if (isCurrent()) onTimeUpdate() })
  art.on('video:waiting', () => { if (isCurrent()) onHlsWaiting() })
  art.on('video:stalled', () => { if (isCurrent()) onHlsWaiting() })
  art.on('video:playing', () => { if (isCurrent()) onHlsPlaying() })
  art.on('video:play', () => { if (isCurrent()) onHlsPlaying() })
  art.on('video:ended', () => {
    if (!isCurrent()) return
    saveProgress(true)
    if (sleepMinutes.value === -1) {
      sleepMinutes.value = 0
      syncCurrentLoop()
      toast('这一集播完，已按睡眠定时暂停', 'info', 2400)
      return
    }
    if (repeatCurrent.value) {
      replayCurrent()
      return
    }
    startAutoNext()
  })
  art.on('pause', () => {
    if (!isCurrent()) return
    hlsStallActive = false
    clearHlsStallWatchdog()
    saveProgress(true)
  })
  art.on('video:loadedmetadata', () => {
    if (!isCurrent()) return
    clearDashStartupWatchdog()
    updateDurationLabel()
  })
  art.on('hls-error', () => {
    if (isCurrent() && sourceMode.value === 'hls' && !audioOnly.value) fallbackCompat('HLS 播放失败').catch(() => {})
  })
  art.on('dash-error', (event) => {
    if (!isCurrent() || sourceMode.value !== 'dash' || compat.value.active || audioOnly.value) return
    if (!dashFailureIsRetryable(event)) {
      fallbackCompat('DASH 播放失败').catch(() => {})
      return
    }
    if (!rotateDashCandidate('DASH 播放失败', dashFailureKind(event))) fallbackCompat('DASH 播放失败').catch(() => {})
  })
  art.on('video:error', () => {
    if (!isCurrent()) return
    if (sourceMode.value === 'hls' && !audioOnly.value) {
      fallbackCompat('HLS 播放失败').catch(() => {})
    } else if (sourceMode.value === 'dash' && !audioOnly.value) {
      if (!rotateDashCandidate('DASH 播放失败')) fallbackCompat('DASH 播放失败').catch(() => {})
    } else if (audioOnly.value) {
      if (!rotateAudioOnlyCandidate()) handleFatal(new Error('音频播放失败'))
    }
  })
}

function onTimeUpdate() {
  if (!art) return
  const time = Number(art.currentTime) || 0
  updateDurationLabel()
  noteHlsProgress(time)

  if (autoNext.value && art.duration && time < Number(art.duration) - 2) clearAutoNext()
  timeLabel.value = formatDuration(time)
  if (Math.abs(time - lastSaved) >= 10) saveProgress(false)
  skipSilence(time)
  skipSponsor(time)
}

function skipSilence(time) {
  if (!prefs.value.skipSilence || !silenceSegments.value.length || !art) return
  const hit = silenceSegments.value.find((seg) => time >= seg.start && time < seg.end - 0.25)
  if (hit) art.currentTime = Math.min(hit.end + 0.05, art.duration || hit.end + 0.05)
}

function skipSponsor(time) {
  if (!prefs.value.skipSponsor || !sponsorSegments.value.length) return
  const hit = sponsorSegments.value.find((seg) => time >= seg.start && time < seg.end - 0.3)
  if (hit && art) {
    art.currentTime = Math.min(hit.end + 0.2, art.duration || hit.end + 0.2)
    toast('已跳过标记片段', 'info', 1600)
    sponsorSkipped.value += 1
  }
}

function saveProgress(final) {
  if (!art) return
  const time = Number(art.currentTime) || 0
  const duration = Number(art.duration) || Number(props.detail.duration) || 0
  if (!time || !duration) return
  if (!final && Math.abs(time - lastSaved) < 9) return
  lastSaved = time
  saveHistory({
    bvid: bvid(),
    cid: props.cid,
    title: props.detail.title || '',
    cover: props.detail.cover || '',
    owner_name: (props.detail.owner && props.detail.owner.name) || '',
    owner_mid: (props.detail.owner && props.detail.owner.mid) || 0,
    duration: Math.round(duration),
    progress: Math.round(time),
    page: pageOfCid()
  })
}

function clearAutoNext() {
  if (autoNextTimer) {
    clearInterval(autoNextTimer)
    autoNextTimer = null
  }
  autoNext.value = null
  autoNextLeft.value = 0
}

function startAutoNext() {
  clearAutoNext()
  if (!upNext.autoplay) return
  const next = findNext()
  if (!next || !next.bvid) return
  if (next.bvid === bvid()) {
    replayCurrent()
    return
  }
  autoNext.value = next
  autoNextLeft.value = AUTO_NEXT_SECONDS
  autoNextTimer = setInterval(() => {
    autoNextLeft.value -= 1
    if (autoNextLeft.value <= 0) playAutoNext()
  }, 1000)
}

function playAutoNext() {
  const target = autoNext.value
  clearAutoNext()
  if (!target || !target.bvid) return
  setCurrent(target.bvid)
  if (target.bvid === bvid()) {
    applySource({ resume: false }).catch(() => {})
    return
  }
  router.push({ name: 'video', params: { bvid: target.bvid } })
}

function cancelAutoNext() {
  if (!autoNext.value) return
  clearAutoNext()
  toast('已取消自动连播', 'info', 1600)
}

function mapMode(mode) {
  if (Number(mode) === 5) return 1
  if (Number(mode) === 4) return 2
  return 0
}

async function loadDanmaku() {
  if (!props.cid) return
  try {
    const data = await api.danmaku(bvid(), props.cid)
    const items = (data.items || [])
      .filter((item) => item && item.text)
      .map((item) => ({
        time: Number(item.t) || 0,
        text: String(item.text),

        color: '#' + Number(item.color || 16777215).toString(16).padStart(6, '0'),
        mode: mapMode(item.mode),
        size: Number(item.size) || 25
      }))
    danmakuItems = items
    danmakuCount.value = items.length
    if (items.length) pushDanmaku(items)
  } catch (err) {
    if (!isAborted(err)) console.warn('[BiliDock] 弹幕加载失败', err)
  }
}

function danmakuPlugin() {
  if (!art || !art.plugins) return null
  return art.plugins.artplayerPluginDanmuku || null
}

function pushDanmaku(items) {
  const plugin = danmakuPlugin()
  if (!plugin || !items.length) return
  try {
    const result = plugin.load(items)
    if (result && typeof result.then === 'function') {
      result
        .then(() => {
          danmakuLoaded.value = true
        })
        .catch((err) => {
          console.warn('[BiliDock] 弹幕载入失败', err)
          danmakuLoaded.value = false
        })
    } else {
      danmakuLoaded.value = true
    }
  } catch (err) {
    console.warn('[BiliDock] 弹幕载入失败', err)
  }
}

function syncDanmaku() {
  const plugin = danmakuPlugin()
  if (!plugin) return
  try {
    plugin.config({
      danmuku: [],
      speed: danmakuSpeedToDuration(prefs.value.danmakuSpeed),
      opacity: prefs.value.danmakuOpacity,
      fontSize: prefs.value.danmakuFontSize,
      margin: [0, danmakuMarginBottom(prefs.value.danmakuArea)]
    })
    if (prefs.value.danmaku === false) plugin.hide()
    else plugin.show()
    if (stage.value) stage.value.dataset.dmSync = 'ok'
  } catch (err) {
    if (stage.value) stage.value.dataset.dmSync = String((err && err.message) || err)
    console.warn('[BiliDock] 弹幕设置同步失败', err)
  }
}

function subtitleMeta(key) {
  return props.subtitles.find((item) => item.key === key) || null
}

function applySubtitle(key) {
  subtitleKey.value = key || ''
  emit('subtitle-change', subtitleKey.value)
  if (!art || !art.subtitle) return
  const meta = subtitleMeta(key)
  if (!meta) {
    try {
      art.subtitle.show = false
    } catch {

    }
    return
  }
  try {
    art.subtitle.switch(meta.url, { name: meta.label, type: 'srt' })
    art.subtitle.show = true
  } catch (err) {
    console.warn('[BiliDock] 字幕载入失败', err)
    toast('字幕载入失败', 'error')
  }
}

async function fallbackCompat(reason) {
  const generation = sourceRequestGeneration
  if (compat.value.active || cancelled || fallbackAttemptGeneration === generation) return
  clearDashStartupWatchdog()
  fallbackAttemptGeneration = generation
  clearHlsStallWatchdog()
  hlsStallActive = false
  sourceMode.value = 'compat'

  compat.value = { active: true, progress: 0.35, message: reason + '，正在尝试免转码直链…' }
  try {
    const data = await api.progressive(bvid(), {
      cid: props.cid,
      qn: currentQn.value || prefs.value.quality || 80
    })
    if (generation !== sourceRequestGeneration || cancelled) return
    if (data && data.url) {
      compat.value = { active: true, progress: 1, message: '已切换到直链（免转码）' }
      mount(data.url, '', 'compat')
      return
    }
  } catch {

  }
  if (generation !== sourceRequestGeneration || cancelled) return
  compat.value = { active: true, progress: 0, message: reason + '，正在切换服务器合并模式…' }
  destroyArt()
  try {
    const job = await api.createDownloadJob({
      bvid: bvid(),
      cid: props.cid,
      qn: currentQn.value || prefs.value.quality || 80,
      audioQn: currentAudio.value || 0,
      type: 'video',
      title: props.detail.title || '',
      page: pageOfCid(),
      bangumi: props.bangumi
    })
    if (generation !== sourceRequestGeneration || cancelled) return
    await waitJob(job.id, generation)
  } catch (err) {
    if (generation !== sourceRequestGeneration || cancelled) return
    compat.value.active = false
    handleFatal(err)
  }
}

function waitJob(id, generation = sourceRequestGeneration) {
  const startedAt = Date.now()
  return new Promise((resolve, reject) => {
    const tick = async () => {
      if (cancelled || generation !== sourceRequestGeneration) return reject(new Error('已取消'))
      if (Date.now() - startedAt > COMPAT_WAIT_TIMEOUT_MS) return reject(new Error('兼容模式等待超时，请到下载中心查看任务'))
      try {
        const job = await api.downloadJob(id)
        if (cancelled || generation !== sourceRequestGeneration) return reject(new Error('已取消'))
        compat.value.progress = Number(job.progress) || 0
        if (job.status === 'done') {
          compat.value = { active: true, progress: 1, message: '已切换兼容模式' }
          mount(api.downloadFileUrl(id), '', 'compat')
          if (pendingSeek > 1 && art) {
            art.on('ready', () => {
              try {
                art.currentTime = pendingSeek
              } catch {

              }
            })
          }
          return resolve(job)
        }
        if (job.status === 'error' || job.status === 'cancelled') {
          return reject(new Error(job.message || '合并失败'))
        }
        setTimeout(tick, 1200)
      } catch (err) {
        reject(err)
      }
    }
    tick()
  })
}

function pageOfCid() {
  const pages = props.detail.pages || []
  const hit = pages.find((item) => item.cid === props.cid)
  return hit ? hit.page : 1
}

function handleFatal(err) {
  if (isAborted(err)) return
  error.value = (err && err.message) || '播放失败'
  loading.value = false
}

function pickStreams() {
  const data = play.value
  if (!data) return
  const list = data.qualities || []
  const wanted = Number(prefs.value.quality) || 0
  const exact = list.find((item) => item.id === wanted)
  const lower = list.filter((item) => item.id <= wanted).sort((a, b) => b.id - a.id)[0]
  const chosen = exact || lower || list[0]
  currentQn.value = chosen ? chosen.id : 0
  const audioList = data.audios || []
  const audioWanted = Number(prefs.value.audioQuality) || 0
  const audioExact = audioList.find((item) => item.id === audioWanted)
  const best = audioList.slice().sort((a, b) => (b.bandwidth || 0) - (a.bandwidth || 0))[0]
  currentAudio.value = (audioExact || best || {}).id || 0
}

async function load() {
  const generation = ++loadGeneration
  sourceRequestGeneration += 1
  clearHlsStallWatchdog()
  clearDashStartupWatchdog()
  hlsStallActive = false
  sourceMode.value = ''
  compat.value = { active: false, progress: 0, message: '' }
  loading.value = true
  error.value = ''
  cancelled = false
  try {
    const qn = Number(prefs.value.quality) || 120
    const data = await api.playurl(bvid(), { cid: props.cid, qn, epId: props.epId, bangumi: props.bangumi })
    if (cancelled || generation !== loadGeneration) return
    play.value = data
    pickStreams()
    loading.value = false
    pendingSeek = pendingSeek || props.startTime || 0
    await applySource()
    if (data.dash) loadDanmaku()
    loadSponsor()
    loadSilence()
  } catch (err) {
    if (isAborted(err) || generation !== loadGeneration) return
    if (err && err.code === 'no_dash') {
      await fallbackCompat('该视频没有 DASH 流')
      return
    }
    handleFatal(err)
  } finally {
    if (generation === loadGeneration) loading.value = false
  }
}

async function loadSponsor() {
  const generation = ++sponsorLoadGeneration
  sponsorSegments.value = []
  sponsorSkipped.value = 0
  if (!prefs.value.skipSponsor) {
    sponsorState.value = 'idle'
    return
  }
  sponsorState.value = 'loading'
  try {
    const data = await api.sponsor(bvid())
    if (generation !== sponsorLoadGeneration || unmounted) return
    sponsorSegments.value = (data.segments || []).filter((seg) => seg.end > seg.start)
    sponsorState.value = 'ready'
  } catch {
    if (generation !== sponsorLoadGeneration || unmounted) return
    sponsorSegments.value = []
    sponsorSkipped.value = 0
    sponsorState.value = 'error'
  }
}

function onRulePref({ key, value }) {
  savePrefs({ [key]: value })
  if (key === 'skipSponsor') {
    sponsorLoadGeneration += 1
    sponsorSegments.value = []
    sponsorSkipped.value = 0
    sponsorState.value = 'idle'
    if (value) loadSponsor()
  }
  if (key === 'skipSilence') {
    silenceSegments.value = []
    if (value) loadSilence(true)
  }
}

async function loadSilence(force = false) {
  if (!prefs.value.skipSilence) {
    silenceSegments.value = []
    return
  }
  if (silenceLoading.value) return
  silenceLoading.value = true
  try {
    const data = await api.silence(bvid(), {
      cid: props.cid,
      noiseDb: prefs.value.silenceDb,
      minSeconds: prefs.value.silenceMin
    })
    silenceSegments.value = (data.segments || []).filter((seg) => seg.end - seg.start > 0.2)
    if (force || data.count) {
      toast(data.count ? `已识别 ${data.count} 段无声，播放时自动跳过` : '未发现明显无声片段', 'info', 2600)
    }
  } catch (err) {
    silenceSegments.value = []
    if (force) toast(err.message || '静音分析失败', 'error', 2600)
  } finally {
    silenceLoading.value = false
  }
}

async function switchQuality(qn) {
  if (qn === currentQn.value) return
  currentQn.value = qn
  settingsOpen.value = false
  savePrefs({ quality: qn }, { silent: true })
  await applySource()
  toast('已切换清晰度', 'success', 1500)
}

async function switchAudio(id) {
  if (id === currentAudio.value) return
  currentAudio.value = id
  settingsOpen.value = false
  await applySource()
  toast('已切换音轨', 'success', 1500)
}

async function toggleAudioOnly(value) {
  audioOnly.value = value
  try { window.localStorage.setItem('bilidock.playback-mode', value ? 'audio' : 'video') } catch {}
  settingsOpen.value = false
  await applySource()
}

function onDanmakuPrefs(patch) {
  savePrefs(patch, { silent: true })
  syncDanmaku()
}

function toggleDanmaku() {
  const next = prefs.value.danmaku === false
  savePrefs({ danmaku: next }, { silent: true })
  syncDanmaku()
  toast(next ? '弹幕已开启' : '弹幕已关闭', 'info', 1400)
}

const castOpen = ref(false)
const castBusy = ref(false)

const sleepMinutes = ref(0)
const sleepLeft = ref(0)
let sleepTimer = null

function clearSleepTimer() {
  if (sleepTimer) {
    clearInterval(sleepTimer)
    sleepTimer = null
  }
}

function setSleepTimer(minutes) {
  clearSleepTimer()
  sleepMinutes.value = minutes
  sleepLeft.value = minutes > 0 ? minutes * 60 : 0
  syncCurrentLoop()
  if (minutes === 0) {
    toast('已关闭睡眠定时', 'info', 1800)
    return
  }
  if (minutes === -1) {
    toast('这一集播完后自动暂停', 'info', 2200)
    return
  }
  toast('睡眠定时 ' + minutes + ' 分钟', 'info', 2000)
  sleepTimer = setInterval(() => {
    sleepLeft.value -= 1
    if (sleepLeft.value <= 0) {
      clearSleepTimer()
      sleepMinutes.value = 0
      if (art) art.pause()
      toast('睡眠定时到点，已暂停', 'info', 2600)
    }
  }, 1000)
}

function replayCurrent() {
  if (!art) return
  try {
    art.currentTime = 0
    art.play().catch(() => {})
  } catch {}
}

const sleepLabel = computed(() => {
  if (!sleepMinutes.value) return ''
  if (sleepMinutes.value === -1) return '播完暂停'
  const m = Math.floor(sleepLeft.value / 60)
  const sec = sleepLeft.value % 60
  return '睡眠 ' + m + ':' + (sec < 10 ? '0' + sec : String(sec))
})

function openCast() {
  castOpen.value = true
}

async function playDirect(url) {
  sourceRequestGeneration += 1
  clearHlsStallWatchdog()
  hlsStallActive = false
  const resumeAt = currentTime()
  pendingSeek = resumeAt > 1 ? resumeAt : pendingSeek
  compat.value = { active: false, progress: 0, message: '' }
  const isHls = isHlsUrl(url)
  mount(url, isHls ? 'm3u8' : '')
  toast(isHls ? '已切到直封 HLS（不转码，音画一体）' : '已切到免转码直链（音画一体，无转码）', 'info', 2600)
}

function onKeydown(event) {
  if (event.target && /input|textarea|select/i.test(event.target.tagName)) return
  if (settingsOpen.value) {
    if (event.key === 'Escape') settingsOpen.value = false
    return
  }
  if (!art) return
  switch (event.key.toLowerCase()) {
    case ' ':
    case 'k':
      event.preventDefault()
      art.toggle()
      break
    case 'arrowleft':
      art.currentTime = Math.max(0, art.currentTime - 5)
      break
    case 'arrowright':
      art.currentTime = Math.min(art.duration || 0, art.currentTime + 5)
      break
    case 'arrowup':
      art.volume = Math.min(1, Number(art.volume) + 0.08)
      break
    case 'arrowdown':
      art.volume = Math.max(0, Number(art.volume) - 0.08)
      break
    case 'f':
      art.fullscreen = !art.fullscreen
      break
    case 'm':
      art.muted = !art.muted
      break
    case 'd':
      toggleDanmaku()
      break
    case '[':
      stepSpeed(-1)
      break
    case ']':
      stepSpeed(1)
      break
    case '\\':
      pickSpeed(1)
      break
    default:
      break
  }
}

onMounted(async () => {
  await load()
  window.addEventListener('keydown', onKeydown)
  saveTimer = setInterval(() => saveProgress(false), 15000)
})

watch(speedMenu, (open) => {
  if (open) {
    window.addEventListener('pointerdown', closeSpeedMenu)
    window.addEventListener('scroll', closeSpeedMenu, true)
    window.addEventListener('resize', placeSpeedMenu)
  } else {
    window.removeEventListener('pointerdown', closeSpeedMenu)
    window.removeEventListener('scroll', closeSpeedMenu, true)
    window.removeEventListener('resize', placeSpeedMenu)
  }
})

onBeforeUnmount(() => {
  unmounted = true
  cancelled = true
  window.removeEventListener('keydown', onKeydown)
  clearAutoNext()
  clearSleepTimer()
  if (speedHoldTimer) {
    clearTimeout(speedHoldTimer)
    speedHoldTimer = null
  }
  if (saveTimer) clearInterval(saveTimer)
  saveProgress(true)
  destroyArt()
})

watch(
  () => [prefs.value.sponsorCategories, prefs.value.sponsorServers],
  () => {
    sponsorLoadGeneration += 1
    sponsorSegments.value = []
    sponsorSkipped.value = 0
    sponsorState.value = 'idle'
    if (prefs.value.skipSponsor) loadSponsor()
  },
  { deep: true }
)

watch(
  () => [props.detail && props.detail.bvid, props.cid, props.epId, props.bangumi],
  () => {
    if (unmounted) return
    clearAutoNext()
    pendingSeek = 0
    danmakuItems = []
    danmakuCount.value = 0
    danmakuLoaded.value = false
    load()
  }
)

watch(
  () => props.activeSubtitle,
  (value) => {
    if (value !== subtitleKey.value) applySubtitle(value)
  }
)

watch(
  () => [prefs.value.danmaku, prefs.value.danmakuOpacity, prefs.value.danmakuFontSize, prefs.value.danmakuSpeed, prefs.value.danmakuArea],
  () => syncDanmaku()
)

defineExpose({ seekTo, currentTime, toggleDanmaku })
</script>

<template>
  <div class="player-shell">
    <div ref="stage" class="player-stage" :class="{ 'is-audio': audioOnly }" />
    <div ref="danmakuMount" class="danmaku-mount" aria-hidden="true" />

    <div v-if="autoNext" class="autonext-overlay" role="dialog" aria-label="自动连播倒计时">
      <div class="autonext-card">
        <span class="autonext-kicker">自动连播 · {{ autoNextLeft }} 秒后播放</span>
        <span class="autonext-bar" aria-hidden="true">
          <span :style="{ width: Math.max(0, (autoNextLeft / AUTO_NEXT_SECONDS) * 100) + '%' }" />
        </span>
        <strong class="autonext-title">{{ autoNext.title || autoNext.bvid }}</strong>
        <span v-if="autoNext.owner_name" class="autonext-owner">{{ autoNext.owner_name }}</span>
        <div class="autonext-act">
          <button class="btn btn-sm btn-primary" type="button" @click="playAutoNext">立即播放</button>
          <button class="btn btn-sm" type="button" @click="cancelAutoNext">取消</button>
        </div>
      </div>
    </div>

    <div v-if="audioOnly" class="audio-cover">
      <img v-if="detail.cover" :src="detail.cover" :alt="detail.title" />
      <div class="audio-meta">
        <strong>{{ detail.title }}</strong>
        <span>{{ (detail.owner && detail.owner.name) || '' }}</span>
      </div>
    </div>

    <div v-if="loading" class="player-mask">
      <span class="spinner-lg" />
      <p>正在获取播放地址…</p>
    </div>

    <div v-else-if="error" class="player-mask error">
      <AppIcon name="alert" :size="30" />
      <p>{{ error }}</p>
      <div class="mask-actions">
        <button class="btn btn-sm" type="button" @click="load"><AppIcon name="refresh" :size="14" />重试</button>
        <button class="btn btn-sm btn-primary" type="button" @click="emit('request-asr')">AI 转写音频</button>
      </div>
    </div>

    <div v-else-if="compat.active && compat.progress < 1" class="player-mask">
      <span class="spinner-lg" />
      <p>{{ compat.message }}</p>
      <div class="mask-progress"><span :style="{ width: Math.round(compat.progress * 100) + '%' }" /></div>
      <small>服务器正在用 ffmpeg 合并音视频，通常需要 10~60 秒</small>
    </div>

    <div class="player-bar">
      <div class="bar-left">
        <span class="mode-tag" :class="{ blue: sourceMode === 'dash' || sourceMode === 'direct' }">{{ modeLabel }}</span>
        <span class="bar-time">{{ timeLabel }} / {{ durationLabel }}</span>
        <span v-if="sleepLabel" class="mode-tag pink" :title="'睡眠定时已开启，点击取消'" @click="setSleepTimer(0)">
          {{ sleepLabel }}
        </span>
        <span v-if="danmakuAvailable" class="bar-danmaku">
          <AppIcon name="danmaku" :size="13" /> {{ danmakuCount }}
        </span>
        <span v-if="sponsorStatus" class="bar-rule" :class="{ active: sponsorState === 'ready' && sponsorSegments.length, error: sponsorState === 'error' }" :title="sponsorState === 'error' ? '标记服务请求失败，播放不会自动跳过' : sponsorStatus">
          <AppIcon name="cut" :size="13" /> {{ sponsorStatus }}
        </span>
      </div>
      <div class="bar-right">
        <div class="speed-wrap">
          <button
            ref="speedBtn"
            class="btn btn-sm btn-ghost speed-btn"
            :class="{ boosting }"
            type="button"
            title="点击选倍速；长按临时 3× 加速，松手还原"
            @pointerdown="onSpeedDown"
            @pointerup="onSpeedUp"
            @pointerleave="onSpeedLeave"
            @contextmenu.prevent
          >
            <AppIcon name="clock" :size="15" />
            {{ boosting ? SPEED_BOOST + '× 加速中' : speed + '×' }}
          </button>
          <Teleport to="body">
            <div
              v-if="speedMenu"
              class="speed-menu speed-menu-float"
              :style="speedPos"
              role="menu"
              aria-label="播放倍速"
              @pointerdown.stop
            >
              <button
                v-for="item in SPEEDS"
                :key="item"
                class="speed-item"
                :class="{ active: item === speed }"
                type="button"
                role="menuitem"
                @click="pickSpeed(item)"
              >
                {{ item }}×
              </button>
              <p class="speed-hint">长按「倍速」按钮可临时 3× 加速</p>
            </div>
          </Teleport>
        </div>
        <button class="btn btn-sm btn-ghost" :class="{ 'loop-current-active': repeatCurrent }" type="button" :aria-pressed="repeatCurrent" :title="repeatCurrent ? '关闭单曲循环' : '开启单曲循环'" @click="toggleRepeatCurrent">
          <span class="repeat-current-icon"><AppIcon name="sync" :size="15" /><span class="repeat-current-one">1</span></span>
          单曲循环
        </button>
        <button class="btn btn-sm btn-ghost" type="button" :title="prefs.danmaku === false ? '开启弹幕' : '关闭弹幕'" @click="toggleDanmaku">
          <AppIcon name="danmaku" :size="15" />
          {{ prefs.danmaku === false ? '弹幕已关' : '弹幕开' }}
        </button>
        <button
          class="btn btn-sm btn-ghost"
          type="button"
          :disabled="castBusy"
          title="免转码直链：音画一体的 mp4，可投屏 / 复制 / 直接用直链播放"
          @click="openCast"
        >
          <AppIcon name="tv" :size="15" /> 直链投屏
        </button>
        <button class="btn btn-sm btn-ghost" type="button" @click="emit('request-asr')">
          <AppIcon name="sparkles" :size="15" /> AI 转写
        </button>
        <button class="btn btn-sm" type="button" @click="settingsOpen = true">
          <AppIcon name="settings" :size="15" /> 设置
        </button>
      </div>
    </div>

    <CastDialog
      v-if="castOpen"
      :bvid="bvid()"
      :cid="props.cid"
      :ep-id="props.epId"
      :bangumi="props.bangumi"
      :title="props.detail.title || ''"
      @close="castOpen = false"
      @play="playDirect"
    />

    <PlayerSettings
      v-if="settingsOpen"
      :qualities="qualities"
      :audios="audios"
      :current-quality="currentQn"
      :current-audio="currentAudio"
      :subtitles="subtitles"
      :current-subtitle="subtitleKey"
      :prefs="prefs"
      :source-mode="settingsSourceMode"
      :audio-only="audioOnly"
      :loading="loading"
      :sleep-minutes="sleepMinutes"
      @close="settingsOpen = false"
      @quality="switchQuality"
      @audio="switchAudio"
      @subtitle="applySubtitle"
      @danmaku="onDanmakuPrefs"
      @audio-only="toggleAudioOnly"
      @sleep="setSleepTimer"
      @pref="onRulePref"
    />
  </div>
</template>

<style scoped>
.player-shell {
  position: relative;
  border-radius: var(--radius-lg);
  overflow: hidden;
  background: #000;

  --player-h: min(68vh, calc(100vh - 200px));
  width: min(100%, calc(var(--player-h) * 16 / 9));
  margin-inline: auto;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.34), 0 30px 66px -34px rgba(0, 0, 0, 0.9);
}
.player-stage {
  width: 100%;
  aspect-ratio: 16 / 9;
  background: #000;
}
.danmaku-mount {
  position: absolute;
  width: 0;
  height: 0;
  overflow: hidden;
  pointer-events: none;
  opacity: 0;
}
.player-stage.is-audio {
  opacity: 0;
  height: 0;
  aspect-ratio: auto;
  min-height: 0;
}
.player-stage :deep(.art-video-player) {
  width: 100%;
  height: 100%;
}
.audio-cover {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 16px;
  padding: 48px 24px;
  background: radial-gradient(600px 300px at 50% 0%, rgba(251, 114, 153, 0.18), transparent 70%), #0b0d12;
}
.audio-cover img {
  width: 200px;
  height: 200px;
  object-fit: cover;
  border-radius: 16px;
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.5);
}
.audio-meta {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  text-align: center;
}
.audio-meta strong {
  font-size: 15px;
  max-width: 520px;
}
.audio-meta span {
  color: var(--text-weak);
  font-size: 13px;
}
.player-mask {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 24px;
  text-align: center;
  background: rgba(8, 10, 14, 0.82);
  backdrop-filter: blur(4px);
  color: var(--text);
  z-index: 5;
}
.player-mask p {
  margin: 0;
  font-size: 14px;
  color: var(--text-weak);
  max-width: 520px;
}
.player-mask.error {
  color: #fca5a5;
}
.mask-actions {
  display: flex;
  gap: 10px;
  margin-top: 4px;
}
.mask-progress {
  width: min(320px, 70%);
  height: 6px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
  overflow: hidden;
}
.mask-progress span {
  display: block;
  height: 100%;
  background: linear-gradient(90deg, #fb7299, #00aeec);
  transition: width 0.4s ease;
}
.speed-wrap {
  position: relative;
  display: inline-flex;
}
.speed-btn.boosting {
  color: var(--blue);
  background: var(--blue-soft);
}
.loop-current-active {
  color: var(--primary-strong);
  background: var(--primary-soft);
}
.repeat-current-icon {
  position: relative;
  display: inline-flex;
  align-items: center;
}
.repeat-current-one {
  position: absolute;
  right: -3px;
  bottom: -3px;
  display: grid;
  width: 9px;
  height: 9px;
  place-items: center;
  border-radius: 50%;
  background: var(--bg-elevated);
  color: currentColor;
  font-size: 7px;
  font-weight: 800;
  line-height: 1;
}
.speed-item {
  border: 0;
  border-radius: 8px;
  padding: 6px 8px;
  font-size: 12px;
  color: var(--text-2);
  background: transparent;
  cursor: pointer;
  font-variant-numeric: tabular-nums;
}
.speed-item:hover {
  background: var(--bg-soft);
  color: var(--text);
}
.speed-item.active {
  background: var(--blue-soft);
  color: var(--blue);
  font-weight: 600;
}
.player-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  background: var(--bg-elevated);
  border-top: 1px solid var(--border);
  flex-wrap: wrap;
}
.bar-left,
.bar-right {
  display: flex;
  align-items: center;
  gap: 10px;
}
.bar-time,
.bar-danmaku {
  font-size: 12px;
  color: var(--text-weak);
  font-variant-numeric: tabular-nums;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.bar-rule {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-weak);
  white-space: nowrap;
}
.bar-rule.active {
  color: #86efac;
}
.bar-rule.error {
  color: #fca5a5;
}
.mode-tag {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  letter-spacing: 0.02em;
  background: rgba(251, 114, 153, 0.16);
  color: #f9a8c4;
  border: 1px solid rgba(251, 114, 153, 0.28);
}
.mode-tag.blue {
  background: rgba(0, 174, 236, 0.14);
  color: #7dd3fc;
  border-color: rgba(0, 174, 236, 0.3);
}
.autonext-overlay {
  position: absolute;
  inset: 0;

  z-index: 200;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(6, 8, 12, 0.74);
  backdrop-filter: blur(10px) saturate(160%);
  -webkit-backdrop-filter: blur(10px) saturate(160%);
  animation: autonext-in 0.2s var(--ease-soft);
}
.autonext-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  width: min(420px, 88%);
  text-align: center;
}
.autonext-kicker {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--primary-strong);
  font-variant-numeric: tabular-nums;
}
.autonext-bar {
  display: block;
  width: min(200px, 70%);
  height: 4px;
  border-radius: 999px;
  overflow: hidden;
  background: rgba(255, 255, 255, 0.16);
}
.autonext-bar span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--primary), var(--blue));
  transition: width 1s linear;
}
.autonext-title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 15px;
  line-height: 1.45;
  color: var(--text);
}
.autonext-owner {
  font-size: 12px;
  color: var(--text-2);
}
.autonext-act {
  display: flex;
  gap: 10px;
  margin-top: 6px;
}
@keyframes autonext-in {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}
</style>

<style>

.speed-menu-float {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  padding: 10px;
  border-radius: 14px;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-lg);
  z-index: 3000;
  animation: speed-pop 0.14s ease-out;
}
.speed-menu-float .speed-item {
  border: 0;
  border-radius: 9px;
  padding: 8px 4px;
  font-size: 12px;
  color: var(--text-2);
  background: transparent;
  cursor: pointer;
  font-variant-numeric: tabular-nums;
}
.speed-menu-float .speed-item:hover {
  background: var(--bg-soft);
  color: var(--text);
}
.speed-menu-float .speed-item.active {
  background: var(--blue-soft);
  color: var(--blue);
  font-weight: 600;
}
.speed-menu-float .speed-hint {
  grid-column: 1 / -1;
  margin: 4px 0 0;
  font-size: 11px;
  color: var(--text-weak);
  text-align: center;
}
@keyframes speed-pop {
  from {
    opacity: 0;
    transform: translateY(6px) scale(0.98);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
</style>
