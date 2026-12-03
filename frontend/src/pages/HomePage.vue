<script setup>

import { computed, onMounted, reactive, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import ErrorCard from '../components/ErrorCard.vue'
import EmptyState from '../components/EmptyState.vue'
import SkeletonCard from '../components/SkeletonCard.vue'
import VideoGrid from '../components/VideoGrid.vue'
import InfiniteSentinel from '../components/InfiniteSentinel.vue'
import SectionHeader from '../components/SectionHeader.vue'
import { api, isAborted } from '../api'
import { loadHistory, store, toast } from '../store'
import { formatCount, formatDuration } from '../utils/format'
import { filterItems } from '../utils/filter'

const route = useRoute()
const router = useRouter()

const tabs = [
  { value: 'recommend', label: '推荐', icon: 'sparkles' },
  { value: 'popular', label: '热门', icon: 'fire' },
  { value: 'ranking', label: '排行榜', icon: 'ranking' }
]

const tab = computed(() => {
  const value = route.query.tab
  return ['recommend', 'popular', 'ranking'].includes(value) ? value : 'recommend'
})

const feeds = reactive({
  recommend: { items: [], page: 0, hasMore: true, loading: false, error: '', loaded: false },
  popular: { items: [], page: 0, hasMore: true, loading: false, error: '', loaded: false },
  ranking: { items: [], loading: false, error: '', loaded: false, categories: [], rid: 0 }
})

const historyMap = computed(() => {
  const map = {}
  for (const item of store.history) {
    if (item.bvid && item.progress > 5) map[item.bvid] = item.progress
  }
  return map
})

const continueItems = computed(() =>
  store.history.filter((item) => item.bvid && item.progress > 5).slice(0, 6)
)

function switchTab(value) {
  if (tab.value === value) return
  router.push({ name: 'home', query: value === 'recommend' ? {} : { tab: value } })
}

async function loadFeed(which, reset = false) {
  const state = feeds[which]
  if (state.loading) return
  if (!reset && !state.hasMore) return
  const nextPage = reset ? 1 : state.page + 1
  state.loading = true
  state.error = ''
  try {
    const data = which === 'recommend' ? await api.recommend(nextPage) : await api.popular(nextPage)
    const items = filterItems(data.items || [], store.prefs)
    state.items = reset ? items : state.items.concat(items)
    state.page = nextPage
    state.hasMore = Boolean(data.hasMore) && items.length > 0
    state.loaded = true
  } catch (err) {
    if (!isAborted(err)) {
      state.error = err.message || '内容加载失败'
      if (reset) state.loaded = true
    }
  } finally {
    state.loading = false
  }
}

async function loadRanking(rid = feeds.ranking.rid) {
  const state = feeds.ranking
  if (state.loading) return
  state.loading = true
  state.error = ''
  state.rid = rid
  try {
    const data = await api.ranking(rid)
    state.items = filterItems(data.items || [], store.prefs)
    if (data.categories && data.categories.length) state.categories = data.categories
    state.loaded = true
  } catch (err) {
    if (!isAborted(err)) state.error = err.message || '排行榜加载失败'
  } finally {
    state.loading = false
  }
}

function retry() {
  if (tab.value === 'ranking') loadRanking()
  else loadFeed(tab.value, true)
}

watch(
  tab,
  (value) => {
    if (value === 'ranking') {
      if (!feeds.ranking.loaded) loadRanking(0)
      return
    }
    if (!feeds[value].loaded) loadFeed(value, true)
  },
  { immediate: true }
)

onMounted(() => {
  if (!store.history.length && !store.historyLoading) loadHistory()
})

function openContinue(item) {
  const query = {}
  if (item.duration) query.p = undefined
  router.push({ name: 'video', params: { bvid: item.bvid }, query })
}

const activeFeed = computed(() => (tab.value === 'ranking' ? feeds.ranking : feeds[tab.value]))
</script>

<template>
  <div class="page home-page">

    <section v-if="continueItems.length" class="continue-section">
      <SectionHeader title="继续观看" icon="history" more-text="全部历史" :more-to="{ name: 'history' }" />
      <div class="continue-row">
        <RouterLink
          v-for="item in continueItems"
          :key="item.bvid + '-' + item.cid"
          :to="{ name: 'video', params: { bvid: item.bvid } }"
          class="continue-card"
        >
          <div class="continue-cover">
            <img v-if="item.cover" :src="item.cover" :alt="item.title || '视频封面'" loading="lazy" />
            <div v-else class="gradient-placeholder fill" aria-hidden="true" />
            <span class="continue-progress">
              <span
                class="continue-progress-inner"
                :style="{
                  width:
                    (item.duration ? Math.min(100, (item.progress / item.duration) * 100) : 0) + '%'
                }"
              />
            </span>
            <span class="continue-time">
              {{ formatDuration(item.progress) }} / {{ formatDuration(item.duration) }}
            </span>
          </div>
          <p class="continue-title line-clamp-2">{{ item.title || item.bvid }}</p>
          <p class="continue-owner">{{ item.owner_name || '未知 UP 主' }}</p>
        </RouterLink>
      </div>
    </section>

    <div class="feed-tabs">
      <div class="tabs feed-tab-list">
        <button
          v-for="item in tabs"
          :key="item.value"
          class="tab"
          :class="{ active: tab === item.value }"
          type="button"
          @click="switchTab(item.value)"
        >
          <AppIcon :name="item.icon" :size="15" />
          {{ item.label }}
        </button>
      </div>
      <RouterLink :to="{ name: 'live-list' }" class="live-entry">
        <span class="live-entry-dot" />
        <AppIcon name="live" :size="15" />
        直播
        <AppIcon name="chevronRight" :size="13" />
      </RouterLink>
    </div>

    <div v-if="tab === 'ranking' && feeds.ranking.categories.length" class="chips ranking-chips">
      <button
        v-for="cat in feeds.ranking.categories"
        :key="cat.rid"
        class="chip"
        :class="{ active: feeds.ranking.rid === cat.rid }"
        type="button"
        :disabled="feeds.ranking.loading"
        @click="loadRanking(cat.rid)"
      >
        {{ cat.name }}
      </button>
    </div>

    <ErrorCard
      v-if="activeFeed.error && !activeFeed.items.length"
      class="feed-error"
      :message="activeFeed.error"
      :retrying="activeFeed.loading"
      @retry="retry"
    />

    <SkeletonCard v-else-if="activeFeed.loading && !activeFeed.items.length" :count="8" />

    <EmptyState
      v-else-if="activeFeed.loaded && !activeFeed.items.length"
      icon="film"
      title="暂时没有内容"
      description="后端可能触发了 B 站风控，稍后重试或登录后再试。"
    >
      <button class="btn btn-sm" type="button" @click="retry">重新加载</button>
    </EmptyState>

    <template v-else-if="activeFeed.items.length">
      <VideoGrid :items="activeFeed.items" :history-map="historyMap" />
      <InfiniteSentinel
        v-if="tab !== 'ranking'"
        :has-more="feeds[tab].hasMore"
        :loading="feeds[tab].loading"
        :error="feeds[tab].items.length ? feeds[tab].error : ''"
        @load="loadFeed(tab)"
      />
      <p v-else class="ranking-end">共 {{ formatCount(feeds.ranking.items.length) }} 条榜单内容</p>
    </template>
  </div>
