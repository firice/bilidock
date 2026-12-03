<script setup>

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import BangumiCard from '../components/BangumiCard.vue'
import ConfirmDialog from '../components/ConfirmDialog.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import LiveCard from '../components/LiveCard.vue'
import Pagination from '../components/Pagination.vue'
import SkeletonCard from '../components/SkeletonCard.vue'
import UserSearchCard from '../components/UserSearchCard.vue'
import VideoCard from '../components/VideoCard.vue'
import { api, isAborted } from '../api'
import { useConfirm } from '../composables/useConfirm'
import { formatCount } from '../utils/format'
import { filterItems } from '../utils/filter'
import { store } from '../store'

const route = useRoute()
const router = useRouter()

const TYPE_TABS = [
  { value: 'video', label: '视频', icon: 'film' },
  { value: 'user', label: 'UP 主', icon: 'user' },
  { value: 'live', label: '直播', icon: 'live' },
  { value: 'bangumi', label: '番剧', icon: 'tv' },
  { value: 'movie', label: '影视', icon: 'tv' }
]

const FALLBACK_ORDERS = [
  { value: '', label: '综合排序' },
  { value: 'click', label: '最多播放' },
  { value: 'pubdate', label: '最新发布' },
  { value: 'dm', label: '最多弹幕' },
  { value: 'scores', label: '最多评论' },
  { value: 'stow', label: '最多收藏' }
]

const FALLBACK_DURATIONS = [
  { value: '', label: '全部时长' },
  { value: '1', label: '0-10 分钟' },
  { value: '2', label: '10-30 分钟' },
  { value: '3', label: '30-60 分钟' },
  { value: '4', label: '60 分钟以上' }
]

const options = reactive({ orders: FALLBACK_ORDERS, durations: FALLBACK_DURATIONS })

const q = computed(() => String(route.query.q || '').trim())
const type = computed(() => (TYPE_TABS.some((t) => t.value === route.query.type) ? route.query.type : 'video'))
const page = computed(() => Math.max(1, Number.parseInt(route.query.page, 10) || 1))
const order = computed(() => String(route.query.order || ''))
const duration = computed(() => String(route.query.duration || ''))

const state = reactive({ items: [], loading: false, error: '', total: 0, numPages: 0, loaded: false })
const recent = ref([])
const confirm = useConfirm()

async function loadRecent() {
  try {
    const data = await api.searchHistory()
    recent.value = data.items || []
  } catch {
    recent.value = []
  }
}

function rememberQuery() {
  if (!q.value) return
  api
    .recordSearch(q.value, type.value)
    .then((data) => {
      if (data && data.items) recent.value = data.items
    })
    .catch(() => {})
}

async function clearRecent() {
  const ok = await confirm.ask({
    title: '清除搜索历史',
    message: '清空后最近搜索列表会立即消失，无法恢复。',
    confirmText: '清除',
    danger: true
  })
  if (!ok) return
  try {
    await api.clearSearchHistory()
    recent.value = []
  } catch {

  }
}

function goRecent(item) {
  updateQuery({ q: item.q, type: item.type || 'video' })
}

onMounted(loadRecent)
let controller = null
let requestId = 0

const isVideoType = computed(() => type.value === 'video')
const isUserType = computed(() => type.value === 'user')

function updateQuery(patch, { replace = false } = {}) {
  const next = { ...route.query, ...patch }
  if (patch.page === undefined) next.page = 1
  for (const key of Object.keys(next)) {
    if (next[key] === '' || next[key] === undefined || next[key] === null) delete next[key]
  }
  const location = { name: 'search', query: next }
  if (replace) router.replace(location)
  else router.push(location)
}

async function fetchOptions() {
  try {
    const data = await api.searchOptions()
    if (data.orders && data.orders.length) {
      options.orders = [
        { value: '', label: '综合排序' },
        ...data.orders.filter((item) => item.value !== 'totalrank')
      ]
    }
    if (data.durations && data.durations.length) options.durations = data.durations
  } catch {

  }
}

async function search() {
  if (!q.value) {
    state.items = []
    state.loaded = true
    state.total = 0
    state.numPages = 0
    return
  }
  if (controller) controller.abort()
  controller = new AbortController()
  const rid = ++requestId
  state.loading = true
  state.error = ''
  try {
    const params = { q: q.value, type: type.value, page: page.value }
    if (isVideoType.value) {
      if (order.value) params.order = order.value
      if (duration.value) params.duration = duration.value
    }
    const data = await api.search(params, { signal: controller.signal })
    if (rid !== requestId) return

    state.items = type.value === 'video' ? filterItems(data.items || [], store.prefs) : data.items || []
    state.total = Number(data.total) || 0
    state.numPages = Number(data.numPages) || 0
    state.loaded = true
    rememberQuery()
  } catch (err) {
    if (rid !== requestId) return
    if (!isAborted(err)) {
      state.error = err.message || '搜索失败'
      state.items = []
      state.loaded = true
    }
  } finally {
    if (rid === requestId) state.loading = false
  }
}

watch([q, type, page, order, duration], search, { immediate: true })
watch(
  () => route.query.q,
  () => {
    state.items = []
    state.loaded = false
  }
)

onBeforeUnmount(() => {
  if (controller) controller.abort()
})

function onTypeChange(value) {
  if (value === type.value) return
  updateQuery({ type: value, page: 1, order: '', duration: '' })
}

function onOrderChange(event) {
  updateQuery({ order: event.target.value, page: 1 })
}

