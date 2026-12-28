<script setup>

import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import { api, isAborted, normalizeDownloadJob } from '../api'
import { toast } from '../store'
import { formatBytes, formatDateTime, relativeTime } from '../utils/format'

const items = ref([])
const loading = ref(false)
const error = ref('')
const updatedAt = ref(0)
const filter = ref('all')
const previewId = ref('')
const busy = ref('')
const pollError = ref('')

let timer = null
let controller = null
let pollInFlight = false
let pollFailures = 0

const TYPE_LABELS = {
  merged: '合并视频',
  vonly: '纯视频',
  audio: '纯音频',
  mixed: '直链视频',
  hls: '投屏 HLS',
  subtitle: '字幕',
  danmaku: '弹幕',
  video: '视频'
}

const STATUS_LABELS = {
  all: '全部',
  queued: '队列中',
  running: '进行中',
  done: '已完成',
  error: '失败',
  cancelled: '已取消'
}

const FILTER_ORDER = ['all', 'queued', 'running', 'done', 'error', 'cancelled']

const counts = computed(() => {
  const base = { all: items.value.length, queued: 0, running: 0, done: 0, error: 0, cancelled: 0 }
  for (const job of items.value) {
    if (Object.prototype.hasOwnProperty.call(base, job.status)) base[job.status] += 1
  }
  return base
})

const stats = computed(() =>
  FILTER_ORDER.filter((key) => key !== 'cancelled' || counts.value.cancelled > 0).map((key) => ({
    key,
    label: STATUS_LABELS[key] || key,
    count: counts.value[key]
  }))
)

const activeJobs = computed(() => items.value.filter((job) => isActive(job)))
const doneJobs = computed(() => items.value.filter((job) => job.status === 'done'))
const visible = computed(() =>
  filter.value === 'all' ? items.value : items.value.filter((job) => job.status === filter.value)
)

function isActive(job) {
  return job.status === 'queued' || job.status === 'running'
}

function typeOf(job) {
  return (job.payload && job.payload.type) || 'video'
}

function typeLabel(job) {
  return TYPE_LABELS[typeOf(job)] || TYPE_LABELS.video
}

function statusLabel(job) {
  return STATUS_LABELS[job.status] || job.status || '未知'
}

function titleOf(job) {
  const payload = job.payload || {}
  const result = job.result || {}
  return result.title || payload.title || payload.bvid || job.id
}

function percent(job) {
  const bytes = bytePercent(job)
  if (bytes !== null) return bytes
  const value = Number(job.status === 'done' ? 1 : job.mediaProgress ?? job.progress)
  if (!Number.isFinite(value)) return 0
  return Math.min(100, Math.max(0, Math.round((value > 1 ? value / 100 : value) * 100)))
}

function totalBytes(job) {
  const value = Number(job && job.totalBytes)
  return Number.isFinite(value) && value > 0 ? value : null
}

function downloadedBytes(job) {
  const value = Number(job && job.downloadedBytes)
  return Number.isFinite(value) && value >= 0 ? value : null
}

function speedBytesPerSecond(job) {
  const value = Number(job && job.speedBytesPerSecond)
  return Number.isFinite(value) && value > 0 ? value : null
}

function bytePercent(job) {
  if (job.status === 'done') return 100
  const total = totalBytes(job)
  const downloaded = downloadedBytes(job)
  if (total === null || downloaded === null) return null
  return Math.min(100, Math.max(0, Math.round((downloaded / total) * 100)))
}

function progressDetail(job) {
  const total = totalBytes(job)
  const downloaded = downloadedBytes(job)
  if (total !== null) {
    const bytes = downloaded === null ? `总计 ${formatBytes(total)}` : `${formatBytes(downloaded)} / ${formatBytes(total)}`
    const speed = speedBytesPerSecond(job)
    return speed === null ? bytes : `${bytes} · ${formatBytes(speed)}/s`
  }
  return `媒体处理 ${percent(job)}%`
}

function subText(job) {
  const result = job.result || {}
  if (job.status === 'done' && result.filename) {
    return [result.filename, result.size ? formatBytes(result.size) : ''].filter(Boolean).join(' · ')
  }
  if (job.status === 'error') return job.message || '下载失败'
  return job.message || job.stage || ''
}

function fileUrl(job) {
  return api.downloadFileUrl(job.id)
}

function canPreview(job) {
  return job.status === 'done' && ['merged', 'vonly', 'mixed', 'hls', 'audio', 'video'].includes(typeOf(job))
}

function isAudio(job) {
  return typeOf(job) === 'audio'
}

