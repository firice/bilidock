<script setup>

import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { api, isAborted, normalizeDownloadJob } from '../api'
import { store, toast } from '../store'
import { formatBitrate, formatBytes, formatDuration } from '../utils/format'

const props = defineProps({
  detail: { type: Object, required: true },
  cid: { type: Number, required: true },
  epId: { type: Number, default: 0 },
  page: { type: Number, default: 1 },
  ep: { type: Number, default: 0 },
  bangumi: { type: Boolean, default: false }
})
const emit = defineEmits(['close'])

const state = reactive({
  loading: true,
  error: '',
  formats: null,
  qn: Number(store.prefs.quality) || 80,
  audioQn: Number(store.prefs.audioQuality) || 0,
  type: 'merged',
  textFormat: 'srt',
  lang: ''
})
const job = ref(null)
const pollError = ref('')
const starting = ref(false)
const castQualities = ref([])
const castQn = ref(80)
const castError = ref('')
const castLoading = ref(false)
const castPreview = ref(false)
let pollTimer = null
let pollInFlight = false
let pollFailures = 0
let disposed = false

const videos = computed(() => (state.formats && state.formats.videos) || [])
const audios = computed(() => (state.formats && state.formats.audios) || [])
const dash = computed(() => Boolean(state.formats && state.formats.dash))
const running = computed(() => job.value && ['queued', 'running'].includes(job.value.status))
const done = computed(() => job.value && job.value.status === 'done')
const fileUrl = computed(() => (job.value ? api.downloadFileUrl(job.value.id) : ''))
const progressPercent = computed(() => {
  if (!job.value) return 0
  if (job.value.status === 'done') return 100
  const total = Number(job.value.totalBytes)
  const downloaded = Number(job.value.downloadedBytes)
  if (Number.isFinite(total) && total > 0 && Number.isFinite(downloaded) && downloaded >= 0) {
    return Math.min(100, Math.max(0, Math.round((downloaded / total) * 100)))
  }
  const media = Number(job.value.mediaProgress ?? job.value.progress)
  if (!Number.isFinite(media)) return 0
  return Math.min(100, Math.max(0, Math.round((media > 1 ? media / 100 : media) * 100)))
})
const progressDetail = computed(() => {
  if (!job.value) return ''
  const total = Number(job.value.totalBytes)
  const downloaded = Number(job.value.downloadedBytes)
  if (Number.isFinite(total) && total > 0) {
    const bytes = Number.isFinite(downloaded) && downloaded >= 0
      ? `${formatBytes(downloaded)} / ${formatBytes(total)}`
      : `总计 ${formatBytes(total)}`
    const speed = Number(job.value.speedBytesPerSecond)
    return Number.isFinite(speed) && speed > 0 ? `${bytes} · ${formatBytes(speed)}/s` : bytes
  }
  return `媒体处理 ${progressPercent.value}%`
})

const chosenVideo = computed(() => {
  const list = videos.value
  if (!list.length) return null
  return list.find((item) => item.id === state.qn) || list[0]
})
const chosenAudio = computed(() => {
  const list = audios.value
  if (!list.length) return null
  return list.find((item) => state.audioQn && item.id === state.audioQn) || list[0]
})
const progressive = computed(() => (state.formats && state.formats.progressive) || null)

function sizeText(entry) {
  if (!entry || !entry.size) return ''
  return (entry.sizeExact ? '' : '约 ') + formatBytes(entry.size)
}

