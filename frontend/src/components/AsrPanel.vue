<script setup>

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { api, initializeAuth, isAborted } from '../api'
import { PROVIDER_LABELS, store, toast, upsertAsrJob } from '../store'
import { formatDuration } from '../utils/format'

const props = defineProps({
  bvid: { type: String, default: '' },
  cid: { type: Number, default: 0 },
  aid: { type: Number, default: 0 },
  epId: { type: Number, default: 0 },
  bangumi: { type: Boolean, default: false },
  title: { type: String, default: '' },
  duration: { type: Number, default: 0 },
  initialJobId: { type: String, default: '' }
})
const emit = defineEmits(['seek', 'use-subtitle'])

const form = reactive({
  language: store.prefs.asrLanguage || 'auto',
  model: store.prefs.asrModel || '',
  translateTo: store.prefs.asrTranslateTo || '',
  translateModel: store.prefs.asrTranslateModel || '',
  summary: false,
  skipSponsor: store.prefs.skipSponsor !== false,
  skipSilence: store.prefs.skipSilence === true
})

const job = ref(null)
const starting = ref(false)

function jobStorageKey() {
  return `bilidock:asr:${props.bvid}:${props.cid}`
}

function rememberJob(id) {
  if (!id || typeof window === 'undefined') return
  try { window.localStorage.setItem(jobStorageKey(), id) } catch {}
}
const error = ref('')
const sourceLabel = computed(() => props.bvid ? 'B 站视频' : '音频来源')
const filter = ref('')
const activeFormat = ref('srt')
let source = null

const meta = computed(() => store.asrMeta || {})
const asrReady = computed(() => {
  if (!store.health || !store.health.asr) return true
  return store.health.asr.available !== false
})
const asrReason = computed(() => (store.health && store.health.asr && store.health.asr.reason) || '')
const models = computed(() => {
  const list = meta.value.models
  if (Array.isArray(list)) return list
  return (list && list[meta.value.provider]) || []
})
const languages = computed(() => meta.value.languages || [
  { value: 'auto', label: '自动检测' },
  { value: 'zh', label: '中文' },
  { value: 'en', label: '英语' },
  { value: 'ja', label: '日语' }
])
const translateTargets = computed(() => meta.value.translateTargets || [
  { value: '', label: '不翻译' },
  { value: 'zh', label: '中文' },
  { value: 'en', label: '英语' }
])

const tr = ref(null)
const trError = ref('')
const trModels = computed(() => (tr.value && tr.value.models) || [])
const trAuto = computed(() => (tr.value && tr.value.auto && tr.value.auto.model) || '')
const trProvider = computed(() => (tr.value && tr.value.provider) || '')
const trHint = computed(() => {
  if (trError.value) return trError.value
  if (!tr.value) return '正在获取翻译模型…'
  const auto = trAuto.value
  const base = tr.value.provider === 'bilibili' ? 'B 站 Index-Translate · 免 Key' : tr.value.provider || ''
  if (!trModels.value.length) {
    const reason = (tr.value && tr.value.error) || '暂时拿不到模型列表'
    return base + ' · ' + reason + '（仍可直接翻译，由服务端挑默认模型）'
  }
  return base + (auto ? ' · 推荐 ' + auto : '')
})

async function loadTranslateModels() {
  try {
    tr.value = await api.translateModels()
  } catch (err) {
    if (!isAborted(err)) trError.value = '翻译模型列表不可用：' + (err.message || '')
  }
}

const status = computed(() => (job.value && job.value.status) || 'idle')
const running = computed(() => ['queued', 'running'].includes(status.value))
const progress = computed(() => Number((job.value && job.value.progress) || 0))
const stage = computed(() => (job.value && job.value.stage) || '')
const message = computed(() => (job.value && job.value.message) || '')
const result = computed(() => (job.value && job.value.result) || null)
const segments = computed(() => (result.value && result.value.segments) || [])
const translated = computed(() => (result.value && result.value.translatedSegments) || [])
const summary = computed(() => (result.value && result.value.summary) || null)

