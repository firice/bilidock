<script setup>

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import InfiniteSentinel from '../components/InfiniteSentinel.vue'
import PlaylistGrid from '../components/PlaylistGrid.vue'
import VideoGrid from '../components/VideoGrid.vue'
import UserAvatar from '../components/UserAvatar.vue'
import { api, isAborted } from '../api'
import { store } from '../store'
import { formatCount, formatDate } from '../utils/format'

const route = useRoute()
const user = ref(null)
const loading = ref(true)
const error = ref('')
const tab = ref('videos')
const order = ref('pubdate')
const videos = reactive({ items: [], page: 0, lastAid: 0, hasMore: true, loading: false, error: '' })
const playlists = ref([])
const playlistsLoaded = ref(false)
const playlistsLoading = ref(false)
const playlistsError = ref('')

const mid = computed(() => Number(route.params.mid) || 0)
const levels = computed(() => (user.value && user.value.level) || 0)
let userRequestId = 0
let userRequestController = null
let videosRequestId = 0
let videosRequestController = null
let playlistsRequestId = 0
let playlistsRequestController = null

async function loadUser() {
  if (userRequestController) userRequestController.abort()
  const requestId = ++userRequestId
  const requestMid = mid.value
  const controller = new AbortController()
  userRequestController = controller
  loading.value = true
  error.value = ''
  try {
    const result = await api.user(requestMid, { signal: controller.signal })
    if (requestId === userRequestId) user.value = result
  } catch (err) {
    if (requestId === userRequestId && !isAborted(err)) error.value = err.message || 'UP 主信息加载失败'
  } finally {
    if (requestId === userRequestId) {
      loading.value = false
      userRequestController = null
    }
  }
}

async function loadVideos(reset = false) {
  if (!reset && (videos.loading || !videos.hasMore)) return
  if (reset) {
    if (videosRequestController) videosRequestController.abort()
    videos.items = []
    videos.page = 0
    videos.hasMore = true
    videos.lastAid = 0
  }
  const requestId = ++videosRequestId
  const requestMid = mid.value
  const requestOrder = order.value
  const controller = new AbortController()
  videosRequestController = controller
  videos.loading = true
  videos.error = ''
  const nextPage = reset ? 1 : videos.page + 1
  try {
    const data = await api.userVideos(requestMid, {
      page: nextPage,
      order: requestOrder,
      lastAid: reset ? 0 : videos.lastAid
    }, { signal: controller.signal })
    if (requestId !== videosRequestId) return
    const items = data.items || []
    videos.items = reset ? items : videos.items.concat(items)
    videos.page = nextPage
    videos.lastAid = data.lastAid || 0
    videos.hasMore = Boolean(data.hasMore) && items.length > 0
  } catch (err) {
    if (requestId === videosRequestId && !isAborted(err)) videos.error = err.message || '投稿加载失败'
  } finally {
    if (requestId === videosRequestId) {
      videos.loading = false
      videosRequestController = null
    }
  }
}

async function loadPlaylists(force = false) {
  if (!force && (playlistsLoaded.value || playlistsLoading.value)) return
  if (playlistsRequestController) playlistsRequestController.abort()
  const requestId = ++playlistsRequestId
  const requestMid = mid.value
  const controller = new AbortController()
  playlistsRequestController = controller
  playlistsLoading.value = true
  playlistsError.value = ''
  try {
    const data = await api.userPlaylists(requestMid, { signal: controller.signal })
    if (requestId !== playlistsRequestId) return
    playlists.value = data.items || []
    playlistsLoaded.value = true
  } catch (err) {
    if (requestId === playlistsRequestId && !isAborted(err)) {
      playlistsError.value = err.message || '合集加载失败'
    }
  } finally {
    if (requestId === playlistsRequestId) {
      playlistsLoading.value = false
      playlistsRequestController = null
    }
  }
}

function switchOrder(value) {
  if (order.value === value) return
  order.value = value
  loadVideos(true)
}

function switchTab(value) {
  tab.value = value
  if (value === 'playlists') loadPlaylists()
}

const historyMap = computed(() => {
  const map = {}
  for (const item of store.history) if (item.bvid && item.progress > 5) map[item.bvid] = item.progress
  return map
})

onMounted(() => {
  loadUser()
  loadVideos(true)
})
watch(mid, () => {
  if (playlistsRequestController) playlistsRequestController.abort()
  playlistsRequestId += 1
  playlistsLoading.value = false
  playlistsError.value = ''
  playlistsLoaded.value = false
  playlists.value = []
  loadUser()
  loadVideos(true)
  if (tab.value === 'playlists') loadPlaylists()
})
onBeforeUnmount(() => {
  userRequestId += 1
  videosRequestId += 1
  playlistsRequestId += 1
  if (userRequestController) userRequestController.abort()
  if (videosRequestController) videosRequestController.abort()
  if (playlistsRequestController) playlistsRequestController.abort()
})
</script>