function onDurationChange(event) {
  updateQuery({ duration: event.target.value, page: 1 })
}

function onPageChange(next) {
  updateQuery({ page: next })
}

const emptyTitle = computed(() => (q.value ? `没有找到「${q.value}」的相关内容` : '输入关键词开始搜索'))
const emptyDesc = computed(() =>
  q.value ? '换个关键词、调整排序或时长筛选试试。' : '顶部搜索框支持关键词、BV 号以及 B 站链接自动解析。'
)
</script>

<template>
  <div class="page search-page">
    <header class="search-header">
      <div class="search-summary">
        <h1 class="search-title">
          <template v-if="q">「{{ q }}」的搜索结果</template>
          <template v-else>搜索</template>
        </h1>
        <p v-if="q && !state.loading" class="search-count">
          共 {{ formatCount(state.total) }} 个结果
        </p>
      </div>
      <div class="search-controls">
        <template v-if="isVideoType">
          <label class="control">
            <span class="control-label">排序</span>
            <select class="select control-select" :value="order" aria-label="排序方式" @change="onOrderChange">
              <option v-for="item in options.orders" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </label>
          <label class="control">
            <span class="control-label">时长</span>
            <select
              class="select control-select"
              :value="duration"
              aria-label="视频时长"
              @change="onDurationChange"
            >
              <option v-for="item in options.durations" :key="item.value" :value="item.value">
                {{ item.label }}
              </option>
            </select>
          </label>
        </template>
      </div>
    </header>

    <div class="tabs type-tabs">
      <button
        v-for="item in TYPE_TABS"
        :key="item.value"
        type="button"
        class="tab"
        :class="{ active: type === item.value }"
        @click="onTypeChange(item.value)"
      >
        <AppIcon :name="item.icon" :size="15" />
        {{ item.label }}
      </button>
    </div>

    <ErrorCard
      v-if="state.error && !state.loading"
      class="search-error"
      :message="state.error"
      :retrying="state.loading"
      @retry="search"
    />

    <SkeletonCard v-else-if="state.loading" :count="8" />

    <section v-if="!q && recent.length" class="card card-pad recent-block">
      <div class="section-head">
        <h2>最近搜索</h2>
        <button class="btn btn-sm" type="button" @click="clearRecent">清除</button>
      </div>
      <div class="recent-chips">
        <button v-for="item in recent" :key="item.q + item.type" class="recent-chip" type="button" @click="goRecent(item)">
          <AppIcon name="search" :size="13" />
          <span>{{ item.q }}</span>
        </button>
      </div>
    </section>

    <EmptyState
      v-else-if="!state.items.length"
      icon="search"
      :title="emptyTitle"
      :description="emptyDesc"
    />

    <template v-else>
      <div v-if="isUserType" class="user-results">
        <UserSearchCard v-for="item in state.items" :key="item.mid" :item="item" />
      </div>
      <div v-else-if="type === 'live'" class="grid-3">
        <LiveCard v-for="item in state.items" :key="item.roomId" :item="item" />
      </div>
      <div v-else-if="type === 'bangumi' || type === 'movie'" class="grid-4">
        <BangumiCard v-for="item in state.items" :key="item.seasonId + '-' + item.title" :item="item" />
      </div>
      <div v-else class="grid-4">
        <VideoCard v-for="item in state.items" :key="item.bvid" :item="item" />
      </div>

      <Pagination
        :page="page"
        :total-pages="state.numPages || Math.ceil(state.total / 20)"
        :loading="state.loading"
        @update:page="onPageChange"
      />
    </template>

    <ConfirmDialog
      :open="confirm.state.open"
      :title="confirm.state.title"
      :message="confirm.state.message"
      :confirm-text="confirm.state.confirmText"
      :danger="confirm.state.danger"
      @confirm="confirm.accept()"
      @cancel="confirm.cancel()"
    />
  </div>
</template>

<style scoped>
.search-page {
  padding-top: 22px;
}
.recent-block {
  margin-bottom: 16px;
}
.recent-block .section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.recent-block h2 {
  margin: 0;
  font-size: 14px;
}
.recent-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.recent-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 6px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: transparent;
  color: var(--text-1);
  font-size: 12.5px;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}
.recent-chip span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.recent-chip:hover {
  background: rgba(251, 114, 153, 0.12);
  border-color: rgba(251, 114, 153, 0.45);
}
.search-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.search-title {
  font-size: 21px;
  font-weight: 700;
  letter-spacing: 0.2px;
  word-break: break-word;
}
.search-count {
  font-size: 12px;
  color: var(--text-3);
  margin-top: 4px;
}
.search-controls {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.control {
  display: flex;
  align-items: center;
  gap: 7px;
}
.control-label {
  font-size: 12px;
  color: var(--text-3);
  white-space: nowrap;
}
.control-select {
  width: auto;
  min-width: 112px;
  height: 32px;
  font-size: 12.5px;
}
.type-tabs {
  margin-bottom: 22px;
}
.search-error {
  margin-top: 8px;
}
.user-results {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.grid-3,
.grid-4 {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(248px, 1fr));
  gap: 26px 20px;
}

@media (max-width: 900px) {
  .grid-3,
  .grid-4 {
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 22px 16px;
  }
}
@media (max-width: 560px) {
  .grid-3,
  .grid-4 {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px 12px;
  }
}
@media (max-width: 767px) {
  .grid-3,
  .grid-4,
  .user-results {
    grid-template-columns: minmax(0, 1fr);
  }
  .search-header {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }
}
</style>
