<script setup>

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import AsrPanel from '../components/AsrPanel.vue'
import CommentList from '../components/CommentList.vue'
import DownloadDialog from '../components/DownloadDialog.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import Player from '../components/Player.vue'
import UserAvatar from '../components/UserAvatar.vue'
import { api, isAborted } from '../api'
import {
  KIND_LABELS,
  MAX_QUEUE,
  appendToQueue,
  clearQueue,
  moveDown,
  moveUp,
  removeAt,
  seedFromPlaylist,
  setAutoplay,
  setCurrent,
  upNext
} from '../composables/useUpNext'
import { findHistory, isFavorite, openLightbox, store, toast, toggleFavorite } from '../store'
import { formatCount, formatDate, formatDuration, relativeTime } from '../utils/format'
import { getResumeTime, isHistoryComplete } from '../utils/playback.js'

const route = useRoute()
const router = useRouter()

const detail = ref(null)
const loading = ref(true)
const error = ref('')
const tab = ref(route.query.tab === 'asr' ? 'asr' : (store.prefs.defaultTab === 'danmaku' ? 'danmaku' : 'comments'))
const subtitles = ref([])
const activeSubtitle = ref('')
const downloadOpen = ref(false)
const danmaku = ref([])
const danmakuLoading = ref(false)
const playerRef = ref(null)
const asrJobId = ref('')
const descExpanded = ref(false)
let upNextRequestId = 0
let upNextRequestController = null

const bvid = computed(() => String(route.params.bvid || ''))
const pageNo = computed(() => Math.max(1, Number(route.query.p) || 1))
const pages = computed(() => (detail.value && detail.value.pages) || [])
const currentPage = computed(() => pages.value.find((item) => item.page === pageNo.value) || pages.value[0] || null)
const cid = computed(() => (currentPage.value && currentPage.value.cid) || 0)
const aid = computed(() => (detail.value && detail.value.aid) || 0)
const favorited = computed(() => (detail.value ? isFavorite(detail.value.bvid) : false))
const history = computed(() => (detail.value ? findHistory(detail.value.bvid, cid.value) : null))
const historyComplete = computed(() => isHistoryComplete(history.value))
const resumeTime = computed(() => getResumeTime(history.value))
const isBangumi = computed(() => route.name === 'bangumi')
const source = computed(() => (store.settings && store.settings.features) || {})

const upNextIndex = computed(() => {
  if (!upNext.current) return -1
  return upNext.queue.findIndex((item) => item.bvid === upNext.current)
})
const upNextSourceLabel = computed(() => {
  const ctx = upNext.context
  if (!ctx) return ''
  return KIND_LABELS[ctx.kind] || '播放列表'
})
const upNextContextTitle = computed(() => (upNext.context && upNext.context.title) || '未命名播放列表')
const upNextContextTo = computed(() => {
  const ctx = upNext.context
  if (!ctx || !ctx.id) return null
  return {
    name: 'playlist',
    params: { kind: ctx.kind, id: ctx.id },
    query: ctx.mid ? { mid: ctx.mid } : {}
  }
})

function toggleAutoPlay(event) {
  const value = Boolean(event && event.target && event.target.checked)
  setAutoplay(value)
  toast(value ? '已开启自动连播' : '已关闭自动连播', 'info', 1600)
}

function playQueued(item) {
  if (!item || !item.bvid || item.bvid === bvid.value) return
  setCurrent(item.bvid)
  router.push({ name: 'video', params: { bvid: item.bvid } })
}

function removeQueued(index) {
  removeAt(index)
}

function moveQueued(index, delta) {
  if (delta < 0) moveUp(index)
  else moveDown(index)
}

function clearQueued() {
  clearQueue()
  toast('播放队列已清空', 'info', 1800)
}