const showTranslated = computed(() => {
  if (!translated.value.length) return false
  const target = (result.value && result.value.translationLanguage) || form.translateTo || 'zh'
  return target !== 'zh' || true
})

const rows = computed(() => {
  const keyword = filter.value.trim().toLowerCase()
  const list = segments.value.map((seg, index) => ({
    index,
    start: seg.start,
    end: seg.end,
    text: seg.text,
    translated: translated.value[index] ? translated.value[index].text : ''
  }))
  if (!keyword) return list
  return list.filter((row) => row.text.toLowerCase().includes(keyword) || row.translated.toLowerCase().includes(keyword))
})

const formats = [
  { value: 'srt', label: 'SRT' },
  { value: 'vtt', label: 'VTT' },
  { value: 'ass', label: 'ASS' },
  { value: 'txt', label: 'TXT' },
  { value: 'json', label: 'JSON' }
]

function closeSource() {
  if (source) {
    source.close()
    source = null
  }
}

async function connect(jobId) {
  closeSource()
  if (typeof EventSource === 'undefined') return poll(jobId)
  try {
    await initializeAuth()
    source = new EventSource(api.asrEventsUrl(jobId), { withCredentials: true })
    source.addEventListener('progress', (event) => {
      try {
        const data = JSON.parse(event.data)
        job.value = { ...(job.value || {}), ...data }
      } catch {

      }
    })
    source.addEventListener('done', () => {
      closeSource()
      refresh(jobId)
    })
    source.addEventListener('error', () => {
      closeSource()
      poll(jobId)
    })
  } catch {
    poll(jobId)
  }
}

function poll(jobId) {
  closeSource()
  let stopped = false
  const tick = async () => {
    if (stopped) return
    try {
      const data = await api.asrJob(jobId)
      rememberJob(data.id)
      job.value = data
      if (['done', 'error', 'cancelled'].includes(data.status)) return
    } catch (err) {
      if (!isAborted(err)) error.value = err.message
      return
    }
    setTimeout(tick, 1500)
  }
  tick()
  source = { close: () => { stopped = true } }
}

async function refresh(jobId) {
  try {
    const data = await api.asrJob(jobId)
    job.value = data
    upsertAsrJob(data)
    if (data.status === 'done') {
      if (data.result && data.result.segmentCount !== undefined) {
        toast('转写完成，共 ' + data.result.segmentCount + ' 段', 'success')
      }
    } else if (data.status === 'error') {
      error.value = data.message || '转写失败'
    }
  } catch (err) {
    if (!isAborted(err)) error.value = err.message
  }
}

async function start() {
  if (starting.value || running.value) return
  if (!props.bvid || !props.cid) {
    error.value = '缺少视频信息'
    return
  }
  starting.value = true
  error.value = ''
  job.value = null
  try {
    const created = await api.asrCreate({
      bvid: props.bvid,
      cid: props.cid,
      epId: props.epId,
      bangumi: props.bangumi,
      aid: props.aid || 0,
      title: props.title,
      duration: Math.round(props.duration || 0),
      language: form.language,
      model: form.model,
      translateTo: form.translateTo,
      ...(form.translateTo ? { translateModel: form.translateModel } : {}),
      summary: form.summary,
      skipSponsor: form.skipSponsor,
      skipSilence: form.skipSilence
    })
    job.value = created
    rememberJob(created.id)
    upsertAsrJob(created)
    connect(created.id)
    if (form.model) store.prefs.asrModel = form.model
    store.prefs.asrLanguage = form.language
    store.prefs.asrTranslateTo = form.translateTo
    store.prefs.asrTranslateModel = form.translateModel
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '创建转写任务失败'
  } finally {
    starting.value = false
  }
}