async function refresh(silent = false) {
  if (silent && pollInFlight) return false
  if (!silent && controller) controller.abort()
  controller = new AbortController()
  const activeController = controller
  pollInFlight = true
  if (!silent) {
    loading.value = true
    error.value = ''
  }
  try {
    const data = await api.downloadJobs({ signal: controller.signal })
    items.value = Array.isArray(data && data.items) ? data.items.map(normalizeDownloadJob).filter(Boolean) : []
    error.value = ''
    pollError.value = ''
    pollFailures = 0
    updatedAt.value = Date.now() / 1000
    return true
  } catch (err) {
    if (isAborted(err)) return
    if (silent) {
      pollFailures += 1
      pollError.value = `进度同步暂时失败（第 ${pollFailures} 次），将继续重试`
    } else {
      error.value = err.message || '加载下载任务失败'
    }
    return false
  } finally {
    if (controller === activeController) {
      controller = null
      pollInFlight = false
    }
    if (!silent) loading.value = false
  }
}

async function cancelJob(job) {
  busy.value = job.id
  try {
    const response = await api.cancelDownloadJob(job.id)
    toast(response && response.ok === false ? '任务已结束，无需取消' : '已请求取消该任务，状态会在下一次同步中更新', 'info')
    await refresh(true)
  } catch (err) {
    if (!isAborted(err)) toast(err.message || '取消失败', 'error')
  } finally {
    busy.value = ''
  }
}

async function removeJob(job) {
  const extra = isActive(job)
    ? '任务进行中，删除会同时取消它。'
    : job.status === 'done'
      ? '已生成的文件也会从磁盘删除。'
      : ''
  if (!window.confirm('删除这个下载任务？' + extra)) return
  busy.value = job.id
  try {
    await api.deleteDownloadJob(job.id)
    if (previewId.value === job.id) previewId.value = ''
    items.value = items.value.filter((item) => item.id !== job.id)
    toast('任务已删除', 'success')
  } catch (err) {
    if (!isAborted(err)) toast(err.message || '删除失败', 'error')
  } finally {
    busy.value = ''
  }
}

async function cancelAll() {
  const list = activeJobs.value
  if (!list.length) return
  if (!window.confirm(`取消全部 ${list.length} 个未结束的任务？`)) return
  busy.value = 'all'
  let ok = 0
  let failed = 0
  for (const job of list) {
    try {
      await api.cancelDownloadJob(job.id)
      ok += 1
    } catch {
      failed += 1
    }
  }
  busy.value = ''
  await refresh(true)
  toast(
    ok ? `已请求取消 ${ok} 个任务${failed ? `，${failed} 个请求失败` : ''}` : '没有任务被取消',
    ok ? 'info' : 'error'
  )
}

async function clearDone() {
  const list = doneJobs.value
  if (!list.length) return
  if (!window.confirm(`删除全部 ${list.length} 个已完成任务？已生成的文件会一起删除。`)) return
  busy.value = 'clear'
  let ok = 0
  let failed = 0
  for (const job of list) {
    try {
      await api.deleteDownloadJob(job.id)
      items.value = items.value.filter((item) => item.id !== job.id)
      if (previewId.value === job.id) previewId.value = ''
      ok += 1
    } catch {
      failed += 1
    }
  }
  busy.value = ''
  await refresh(true)
  toast(
    ok ? `已清理 ${ok} 个已完成任务${failed ? `，${failed} 个任务清理失败` : ''}` : '清理失败',
    ok && !failed ? 'success' : ok ? 'info' : 'error'
  )
}

function saveFile(job) {
  window.open(fileUrl(job), '_blank', 'noopener')
}

function legacyCopy(text) {
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.top = '-1000px'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(area)
    return ok
  } catch {
    return false
  }
}

async function copyLink(job) {
  const url = new URL(fileUrl(job), window.location.origin).href
  let copied = false
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(url)
      copied = true
    }
  } catch {
    copied = false
  }
  if (!copied) copied = legacyCopy(url)
  toast(copied ? '直链已复制到剪贴板' : '复制失败：' + url, copied ? 'success' : 'error')
}

function togglePreview(job) {
  previewId.value = previewId.value === job.id ? '' : job.id
}

onMounted(async () => {
  await refresh()

  timer = setInterval(() => {
    if (document.hidden || loading.value || !activeJobs.value.length) return
    void refresh(true)
  }, 2500)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  if (controller) controller.abort()
})
</script>