const options = computed(() => {
  const video = chosenVideo.value
  const audio = chosenAudio.value
  const direct = progressive.value
  const mergeSize = (video && video.size ? video.size : 0) + (audio && audio.size ? audio.size : 0)
  const mergeExact = Boolean(video && video.sizeExact) && Boolean(audio && audio.sizeExact)
  return [
    {
      id: 'merged',
      title: '带声音的视频',
      note: '服务端 ffmpeg 合并音视频轨，兼容性最好；体积≈两条轨之和',
      tag: '需要转码',
      tone: 'pink',
      size: mergeSize ? (mergeExact ? '≈ ' + formatBytes(mergeSize) : '约 ' + formatBytes(mergeSize)) : '',
      quality: video ? video.label : ''
    },
    {
      id: 'vonly',
      title: '纯视频（无音轨）',
      note: '直接复制视频轨，不重新编码，体积可预估',
      tag: '免转码',
      tone: 'blue',
      size: sizeText(video),
      quality: video ? video.label : ''
    },
    {
      id: 'audio',
      title: '纯音频（M4A）',
      note: '直接复制音轨，不重新编码，体积可预估',
      tag: '免转码',
      tone: 'blue',
      size: sizeText(audio),
      quality: audio ? audio.label : ''
    },
    {
      id: 'mixed',
      title: '直链视频（音画一体）',
      note: direct ? 'B 站 h5 单文件 mp4，免转码，可直接投屏 / 复制链接' : '该视频没有可用直链（B 站只对部分清晰度开放）',
      tag: '免转码',
      tone: 'blue',
      size: sizeText(direct),
      quality: direct ? direct.desc : '',
      disabled: !direct
    },
    {
      id: 'hls',
      title: castPreview.value ? '投屏预览 MP4（音画一体）' : '投屏 HLS（音画一体）',
      note: castPreview.value ? '当前账号只获得会员预览 MP4，直接保存可用片段；登录有权限的账号后才会启用完整 DASH HLS' : '服务端把 DASH 音视频直封成音画一体 m3u8 再转存 mp4；清晰度按当前账号权限和接口返回',
      tag: castPreview.value ? '会员预览' : '服务端转存',
      tone: 'pink',
      size: '',
      quality: castPreview.value ? '当前账号可用预览片段' : ''
    },
    {
      id: 'subtitle',
      title: '字幕',
      note: '导出 B 站字幕（AI 字幕需登录），SRT / VTT / ASS / TXT',
      tag: '文本',
      tone: 'grey',
      size: '',
      quality: ''
    },
    {
      id: 'danmaku',
      title: '弹幕',
      note: '按时间轴导出，默认 ASS 便于本地播放器加载',
      tag: '文本',
      tone: 'grey',
      size: '',
      quality: ''
    }
  ]
})

function pick(option) {
  if (option.disabled || running.value) return
  state.type = option.id
  if (option.id === 'hls') loadCast()
}

async function loadCast() {
  if (castQualities.value.length || castLoading.value) return
  castLoading.value = true
  castError.value = ''
  try {
    const data = await api.castOptions(props.detail.bvid, { cid: props.cid, epId: props.epId, bangumi: props.bangumi })
    const list = data.qualities || []
    castQualities.value = list
    castPreview.value = Boolean(data.preview || list.some((item) => item.preview || item.mode === 'direct'))
    if (list.length) {
      const hit = list.find((item) => Number(item.qn) === Number(state.qn))
      castQn.value = hit ? Number(hit.qn) : Number(list[0].qn)
    }
  } catch (err) {
    if (!isAborted(err)) castError.value = err.message || '获取投屏清晰度失败'
  } finally {
    castLoading.value = false
  }
}

function estimate(quality) {
  const item = videos.value.find((v) => v.id === quality)
  if (!item) return ''
  const parts = []
  if (item.width && item.height) parts.push(item.width + '×' + item.height)
  if (item.bandwidth) parts.push(formatBitrate(item.bandwidth))
  if (item.size) parts.push((item.sizeExact ? '' : '约 ') + formatBytes(item.size))
  if (item.codecs) parts.push(item.codecs.split('.')[0].toUpperCase())
  return parts.join(' · ')
}

