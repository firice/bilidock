<script setup>

import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import DanmakuSettings from './DanmakuSettings.vue'
import { formatBitrate } from '../utils/format'

const props = defineProps({
  qualities: { type: Array, default: () => [] },
  audios: { type: Array, default: () => [] },
  currentQuality: { type: Number, default: 0 },
  currentAudio: { type: Number, default: 0 },
  subtitles: { type: Array, default: () => [] },
  currentSubtitle: { type: String, default: '' },
  prefs: { type: Object, required: true },
  sourceMode: { type: String, default: 'dash' },
  audioOnly: { type: Boolean, default: false },
  loading: { type: Boolean, default: false },
  sleepMinutes: { type: Number, default: 0 }
})

const emit = defineEmits(['close', 'quality', 'audio', 'subtitle', 'danmaku', 'audio-only', 'pref', 'sleep'])
const tab = ref('quality')

const tabs = [
  { key: 'quality', label: '画质', icon: 'film' },
  { key: 'audio', label: '音轨', icon: 'volume' },
  { key: 'danmaku', label: '弹幕', icon: 'danmaku' },
  { key: 'subtitle', label: '字幕', icon: 'subtitle' },
  { key: 'play', label: '播放', icon: 'clock' }
]

const SLEEP_CHOICES = [
  { value: 0, label: '关闭', sub: '不自动停止' },
  { value: 15, label: '15 分钟', sub: '适合睡前听一会儿' },
  { value: 30, label: '30 分钟' },
  { value: 45, label: '45 分钟' },
  { value: 60, label: '1 小时' },
  { value: 90, label: '1.5 小时' },
  { value: -1, label: '播完这一集', sub: '当前视频结束后自动暂停' }
]

const qualityLabel = computed(() => {
  const item = props.qualities.find((q) => q.id === props.currentQuality)
  return item ? item.label : '自动'
})

const audioItems = computed(() =>
  props.audios.map((item) => {
    const label = item.label || (item.id ? String(item.id) : '音轨')
    return {
      ...item,
      label,
      tag: label.includes('杜比') ? '杜比' : label.includes('Hi-Res') ? 'Hi-Res' : ''
    }
  })
)

function onKeydown(event) {
  if (event.key === 'Escape') emit('close')
}

onMounted(() => document.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => document.removeEventListener('keydown', onKeydown))
</script>