async function cancel() {
  if (!job.value) return
  try {
    await api.asrCancel(job.value.id)
    toast('已请求取消', 'info')
    refresh(job.value.id)
  } catch (err) {
    if (!isAborted(err)) error.value = err.message
  }
}

function download(format, translatedFlag = 0) {
  if (!job.value) return
  const url = api.asrSubtitleUrl(job.value.id, format, translatedFlag)
  window.open(url, '_blank', 'noopener')
}

function useSubtitle(translatedFlag = 0) {
  if (!job.value) return
  const suffix = translatedFlag ? '.translated' : ''
  emit('use-subtitle', {
    key: 'asr:' + job.value.id + suffix,
    label: 'AI 转写' + (translatedFlag ? '（译文）' : ''),
    hint: formatDuration(result.value && result.value.duration ? result.value.duration : 0) + ' · ' + segments.value.length + ' 段',
    source: 'asr',
    url: api.asrSubtitleUrl(job.value.id, 'srt', translatedFlag)
  })
  toast('已载入播放器字幕', 'success')
}

async function copyAll() {
  const text = segments.value.map((seg) => seg.text).join('\n')
  try {
    await navigator.clipboard.writeText(text)
    toast('已复制全文', 'success')
  } catch {
    toast('复制失败，请手动选择文本', 'error')
  }
}

function seek(row) {
  emit('seek', row.start)
}

watch(
  () => props.initialJobId,
  (value) => {
    if (value) {
      refresh(value)
      connect(value)
    }
  },
  { immediate: true }
)

watch(
  () => [props.bvid, props.cid],
  (next, prev) => {
    if (job.value && prev && next[0] === prev[0]) return
    closeSource()
    job.value = null
    error.value = ''
    if (next[0]) {
      let id = ''
      try { id = window.localStorage.getItem(jobStorageKey()) || '' } catch {}
      if (id) { refresh(id); connect(id) }
    }
  }
)

onBeforeUnmount(closeSource)
onMounted(loadTranslateModels)
</script>