async function load() {
  state.loading = true
  state.error = ''
  try {
    const data = await api.formats(props.detail.bvid, {
      cid: props.cid,
      qn: state.qn,
      page: props.page,
      epId: props.epId,
      bangumi: props.bangumi
    })
    state.formats = data
    if (data.recommended) {
      if (data.recommended.video) state.qn = data.recommended.video
      if (data.recommended.audio) state.audioQn = data.recommended.audio
    }
  } catch (err) {
    if (!isAborted(err)) state.error = err.message || '获取清晰度失败'
  } finally {
    state.loading = false
  }
}

async function start() {
  if (starting.value || running.value) return
  starting.value = true
  try {
    const created = await api.createDownloadJob({
      bvid: props.detail.bvid,
      cid: props.cid,
      qn: state.type === 'hls' ? castQn.value : state.qn,
      audioQn: state.audioQn,
      type: state.type,
      title: props.detail.title || '',
      page: props.page,
      epId: props.epId,
      bangumi: props.bangumi,
      ep: props.ep || props.epId || 0,
      ...(state.type === 'subtitle' || state.type === 'danmaku'
        ? { format: state.type === 'danmaku' ? 'ass' : state.textFormat, lang: state.lang }
        : {})
    })
    job.value = normalizeDownloadJob(created)
    watchJob(created.id)
  } catch (err) {
    if (!isAborted(err)) state.error = err.message || '创建下载任务失败'
  } finally {
    starting.value = false
  }
}

function watchJob(id) {
  if (pollTimer) clearTimeout(pollTimer)
  pollInFlight = false
  pollFailures = 0
  pollError.value = ''
  const poll = async () => {
    if (disposed || pollInFlight) return
    pollInFlight = true
    let terminal = false
    try {
      const data = await api.downloadJob(id)
      if (disposed) return
      pollFailures = 0
      pollError.value = ''
      job.value = normalizeDownloadJob(data)
      if (['done', 'error', 'cancelled'].includes(data.status)) {
        terminal = true
        if (data.status === 'done') toast('下载完成', 'success')
        if (data.status === 'error') state.error = data.message || '下载失败'
      }
    } catch (err) {
      if (isAborted(err) || disposed) return
      pollFailures += 1
      pollError.value = `进度读取暂时失败（第 ${pollFailures} 次），将继续重试`
    } finally {
      pollInFlight = false
      if (!disposed && !terminal) {
        const delay = Math.min(5000, 1000 * (pollFailures + 1))
        pollTimer = setTimeout(poll, delay)
      }
    }
  }
  poll()
}

async function cancel() {
  if (!job.value) return
  try {
    const response = await api.cancelDownloadJob(job.value.id)
    toast(response && response.ok === false ? '任务已结束，无需取消' : '已请求取消，状态会在下一次同步中更新', 'info')
  } catch (err) {
    if (!isAborted(err)) state.error = err.message
  }
}

onMounted(load)
onBeforeUnmount(() => {
  disposed = true
  if (pollTimer) clearTimeout(pollTimer)
})
</script>

