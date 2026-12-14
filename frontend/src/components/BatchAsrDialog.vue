<script setup>

import { computed, onBeforeUnmount, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
import { api, isAborted } from '../api'
import { PROVIDER_LABELS, store, toast } from '../store'

const props = defineProps({
  playlist: { type: Object, required: true }
})
const emit = defineEmits(['close'])

const router = useRouter()

const state = reactive({
  limit: 10,
  language: store.prefs.asrLanguage || 'auto',
  model: store.prefs.asrModel || '',
  translateTo: store.prefs.asrTranslateTo || '',
  translateModel: store.prefs.asrTranslateModel || '',
  summary: false,
  starting: false
})

const items = ref([])
const error = ref('')
let timer = null
let disposed = false

const POLL_INTERVAL = 2500
const PENDING_STATUS = ['queued', 'running']

const LIMITS = [1, 3, 5, 10, 20, 30, 50]
const STATUS_LABELS = {
  queued: '排队中',
  running: '转写中',
  done: '已完成',
  error: '失败',
  cancelled: '已取消'
}

const meta = computed(() => (store.settings && store.settings.asr) || {})
const providerLabel = computed(() => PROVIDER_LABELS[meta.value.provider] || meta.value.provider || '未启用')
const languages = computed(() => meta.value.languages || [
  { value: 'auto', label: '自动检测' },
  { value: 'zh', label: '中文' },
  { value: 'en', label: '英语' },
  { value: 'ja', label: '日语' }
])
const models = computed(() => (meta.value.models && meta.value.models[meta.value.provider]) || [])
const translateTargets = computed(() => meta.value.translateTargets || [
  { value: '', label: '不翻译' },
  { value: 'zh', label: '中文' },
  { value: 'en', label: '英语' }
])
const kindLabel = computed(() => ({ season: '合集', series: '系列', fav: '收藏夹' }[props.playlist.kind] || '列表'))
const totalCount = computed(() => Number(props.playlist.count) || 0)
const busy = computed(() => items.value.some((item) => PENDING_STATUS.includes(item.status)))
const doneCount = computed(() => items.value.filter((item) => item.status === 'done').length)
const failedCount = computed(() => items.value.filter((item) => item.status === 'error').length)

function statusLabel(status) {
  return STATUS_LABELS[status] || status || '排队中'
}

async function submit() {
  if (state.starting) return
  state.starting = true
  error.value = ''
  items.value = []
  try {
    const data = await api.asrBatch({
      kind: props.playlist.kind,
      id: Number(props.playlist.id),
      mid: Number(props.playlist.mid) || 0,
      limit: Number(state.limit),
      language: state.language,
      model: state.model,
      translateTo: state.translateTo,
      ...(state.translateTo ? { translateModel: state.translateModel } : {}),
      summary: state.summary,
      title: props.playlist.title || ''
    })
    items.value = (data.items || []).map((item) => ({ ...item, progress: 0, stage: '', message: '' }))
    toast(`已提交 ${data.count} 个转写任务`, 'success')
    startPolling()
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '批量转写失败'
  } finally {
    state.starting = false
  }
}

function isPending(item) {
  return PENDING_STATUS.includes(item.status)
}

async function refresh() {
  const pending = items.value.filter((item) => isPending(item))
  if (!pending.length) {
    stopPolling()
    return
  }
  for (const item of pending) {
    try {
      const job = await api.asrJob(item.jobId)
      const index = items.value.findIndex((row) => row.jobId === item.jobId)
      if (index < 0) continue
      items.value[index] = {
        ...items.value[index],
        status: job.status,
        progress: Number(job.progress || 0),
        stage: job.stage || '',
        message: job.message || ''
      }
    } catch (err) {
      if (!isAborted(err)) error.value = err.message || '查询任务状态失败'
    }
  }
}

async function runPoll() {
  timer = null
  try {
    await refresh()
  } finally {
    if (!disposed && items.value.some((item) => isPending(item))) schedulePoll()
  }
}

function schedulePoll() {
  stopPolling()
  if (disposed) return
  timer = setTimeout(runPoll, POLL_INTERVAL)
}

function startPolling() {
  schedulePoll()
}

function stopPolling() {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

function openSubtitle(item) {
  window.open(api.asrSubtitleUrl(item.jobId, 'srt'), '_blank', 'noopener')
}

function goAsrPage() {
  emit('close')
  router.push({ name: 'asr' })
}

onBeforeUnmount(() => {
  disposed = true
  stopPolling()
})
</script>

<template>
  <Teleport to="body">
    <div class="bd-mask" @click.self="emit('close')">
      <div class="bd-panel card" role="dialog" aria-label="批量转写">
        <header class="bd-head">
          <div class="bd-title">
            <AppIcon name="sparkles" :size="17" />
            批量转写{{ kindLabel }}
          </div>
          <button class="btn-icon" type="button" aria-label="关闭" @click="emit('close')">
            <AppIcon name="close" :size="16" />
          </button>
        </header>

        <div class="bd-body">
          <p class="bd-name">{{ playlist.title || '未命名列表' }}</p>
          <p class="bd-hint">
            共 {{ totalCount || '若干' }} 个视频；当前引擎 {{ providerLabel }}，服务端会按合集顺序逐集解析分P并建立转写任务，最多 {{ state.limit }} 个。
          </p>

          <div class="bd-row">
            <label class="bd-field">
              <span class="bd-label">语言</span>
              <select v-model="state.language" class="select">
                <option v-for="item in languages" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </label>
            <label class="bd-field">
              <span class="bd-label">转写数量</span>
              <select v-model.number="state.limit" class="select">
                <option v-for="item in LIMITS" :key="item" :value="item">{{ item }} 个</option>
              </select>
            </label>
          </div>

          <div class="bd-row">
            <label v-if="models.length" class="bd-field">
              <span class="bd-label">转写模型</span>
              <select v-model="state.model" class="select">
                <option value="">默认（{{ meta.model || '引擎默认' }}）</option>
                <option v-for="item in models" :key="item.id" :value="item.id">{{ item.label || item.id }}</option>
              </select>
            </label>
            <label class="bd-field">
              <span class="bd-label">翻译为</span>
              <select v-model="state.translateTo" class="select">
                <option v-for="item in translateTargets" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </label>
          </div>

          <label class="checkbox">
            <input v-model="state.summary" type="checkbox" />
            生成摘要与章节
          </label>
          <p class="bd-hint">摘要与章节使用设置页的「对话模型（摘要 / 章节）」；此处的转写模型和翻译模型分别独立生效。</p>

          <p v-if="error" class="bd-error">{{ error }}</p>

          <div v-if="items.length" class="bd-list">
            <p class="bd-hint">
              已提交 {{ items.length }} 个 · 完成 {{ doneCount }} · 失败 {{ failedCount }}
              <button class="btn btn-sm btn-ghost" type="button" @click="goAsrPage">去 AI 转写页</button>
            </p>
            <ul class="bd-items">
              <li v-for="item in items" :key="item.jobId" class="bd-item">
                <span class="bd-item-title">{{ item.title || item.bvid }}</span>
                <span class="bd-item-status" :class="'st-' + item.status">{{ statusLabel(item.status) }}</span>
                <span v-if="item.status === 'running'" class="bd-item-progress">{{ Math.round((item.progress || 0) * 100) }}%</span>
                <button v-if="item.status === 'done'" class="btn btn-sm btn-ghost" type="button" @click="openSubtitle(item)">
                  下载字幕
                </button>
              </li>
            </ul>
          </div>
        </div>

        <footer class="bd-actions">
          <button class="btn btn-ghost" type="button" @click="emit('close')">取消</button>
          <button class="btn btn-primary" type="button" :disabled="state.starting || busy" @click="submit">
            {{ state.starting ? '提交中…' : '开始批量转写' }}
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.bd-mask {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.62);
  backdrop-filter: blur(8px);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 420;
  padding: 20px;
}
.bd-panel {
  width: min(560px, 100%);
  max-height: min(86vh, 780px);
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px;
  border-radius: 20px;
  background: var(--bg-card-solid);
  border: 1px solid var(--border);
  box-shadow: 0 28px 70px rgba(0, 0, 0, 0.55);
}
.bd-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.bd-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 600;
  color: var(--text-1);
}
.bd-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.bd-name {
  margin: 0;
  font-size: 13px;
  color: var(--text-1);
}
.bd-hint {
  margin: 0;
  font-size: 12px;
  color: var(--text-weak);
  line-height: 1.55;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.bd-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.bd-label {
  font-size: 12px;
  color: var(--text-weak);
}
.bd-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.bd-error {
  margin: 0;
  font-size: 12px;
  color: #fca5a5;
}
.bd-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 4px;
  border-top: 1px solid var(--border);
}
.bd-items {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 260px;
  overflow: auto;
}
.bd-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 10px;
  background: var(--bg-soft);
  font-size: 12px;
}
.bd-item-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-1);
}
.bd-item-status {
  flex: none;
  font-size: 11.5px;
  color: var(--text-weak);
}
.bd-item-progress {
  flex: none;
  font-size: 11.5px;
  color: var(--brand-pink);
  font-variant-numeric: tabular-nums;
}
.st-done {
  color: var(--green, #34d399);
}
.st-error {
  color: #fca5a5;
}
.bd-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
