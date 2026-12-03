<script setup>

import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
import { api } from '../api'
import { toast } from '../store'

const props = defineProps({
  playlist: { type: Object, required: true }
})
const emit = defineEmits(['close'])

const router = useRouter()
const state = reactive({
  type: 'merged',
  qn: 80,
  audioQn: 0,
  limit: 30,
  starting: false
})
const result = ref(null)

const totalCount = computed(() => Number(props.playlist.count) || 0)
const kindLabel = computed(() => ({ season: '合集', series: '系列', fav: '收藏夹' }[props.playlist.kind] || '列表'))

const TYPES = [
  { value: 'merged', label: '带声音的视频', hint: '服务端 ffmpeg 合并音视频' },
  { value: 'vonly', label: '纯视频（无音轨）', hint: '只要画面，免转码' },
  { value: 'audio', label: '纯音频 M4A', hint: '只要声音，免转码' },
  { value: 'mixed', label: '直链视频', hint: 'h5 直链 mp4，音画一体' },
  { value: 'hls', label: '投屏 HLS', hint: '音画一体 m3u8 转存，游客也能拿 1080P' },
  { value: 'subtitle', label: '字幕', hint: '取 B 站现成字幕' },
  { value: 'danmaku', label: '弹幕', hint: '导出 ASS/SRT/TXT' }
]
const QUALITIES = [
  { value: 120, label: '4K（需大会员）' },
  { value: 80, label: '1080P（需登录）' },
  { value: 64, label: '720P' },
  { value: 32, label: '480P' }
]
const CAST_QUALITIES = [
  { value: 80, label: '1080P（投屏通道，游客可用）' },
  { value: 64, label: '720P' },
  { value: 32, label: '480P' }
]
const qualityOptions = computed(() => (state.type === 'hls' ? CAST_QUALITIES : QUALITIES))
const LIMITS = [10, 20, 30, 50, 100, 200]

function pickType(value) {
  state.type = value
  if (value === 'hls' && !CAST_QUALITIES.some((item) => item.value === state.qn)) {
    state.qn = CAST_QUALITIES[0].value
  }
}

async function submit() {
  if (state.starting) return
  state.starting = true
  result.value = null
  try {
    const data = await api.createDownloadBatch({
      kind: props.playlist.kind,
      id: Number(props.playlist.id),
      mid: Number(props.playlist.mid) || 0,
      type: state.type,
      qn: state.qn,
      audioQn: state.type === 'merged' ? state.audioQn : 0,
      limit: state.limit
    })
    result.value = data
    toast(`已入队 ${data.count} 个任务`, 'success')
  } catch (err) {
    toast(err.message || '批量下载失败', 'error')
  } finally {
    state.starting = false
  }
}

function goDownloads() {
  emit('close')
  router.push({ name: 'downloads' })
}
</script>

<template>
  <Teleport to="body">
    <div class="bd-mask" @click.self="emit('close')">
      <div class="bd-panel card" role="dialog" aria-label="批量下载">
        <header class="bd-head">
          <div class="bd-title">
            <AppIcon name="download" :size="17" />
            批量下载{{ kindLabel }}
          </div>
          <button class="btn-icon" type="button" aria-label="关闭" @click="emit('close')">
            <AppIcon name="close" :size="16" />
          </button>
        </header>

        <div class="bd-body">
          <p class="bd-name">{{ playlist.title || '未命名列表' }}</p>
          <p class="bd-hint">
            共 {{ totalCount || '若干' }} 个视频；服务端会翻页取满所选数量，超出部分不会入队。
          </p>

          <label class="bd-field">
            <span class="bd-label">下载什么</span>
            <div class="bd-types">
              <button
                v-for="item in TYPES"
                :key="item.value"
                type="button"
                class="bd-type"
                :class="{ active: state.type === item.value }"
                @click="pickType(item.value)"
              >
                <strong>{{ item.label }}</strong>
                <span>{{ item.hint }}</span>
              </button>
            </div>
          </label>

          <p v-if="state.type === 'hls'" class="bd-hint">
            投屏 HLS 走投屏通道：服务端先把 DASH 音视频直封成音画一体 m3u8，再转存成 mp4；游客也能拿到 1080P，登录后上限更高。清晰度按投屏通道实际可用的档位选择，若某个视频不支持所选档位，服务端会自动降到可用的最高档。
          </p>

          <div class="bd-row">
            <label class="bd-field">
              <span class="bd-label">清晰度</span>
              <select v-model.number="state.qn" class="select">
                <option v-for="item in qualityOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </label>
            <label class="bd-field">
              <span class="bd-label">最多下载</span>
              <select v-model.number="state.limit" class="select">
                <option v-for="item in LIMITS" :key="item" :value="item">{{ item }} 个</option>
              </select>
            </label>
          </div>

          <p v-if="result" class="bd-result">
            已入队 {{ result.count }} 个（列表共 {{ result.total }} 个<template v-if="result.truncated">，其余未入队</template>）
            <button class="btn btn-sm btn-ghost" type="button" @click="goDownloads">去下载中心</button>
          </p>
        </div>

        <footer class="bd-actions">
          <button class="btn btn-ghost" type="button" @click="emit('close')">取消</button>
          <button class="btn btn-primary" type="button" :disabled="state.starting" @click="submit">
            {{ state.starting ? '提交中…' : '全部加入下载队列' }}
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
.bd-types {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}
.bd-type {
  display: flex;
  flex-direction: column;
  gap: 2px;
  text-align: left;
  padding: 9px 11px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: transparent;
  cursor: pointer;
  color: var(--text-2);
}
.bd-type strong {
  font-size: 12px;
  color: var(--text-1);
}
.bd-type span {
  font-size: 11px;
  color: var(--text-weak);
}
.bd-type.active {
  border-color: var(--blue);
  background: var(--blue-soft);
}
.bd-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.bd-result {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--green, #34d399);
}
.bd-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
