<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import { clearQueue, findNext, moveDown, moveUp, removeAt, setAutoplay, setCurrent, setRepeatMode, upNext } from '../composables/useUpNext'
import { toast } from '../store'
import { api } from '../api'
import { formatDuration } from '../utils/format'

const router = useRouter()
const playlists = ref([])
const selectedPlaylist = ref(null)
const playlistItems = ref([])
const loadingPlaylists = ref(false)

async function loadPlaylists() {
  loadingPlaylists.value = true
  try {
    const data = await api.playlists()
    playlists.value = data.items || []
    const target = playlists.value.find((item) => item.is_default) || playlists.value[0]
    if (target) await selectPlaylist(target.id)
  } catch (err) {
    toast(err.message || '读取歌单失败', 'error')
  } finally {
    loadingPlaylists.value = false
  }
}

async function selectPlaylist(id) {
  const data = await api.playlistDetail(id)
  selectedPlaylist.value = data
  playlistItems.value = data.items || []
}

async function createPlaylist() {
  const name = window.prompt('歌单名称')
  if (!name || !name.trim()) return
  try {
    const created = await api.createPlaylist({ name: name.trim(), is_default: playlists.value.length === 0 })
    playlists.value = [...playlists.value, created]
    await selectPlaylist(created.id)
    toast('歌单已创建', 'success', 1400)
  } catch (err) {
    toast(err.message || '创建歌单失败', 'error')
  }
}

async function saveQueueToPlaylist() {
  if (!selectedPlaylist.value || !upNext.queue.length) return
  try {
    for (const item of upNext.queue) await api.addPlaylistItem(selectedPlaylist.value.id, item)
    await selectPlaylist(selectedPlaylist.value.id)
    toast('播放队列已保存到歌单', 'success', 1600)
  } catch (err) {
    toast(err.message || '保存歌单失败', 'error')
  }
}

onMounted(loadPlaylists)
const repeatMode = computed(() => upNext.repeatMode)
const playbackMode = ref(localStorage.getItem('bilidock.playback-mode') || 'video')
const currentItem = computed(() => upNext.queue.find((item) => item.bvid === upNext.current) || null)
const nextItem = computed(() => findNext())
const currentIndex = computed(() => (upNext.current ? upNext.queue.findIndex((item) => item.bvid === upNext.current) : -1))
function saveRepeat(value) { setRepeatMode(value); toast(value === 'off' ? '已关闭自动连播' : value === 'one' ? '已设为单曲循环' : '已设为列表循环', 'info', 1400) }
function savePlayback(value) { playbackMode.value = value; localStorage.setItem('bilidock.playback-mode', value); toast(value === 'audio' ? '已选择纯音频模式，进入播放器后生效' : '已选择视频模式，进入播放器后生效', 'info', 1600) }
function play(item) { if (!item || !item.bvid) return; setCurrent(item.bvid); router.push({ name: 'video', params: { bvid: item.bvid } }) }
function remove(index) { removeAt(index); toast('已从播放列表移除', 'info', 1200) }
function move(index, delta) { if (delta < 0) moveUp(index); else moveDown(index) }
function clearAll() { clearQueue(); toast('播放列表已清空', 'info', 1400) }
</script>