<template>
  <Teleport to="body">
    <div class="dl-mask" @click.self="emit('close')">
      <div class="dl-panel card" role="dialog" aria-label="下载视频">
        <header class="dl-head">
          <div class="dl-title">
            <AppIcon name="download" :size="17" />
            下载
          </div>
          <button class="btn-icon" type="button" aria-label="关闭" @click="emit('close')">
            <AppIcon name="close" :size="16" />
          </button>
        </header>

        <div class="dl-body">
          <p class="dl-video">{{ detail.title }}</p>

          <div v-if="state.error" class="dl-error">{{ state.error }}</div>
          <div v-else-if="state.loading" class="dl-loading"><span class="spinner" /> 正在获取清晰度…</div>

          <template v-else>
            <ul class="dl-options">
              <li v-for="option in options" :key="option.id">
                <button
                  class="dl-option"
                  :class="{ active: state.type === option.id, disabled: option.disabled }"
                  type="button"
                  :disabled="option.disabled || running"
                  @click="pick(option)"
                >
                  <span class="dl-option-main">
                    <span class="dl-option-title">
                      {{ option.title }}
                      <span class="dl-tag" :class="option.tone">{{ option.tag }}</span>
                    </span>
                    <span class="dl-option-note">{{ option.note }}</span>
                  </span>
                  <span class="dl-option-meta">
                    <span v-if="option.quality" class="dl-option-quality">{{ option.quality }}</span>
                    <span v-if="option.size" class="dl-option-size">{{ option.size }}</span>
                    <AppIcon v-if="state.type === option.id" name="check" :size="15" class="dl-option-check" />
                  </span>
                </button>
              </li>
            </ul>

            <label v-if="['merged', 'vonly', 'mixed'].includes(state.type)" class="field">
              <span class="field-label">清晰度</span>
              <select v-model.number="state.qn" class="select" :disabled="running">
                <option v-for="item in videos" :key="item.id" :value="item.id">
                  {{ item.label }}<template v-if="item.codecs"> · {{ item.codecs.split('.')[0].toUpperCase() }}</template>
                </option>
              </select>
            </label>
            <p v-if="['merged', 'vonly', 'mixed'].includes(state.type)" class="dl-hint">{{ estimate(state.qn) }}</p>
            <label v-if="state.type === 'hls'" class="field">
              <span class="field-label">清晰度（投屏通道）</span>
              <select v-model.number="castQn" class="select" :disabled="running || !castQualities.length">
                <option v-for="item in castQualities" :key="item.qn" :value="item.qn">
                  {{ item.label }}<template v-if="item.codec"> · {{ item.codec.split('.')[0].toUpperCase() }}</template>
                </option>
              </select>
            </label>
            <p v-if="state.type === 'hls'" class="dl-hint">
              投屏通道对游客同样开放 1080P，登录后上限更高；服务端先直封音画一体 m3u8，再转存成 mp4。<template v-if="castError">{{ castError }}</template>
            </p>
            <label v-if="['merged', 'audio'].includes(state.type)" class="field">
              <span class="field-label">音轨</span>
              <select v-model.number="state.audioQn" class="select" :disabled="running || !audios.length">
                <option :value="0">自动（最佳）</option>
                <option v-for="item in audios" :key="item.id" :value="item.id">
                  {{ item.label }} · {{ formatBitrate(item.bandwidth) }}
                </option>
              </select>
            </label>
            <p v-if="!dash && ['merged', 'vonly'].includes(state.type)" class="dl-hint">
              该视频为单流（durl），会直接保存原始文件。
            </p>

            <template v-if="state.type === 'subtitle'">
              <label class="field">
                <span class="field-label">字幕格式</span>
                <select v-model="state.textFormat" class="select" :disabled="running">
                  <option value="srt">SRT</option>
                  <option value="vtt">VTT</option>
                  <option value="ass">ASS</option>
                  <option value="txt">纯文本</option>
                </select>
              </label>
              <p class="dl-hint">取 B 站现成字幕（AI 字幕需登录）；没有字幕时可先用「AI 转写」生成。</p>
            </template>
            <template v-if="state.type === 'danmaku'">
              <label class="field">
                <span class="field-label">弹幕格式</span>
                <select v-model="state.textFormat" class="select" :disabled="running">
                  <option value="ass">ASS（播放器可读）</option>
                  <option value="srt">SRT</option>
                  <option value="txt">纯文本</option>
                </select>
              </label>
              <p class="dl-hint">弹幕按时间轴导出，默认 ASS 便于本地播放器加载。</p>
            </template>

            <div v-if="job" class="dl-progress">
              <div class="dl-progress-head">
                <span>{{ job.stage || job.status }}</span>
                <span>{{ progressPercent }}%</span>
              </div>
              <div class="dl-track"><span :style="{ width: Math.max(2, progressPercent) + '%' }" /></div>
              <p class="dl-progress-detail">{{ progressDetail }}</p>
              <p class="dl-hint">{{ job.message || '' }}</p>
               <p v-if="pollError" class="dl-hint">{{ pollError }}</p>
            </div>
          </template>
        </div>

        <footer class="dl-foot">
          <span class="dl-note">纯视频 / 纯音频 / 直链都免转码；「带声音的视频」与「投屏 HLS」由服务端 ffmpeg 处理</span>
          <div class="dl-actions">
            <button v-if="running" class="btn btn-sm btn-danger" type="button" @click="cancel">取消</button>
            <a v-if="done" class="btn btn-sm btn-primary" :href="fileUrl" :download="(job.result && job.result.filename) || ''">
              <AppIcon name="download" :size="14" />保存文件
            </a>
            <button v-else class="btn btn-sm btn-primary" type="button" :disabled="starting || running || state.loading" @click="start">
              <span v-if="starting || running" class="spinner" style="width: 14px; height: 14px" />
              <AppIcon v-else name="download" :size="14" />
              {{ running ? '下载中…' : '开始下载' }}
            </button>
          </div>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.dl-mask {
  position: fixed;
  inset: 0;
  z-index: 420;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(4, 6, 10, 0.66);
  backdrop-filter: blur(6px);
}
.dl-panel {
  width: min(460px, 100%);
  max-height: min(86vh, 760px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg-elevated);
  backdrop-filter: none;
}
.dl-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid var(--border);
}
.dl-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}
.dl-body {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow-y: auto;
  min-height: 0;
}
.dl-video {
  margin: 0;
  font-size: 13px;
  color: var(--text-weak);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.dl-options {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.dl-option {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: var(--bg-soft-2, rgba(118, 118, 128, 0.08));
  color: var(--text);
  text-align: left;
  cursor: pointer;
  transition: border-color 0.16s ease, background 0.16s ease, transform 0.16s ease;
}
.dl-option:hover:not(.disabled) {
  border-color: var(--border-strong);
  transform: translateY(-1px);
}
.dl-option.active {
  border-color: var(--blue);
  background: var(--blue-soft);
}
.dl-option.disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.dl-option-main {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.dl-option-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 600;
}
.dl-option-note {
  font-size: 11px;
  color: var(--text-weak);
  line-height: 1.5;
}
.dl-option-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
  flex: none;
  font-size: 11px;
  color: var(--text-weak);
}
.dl-option-size {
  color: var(--text-2);
  font-variant-numeric: tabular-nums;
}
.dl-option-check {
  color: var(--blue);
}
.dl-tag {
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 500;
}
.dl-tag.pink {
  background: rgba(251, 114, 153, 0.16);
  color: #f9a8c4;
}
.dl-tag.blue {
  background: rgba(0, 174, 236, 0.14);
  color: #7dd3fc;
}
.dl-tag.grey {
  background: var(--bg-soft);
  color: var(--text-weak);
}
.dl-hint {
  margin: -4px 0 0;
  font-size: 12px;
  color: var(--text-weak);
}
.dl-error {
  color: #fca5a5;
  font-size: 13px;
}
.dl-loading {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-weak);
}
.dl-progress-head {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-weak);
  margin-bottom: 6px;
}
.dl-track {
  height: 6px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.1);
  overflow: hidden;
}
.dl-track span {
  display: block;
  height: 100%;
  background: linear-gradient(90deg, #fb7299, #00aeec);
  transition: width 0.4s ease;
}
.dl-progress-detail {
  margin: 8px 0 -2px;
  color: var(--text-2);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}
.dl-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  border-top: 1px solid var(--border);
  flex-wrap: wrap;
}
.dl-note {
  font-size: 11px;
  color: var(--text-weak);
}
.dl-actions {
  display: flex;
  gap: 8px;
}
</style>