<template>
  <div class="downloads-page page">
    <header class="page-head">
      <div class="head-text">
        <h1 class="page-title"><AppIcon name="download" :size="20" />下载中心</h1>
        <p class="page-sub muted small">合并音视频 · 直链 · 字幕 / 弹幕导出，任务进度实时同步</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-sm" type="button" :disabled="loading" @click="refresh()">
          <span v-if="loading" class="spinner" style="width: 13px; height: 13px" />
          <AppIcon v-else name="refresh" :size="14" />
          刷新
        </button>
        <button
          class="btn btn-sm btn-danger"
          type="button"
          :disabled="!activeJobs.length || busy === 'all'"
          @click="cancelAll"
        >
          <AppIcon name="close" :size="14" />
          全部取消
        </button>
        <button
          class="btn btn-sm"
          type="button"
          :disabled="!doneJobs.length || busy === 'clear'"
          @click="clearDone"
        >
          <AppIcon name="trash" :size="14" />
          清空已完成
        </button>
      </div>
    </header>

    <div class="stat-row" role="group" aria-label="按状态筛选下载任务">
      <button
        v-for="stat in stats"
        :key="stat.key"
        class="stat-pill"
        :class="{ active: filter === stat.key }"
        type="button"
        :aria-pressed="filter === stat.key"
        @click="filter = stat.key"
      >
        <span class="stat-count tnum">{{ stat.count }}</span>
        <span class="stat-label">{{ stat.label }}</span>
      </button>
      <span class="spacer" />
      <span v-if="updatedAt" class="muted small tnum">更新于 {{ relativeTime(updatedAt) }}</span>
    </div>
    <p v-if="pollError" class="poll-warning muted small" role="status">{{ pollError }}</p>

    <ErrorCard v-if="error" :message="error" :retrying="loading" @retry="refresh()" />

    <div v-if="loading && !items.length" class="loading-box card">
      <span class="spinner spinner-lg" />
      <p class="muted small">正在读取下载任务…</p>
    </div>

    <ul v-else-if="visible.length" class="job-list">
      <li v-for="job in visible" :key="job.id" class="job card">
        <div class="job-head">
          <span class="type-tag" :class="'type-' + typeOf(job)">{{ typeLabel(job) }}</span>
          <p class="job-title line-clamp-1" :title="titleOf(job)">{{ titleOf(job) }}</p>
          <span class="status-pill" :class="'st-' + job.status">{{ statusLabel(job) }}</span>
        </div>

        <div class="job-meta">
          <span class="tnum">{{ formatDateTime(job.createdAt) }}</span>
          <span class="dot-sep">·</span>
          <span>{{ relativeTime(job.createdAt) }}</span>
          <template v-if="subText(job)">
            <span class="dot-sep">·</span>
            <span class="job-sub line-clamp-1" :class="{ 'is-error': job.status === 'error' }" :title="subText(job)">
              {{ subText(job) }}
            </span>
          </template>
        </div>

        <div class="job-progress" :class="'prog-' + job.status">
          <span class="track">
            <span class="fill" :style="{ width: Math.max(percent(job), 2) + '%' }" />
          </span>
          <span class="pct tnum">{{ percent(job) }}%</span>
          <span class="progress-detail tnum">{{ progressDetail(job) }}</span>
        </div>

        <div class="job-actions">
          <button
            v-if="isActive(job)"
            class="btn btn-sm btn-danger"
            type="button"
            :disabled="busy === job.id"
            @click="cancelJob(job)"
          >
            <AppIcon name="close" :size="13" />
            取消
          </button>
          <template v-if="job.status === 'done'">
            <button class="btn btn-sm btn-primary" type="button" @click="saveFile(job)">
              <AppIcon name="download" :size="13" />
              下载文件
            </button>
            <button class="btn btn-sm" type="button" @click="copyLink(job)">
              <AppIcon name="copy" :size="13" />
              复制直链
            </button>
            <button v-if="canPreview(job)" class="btn btn-sm btn-ghost" type="button" @click="togglePreview(job)">
              <AppIcon :name="previewId === job.id ? 'chevron-up' : 'play'" :size="13" />
              {{ previewId === job.id ? '收起' : isAudio(job) ? '试听' : '播放' }}
            </button>
          </template>
          <button class="btn btn-sm btn-ghost" type="button" :disabled="busy === job.id" @click="removeJob(job)">
            <AppIcon name="trash" :size="13" />
            删除
          </button>
        </div>

        <div v-if="previewId === job.id" class="preview">
          <video
            v-if="!isAudio(job)"
            class="preview-video"
            :src="fileUrl(job)"
            controls
            playsinline
            preload="metadata"
          />
          <audio v-else class="preview-audio" :src="fileUrl(job)" controls preload="metadata" />
          <p class="preview-hint small weak">直接读取服务端文件流，可拖动进度条；长期保存请点「下载文件」。</p>
        </div>
      </li>
    </ul>

    <EmptyState
      v-else-if="!items.length"
      icon="download"
      title="还没有下载任务"
      description="在播放页点「下载」，选择清晰度、字幕或弹幕，任务会实时出现在这里。"
    >
      <RouterLink class="btn btn-primary btn-sm" :to="{ name: 'home' }">
        <AppIcon name="home" :size="14" />
        去首页逛逛
      </RouterLink>
    </EmptyState>

    <EmptyState v-else icon="list" title="这个状态下没有任务" description="切换上方的状态筛选，或点「刷新」重新读取。" />
  </div>
