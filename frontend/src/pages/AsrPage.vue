<script setup>

import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import { api, isAborted } from '../api'
import { PROVIDER_LABELS, loadAsrJobs, removeAsrJob, store, toast, upsertAsrJob } from '../store'
import { formatDuration, relativeTime } from '../utils/format'

const router = useRouter()

const form = reactive({
  file: null,
  title: '',
  language: store.prefs.asrLanguage || 'auto',
  model: store.prefs.asrModel || '',
  translateTo: store.prefs.asrTranslateTo || '',
  summary: false,
  skipSilence: store.prefs.skipSilence === true
})
const uploading = ref(false)
const uploadError = ref('')
const activeJob = ref(null)
const detailLoading = ref(false)
const expanded = ref('')
const fileInput = ref(null)
let timer = null

const jobs = computed(() => store.asrJobs)
const health = computed(() => (store.health && store.health.asr) || {})
const meta = computed(() => (store.settings && store.settings.asr) || {})
const asrProviderLabel = (provider) => PROVIDER_LABELS[provider] || '讯飞听写'
const ready = computed(() => health.value.available !== false)
const languages = computed(() => meta.value.languages || [])
const models = computed(() => {
  const provider = meta.value.provider || health.value.provider || 'local'
  const source = (meta.value.models && meta.value.models[provider]) || meta.value.localModels || []
  const ids = source.map((item) => (typeof item === 'string' ? item : item && item.id)).filter(Boolean)
  const selected = provider === 'openai' && meta.value.openai && meta.value.openai.model
  if (selected && !ids.includes(selected)) ids.unshift(selected)
  return ids
})
const translateTargets = computed(() => meta.value.translateTargets || [])

function onFile(event) {
  const file = event.target.files && event.target.files[0]
  form.file = file || null
  if (file && !form.title) form.title = file.name.replace(/\.[^.]+$/, '')
}

async function upload() {
  if (!form.file) {
    uploadError.value = '请选择音频或视频文件'
    return
  }
  uploading.value = true
  uploadError.value = ''
  try {
    const data = new FormData()
    data.append('file', form.file)
    data.append('title', form.title || form.file.name)
    data.append('language', form.language)
    data.append('model', form.model)
    data.append('translateTo', form.translateTo)
    data.append('summary', form.summary ? '1' : '0')
    data.append('skipSilence', form.skipSilence ? '1' : '0')
    const job = await api.asrUpload(data)
    upsertAsrJob(job)
    toast('已提交转写任务', 'success')
    form.file = null
    if (fileInput.value) fileInput.value.value = ''
  } catch (err) {
    if (!isAborted(err)) uploadError.value = err.message || '上传失败'
  } finally {
    uploading.value = false
  }
}

function statusLabel(status) {
  return {
    queued: '排队中',
    running: '转写中',
    done: '已完成',
    error: '失败',
    cancelled: '已取消'
  }[status] || status
}

function statusClass(status) {
  return 'st-' + (status || 'queued')
}

function sourceLabel(job) {
  const payload = job && job.payload
  if (payload && payload.source === 'upload') return '本地上传'
  if (payload && payload.bvid) return 'B 站视频'
  return '音频地址'
}

function jobTitle(job) {
  return (job && job.payload && job.payload.title) || (job && job.result && job.result.title) || job.id
}

function backToVideo(job) {
  const payload = job && job.payload
  if (!payload || !payload.bvid) return
  const query = { tab: 'asr' }
  if (Number(payload.page) > 1) query.p = Number(payload.page)
  router.push({ name: 'video', params: { bvid: payload.bvid }, query })
}

async function view(job) {
  if (expanded.value === job.id) {
    expanded.value = ''
    activeJob.value = null
    return
  }
  expanded.value = job.id
  activeJob.value = job
  detailLoading.value = true
  try {
    const full = await api.asrJob(job.id)
    activeJob.value = full
    upsertAsrJob(full)
  } catch (err) {
    if (!isAborted(err)) toast(err.message, 'error')
  } finally {
    detailLoading.value = false
  }
}

function download(job, format, translated = 0) {
  window.open(api.asrSubtitleUrl(job.id, format, translated), '_blank', 'noopener')
}

