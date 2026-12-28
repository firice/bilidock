<script setup>

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import ErrorCard from '../components/ErrorCard.vue'
import LiveChat from '../components/LiveChat.vue'
import UserAvatar from '../components/UserAvatar.vue'
import { useArtplayer } from '../composables/useArtplayer'
import { api, isAborted } from '../api'
import { store, toast } from '../store'
import { formatCount } from '../utils/format'

const route = useRoute()
const player = useArtplayer()
const stage = ref(null)
const data = ref(null)
const loading = ref(true)
const error = ref('')
const engineError = ref('')
const useFlv = ref(false)
const qn = ref(0)
const switching = ref(false)
const engineLabel = ref('')

const roomId = computed(() => Number(route.params.roomId) || 0)
const play = computed(() => (data.value && data.value.play) || null)
const online = computed(() => (data.value && (data.value.online || (data.value.stat && data.value.stat.online))) || 0)
const qualities = computed(() => ((play.value && play.value.qualities) || []).slice())
const currentQuality = computed(() => qualities.value.find((item) => item.current) || null)
const currentLabel = computed(() => (currentQuality.value && currentQuality.value.label) || '自动')

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.live(roomId.value, { qn: qn.value || undefined })
    mountPlayer()
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '直播间加载失败'
  } finally {
    loading.value = false
    switching.value = false
  }
}

async function changeQuality(value) {
  if (value === qn.value || switching.value) return
  qn.value = value
  switching.value = true
  try {
    data.value = await api.live(roomId.value, { qn: value || undefined })
    mountPlayer()
    toast('已切换画质：' + currentLabel.value, 'success')
  } catch (err) {
    if (!isAborted(err)) toast(err.message || '切换画质失败', 'error')
  } finally {
    switching.value = false
  }
}

function mountPlayer() {
  const info = play.value
  if (!info || !stage.value) return
  const hls = info.hlsUrl
  const flv = info.flvUrl
  const url = useFlv.value || !hls ? flv : hls
  if (!url) {
    engineError.value = '该直播间没有可用的播放地址'
    return
  }
  const type = useFlv.value || !hls ? 'flv' : 'm3u8'
  engineLabel.value = type === 'm3u8' ? 'HLS 低延迟' : 'FLV'
  engineError.value = ''
  player.destroy()
  try {
    const art = player.mount(stage.value, {
      url,
      type,
      poster: (data.value && data.value.cover) || '',
      autoplay: store.prefs.autoplay !== false,
      isLive: true,
      danmaku: false
    })
    art.on('hls-ready', () => {
      engineError.value = ''
      engineLabel.value = 'HLS 低延迟'
    })
    startStallWatch(art, type)
    art.on('hls-error', (data) => {
      const detail = (data && (data.details || data.type)) || '未知原因'
      engineError.value = 'HLS 播放失败（' + detail + '），正在回退 FLV'
      if (!useFlv.value && play.value && play.value.flvUrl) {
        useFlv.value = true
        mountPlayer()
      }
    })
    art.on('flv-error', (data) => {
      const detail = (data && (data.detail || data.type)) || '未知原因'
      engineError.value = 'FLV 播放失败（' + detail + '），可尝试切换 HLS 或刷新'
    })
    art.on('video:loadedmetadata', () => {
      engineError.value = ''
    })
  } catch (err) {
    engineError.value = String(err)
  }
}

function toggleProtocol() {
  useFlv.value = !useFlv.value
  mountPlayer()
}

let stallTimer = null
let stallLast = -1
function clearStall() {
  if (stallTimer) {
    clearInterval(stallTimer)
    stallTimer = null
  }
}
function startStallWatch(art, type) {
  clearStall()
  if (type !== 'm3u8') return
  stallLast = -1
  let ticks = 0
  stallTimer = setInterval(() => {
    const video = art && art.video
    if (!video) return
    if (video.error) {
      clearStall()
      return
    }
    const t = Number(video.currentTime) || 0
    if (t > 0.5 && t !== stallLast) {
      stallLast = t
      ticks = 0
      return
    }
    ticks += 1
    if (ticks < 8) return
    clearStall()
    if (useFlv.value) return
    engineError.value = 'HLS 8 秒没有画面，已自动切到 FLV'
    toast('HLS 无响应，已自动切到 FLV', 'info', 2600)
    useFlv.value = true
    mountPlayer()
  }, 1000)
}

onMounted(load)
watch(roomId, () => {
  data.value = null
  qn.value = 0
  load()
})
onBeforeUnmount(() => {
  clearStall()
  player.destroy()
})
</script>