async function loadUpNext() {
  const info = detail.value
  if (!info) return
  if (upNextRequestController) upNextRequestController.abort()
  const requestId = ++upNextRequestId
  const requestBvid = info.bvid
  const season = info.season
  if (season && season.id) {
    try {
      const requestMid = season.mid || (info.owner && info.owner.mid) || 0
      const controller = new AbortController()
      upNextRequestController = controller
      let page = 1
      let firstPage = true
      let playlist = null
      while (page <= 100 && requestId === upNextRequestId) {
        playlist = await api.playlist(
          'season',
          season.id,
          { mid: requestMid, page },
          { signal: controller.signal }
        )
        if (requestId !== upNextRequestId) return
        const items = playlist.items || []
        if (firstPage) {
          seedFromPlaylist({
            kind: 'season',
            id: season.id,
            mid: playlist.mid || requestMid,
            title: playlist.title || season.title,
            items,
            bvid: requestBvid
          })
          firstPage = false
        } else {
          appendToQueue(items)
        }
        if (!playlist.hasMore || !items.length || upNext.queue.length >= MAX_QUEUE) break
        page += 1
      }
      return
    } catch (err) {
      if (!isAborted(err)) console.warn('[BiliDock] 合集队列加载失败', err)
    } finally {
      if (requestId === upNextRequestId) upNextRequestController = null
    }
  }
  setCurrent(info.bvid)
}

const tabs = computed(() => [
  { value: 'comments', label: '评论', icon: 'comment' },
  { value: 'danmaku', label: '弹幕', icon: 'danmaku' },
  { value: 'asr', label: 'AI 转写', icon: 'sparkles' }
])

async function load() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.video(bvid.value, pageNo.value)
    detail.value = data
    loadUpNext()
    await Promise.allSettled([loadSubtitles(), loadDanmaku(), loadExistingAsr()])
    if (resumeTime.value > 5) {
      toast('已从上次观看位置继续', 'info', 2200)
    }
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '视频加载失败'
  } finally {
    loading.value = false
  }
}

async function loadExistingAsr() {
  if (!detail.value || !cid.value) return
  try {
    const data = await api.asrJobs({ limit: 200 })
    const match = (data.items || []).find((item) => {
      const payload = item.payload || {}
      return payload.source !== 'upload' && payload.bvid === detail.value.bvid && Number(payload.cid || 0) === Number(cid.value)
    })
    if (match) asrJobId.value = match.id
  } catch (err) {
    if (!isAborted(err)) console.warn('[BiliDock] 已有 AI 转写任务加载失败', err)
  }
}

async function loadSubtitles() {
  if (!detail.value) return
  try {
    const data = await api.subtitles(detail.value.bvid, { cid: cid.value, aid: aid.value })
    subtitles.value = (data.items || []).map((item) => ({
      key: item.lan,
      label: item.lanDoc || item.lan,
      hint: item.aiGenerated ? 'B 站 AI 字幕' : 'B 站 CC 字幕',
      source: 'bilibili',
      url: item.url
    }))
  } catch {
    subtitles.value = []
  }
}

async function loadDanmaku() {
  if (!cid.value) return
  danmakuLoading.value = true
  try {
    const data = await api.danmaku(bvid.value, cid.value)
    danmaku.value = data.items || []
  } catch {
    danmaku.value = []
  } finally {
    danmakuLoading.value = false
  }
}

function switchPage(pageNumber) {
  if (pageNumber === pageNo.value) return
  router.push({ name: 'video', params: { bvid: bvid.value }, query: pageNumber > 1 ? { p: pageNumber } : {} })
}

function useAsrSubtitle(item) {
  if (!subtitles.value.find((sub) => sub.key === item.key)) {
    subtitles.value = [item, ...subtitles.value]
  }
  activeSubtitle.value = item.key
}

function seek(time) {
  if (playerRef.value && playerRef.value.seekTo) playerRef.value.seekTo(time)
}

async function onFavorite() {
  if (!detail.value) return
  const next = await toggleFavorite(detail.value)
  if (detail.value) detail.value.isFavorite = next
}

async function share() {
  const url = window.location.href
  try {
    await navigator.clipboard.writeText(url)
    toast('链接已复制', 'success')
  } catch {
    toast(url, 'info', 6000)
  }
}