async function cancel(job) {
  try {
    await api.asrCancel(job.id)
    toast('已请求取消', 'info')
    refreshOne(job.id)
  } catch (err) {
    if (!isAborted(err)) toast(err.message, 'error')
  }
}

async function remove(job) {
  if (!window.confirm('删除任务与已生成的字幕文件？')) return
  try {
    await api.asrDelete(job.id)
    removeAsrJob(job.id)
    if (expanded.value === job.id) expanded.value = ''
  } catch (err) {
    toast(err.message || '删除失败', 'error')
  }
}

async function refreshOne(id) {
  try {
    const data = await api.asrJob(id)
    upsertAsrJob(data)
    if (expanded.value === id) activeJob.value = data
  } catch {

  }
}

onMounted(async () => {
  await loadAsrJobs()
  timer = setInterval(async () => {
    const running = store.asrJobs.filter((job) => ['queued', 'running'].includes(job.status))
    for (const job of running) await refreshOne(job.id)
  }, 3000)
})

onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div class="asr-page page">
    <header class="page-head">
      <h1 class="page-title"><AppIcon name="sparkles" :size="20" />AI 转写</h1>
      <span class="muted small">
        {{ asrProviderLabel(meta.provider || health.provider) }} ·
        {{ meta.model || health.model || 'small' }}
      </span>
    </header>

    <p v-if="!ready" class="warn">
      ASR 引擎不可用：{{ health.reason }}。请配置 <code>BILIDOCK_ASR_PROVIDER</code> 或 <code>OPENAI_API_KEY</code> 后重启容器。
    </p>

    <section class="card card-pad upload-card">
      <div class="section-head">
        <h2><AppIcon name="upload" :size="16" />上传本地音视频</h2>
        <span class="muted small">支持 mp3 / m4a / wav / flac / mp4 / mkv，上限由服务端控制</span>
      </div>

      <div class="upload-row">
        <label class="file-picker">
          <input ref="fileInput" type="file" accept="audio/*,video/*" @change="onFile" />
          <AppIcon name="upload" :size="18" />
          <span>{{ form.file ? form.file.name : '选择文件' }}</span>
        </label>
        <input v-model="form.title" class="input" placeholder="标题（可选）" />
      </div>

      <div class="form-row">
        <label class="field">
          <span class="field-label">语言</span>
          <select v-model="form.language" class="select">
            <option v-for="item in languages" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">转写模型</span>
          <select v-model="form.model" class="select">
            <option value="">默认</option>
            <option v-for="item in models" :key="item" :value="item">{{ item }}</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">翻译为</span>
          <select v-model="form.translateTo" class="select">
            <option v-for="item in translateTargets" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="checkbox"><input v-model="form.summary" type="checkbox" />摘要/章节</label>
        <p class="hint form-hint">摘要与章节使用设置页的「对话模型（摘要 / 章节）」；转写模型和翻译模型分别独立生效。</p>
        <label class="checkbox"><input v-model="form.skipSilence" type="checkbox" />跳过无声</label>
        <button class="btn btn-primary" type="button" :disabled="uploading || !ready" @click="upload">
          <span v-if="uploading" class="spinner" style="width: 14px; height: 14px" />
          <AppIcon v-else name="sparkles" :size="15" />
          {{ uploading ? '上传中…' : '开始转写' }}
        </button>
      </div>
      <p v-if="uploadError" class="error-text">{{ uploadError }}</p>
      <p class="hint">也可以在播放页点击「AI 转写」，直接对 B 站视频的音轨转写。</p>
    </section>

    <section class="jobs">
      <div class="section-head">
        <h2><AppIcon name="list" :size="16" />转写任务（{{ jobs.length }}）</h2>
        <button class="btn btn-sm" type="button" @click="loadAsrJobs"><AppIcon name="refresh" :size="14" />刷新</button>
      </div>

      <ul v-if="jobs.length" class="job-list">
        <li v-for="job in jobs" :key="job.id" class="job card">
          <button class="job-main" type="button" @click="view(job)">
            <span class="job-status" :class="statusClass(job.status)">{{ statusLabel(job.status) }}</span>
            <span class="job-info">
              <span class="job-title">{{ jobTitle(job) }}</span>
              <span class="job-sub">
                {{ sourceLabel(job) }} · {{ relativeTime(job.updatedAt || job.createdAt) }}
                <template v-if="job.result && job.result.segmentCount"> · {{ job.result.segmentCount }} 段</template>
                <template v-if="job.result && job.result.language"> · {{ job.result.language }}</template>
                <template v-if="job.result && job.result.hasSummary"> · 有摘要</template>
              </span>
              <span v-if="job.status === 'running'" class="job-track">
                <span :style="{ width: Math.max(2, Math.round((job.progress || 0) * 100)) + '%' }" />
              </span>
              <span v-else-if="job.status === 'error'" class="job-error">{{ job.message }}</span>
            </span>
            <AppIcon :name="expanded === job.id ? 'chevron-up' : 'chevron-down'" :size="16" />
          </button>

          <div class="job-actions">
            <button v-if="job.payload && job.payload.bvid" class="btn btn-sm btn-primary" type="button" @click="backToVideo(job)">回到视频</button>
            <button v-if="['queued', 'running'].includes(job.status)" class="btn btn-sm btn-danger" type="button" @click="cancel(job)">
              取消
            </button>
            <template v-if="job.status === 'done'">
              <button class="btn btn-sm" type="button" @click="download(job, 'srt')">SRT</button>
              <button class="btn btn-sm" type="button" @click="download(job, 'vtt')">VTT</button>
              <button class="btn btn-sm" type="button" @click="download(job, 'ass')">ASS</button>
              <button class="btn btn-sm" type="button" @click="download(job, 'txt')">TXT</button>
              <button class="btn btn-sm" type="button" @click="download(job, 'json')">JSON</button>
              <button
                v-if="job.result && job.result.translatedSegments && job.result.translatedSegments.length"
                class="btn btn-sm"
                type="button"
                @click="download(job, 'srt', 1)"
              >
                译文 SRT
              </button>
            </template>
            <button class="btn btn-sm btn-ghost" type="button" @click="remove(job)">删除</button>
          </div>

          <div v-if="expanded === job.id && activeJob" class="job-detail">
            <p v-if="detailLoading" class="muted small">正在加载完整转写结果…</p>
            <p v-else-if="activeJob.status === 'error'" class="job-error">{{ activeJob.message || activeJob.error || '转写失败' }}</p>
            <div v-if="activeJob.result" class="job-models">
              <span v-if="activeJob.result.model">转写模型：{{ activeJob.result.provider || 'ASR' }} / {{ activeJob.result.model }}</span>
              <span v-if="activeJob.result.summaryModel">摘要 / 章节模型：{{ activeJob.result.summaryModel }}</span>
              <span v-if="activeJob.result.translationModel">翻译模型：{{ activeJob.result.translationModel }}</span>
            </div>
            <div v-if="activeJob.result && activeJob.result.summary" class="job-ai-result">
              <p v-if="activeJob.result.summary.summary" class="job-summary">{{ activeJob.result.summary.summary }}</p>
              <div v-if="activeJob.result.summary.key_points && activeJob.result.summary.key_points.length" class="job-points">
                <strong>内容要点</strong>
                <ul><li v-for="(point, index) in activeJob.result.summary.key_points" :key="`point-${index}`">{{ point }}</li></ul>
              </div>
              <div v-if="activeJob.result.summary.chapters && activeJob.result.summary.chapters.length" class="job-chapters">
                <strong>章节</strong>
                <ul><li v-for="(chapter, index) in activeJob.result.summary.chapters" :key="`chapter-${index}`"><span>{{ formatDuration(chapter.time) }}</span>{{ chapter.title }}</li></ul>
              </div>
            </div>
            <p v-if="activeJob.result && activeJob.result.summaryError" class="job-error">摘要生成失败：{{ activeJob.result.summaryError }}</p>
            <p v-if="activeJob.result && activeJob.result.translationError" class="job-error">翻译生成失败：{{ activeJob.result.translationError }}</p>
            <ul v-if="activeJob.result && activeJob.result.segments" class="job-segments">
              <li v-for="(seg, index) in activeJob.result.segments.slice(0, 200)" :key="index">
                <span class="seg-time">{{ formatDuration(seg.start) }}</span>
                <span class="seg-text">{{ seg.text }}</span>
              </li>
            </ul>
            <p v-if="activeJob.result && activeJob.result.segments && activeJob.result.segments.length > 200" class="muted small">
              仅显示前 200 段，完整内容请下载字幕文件。
            </p>
          </div>
        </li>
      </ul>

      <EmptyState v-else icon="sparkles" title="还没有转写任务" description="上传一个音频文件，或在播放页点击「AI 转写」。" />
    </section>
  </div>