<template>
  <Teleport to="body">
    <div class="settings-mask" @click.self="emit('close')">
      <div class="settings-panel" role="dialog" aria-modal="true" aria-label="播放设置">
        <header class="settings-head">
          <div class="settings-title">
            <AppIcon name="settings" :size="17" />
            播放设置
          </div>
          <div class="settings-head-meta">
            <span v-if="sourceMode === 'dash'" class="mode-tag blue">DASH</span>
            <span v-else-if="sourceMode === 'hls'" class="mode-tag blue">HLS</span>
            <span v-else-if="sourceMode === 'compat'" class="mode-tag pink">兼容模式</span>
            <span v-else-if="sourceMode === 'direct'" class="mode-tag pink">单流直连</span>
            <span v-else class="mode-tag">音频模式</span>
            <button class="btn-icon" type="button" aria-label="关闭设置" @click="emit('close')">
              <AppIcon name="close" :size="16" />
            </button>
          </div>
        </header>

        <nav class="settings-tabs" aria-label="设置分类">
          <button
            v-for="item in tabs"
            :key="item.key"
            class="settings-tab"
            :class="{ active: tab === item.key }"
            type="button"
            @click="tab = item.key"
          >
            <AppIcon :name="item.icon" :size="15" />
            {{ item.label }}
          </button>
        </nav>

        <div class="settings-body">

          <div v-if="tab === 'quality'">
            <div v-if="props.loading" class="settings-empty">
              <span class="spinner" /> 正在获取清晰度列表…
            </div>
            <ul v-else-if="qualities.length" class="option-list">
              <li v-for="item in qualities" :key="item.id">
                <button
                  class="option-item"
                  :class="{ active: item.id === currentQuality }"
                  type="button"
                  @click="emit('quality', item.id)"
                >
                  <span class="option-main">
                    <span class="option-label">{{ item.label }}</span>
                    <span class="option-sub">
                      <template v-if="item.width && item.height">{{ item.width }}×{{ item.height }}</template>
                      <template v-if="item.fps"> · {{ item.fps }}fps</template>
                      <template v-if="item.bandwidth"> · {{ formatBitrate(item.bandwidth) }}</template>
                    </span>
                  </span>
                  <span class="option-flag">{{ item.codecs ? item.codecs.split('.')[0].toUpperCase() : '' }}</span>
                  <AppIcon v-if="item.id === currentQuality" name="check" :size="17" class="option-check" />
                </button>
              </li>
            </ul>
            <p v-else class="settings-empty">当前视频没有可用的 DASH 清晰度，已回退兼容模式。</p>
            <p class="settings-note">当前：{{ qualityLabel }}。切换清晰度会保持播放进度。</p>
          </div>

          <div v-else-if="tab === 'audio'">
            <ul v-if="audioItems.length" class="option-list">
              <li v-for="item in audioItems" :key="item.id">
                <button
                  class="option-item"
                  :class="{ active: item.id === currentAudio }"
                  type="button"
                  :disabled="audioOnly"
                  @click="emit('audio', item.id)"
                >
                  <span class="option-main">
                    <span class="option-label">{{ item.label }}</span>
                    <span class="option-sub">{{ formatBitrate(item.bandwidth) || '音轨' }}</span>
                  </span>
                  <span v-if="item.tag" class="option-flag">{{ item.tag }}</span>
                  <AppIcon v-if="item.id === currentAudio" name="check" :size="17" class="option-check" />
                </button>
              </li>
            </ul>
            <p v-else class="settings-empty">该视频没有独立音轨（单流视频）。</p>

            <div class="audio-only-row">
              <div class="setting-label">
                <span>仅音频模式</span>
                <small>隐藏视频画面，使用音频元素播放，支持锁屏媒体控制</small>
              </div>
              <button
                class="switch"
                type="button"
                role="switch"
                :aria-checked="audioOnly ? 'true' : 'false'"
                aria-label="仅音频模式"
                :disabled="!audioItems.length"
                @click="emit('audio-only', !audioOnly)"
              />
            </div>
            <div class="audio-only-row">
              <div class="setting-label">
                <span>跳过标记片段</span>
                <small>标记服务（bsb.wuyuan.dev）规则，自动跳过已标记片段</small>
              </div>
              <button
                class="switch"
                type="button"
                role="switch"
                :aria-checked="prefs.skipSponsor !== false ? 'true' : 'false'"
                aria-label="跳过标记片段"
                @click="emit('pref', { key: 'skipSponsor', value: prefs.skipSponsor === false })"
              />
            </div>
            <div class="audio-only-row">
              <div class="setting-label">
                <span>跳过无声片段</span>
                <small>按 ffmpeg 静音检测规则跳过长时间没声音的段落</small>
              </div>
              <button
                class="switch"
                type="button"
                role="switch"
                :aria-checked="prefs.skipSilence === true ? 'true' : 'false'"
                aria-label="跳过无声片段"
                @click="emit('pref', { key: 'skipSilence', value: prefs.skipSilence !== true })"
              />
            </div>
            <p class="settings-note">切换音轨会重新获取 MPD 并恢复播放进度。</p>
          </div>

          <DanmakuSettings v-else-if="tab === 'danmaku'" :prefs="prefs" @change="emit('danmaku', $event)" />

          <div v-else-if="tab === 'play'">
            <p class="settings-note">睡眠定时到点会自动暂停；也可以在播完当前这一集后停止。</p>
            <ul class="option-list">
              <li v-for="item in SLEEP_CHOICES" :key="item.value">
                <button
                  class="option-item"
                  :class="{ active: sleepMinutes === item.value }"
                  type="button"
                  @click="emit('sleep', item.value)"
                >
                  <span class="option-main">
                    <span class="option-label">{{ item.label }}</span>
                    <span v-if="item.sub" class="option-sub">{{ item.sub }}</span>
                  </span>
                  <AppIcon v-if="sleepMinutes === item.value" name="check" :size="15" />
                </button>
              </li>
            </ul>
            <div class="audio-only-row">
              <div class="setting-label">
                <span>打开就自动播放</span>
                <small>进入视频页后自动开始播放</small>
              </div>
              <button
                class="switch"
                type="button"
                role="switch"
                :aria-checked="prefs.autoplay !== false ? 'true' : 'false'"
                aria-label="自动播放"
                @click="emit('pref', { key: 'autoplay', value: prefs.autoplay === false })"
              />
            </div>
            <div class="audio-only-row">
              <div class="setting-label">
                <span>长按倍速</span>
                <small>长按倍速按钮临时 3× 加速，松手还原（当前 {{ prefs.playbackSpeed || 1 }}×）</small>
              </div>
              <span class="mode-tag">已启用</span>
            </div>
          </div>

          <div v-else>
            <ul class="option-list">
              <li>
                <button
                  class="option-item"
                  :class="{ active: !currentSubtitle }"
                  type="button"
                  @click="emit('subtitle', '')"
                >
                  <span class="option-main">
                    <span class="option-label">关闭字幕</span>
                    <span class="option-sub">不显示任何字幕</span>
                  </span>
                  <AppIcon v-if="!currentSubtitle" name="check" :size="17" class="option-check" />
                </button>
              </li>
              <li v-for="item in subtitles" :key="item.key">
                <button
                  class="option-item"
                  :class="{ active: item.key === currentSubtitle }"
                  type="button"
                  @click="emit('subtitle', item.key)"
                >
                  <span class="option-main">
                    <span class="option-label">{{ item.label }}</span>
                    <span class="option-sub">{{ item.hint || 'SRT 字幕' }}</span>
                  </span>
                  <span class="option-flag">{{ item.source === 'asr' ? 'AI' : 'B站' }}</span>
                  <AppIcon v-if="item.key === currentSubtitle" name="check" :size="17" class="option-check" />
                </button>
              </li>
            </ul>
            <p v-if="!subtitles.length" class="settings-empty">
              暂无字幕。B 站字幕需要登录后才有；也可以在「AI 转写」里生成字幕并载入播放器。
            </p>
          </div>
        </div>

        <footer class="settings-foot">
          <span>快捷键：空格播放 / ←→ 5s / ↑↓ 音量 / F 全屏 / M 静音 / D 弹幕 / [ ] 倍速 / \ 复位</span>
          <button class="btn btn-sm" type="button" @click="emit('close')">完成</button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.settings-mask {
  position: fixed;
  inset: 0;
  z-index: 400;
  background: rgba(4, 6, 10, 0.62);
  backdrop-filter: blur(6px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}
.settings-panel {
  width: min(560px, 100%);
  max-height: min(82vh, 720px);
  display: flex;
  flex-direction: column;
  border-radius: var(--radius-lg);
  background: var(--bg-elevated);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow);
  overflow: hidden;
}
.settings-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 14px 16px 12px 18px;
  border-bottom: 1px solid var(--border);
}
.settings-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 600;
}
.settings-head-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}
.mode-tag {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 5px;
  background: var(--bg-hover);
  color: var(--text-2);
  border: 1px solid var(--border);
}
.mode-tag.blue {
  color: var(--blue);
  border-color: rgba(0, 174, 236, 0.3);
  background: var(--blue-soft);
}
.mode-tag.pink {
  color: var(--primary-strong);
  border-color: rgba(251, 114, 153, 0.3);
  background: var(--primary-soft);
}
.settings-tabs {
  display: flex;
  gap: 4px;
  padding: 8px 12px 0;
  border-bottom: 1px solid var(--border);
}
.settings-tab {
  position: relative;
  height: 38px;
  padding: 0 12px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--text-2);
  border-radius: 8px 8px 0 0;
}
.settings-tab:hover {
  color: var(--text);
  background: var(--bg-hover);
}
.settings-tab.active {
  color: var(--primary-strong);
  font-weight: 600;
}
.settings-tab.active::after {
  content: '';
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: -1px;
  height: 2px;
  border-radius: 2px;
  background: var(--primary);
}
.settings-body {
  flex: 1;
  overflow-y: auto;
  padding: 10px 14px 16px;
  min-height: 220px;
}
.option-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.option-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border-radius: 8px;
  text-align: left;
  color: var(--text-2);
  transition: background 0.16s var(--ease), color 0.16s var(--ease);
}
.option-item:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--text);
}
.option-item.active {
  background: var(--primary-soft);
  color: var(--text);
}
.option-item:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.option-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.option-label {
  font-size: 13px;
  font-weight: 500;
}
.option-sub {
  font-size: 11.5px;
  color: var(--text-3);
}
.option-flag {
  flex: none;
  font-size: 10.5px;
  color: var(--text-3);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 0 5px;
  line-height: 16px;
}
.option-check {
  color: var(--primary);
  flex: none;
}
.settings-empty {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 22px 10px;
  color: var(--text-3);
  font-size: 12.5px;
  line-height: 1.7;
}
.settings-note {
  padding: 10px 12px 0;
  color: var(--text-3);
  font-size: 11.5px;
  line-height: 1.7;
}
.audio-only-row {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-top: 10px;
  padding: 12px;
  border-radius: var(--radius);
  background: var(--bg-hover);
}
.setting-label {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
}
.setting-label small {
  font-size: 11.5px;
  color: var(--text-3);
}
.settings-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 18px;
  border-top: 1px solid var(--border);
  color: var(--text-3);
  font-size: 11px;
}
.settings-foot span {
  line-height: 1.5;
}
@media (max-width: 600px) {
  .settings-mask {
    padding: 12px;
    align-items: flex-end;
  }
  .settings-panel {
    max-height: 90vh;
  }
  .settings-foot span {
    display: none;
  }
  .settings-foot {
    justify-content: flex-end;
  }
}
</style>