</template>

<style scoped>
.downloads-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.page-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  font-size: 20px;
}
.page-sub {
  margin: 6px 0 0;
}
.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.stat-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.stat-pill {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 30px;
  padding: 0 13px;
  border-radius: var(--radius-pill);
  background: var(--bg-hover);
  border: 1px solid transparent;
  color: var(--text-2);
  font-size: var(--fs-footnote);
  font-weight: 550;
  transition: background var(--dur) var(--ease), color var(--dur) var(--ease),
    box-shadow var(--dur) var(--ease);
}
.stat-pill:hover {
  color: var(--text);
  background: rgba(255, 255, 255, 0.11);
}
[data-theme='light'] .stat-pill:hover {
  background: rgba(120, 120, 128, 0.18);
}
.stat-pill.active {
  background: var(--primary);
  color: #fff;
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.18), 0 8px 20px -12px rgba(255, 55, 95, 0.8);
}
.stat-pill.active:hover {
  background: var(--primary-strong);
}
.stat-count {
  font-weight: 660;
}
.stat-label {
  opacity: 0.86;
}

.loading-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 56px 20px;
}

.job-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.job {
  display: flex;
  flex-direction: column;
  gap: 9px;
  padding: 14px 18px;
  transition: border-color var(--dur) var(--ease), box-shadow var(--dur) var(--ease);
}
.job:hover {
  border-color: var(--border-strong);
}

.job-head {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}
.job-title {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  letter-spacing: -0.012em;
  color: var(--text);
}

.type-tag {
  flex: none;
  height: 22px;
  padding: 0 9px;
  border-radius: 7px;
  display: inline-flex;
  align-items: center;
  background: var(--bg-hover);
  color: var(--text-2);
  font-size: 11.5px;
  font-weight: 600;
}
.type-tag.type-merged {
  background: var(--primary-soft);
  color: var(--primary-strong);
}
.type-tag.type-vonly,
.type-tag.type-audio {
  background: var(--blue-soft);
  color: var(--blue);
}
.type-tag.type-mixed {
  background: var(--green-soft);
  color: var(--green);
}

.status-pill {
  flex: none;
  height: 22px;
  padding: 0 10px;
  border-radius: var(--radius-pill);
  display: inline-flex;
  align-items: center;
  background: var(--bg-hover);
  color: var(--text-2);
  font-size: 11.5px;
  font-weight: 600;
}
.status-pill.st-running {
  background: var(--blue-soft);
  color: var(--blue);
}
.status-pill.st-done {
  background: var(--green-soft);
  color: var(--green);
}
.status-pill.st-error {
  background: var(--red-soft);
  color: var(--red);
}
.status-pill.st-cancelled {
  color: var(--text-3);
}

.job-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
  font-size: var(--fs-caption);
  color: var(--text-3);
}
.job-sub {
  min-width: 0;
  color: var(--text-2);
}
.job-sub.is-error {
  color: var(--red);
}
.dot-sep {
  opacity: 0.6;
}

.job-progress {
  display: flex;
  align-items: center;
  gap: 10px;
}
.progress-detail {
  flex: none;
  max-width: min(42%, 280px);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-caption);
  color: var(--text-3);
}
.poll-warning {
  margin: -8px 0 0;
  color: var(--orange, var(--text-3));
}
.track {
  flex: 1;
  height: 5px;
  border-radius: var(--radius-pill);
  background: rgba(118, 118, 128, 0.24);
  overflow: hidden;
}
.fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--blue), var(--teal));
  transition: width 0.35s var(--ease);
}
.prog-done .fill {
  background: var(--green);
}
.prog-error .fill {
  background: var(--red);
}
.prog-cancelled .fill {
  background: var(--text-3);
}
.pct {
  flex: none;
  width: 38px;
  text-align: right;
  font-size: var(--fs-caption);
  color: var(--text-2);
}

.job-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.job-actions .btn {
  gap: 5px;
}

.preview {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
}
.preview-video {
  width: 100%;
  max-height: 380px;
  border-radius: var(--radius-sm);
  background: #000;
}
.preview-audio {
  width: 100%;
}
.preview-hint {
  margin: 0;
}

@media (max-width: 767px) {
  .page-head {
    align-items: flex-start;
  }
  .job {
    padding: 12px 14px;
  }
  .job-head {
    flex-wrap: wrap;
  }
  .pct {
    width: 34px;
  }
}
</style>