</template>

<style scoped>
.asr-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.page-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  font-size: 20px;
}
.warn {
  margin: 0;
  padding: 10px 14px;
  border-radius: 10px;
  background: rgba(251, 191, 36, 0.1);
  border: 1px solid rgba(251, 191, 36, 0.28);
  color: #fbbf24;
  font-size: 13px;
}
.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
}
.section-head h2 {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: 15px;
}
.upload-row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}
.file-picker {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 0 14px;
  height: 38px;
  border-radius: 10px;
  border: 1px dashed var(--border-strong);
  background: var(--bg-soft);
  cursor: pointer;
  font-size: 13px;
  max-width: 320px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.file-picker input {
  display: none;
}
.upload-row .input {
  flex: 1;
  min-width: 200px;
}
.form-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
  margin-top: 12px;
}
.form-row .field {
  min-width: 130px;
}
.checkbox {
  font-size: 13px;
  white-space: nowrap;
}
.hint {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--text-weak);
}
.error-text {
  color: #fca5a5;
  font-size: 13px;
}
.job-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.job {
  padding: 10px 14px;
}
.job-main {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  border: 0;
  background: transparent;
  color: var(--text);
  cursor: pointer;
  text-align: left;
  padding: 4px 0;
}
.job-status {
  flex: none;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11px;
  background: var(--bg-soft);
  color: var(--text-weak);
  border: 1px solid var(--border);
}
.job-status.st-running {
  color: #7dd3fc;
  border-color: rgba(0, 174, 236, 0.3);
  background: rgba(0, 174, 236, 0.12);
}
.job-status.st-done {
  color: #4ade80;
  border-color: rgba(74, 222, 128, 0.3);
  background: rgba(74, 222, 128, 0.1);
}
.job-status.st-error {
  color: #fca5a5;
  border-color: rgba(248, 113, 113, 0.3);
  background: rgba(248, 113, 113, 0.1);
}
.job-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.job-title {
  font-size: 13.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.job-sub {
  font-size: 11.5px;
  color: var(--text-weak);
}
.job-track {
  display: block;
  height: 4px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.1);
  overflow: hidden;
  max-width: 320px;
  margin-top: 2px;
}
.job-track span {
  display: block;
  height: 100%;
  background: linear-gradient(90deg, #fb7299, #00aeec);
}
.job-error {
  font-size: 11.5px;
  color: #fca5a5;
}
.job-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}
.job-detail {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
}
.job-models {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin-bottom: 10px;
  color: var(--text-weak);
  font-size: 11px;
  overflow-wrap: anywhere;
}
.job-summary {
  margin: 0 0 8px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--text);
}
.job-ai-result {
  margin-bottom: 12px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-soft);
}
.job-points strong,
.job-chapters strong {
  display: block;
  margin-bottom: 5px;
  font-size: 12px;
  color: var(--text-2);
}
.job-points ul,
.job-chapters ul {
  margin: 0 0 8px;
  padding-left: 18px;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.65;
}
.job-chapters li {
  display: flex;
  gap: 8px;
}
.job-chapters li span {
  min-width: 42px;
  color: var(--brand-pink);
  font-variant-numeric: tabular-nums;
}
.job-segments {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 320px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
}
.job-segments li {
  display: flex;
  gap: 10px;
}
.seg-time {
  color: var(--brand-pink);
  font-size: 12px;
  width: 52px;
  flex: none;
  font-variant-numeric: tabular-nums;
}
</style>