function startAsr() {
  tab.value = 'asr'
  const node = document.getElementById('video-tabs')
  if (node) node.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

onMounted(load)
onBeforeUnmount(() => {
  upNextRequestId += 1
  if (upNextRequestController) upNextRequestController.abort()
})
watch(() => [route.params.bvid, route.query.p, route.query.tab], (next, prev) => {
  if (prev && next[0] !== prev[0]) {
    detail.value = null
    subtitles.value = []
    activeSubtitle.value = ''
    danmaku.value = []
    descExpanded.value = false
    tab.value = next[2] === 'asr' ? 'asr' : 'comments'
    asrJobId.value = ''
  }
  load()
})
</script>

<template>
  <div class="video-page page">
    <ErrorCard v-if="error" title="视频加载失败" :message="error" @retry="load" />

    <template v-else>
      <div class="watch-layout">
        <div class="watch-main">
          <Player
            v-if="detail && cid"
            ref="playerRef"
            :detail="detail"
            :cid="cid"
            :ep-id="detail.epId"
            :bangumi="isBangumi"
            :subtitles="subtitles"
            :active-subtitle="activeSubtitle"
            :start-time="resumeTime"
            :autoplay="store.prefs.autoplay !== false"
            @subtitle-change="activeSubtitle = $event"
            @request-asr="startAsr"
          />
          <div v-else-if="loading" class="player-placeholder skeleton" />

          <div v-if="detail" class="video-head">
            <h1 class="video-title">{{ detail.title }}</h1>
            <div class="video-meta">
              <span><AppIcon name="play" :size="13" />{{ formatCount(detail.stat.view) }}</span>
              <span><AppIcon name="danmaku" :size="13" />{{ formatCount(detail.stat.danmaku) }}</span>
              <span><AppIcon name="comment" :size="13" />{{ formatCount(detail.stat.reply) }}</span>
              <span><AppIcon name="like" :size="13" />{{ formatCount(detail.stat.like) }}</span>
              <span><AppIcon name="coin" :size="13" />{{ formatCount(detail.stat.coin) }}</span>
              <span><AppIcon name="star" :size="13" />{{ formatCount(detail.stat.favorite) }}</span>
              <span v-if="detail.pubdate">{{ formatDate(detail.pubdate) }}</span>
              <span v-if="detail.tname" class="badge">{{ detail.tname }}</span>
            </div>

            <div class="video-actions">
              <button class="btn btn-sm" :class="{ 'btn-primary': favorited }" type="button" @click="onFavorite">
                <AppIcon name="star" :size="15" />{{ favorited ? '已收藏' : '收藏' }}
              </button>
              <button class="btn btn-sm" type="button" @click="downloadOpen = true">
                <AppIcon name="download" :size="15" />下载
              </button>
              <button class="btn btn-sm" type="button" @click="startAsr">
                <AppIcon name="sparkles" :size="15" />AI 转写
              </button>
              <button class="btn btn-sm" type="button" @click="share">
                <AppIcon name="share" :size="15" />分享
              </button>
              <button
                v-if="detail.cover"
                class="btn btn-sm"
                type="button"
                title="查看封面大图"
                @click="openLightbox(detail.cover, detail.title)"
              >
                <AppIcon name="film" :size="15" />封面
              </button>
            </div>
          </div>

          <div v-if="pages.length > 1" class="pages card card-pad">
            <div class="pages-head">
              <span class="panel-title">分P（{{ pages.length }}）</span>
              <span class="muted small">{{ detail.duration ? '总时长 ' + formatDuration(detail.duration) : '' }}</span>
            </div>
            <div class="pages-list">
              <button
                v-for="item in pages"
                :key="item.cid"
                class="page-item"
                :class="{ active: item.page === pageNo }"
                type="button"
                @click="switchPage(item.page)"
              >
                <span class="page-no">P{{ item.page }}</span>
                <span class="page-part">{{ item.part || '第 ' + item.page + ' P' }}</span>
                <span class="page-dur">{{ formatDuration(item.duration) }}</span>
              </button>
            </div>
          </div>

          <section v-if="detail" class="card card-pad intro intro-top">
            <div class="intro-head">
              <span class="panel-title">简介</span>
              <button class="intro-toggle" type="button" @click="descExpanded = !descExpanded">
                {{ descExpanded ? '收起' : '展开' }}
              </button>
            </div>
            <div class="intro-desc" :class="{ expanded: descExpanded }">
              <p>{{ detail.desc || '这个 UP 主很懒，什么都没写。' }}</p>
            </div>
            <div v-if="detail.tags && detail.tags.length" class="intro-tags">
              <RouterLink
                v-for="tag in detail.tags"
                :key="tag"
                class="chip"
                :to="{ name: 'search', query: { q: tag } }"
              >
                {{ tag }}
              </RouterLink>
            </div>
          </section>

          <div id="video-tabs" class="tabs video-tabs">
            <button
              v-for="item in tabs"
              :key="item.value"
              class="tab"
              :class="{ active: tab === item.value }"
              type="button"
              @click="tab = item.value"
            >
              <AppIcon :name="item.icon" :size="14" />
              {{ item.label }}
            </button>
          </div>

          <CommentList v-if="tab === 'comments' && detail" :bvid="detail.bvid" :aid="aid" />

          <section v-else-if="tab === 'danmaku'" class="card card-pad danmaku-tab">
            <div class="danmaku-head">
              <span class="panel-title">历史弹幕（{{ danmaku.length }}）</span>
              <span class="muted small">按时间排序，点击可跳转</span>
            </div>
            <div v-if="danmakuLoading" class="danmaku-loading"><span class="spinner" /></div>
            <ul v-else class="danmaku-list">
              <li v-for="(item, index) in danmaku" :key="index">
                <button class="danmaku-item" type="button" @click="seek(item.t)">
                  <span class="danmaku-time">{{ formatDuration(item.t) }}</span>
                  <span class="danmaku-text" :style="{ color: '#' + Number(item.color || 16777215).toString(16).padStart(6, '0') }">
                    {{ item.text }}
                  </span>
                </button>
              </li>
            </ul>
            <EmptyState v-if="!danmakuLoading && !danmaku.length" icon="danmaku" title="没有弹幕" description="该视频可能关闭了弹幕或需要登录。" />
          </section>

          <AsrPanel
            v-else-if="tab === 'asr' && detail"
            :bvid="detail.bvid"
            :cid="cid"
            :ep-id="detail.epId"
            :bangumi="isBangumi"
            :aid="aid"
            :title="detail.title"
            :duration="detail.duration"
            :initial-job-id="asrJobId"
            @seek="seek"
            @use-subtitle="useAsrSubtitle"
          />
        </div>

        <aside class="watch-aside">
          <section v-if="detail" class="card card-pad upnext" aria-label="接下来播放">
            <div class="upnext-head">
              <span class="panel-title">
                接下来播放
                <span v-if="upNext.queue.length" class="upnext-count">{{ upNext.queue.length }}</span>
              </span>
              <label class="upnext-switch" title="当前视频播完后自动播放队列里的下一项">
                <input class="upnext-switch-input" type="checkbox" :checked="upNext.autoplay" @change="toggleAutoPlay" />
                <span class="upnext-switch-track" aria-hidden="true"><span class="upnext-switch-thumb" /></span>
                <span class="upnext-switch-label">自动连播</span>
              </label>
            </div>

            <p v-if="upNext.context" class="upnext-source">
              {{ upNextSourceLabel }} ·
              <RouterLink v-if="upNextContextTo" class="upnext-source-link" :to="upNextContextTo">{{ upNextContextTitle }}</RouterLink>
              <span v-else>{{ upNextContextTitle }}</span>
            </p>

            <p v-if="upNext.queue.length && !upNext.current" class="upnext-note">
              当前视频不在这个队列里，播完不会自动连播；从上面点一条即可继续。
            </p>

            <ul v-if="upNext.queue.length" class="upnext-list">
              <li
                v-for="(item, index) in upNext.queue"
                :key="item.bvid"
                class="upnext-item"
                :class="{ current: upNext.current === item.bvid, past: upNextIndex > -1 && index < upNextIndex }"
              >
                <button class="upnext-main" type="button" :title="item.title" @click="playQueued(item)">
                  <span class="upnext-thumb">
                    <img v-if="item.cover" :src="item.cover" alt="" loading="lazy" />
                    <span v-else class="upnext-thumb-empty" aria-hidden="true"><AppIcon name="film" :size="14" /></span>
                  </span>
                  <span class="upnext-info">
                    <span class="upnext-title">{{ item.title || '未命名视频' }}</span>
                    <span class="upnext-sub">
                      <span class="upnext-owner">{{ item.owner_name || '未知 UP 主' }}</span>
                      <span v-if="item.duration" class="upnext-dur">{{ formatDuration(item.duration) }}</span>
                    </span>
                  </span>
                  <span v-if="upNext.current === item.bvid" class="upnext-now">正在播放</span>
                </button>
                <div class="upnext-actions">
                  <button class="upnext-action" type="button" title="上移" :disabled="index === 0" @click.stop="moveQueued(index, -1)">
                    <AppIcon name="chevron-up" :size="13" />
                  </button>
                  <button
                    class="upnext-action"
                    type="button"
                    title="下移"
                    :disabled="index === upNext.queue.length - 1"
                    @click.stop="moveQueued(index, 1)"
                  >
                    <AppIcon name="chevron-down" :size="13" />
                  </button>
                  <button class="upnext-action danger" type="button" title="从队列移除" @click.stop="removeQueued(index)">
                    <AppIcon name="close" :size="13" />
                  </button>
                </div>
              </li>
            </ul>

            <p v-else class="upnext-empty muted small">
              队列为空。从合集 / 系列 / 收藏夹进入的视频会自动排到这里的队首。
            </p>

            <div v-if="upNext.queue.length" class="upnext-foot">
              <span class="muted small">本地保存，刷新后仍在</span>
              <button class="btn btn-sm btn-ghost" type="button" @click="clearQueued">
                <AppIcon name="trash" :size="13" />清空
              </button>
            </div>
          </section>

          <div v-if="detail" class="card card-pad uploader">
            <RouterLink class="uploader-link" :to="{ name: 'user', params: { mid: detail.owner.mid } }">
              <UserAvatar :src="detail.owner.avatar" :name="detail.owner.name" :size="46" />
              <span class="uploader-info">
                <strong>{{ detail.owner.name }}</strong>
                <span class="muted small">UP 主主页</span>
              </span>
            </RouterLink>
            <p v-if="detail.owner.sign" class="uploader-sign">{{ detail.owner.sign }}</p>
            <div class="uploader-stats">
              <span v-if="detail.owner.fans !== undefined">{{ formatCount(detail.owner.fans) }} 粉丝</span>
              <span v-if="detail.stat">{{ formatCount(detail.stat.view) }} 播放</span>
            </div>
          </div>

          <div class="card card-pad related">
            <div class="related-head"><span class="panel-title">相关推荐</span></div>
            <ul v-if="detail && detail.related && detail.related.length" class="related-list">
              <li v-for="item in detail.related" :key="item.bvid">
                <RouterLink class="related-item" :to="{ name: 'video', params: { bvid: item.bvid } }">
                  <img v-if="item.cover" :src="item.cover" :alt="item.title" loading="lazy" />
                  <span class="related-info">
                    <span v-if="item.titleMissing" class="related-title related-title-missing">
                      B 站下架了标题（仍可播放）
                    </span>
                    <span v-else class="related-title line-clamp-2">{{ item.title }}</span>
                    <span class="related-sub">{{ (item.owner && item.owner.name) || '' }}</span>
                    <span class="related-sub">{{ formatCount(item.stat && item.stat.view) }} 播放 · {{ formatDuration(item.duration) }}</span>
                  </span>
                </RouterLink>
              </li>
            </ul>
            <p v-else class="muted small">暂无相关推荐</p>
          </div>

          <div v-if="history" class="card card-pad resume-card">
            <span class="panel-title">{{ historyComplete ? '已看完' : '上次看到' }}</span>
            <p class="muted small">{{ formatDuration(history.progress) }} / {{ formatDuration(history.duration) }}</p>
            <button class="btn btn-sm" type="button" @click="seek(historyComplete ? 0 : history.progress)">{{ historyComplete ? '从头播放' : '继续播放' }}</button>
          </div>
        </aside>
      </div>
    </template>

    <DownloadDialog
      v-if="downloadOpen && detail && cid"
      :detail="detail"
      :cid="cid"
      :ep-id="detail.epId"
      :page="pageNo"
      :bangumi="isBangumi"
      @close="downloadOpen = false"
    />
  </div>
</template>

<style scoped>
.video-page {
  padding-top: 18px;
}
.watch-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: 22px;
  align-items: start;
}
.watch-main {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.watch-aside {
  display: flex;
  flex-direction: column;
  gap: 14px;
  position: sticky;
  top: 76px;
}
.player-placeholder {
  width: 100%;
  aspect-ratio: 16 / 9;
  border-radius: var(--radius-lg);
}
.video-title {
  margin: 6px 0 8px;
  font-size: 19px;
  line-height: 1.45;
}
.video-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12px;
  color: var(--text-weak);
}
.video-meta span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.video-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 12px;
}
.pages-head,
.danmaku-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}
.pages-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px;
  max-height: 260px;
  overflow-y: auto;
}
.page-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-soft);
  color: var(--text);
  font-size: 12px;
  cursor: pointer;
  text-align: left;
}
.page-item.active {
  border-color: var(--brand-pink);
  background: rgba(251, 114, 153, 0.12);
}
.page-no {
  color: var(--brand-pink);
  font-weight: 600;
}
.page-part {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.page-dur {
  color: var(--text-weak);
  font-variant-numeric: tabular-nums;
}
.video-tabs {
  padding: 0 2px;
}
.intro-desc {
  max-height: 148px;
  overflow: hidden;
  font-size: var(--fs-body);
  line-height: 1.72;
  color: rgba(235, 235, 245, 0.86);
  white-space: pre-wrap;
  word-break: break-word;
  -webkit-mask-image: linear-gradient(180deg, #000 74%, transparent 100%);
  mask-image: linear-gradient(180deg, #000 74%, transparent 100%);
}
[data-theme='light'] .intro-desc {
  color: var(--text);
}
.intro-desc.expanded {
  max-height: none;
  -webkit-mask-image: none;
  mask-image: none;
}
.intro-desc p {
  margin: 0;
}
.intro-toggle {
  margin-top: 10px;
  background: none;
  border: 0;
  padding: 0;
  color: var(--blue);
  font-size: var(--fs-caption);
  font-weight: 550;
  cursor: pointer;
}
.intro-toggle:hover {
  text-decoration: underline;
}
.intro-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 14px;
}
.danmaku-list {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 480px;
  overflow-y: auto;
}
.danmaku-item {
  display: flex;
  gap: 12px;
  width: 100%;
  padding: 6px 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  text-align: left;
  cursor: pointer;
  font-size: 13px;
}
.danmaku-item:hover {
  background: var(--bg-soft);
}
.danmaku-time {
  flex: none;
  width: 52px;
  color: var(--text-weak);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
}
.danmaku-text {
  flex: 1;
  word-break: break-word;
}
.danmaku-loading {
  display: flex;
  justify-content: center;
  padding: 24px;
}
.uploader-link {
  display: flex;
  align-items: center;
  gap: 12px;
  text-decoration: none;
  color: var(--text);
}
.uploader-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.uploader-sign {
  margin: 10px 0 0;
  font-size: 12px;
  color: var(--text-weak);
  line-height: 1.6;
}
.uploader-stats {
  display: flex;
  gap: 14px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-weak);
}
.related-head {
  margin-bottom: 8px;
}
.related-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.related-item {
  display: flex;
  gap: 10px;
  text-decoration: none;
  color: var(--text);
}
.related-item img {
  width: 112px;
  height: 63px;
  object-fit: cover;
  border-radius: 8px;
  flex: none;
  background: var(--bg-soft);
}
.related-info {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.related-title-missing {
  color: var(--text-2);
  font-style: italic;
}
.related-title {
  font-size: 12.5px;
  line-height: 1.4;
}
.related-sub {
  font-size: 11px;
  color: var(--text-weak);
}
.resume-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-start;
}

.upnext {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.upnext-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.upnext-count {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 20px;
  height: 20px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--bg-soft);
  color: var(--text-2);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.upnext-switch {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  cursor: pointer;
  user-select: none;
  flex: none;
}
.upnext-switch-input {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}
.upnext-switch-track {
  position: relative;
  width: 34px;
  height: 20px;
  border-radius: 999px;
  background: rgba(120, 120, 128, 0.34);
  flex: none;
  transition: background var(--dur) var(--ease);
}
.upnext-switch-thumb {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.32);
  transition: transform var(--dur) var(--ease);
}
.upnext-switch-input:checked + .upnext-switch-track {
  background: var(--green);
}
.upnext-switch-input:checked + .upnext-switch-track .upnext-switch-thumb {
  transform: translateX(14px);
}
.upnext-switch-input:focus-visible + .upnext-switch-track {
  box-shadow: 0 0 0 3px var(--primary-ring);
}
.upnext-switch-label {
  font-size: 12px;
  color: var(--text-2);
}
.upnext-note {
  margin: -4px 0 0;
  font-size: 11.5px;
  line-height: 1.5;
  color: var(--text-weak);
}
.upnext-source {
  margin: 0;
  font-size: 11.5px;
  color: var(--text-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.upnext-source-link {
  color: var(--blue);
  text-decoration: none;
}
.upnext-source-link:hover {
  text-decoration: underline;
}
.upnext-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 384px;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.upnext-item {
  display: flex;
  align-items: center;
  gap: 4px;
  border-radius: 10px;
  padding-right: 2px;
}
.upnext-item:hover {
  background: var(--bg-soft);
}
.upnext-item.current {
  background: var(--primary-soft);
  box-shadow: inset 0 0 0 1px var(--primary-ring);
}
.upnext-item.past:not(.current) {
  opacity: 0.55;
}
.upnext-main {
  display: flex;
  align-items: center;
  gap: 9px;
  flex: 1;
  min-width: 0;
  padding: 6px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: var(--text);
  text-align: left;
  cursor: pointer;
}
.upnext-thumb {
  position: relative;
  width: 64px;
  height: 36px;
  border-radius: 7px;
  overflow: hidden;
  background: var(--bg-hover);
  flex: none;
}
.upnext-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.upnext-thumb-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 100%;
  color: var(--text-3);
}
.upnext-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.upnext-title {
  font-size: 12.5px;
  line-height: 1.35;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.upnext-sub {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 11px;
  color: var(--text-3);
  min-width: 0;
}
.upnext-owner {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.upnext-dur {
  flex: none;
  font-variant-numeric: tabular-nums;
}
.upnext-now {
  flex: none;
  font-size: 10.5px;
  line-height: 16px;
  padding: 1px 6px;
  border-radius: 999px;
  color: var(--primary-strong);
  background: var(--primary-soft);
  border: 1px solid var(--primary-ring);
}
.upnext-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: none;
  opacity: 0.62;
  transition: opacity var(--dur) var(--ease);
}
.upnext-item:hover .upnext-actions,
.upnext-item.current .upnext-actions,
.upnext-actions:focus-within {
  opacity: 1;
}
.upnext-action {
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--text-2);
  cursor: pointer;
}
.upnext-action:hover:not(:disabled) {
  background: var(--bg-hover);
  color: var(--text);
}
.upnext-action:disabled {
  opacity: 0.3;
  cursor: default;
}
.upnext-action.danger:hover {
  color: var(--red);
  background: var(--red-soft);
}
.upnext-empty {
  margin: 0;
  line-height: 1.6;
}
.upnext-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}
@media (max-width: 1200px) {
  .watch-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .watch-aside {
    position: static;
  }
}
</style>