</template>

<style scoped>
.home-page {
  padding-top: 20px;
}

.continue-section {
  margin-bottom: 26px;
}
.continue-row {
  display: grid;
  grid-auto-flow: column;
  grid-auto-columns: minmax(190px, 236px);
  gap: 16px;
  overflow-x: auto;
  padding-bottom: 6px;
  scroll-snap-type: x proximity;
}
.continue-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  scroll-snap-align: start;
}
.continue-cover {
  position: relative;
  aspect-ratio: 16 / 9;
  border-radius: 10px;
  overflow: hidden;
  background: var(--bg-hover);
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.24);
}
.continue-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 0.4s var(--ease);
}
.continue-card:hover .continue-cover img {
  transform: scale(1.05);
}
.continue-cover .fill {
  width: 100%;
  height: 100%;
}
.continue-progress {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 3px;
  background: rgba(255, 255, 255, 0.22);
}
.continue-progress-inner {
  display: block;
  height: 100%;
  background: var(--primary);
}
.continue-time {
  position: absolute;
  right: 6px;
  bottom: 7px;
  padding: 0 5px;
  border-radius: 4px;
  background: rgba(0, 0, 0, 0.66);
  color: #fff;
  font-size: 10.5px;
  line-height: 16px;
  font-variant-numeric: tabular-nums;
}
.continue-title {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
}
.continue-owner {
  font-size: 11.5px;
  color: var(--text-3);
}
.continue-card:hover .continue-title {
  color: var(--primary-strong);
}

.feed-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
  border-bottom: 1px solid var(--border);
}
.feed-tab-list {
  border-bottom: none;
  gap: 2px;
}
.feed-tab-list .tab {
  height: 46px;
  font-size: 15px;
}
.live-entry {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-2);
  font-size: 12.5px;
  flex: none;
  margin-bottom: 6px;
  transition: all 0.16s var(--ease);
}
.live-entry:hover {
  color: var(--primary-strong);
  border-color: rgba(251, 114, 153, 0.35);
  background: var(--primary-soft);
}
.live-entry-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--primary);
  box-shadow: 0 0 0 3px rgba(251, 114, 153, 0.16);
}

.ranking-chips {
  margin-bottom: 20px;
}
.feed-error {
  margin-top: 8px;
}
.ranking-end {
  text-align: center;
  color: var(--text-3);
  font-size: 12px;
  padding: 26px 0 8px;
}

@media (max-width: 767px) {
  .continue-row {
    grid-auto-columns: minmax(160px, 62vw);
  }
}
</style>