<template>
  <div class="playlist-queue-page page">
    <header class="queue-hero"><div><p class="eyebrow"><AppIcon name="playlist" :size="14" /> 播放队列</p><h1>播放列表</h1><p class="muted">管理当前播放、下一首和队列顺序，设置会保存在本机。</p></div><div class="queue-count">{{ upNext.queue.length }} <span>项</span></div></header>
    <section class="playlist-library card card-pad"><div class="library-head"><div><span class="setting-title">我的歌单</span><p class="muted small">歌单保存在服务端，可在不同浏览器继续使用。</p></div><button class="btn btn-sm btn-primary" type="button" @click="createPlaylist">新建歌单</button></div><div class="playlist-picker"><select class="select" :value="selectedPlaylist && selectedPlaylist.id" :disabled="loadingPlaylists || !playlists.length" @change="selectPlaylist(Number($event.target.value))"><option v-if="!playlists.length" value="">暂无歌单</option><option v-for="item in playlists" :key="item.id" :value="item.id">{{ item.name }}{{ item.is_default ? ' · 默认' : '' }}</option></select><button v-if="selectedPlaylist && upNext.queue.length" class="btn btn-sm" type="button" @click="saveQueueToPlaylist">保存当前队列</button></div><p v-if="selectedPlaylist" class="muted small">歌单内 {{ playlistItems.length }} 项</p></section>
    <section class="queue-settings card card-pad"><div class="setting-group"><span class="setting-title">循环模式</span><div class="segmented"><button v-for="item in [{ value: 'off', label: '关闭' }, { value: 'all', label: '列表循环' }, { value: 'one', label: '单曲循环' }]" :key="item.value" type="button" :class="{ active: repeatMode === item.value }" @click="saveRepeat(item.value)">{{ item.label }}</button></div></div><div class="setting-group"><span class="setting-title">播放模式</span><div class="segmented"><button type="button" :class="{ active: playbackMode === 'video' }" @click="savePlayback('video')"><AppIcon name="film" :size="14" />视频</button><button type="button" :class="{ active: playbackMode === 'audio' }" @click="savePlayback('audio')"><AppIcon name="volume" :size="14" />纯音频</button></div></div><label class="autoplay-toggle"><input type="checkbox" :checked="upNext.autoplay" @change="setAutoplay($event.target.checked)" /><span>自动播放下一首</span></label></section>
    <section class="now-next-grid"><article class="card card-pad status-card"><div class="card-kicker"><AppIcon name="play" :size="14" /> 当前播放</div><button v-if="currentItem" class="media-row media-button" type="button" @click="play(currentItem)"><img v-if="currentItem.cover" :src="currentItem.cover" alt="" /><span v-else class="media-placeholder"><AppIcon name="film" :size="20" /></span><span class="media-copy"><strong>{{ currentItem.title || '未命名视频' }}</strong><small>{{ currentItem.owner_name || '未知 UP 主' }}<template v-if="currentItem.duration"> · {{ formatDuration(currentItem.duration) }}</template></small></span><AppIcon name="chevron-right" :size="16" /></button><p v-else class="muted empty-inline">尚未选择播放项目</p></article><article class="card card-pad status-card"><div class="card-kicker"><AppIcon name="playlist" :size="14" /> 下一首</div><button v-if="nextItem" class="media-row media-button" type="button" @click="play(nextItem)"><img v-if="nextItem.cover" :src="nextItem.cover" alt="" /><span v-else class="media-placeholder"><AppIcon name="film" :size="20" /></span><span class="media-copy"><strong>{{ nextItem.title || '未命名视频' }}</strong><small>{{ nextItem.owner_name || '未知 UP 主' }}<template v-if="nextItem.duration"> · {{ formatDuration(nextItem.duration) }}</template></small></span><AppIcon name="chevron-right" :size="16" /></button><p v-else class="muted empty-inline">队列中没有下一首</p></article></section>
    <section class="card queue-card"><div class="queue-card-head"><div><h2>队列列表</h2><p class="muted small">{{ currentIndex >= 0 ? '正在播放第 ' + (currentIndex + 1) + ' 项' : '点击项目开始播放' }}</p></div><button v-if="upNext.queue.length" class="btn btn-sm btn-danger" type="button" @click="clearAll"><AppIcon name="trash" :size="14" />清空</button></div><EmptyState v-if="!upNext.queue.length" icon="playlist" title="播放列表为空" description="从合集、系列或收藏夹进入视频后会自动加入队列。" /><ol v-else class="queue-list"><li v-for="(item, index) in upNext.queue" :key="item.bvid" class="queue-item" :class="{ current: item.bvid === upNext.current }"><span class="queue-index">{{ index + 1 }}</span><button class="media-row media-button" type="button" @click="play(item)"><img v-if="item.cover" :src="item.cover" alt="" /><span v-else class="media-placeholder"><AppIcon name="film" :size="18" /></span><span class="media-copy"><strong>{{ item.title || '未命名视频' }}</strong><small>{{ item.owner_name || '未知 UP 主' }}<template v-if="item.duration"> · {{ formatDuration(item.duration) }}</template></small></span><span v-if="item.bvid === upNext.current" class="playing-badge">正在播放</span></button><div class="row-actions"><button class="btn-icon" type="button" title="上移" :disabled="index === 0" @click="move(index, -1)"><AppIcon name="chevron-up" :size="15" /></button><button class="btn-icon" type="button" title="下移" :disabled="index === upNext.queue.length - 1" @click="move(index, 1)"><AppIcon name="chevron-down" :size="15" /></button><button class="btn-icon danger-icon" type="button" title="移除" @click="remove(index)"><AppIcon name="close" :size="15" /></button></div></li></ol></section>
  </div>