<template>
  <div class="user-page page">
    <ErrorCard v-if="error" title="加载失败" :message="error" @retry="loadUser" />

    <template v-else>
      <header class="user-hero card">
        <div v-if="user && user.banner" class="hero-banner" :style="{ backgroundImage: 'url(' + user.banner + ')' }" />
        <div class="hero-body">
          <UserAvatar :src="user && user.avatar" :name="user && user.name" :size="82" />
          <div class="hero-info">
            <h1 class="hero-name">
              {{ (user && user.name) || '加载中…' }}
              <span v-if="levels" class="level-tag">Lv{{ levels }}</span>
              <span v-if="user && user.vip && user.vip.active" class="badge badge-pink">大会员</span>
            </h1>
            <p v-if="user && user.sign" class="hero-sign">{{ user.sign }}</p>
            <div v-if="user" class="hero-stats">
              <span><strong>{{ formatCount(user.fans) }}</strong> 粉丝</span>
              <span><strong>{{ formatCount(user.following) }}</strong> 关注</span>
              <span><strong>{{ formatCount(user.likes) }}</strong> 获赞</span>
              <span><strong>{{ formatCount(user.archiveCount) }}</strong> 投稿</span>
              <span v-if="user.live && user.live.liveStatus" class="live-flag">直播中 · {{ user.live.title }}</span>
            </div>
          </div>
          <div class="hero-actions">
            <RouterLink
              v-if="user && user.live && user.live.liveStatus && user.live.roomId"
              class="btn btn-sm btn-primary"
              :to="{ name: 'live-room', params: { roomId: user.live.roomId } }"
            >
              <AppIcon name="live" :size="14" />进入直播间
            </RouterLink>
          </div>
        </div>
      </header>

      <div class="tabs user-tabs">
        <button class="tab" :class="{ active: tab === 'videos' }" type="button" @click="switchTab('videos')">
          <AppIcon name="film" :size="14" />投稿
        </button>
        <button class="tab" :class="{ active: tab === 'playlists' }" type="button" @click="switchTab('playlists')">
          <AppIcon name="playlist" :size="14" />合集 / 系列
        </button>
      </div>

      <template v-if="tab === 'videos'">
        <div class="sort-row">
          <button class="chip" :class="{ active: order === 'pubdate' }" type="button" @click="switchOrder('pubdate')">最新发布</button>
          <button class="chip" :class="{ active: order === 'click' }" type="button" @click="switchOrder('click')">最多播放</button>
        </div>
        <VideoGrid v-if="videos.items.length" :items="videos.items" :history-map="historyMap" />
        <EmptyState v-else-if="videos.loading" icon="film" title="正在加载投稿…" />
        <EmptyState v-else icon="film" title="没有公开投稿" description="该 UP 主可能设置了隐私或还没有投稿。" />
        <ErrorCard v-if="videos.error" :message="videos.error" @retry="loadVideos(false)" />
        <InfiniteSentinel
          :has-more="videos.hasMore"
          :loading="videos.loading"
          :error="videos.error"
          @load="loadVideos(false)"
        />
      </template>

      <template v-else>
        <ErrorCard v-if="playlistsError" title="合集加载失败" :message="playlistsError" @retry="loadPlaylists(true)" />
        <EmptyState v-else-if="playlistsLoading" icon="playlist" title="正在加载合集…" />
        <PlaylistGrid v-else-if="playlists.length" :items="playlists" :mid="mid" />
        <EmptyState v-else icon="playlist" title="没有合集或系列" description="UP 主还没有创建合集。" />
      </template>
    </template>
  </div>
</template>

<style scoped>
.user-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.user-hero {
  overflow: hidden;
  padding: 0;
}
.hero-banner {
  height: 150px;
  background-size: cover;
  background-position: center;
}
.hero-body {
  display: flex;
  align-items: flex-start;
  gap: 18px;
  padding: 18px 20px;
  margin-top: -34px;
}
.hero-body :deep(.user-avatar) {
  border: 3px solid var(--bg-elevated);
  box-shadow: var(--shadow);
}
.hero-info {
  flex: 1;
  min-width: 0;
}
.hero-name {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin: 26px 0 6px;
  font-size: 20px;
}
.level-tag {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  background: rgba(0, 174, 236, 0.16);
  color: #7dd3fc;
  font-weight: 500;
}
.hero-sign {
  margin: 0 0 10px;
  font-size: 13px;
  color: var(--text-weak);
  line-height: 1.6;
}
.hero-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 18px;
  font-size: 12px;
  color: var(--text-weak);
}
.hero-stats strong {
  color: var(--text);
  font-size: 14px;
  margin-right: 2px;
}
.live-flag {
  color: var(--brand-pink);
}
.hero-actions {
  align-self: center;
}
.user-tabs {
  padding: 0 4px;
}
.sort-row {
  display: flex;
  gap: 8px;
}
.chip.active {
  border-color: var(--brand-pink);
  color: var(--brand-pink);
  background: rgba(251, 114, 153, 0.12);
}
</style>
