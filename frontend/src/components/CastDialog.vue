<script setup>

import { computed, onMounted, reactive, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { api, isAborted } from '../api'
import { formatBytes } from '../utils/format'
import { toast } from '../store'

const props = defineProps({
  bvid: { type: String, required: true },
  cid: { type: Number, required: true },
  epId: { type: Number, default: 0 },
  bangumi: { type: Boolean, default: false },
  title: { type: String, default: '' }
})
const emit = defineEmits(['close', 'play'])

const state = reactive({ loading: true, error: '', options: null, qn: 0, mode: 'hls', mp4Loading: false, mp4: null })
const castVideo = ref(null)

const qualities = computed(() => (state.options && state.options.qualities) || [])
const selected = computed(() => qualities.value.find((item) => item.qn === state.qn) || qualities.value[0] || null)
const note = computed(() => (state.options && state.options.note) || '')
const selectedMode = computed(() => (selected.value && selected.value.mode) || 'remux')

const mp4Fallback = computed(() => {
  const data = state.mp4
  if (!data || !data.quality || data.quality === state.qn) return ''
  return 'B 站 h5 只给到 ' + (data.desc || data.quality + 'P') + '，要更高清晰度请用「直封 HLS」'
})

const url = computed(() => {
  const raw = state.mode === 'hls' ? (selected.value && selected.value.url) || '' : (state.mp4 && state.mp4.url) || ''
  if (!raw) return ''
  return new URL(raw, window.location.origin).toString()
})

const infoText = computed(() => {
  if (state.mode === 'hls') {
    const item = selected.value
    if (!item) return ''
    const size = item.size ? ' · ' + formatBytes(item.size) : ''
    if (item.mode === 'direct' || item.preview) return item.label + ' · 当前账号可用预览片段 · 直链投屏'
    return item.label + ' · ' + item.width + '×' + item.height + size + ' · 服务端直封，不转码'
  }
  const data = state.mp4
  if (!data) return ''
  const size = data.size ? (data.sizeExact ? formatBytes(data.size) : '约 ' + formatBytes(data.size)) : '体积未知'
  return (data.desc || data.quality + 'P') + ' · ' + (data.format || 'mp4') + ' · ' + size + ' · 单文件免转码'
})

async function loadOptions() {
  state.loading = true
  state.error = ''
  try {
    const data = await api.castOptions(props.bvid, { cid: props.cid, epId: props.epId, bangumi: props.bangumi })
    state.options = data
    const list = data.qualities || []
    state.qn = list.length ? list[0].qn : 0
  } catch (err) {
    if (!isAborted(err)) {
      state.options = null
      state.error = err.message || '这个视频没有可投屏的清晰度'
    }
  } finally {
    state.loading = false
  }
  if (!state.options) await loadMp4()
}

async function loadMp4() {
  if (state.mp4Loading) return
  state.mp4Loading = true
  try {
    state.mp4 = await api.progressive(props.bvid, { cid: props.cid, qn: 64 })
  } catch {
    state.mp4 = null
  } finally {
    state.mp4Loading = false
  }
}

async function setMode(mode) {
  state.mode = mode
  if (mode === 'mp4' && !state.mp4) await loadMp4()
}

async function copy() {
  if (!url.value) return
  try {
    await navigator.clipboard.writeText(url.value)
    toast('链接已复制', 'success')
  } catch {
    toast('复制失败，请手动选择文本复制', 'error')
  }
}

function cast() {
  const el = castVideo.value
  if (!url.value || !el) return
  if (typeof el.webkitShowPlaybackTargetPicker !== 'function') {
    copy()
    toast('当前浏览器不支持 AirPlay，链接已复制，可粘贴到电视/盒子播放器', 'info', 3200)
    return
  }
  el.src = url.value
  try {
    el.webkitShowPlaybackTargetPicker()
    toast('选择 AirPlay 设备即可投屏', 'info', 2600)
  } catch {
    copy()
  }
}

function playDirect() {
  if (!url.value) return
  emit('play', url.value)
  emit('close')
}

watch(() => state.qn, () => {
  if (state.mode === 'mp4') loadMp4()
})
onMounted(async () => {
  await Promise.all([loadOptions(), loadMp4()])
})
</script>

<template>
  <Teleport to="body">
    <div class="cast-mask" @click.self="emit('close')">
      <div class="cast-panel card" role="dialog" aria-label="直链与投屏">
        <header class="cast-head">
          <span class="cast-title"><AppIcon name="tv" :size="16" />直链 / 投屏</span>
          <button class="btn-icon" type="button" aria-label="关闭" @click="emit('close')">
            <AppIcon name="close" :size="16" />
          </button>
        </header>
        <div class="cast-body">
          <p class="cast-video">{{ title }}</p>

          <div class="cast-modes">
            <button
              class="cast-mode"
              :class="{ active: state.mode === 'hls' }"
              type="button"
              @click="setMode('hls')"
            >
              {{ selectedMode === 'direct' ? '会员预览直链' : '直封 HLS' }}
            </button>
            <button
              class="cast-mode"
              :class="{ active: state.mode === 'mp4' }"
              type="button"
              @click="setMode('mp4')"
            >
              MP4 直链 · 秒开
            </button>
          </div>

          <div v-if="state.mode === 'hls'" class="cast-quality">
            <button
              v-for="item in qualities"
              :key="item.qn"
              class="cast-q"
              :class="{ active: state.qn === item.qn }"
              type="button"
              @click="state.qn = item.qn"
            >
              {{ item.label }}
            </button>
          </div>

          <p v-if="state.loading || (state.mode === 'mp4' && state.mp4Loading)" class="cast-hint">
            <span class="spinner" /> 正在获取清晰度…
          </p>
          <p v-else-if="state.error" class="cast-error">{{ state.error }}</p>
          <template v-else-if="url">
            <p class="cast-hint">{{ infoText }}</p>
            <input class="cast-url" :value="url" readonly spellcheck="false" @focus="$event.target.select()" />
            <p v-if="state.mode === 'mp4' && mp4Fallback" class="cast-note">{{ mp4Fallback }}</p>
            <p v-else-if="state.mode === 'hls' && note" class="cast-note">{{ note }}</p>
          </template>
          <video ref="castVideo" class="cast-video-el" playsinline muted />
        </div>
        <footer class="cast-foot">
          <button class="btn btn-sm btn-ghost" type="button" :disabled="!url" @click="copy">
            <AppIcon name="copy" :size="14" />复制链接
          </button>
          <button class="btn btn-sm btn-ghost" type="button" :disabled="!url" @click="cast">
            <AppIcon name="tv" :size="14" />投屏
          </button>
          <button class="btn btn-sm btn-primary" type="button" :disabled="!url" @click="playDirect">
            <AppIcon name="play" :size="14" />用直链播放
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.cast-mask {
  position: fixed;
  inset: 0;
  z-index: 430;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(4, 6, 10, 0.66);
  backdrop-filter: blur(6px);
}
.cast-panel {
  width: min(460px, 100%);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg-elevated);
  backdrop-filter: none;
}
.cast-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-bottom: 1px solid var(--border);
}
.cast-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}
.cast-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 16px;
}
.cast-video {
  margin: 0;
  font-size: 13px;
  color: var(--text-weak);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.cast-quality {
  display: flex;
  gap: 8px;
}
.cast-q {
  flex: 1;
  padding: 7px 0;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: transparent;
  color: var(--text-2);
  font-size: 12px;
  cursor: pointer;
}
.cast-q.active {
  border-color: var(--blue);
  background: var(--blue-soft);
  color: var(--blue);
  font-weight: 600;
}
.cast-hint {
  margin: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-weak);
}
.cast-error {
  margin: 0;
  font-size: 12px;
  color: #fca5a5;
}
.cast-url {
  width: 100%;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-soft);
  color: var(--text-2);
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, monospace;
}
.cast-note {
  margin: 0;
  font-size: 11px;
  color: #fbbf24;
  line-height: 1.5;
}
.cast-video-el {
  display: none;
}
.cast-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid var(--border);
}

.cast-modes {
  display: flex;
  gap: 6px;
  padding: 4px;
  border-radius: 12px;
  background: var(--bg-soft);
}
.cast-mode {
  flex: 1;
  padding: 7px 0;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--text-weak);
  font-size: 12px;
  cursor: pointer;
}
.cast-mode.active {
  background: var(--bg-elevated);
  color: var(--text-1);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.18);
}
</style>