<template>
  <section class="asr-panel">
    <header class="asr-head">
      <div class="asr-title">
        <AppIcon name="sparkles" :size="17" />
        AI 音频转写
        <span class="badge badge-blue">{{ sourceLabel }}</span>
        <span class="badge badge-blue">{{ PROVIDER_LABELS[meta.provider] || '讯飞听写' }}</span>
      </div>
      <span v-if="meta.model" class="asr-model">转写模型：{{ meta.model }}</span>
    </header>

    <p v-if="!asrReady" class="asr-warn">
      ASR 引擎不可用：{{ asrReason }}。请在 .env 中配置 BILIDOCK_ASR_PROVIDER / OPENAI_API_KEY 后重启容器。
    </p>

    <div class="asr-form">
      <label class="field">
        <span class="field-label">语言</span>
        <select v-model="form.language" class="select" :disabled="running">
          <option v-for="item in languages" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </label>
      <label class="field">
        <span class="field-label">转写模型</span>
        <select v-model="form.model" class="select" :disabled="running">
          <option value="">默认（{{ meta.model || 'small' }}）</option>
          <option v-for="item in models" :key="item.id || item.value || item" :value="item.id || item.value || item">
            {{ item.label || item }}
          </option>
        </select>
      </label>
      <label class="field">
        <span class="field-label">翻译为</span>
        <select v-model="form.translateTo" class="select" :disabled="running">
          <option v-for="item in translateTargets" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </label>
      <label v-if="form.translateTo" class="field">
        <span class="field-label">翻译模型</span>
        <select v-model="form.translateModel" class="select" :disabled="running || !trModels.length">
          <option value="">自动（{{ trAuto || '引擎默认' }}）</option>
          <option v-for="item in trModels" :key="item.id" :value="item.id">{{ item.id }} · {{ item.note }}</option>
        </select>
      </label>
      <p v-if="form.translateTo" class="asr-hint" :class="{ muted: Boolean(trError) }">{{ trHint }}</p>
      <label class="checkbox asr-summary">
        <input v-model="form.summary" type="checkbox" :disabled="running" />
        生成摘要与章节
      </label>
      <p class="asr-hint">摘要与章节使用设置页的「对话模型（摘要 / 章节）」；转写模型和翻译模型不会代替它。</p>
      <div class="asr-rules">
        <label class="checkbox">
          <input v-model="form.skipSponsor" type="checkbox" :disabled="running" />
          转写时跳过标记片段
        </label>
        <label class="checkbox">
          <input v-model="form.skipSilence" type="checkbox" :disabled="running" />
          转写时跳过无声片段
        </label>
      </div>
      <button class="btn btn-primary" type="button" :disabled="starting || running || !asrReady" @click="start">
        <span v-if="starting || running" class="spinner" style="width: 14px; height: 14px" />
        <AppIcon v-else name="sparkles" :size="15" />
        {{ running ? '转写中…' : '开始转写' }}
      </button>
      <button v-if="running" class="btn btn-danger btn-sm" type="button" @click="cancel">取消</button>
    </div>

    <p v-if="error" class="asr-error">{{ error }}</p>

    <div v-if="running" class="asr-progress">
      <div class="progress-row">
        <span class="progress-stage">{{ stage || '排队中' }}</span>
        <span class="progress-pct">{{ Math.round(progress * 100) }}%</span>
      </div>
      <div class="progress-track"><span :style="{ width: Math.max(2, Math.round(progress * 100)) + '%' }" /></div>
      <p class="progress-msg">{{ message || '正在准备音频…' }}</p>
    </div>

    <template v-if="result">
      <div class="asr-meta">
        <span>语言：{{ result.language || '未知' }}</span>
        <span v-if="result.languageProbability">置信度：{{ Math.round(result.languageProbability * 100) }}%</span>
        <span>{{ segments.length }} 段</span>
        <span>时长：{{ formatDuration(result.duration || 0) }}</span>
        <span v-if="result.model">转写模型：{{ result.model }}</span>
        <span v-if="result.summaryModel">摘要 / 章节模型：{{ result.summaryModel }}</span>
        <span v-if="result.translationModel">翻译模型：{{ result.translationModel }}</span>
      </div>
      <p v-if="result.summaryError" class="asr-error">摘要生成失败：{{ result.summaryError }}</p>
      <p v-if="result.translationError" class="asr-error">翻译生成失败：{{ result.translationError }}</p>

      <div class="asr-actions">
        <input v-model="filter" class="input asr-search" type="search" placeholder="搜索转写内容…" />
        <button class="btn btn-sm btn-primary" type="button" @click="useSubtitle(0)">
          <AppIcon name="subtitle" :size="14" />载入播放器
        </button>
        <button
          v-if="translated.length"
          class="btn btn-sm"
          type="button"
          @click="useSubtitle(1)"
        >
          载入译文
        </button>
        <button class="btn btn-sm" type="button" @click="copyAll">复制全文</button>
        <div class="download-group">
          <select v-model="activeFormat" class="select select-sm">
            <option v-for="item in formats" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
          <button class="btn btn-sm" type="button" @click="download(activeFormat, 0)">下载</button>
          <button v-if="translated.length" class="btn btn-sm" type="button" @click="download(activeFormat, 1)">
            下载译文
          </button>
        </div>
      </div>

      <div v-if="summary && (summary.summary || (summary.key_points || []).length)" class="asr-summary-card">
        <h4><AppIcon name="sparkles" :size="14" /> AI 摘要</h4>
        <p v-if="result.summaryModel" class="asr-model-note">摘要 / 章节模型：{{ result.summaryModel }}</p>
        <p v-if="summary.summary">{{ summary.summary }}</p>
        <ul v-if="(summary.key_points || []).length">
          <li v-for="(point, index) in summary.key_points" :key="index">{{ point }}</li>
        </ul>
        <div v-if="(summary.chapters || []).length" class="chapters">
          <button
            v-for="(chapter, index) in summary.chapters"
            :key="index"
            class="chapter"
            type="button"
            @click="emit('seek', chapter.time)"
          >
            <span class="chapter-time">{{ formatDuration(chapter.time) }}</span>
            {{ chapter.title }}
          </button>
        </div>
      </div>

      <ul class="segments">
        <li v-for="row in rows" :key="row.index">
          <button class="segment" type="button" @click="seek(row)">
            <span class="segment-time">{{ formatDuration(row.start) }}</span>
            <span class="segment-text">
              {{ row.text }}
              <span v-if="row.translated" class="segment-translated">{{ row.translated }}</span>
            </span>
          </button>
        </li>
      </ul>
      <p v-if="!rows.length" class="muted small">没有匹配的片段。</p>
    </template>

    <p v-else-if="!running && !error" class="asr-hint">
      转写会从 B 站拉取最佳音轨，ffmpeg 提取 16kHz 单声道后在服务端识别；结果可导出 SRT/VTT/ASS，也可直接作为播放器字幕。
    </p>
  </section>