</template>

<style scoped>
.playlist-queue-page{display:flex;flex-direction:column;gap:18px}.queue-hero{display:flex;align-items:flex-end;justify-content:space-between;gap:16px}.queue-hero h1{margin:5px 0 6px;font-size:28px;letter-spacing:-.03em}.queue-hero p{margin:0}.eyebrow,.card-kicker{display:flex;align-items:center;gap:7px;color:var(--primary);font-size:var(--fs-caption);font-weight:650}.queue-count{color:var(--text);font-size:32px;font-weight:700;font-variant-numeric:tabular-nums}.queue-count span{color:var(--text-3);font-size:13px;font-weight:500}.queue-settings{display:flex;align-items:center;gap:28px;flex-wrap:wrap}.setting-group{display:flex;align-items:center;gap:11px}.setting-title{color:var(--text-2);font-size:var(--fs-footnote);font-weight:600;white-space:nowrap}.segmented{display:inline-flex;gap:2px;padding:3px;border-radius:10px;background:var(--bg-hover)}.segmented button{height:28px;padding:0 11px;border:0;border-radius:8px;display:inline-flex;align-items:center;gap:5px;color:var(--text-2);background:transparent;font-size:var(--fs-caption);cursor:pointer}.segmented button.active{color:var(--text);background:var(--bg-card);box-shadow:0 1px 3px rgba(0,0,0,.16)}.autoplay-toggle{display:inline-flex;align-items:center;gap:8px;color:var(--text-2);font-size:var(--fs-caption);cursor:pointer}.autoplay-toggle input{accent-color:var(--primary)}.now-next-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px}.status-card{min-height:130px}.card-kicker{margin-bottom:13px;color:var(--text-2)}.media-row{width:100%;min-width:0;display:flex;align-items:center;gap:11px;text-align:left}.media-button{padding:0;border:0;background:transparent;color:inherit;cursor:pointer}.media-button:hover .media-copy strong{color:var(--primary)}.media-row img,.media-placeholder{width:86px;height:52px;flex:none;border-radius:8px;object-fit:cover;background:var(--bg-hover)}.media-placeholder{display:inline-flex;align-items:center;justify-content:center;color:var(--text-3)}.media-copy{min-width:0;flex:1;display:flex;flex-direction:column;gap:5px}.media-copy strong{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:var(--fs-footnote);font-weight:620;transition:color var(--dur) var(--ease)}.media-copy small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text-3);font-size:var(--fs-caption)}.empty-inline{margin:22px 0 5px;font-size:var(--fs-footnote)}.queue-card{overflow:hidden}.queue-card-head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:18px 22px;border-bottom:1px solid var(--separator)}.queue-card-head h2{margin:0 0 4px;font-size:var(--fs-headline)}.queue-card-head p{margin:0}.queue-list{margin:0;padding:0;list-style:none}.queue-item{display:flex;align-items:center;gap:10px;padding:10px 18px;border-bottom:1px solid var(--separator);transition:background var(--dur) var(--ease)}.queue-item:last-child{border-bottom:0}.queue-item:hover,.queue-item.current{background:var(--bg-hover)}.queue-index{width:24px;color:var(--text-3);text-align:center;font-size:var(--fs-caption);font-variant-numeric:tabular-nums}.queue-item .media-row img,.queue-item .media-placeholder{width:92px;height:56px}.playing-badge{flex:none;padding:4px 8px;border-radius:6px;color:var(--primary-strong);background:var(--primary-soft);font-size:11px;white-space:nowrap}.row-actions{display:flex;gap:1px}.danger-icon:hover{color:var(--red)}@media(max-width:700px){.queue-hero{align-items:flex-start}.queue-hero h1{font-size:24px}.now-next-grid{grid-template-columns:1fr}.queue-settings{align-items:flex-start;flex-direction:column;gap:14px}.queue-item{padding:10px 12px}.queue-index{display:none}.playing-badge{display:none}.row-actions .btn-icon{width:28px;height:28px}}
</style>