<template>
  <div class="live-room page">
    <ErrorCard v-if="error" title="直播间加载失败" :message="error" @retry="load" />

    <template v-else>
      <div class="room-layout">
        <div class="room-main">
          <div class="room-player-wrap">
            <div ref="stage" class="room-player" />
            <div v-if="loading" class="room-mask"><span class="spinner-lg" /><p>正在进入直播间…</p></div>
            <div v-else-if="engineError" class="room-mask error">
              <AppIcon name="alert" :size="28" />
              <p>{{ engineError }}</p>
              <button class="btn btn-sm" type="button" @click="mountPlayer">重试</button>
            </div>
          </div>

          <div v-if="play && play.note" class="quality-note">
            <AppIcon name="alert" :size="15" />
            <span>{{ play.note }}</span>
            <RouterLink class="btn btn-sm btn-tinted" :to="{ name: 'settings' }">去登录</RouterLink>
          </div>

          <div v-if="data" class="room-head card card-pad">
            <div class="room-title-row">
              <h1 class="room-title">
                <span v-if="data.liveStatus" class="live-dot" />
                {{ data.title }}
              </h1>
              <div class="room-actions">
                <label class="quality-picker" :class="{ busy: switching }">
                  <AppIcon name="settings" :size="13" />
                  <select :value="qn" :disabled="switching" @change="changeQuality(Number($event.target.value))">
                    <option :value="0">自动 · {{ currentLabel }}</option>
                    <option v-for="item in qualities" :key="item.qn" :value="item.qn" :disabled="!item.available">
                      {{ item.label }}{{ item.available ? '' : '（需登录）' }}
                    </option>
                  </select>
                </label>
                <button class="btn btn-sm" type="button" @click="toggleProtocol">
                  {{ useFlv ? '切换 HLS' : '切换 FLV' }}
                </button>
              </div>
            </div>
            <div class="room-meta">
              <span><AppIcon name="live" :size="13" />{{ formatCount(online) }} 人气</span>
              <span v-if="data.area">{{ data.parentArea ? data.parentArea + ' · ' : '' }}{{ data.area }}</span>
              <span v-if="play && play.currentQn" class="quality-tag">{{ currentLabel }}</span>
              <span v-if="engineLabel && !engineError" class="quality-tag engine">{{ engineLabel }}</span>
              <span v-if="!data.liveStatus" class="offline">未开播</span>
            </div>
            <p v-if="data.description" class="room-desc">{{ data.description }}</p>
          </div>

          <div v-if="data && data.owner" class="card card-pad owner-row">
            <RouterLink class="owner-link" :to="{ name: 'user', params: { mid: data.owner.mid } }">
              <UserAvatar :src="data.owner.avatar" :name="data.owner.name" :size="42" />
              <span class="owner-info">
                <strong>{{ data.owner.name }}</strong>
                <span class="muted small">主播主页</span>
              </span>
            </RouterLink>
            <span v-if="data.attention" class="muted small">{{ formatCount(data.attention) }} 关注</span>
          </div>
        </div>

        <aside class="room-aside">
          <LiveChat :room-id="roomId" />
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.live-room {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.room-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 20px;
  align-items: start;
}
.room-main {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}
.room-player-wrap {
  position: relative;
  border-radius: var(--radius-lg);
  overflow: hidden;
  background: #000;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3), 0 26px 60px -30px rgba(0, 0, 0, 0.9);
}
.room-player {
  --player-h: min(68vh, calc(100vh - 190px));
  width: min(100%, calc(var(--player-h) * 16 / 9));
  margin-inline: auto;
  aspect-ratio: 16 / 9;
}
.room-player :deep(.art-video-player) {
  width: 100%;
  height: 100%;
}
.room-mask {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  background: rgba(8, 8, 10, 0.82);
  backdrop-filter: blur(10px);
  color: var(--text-2);
  font-size: var(--fs-footnote);
}
.room-mask.error {
  color: var(--red);
}

.quality-note {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: var(--radius);
  background: rgba(255, 159, 10, 0.12);
  border: 1px solid rgba(255, 159, 10, 0.22);
  color: #ffc46b;
  font-size: var(--fs-footnote);
  line-height: 1.5;
}
.quality-note span {
  flex: 1;
}

.room-title-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}
.room-title {
  display: flex;
  align-items: center;
  gap: 9px;
  margin: 0;
  font-size: var(--fs-title);
  font-weight: 650;
  letter-spacing: -0.024em;
  line-height: 1.32;
}
.live-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--primary);
  box-shadow: 0 0 0 4px var(--primary-soft);
  flex: none;
}
.room-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: none;
}
.quality-picker {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 8px 0 10px;
  border-radius: var(--radius-pill);
  background: rgba(120, 120, 128, 0.18);
  color: var(--text-2);
  transition: background var(--dur) var(--ease);
}
.quality-picker:hover {
  background: rgba(120, 120, 128, 0.28);
}
.quality-picker.busy {
  opacity: 0.6;
  pointer-events: none;
}
.quality-picker select {
  appearance: none;
  border: none;
  outline: none;
  background: transparent;
  color: var(--text);
  font-size: var(--fs-caption);
  font-weight: 560;
  padding-right: 2px;
  cursor: pointer;
}
.quality-picker select option {
  background: var(--bg-elevated);
  color: var(--text);
}

.room-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  margin-top: 10px;
  font-size: var(--fs-caption);
  color: var(--text-3);
}
.room-meta span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.offline {
  color: var(--orange);
}
.quality-tag {
  padding: 1px 8px;
  border-radius: 6px;
  background: var(--bg-hover);
  color: var(--text-2);
  font-weight: 550;
}
.room-desc {
  margin: 12px 0 0;
  font-size: var(--fs-footnote);
  color: var(--text-2);
  line-height: 1.65;
}
.owner-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.owner-link {
  display: flex;
  align-items: center;
  gap: 11px;
  text-decoration: none;
  color: var(--text);
}
.owner-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.owner-info strong {
  font-size: var(--fs-callout);
  font-weight: 600;
}
.room-aside {
  position: sticky;
  top: 76px;
}
@media (max-width: 1100px) {
  .room-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .room-aside {
    position: static;
  }
}
@media (max-width: 767px) {
  .room-title-row {
    flex-direction: column;
  }
}
</style>