</template>

<style scoped>
.asr-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 18px;
  border-radius: var(--radius-lg);
  border: 1px solid var(--border);
  background: linear-gradient(180deg, rgba(251, 114, 153, 0.06), transparent 40%), var(--bg-elevated);
}
.asr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.asr-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 600;
}
.asr-model {
  font-size: 12px;
  color: var(--text-weak);
}
.asr-model-note {
  margin: -6px 0 8px;
  font-size: 11px;
  color: var(--text-weak);
}
.asr-form {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
}
.asr-form .field {
  min-width: 132px;
}
.asr-summary {
  font-size: 13px;
  white-space: nowrap;
}
.asr-warn,
.asr-error {
  margin: 0;
  font-size: 13px;
  color: #fca5a5;
}
.progress-row {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--text-weak);
  margin-bottom: 6px;
}
.progress-track {
  height: 6px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.1);
  overflow: hidden;
}
.progress-track span {
  display: block;
  height: 100%;
  background: linear-gradient(90deg, #fb7299, #00aeec);
  transition: width 0.4s ease;
}
.progress-msg {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--text-weak);
}
.asr-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12px;
  color: var(--text-weak);
}
.asr-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.asr-search {
  flex: 1;
  min-width: 180px;
  height: 34px;
}
.download-group {
  display: flex;
  align-items: center;
  gap: 6px;
}
.select-sm {
  height: 30px;
  padding: 0 8px;
  font-size: 12px;
}
.asr-summary-card {
  padding: 14px;
  border-radius: 12px;
  background: rgba(0, 174, 236, 0.07);
  border: 1px solid rgba(0, 174, 236, 0.2);
}
.asr-summary-card h4 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0 0 8px;
  font-size: 13px;
}
.asr-summary-card p {
  margin: 0 0 8px;
  font-size: 13px;
  line-height: 1.7;
}
.asr-summary-card ul {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.7;
}
.chapters {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}
.chapter {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg-soft);
  color: var(--text);
  font-size: 12px;
  cursor: pointer;
}
.chapter-time {
  color: var(--brand-pink);
  font-variant-numeric: tabular-nums;
}
.segments {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 420px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.segment {
  display: flex;
  gap: 12px;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  text-align: left;
  cursor: pointer;
  font-size: 13px;
  line-height: 1.6;
}
.segment:hover {
  background: var(--bg-soft);
}
.segment-time {
  flex: none;
  width: 52px;
  color: var(--brand-pink);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  padding-top: 2px;
}
.segment-text {
  flex: 1;
}
.segment-translated {
  display: block;
  color: var(--text-weak);
  font-size: 12px;
}
.asr-hint {
  margin: 0;
  font-size: 13px;
  color: var(--text-weak);
}
</style>
