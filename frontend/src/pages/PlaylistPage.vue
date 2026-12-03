<script setup>

import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import VideoGrid from '../components/VideoGrid.vue'
import BatchDownloadDialog from '../components/BatchDownloadDialog.vue'
import BatchAsrDialog from '../components/BatchAsrDialog.vue'
import { api, isAborted } from '../api'
import { seedFromPlaylist, upNext } from '../composables/useUpNext'
import { store, toast } from '../store'
import { formatCount } from '../utils/format'

const route = useRoute()
const data = ref(null)
const loading = ref(true)
const error = ref('')
const page = ref(1)
const showBatch = ref(false)
const showBatchAsr = ref(false)

const batchTarget = computed(() => ({
  kind: kind.value,
  id: id.value,
  mid: mid.value,
  title: (data.value && data.value.title) || '',
  count: (data.value && data.value.count) || 0
}))

const kind = computed(() => String(route.params.kind || 'season'))
const id = computed(() => String(route.params.id || ''))
const mid = computed(() => Number(route.query.mid) || 0)
const kindLabel = computed(() => ({ season: '合集', series: '系列', fav: '收藏夹' }[kind.value] || '播放列表'))

const queuedCount = computed(() => {
  const ctx = upNext.context
  if (!ctx || ctx.kind !== kind.value || String(ctx.id) !== id.value) return 0
  return upNext.queue.length
})

const historyMap = computed(() => {
  const map = {}
  for (const item of store.history) if (item.bvid && item.progress > 5) map[item.bvid] = item.progress
  return map
})

async function load(reset = true) {
  loading.value = true
  error.value = ''
  if (reset) page.value = 1
  try {
    data.value = await api.playlist(kind.value, id.value, { mid: mid.value, page: page.value })

    seedFromPlaylist({
      kind: kind.value,
      id: id.value,
      mid: mid.value || (data.value && data.value.mid) || 0,
      title: (data.value && data.value.title) || '',
      items: (data.value && data.value.items) || []
    })
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '播放列表加载失败'
  } finally {
    loading.value = false
  }
}

async function loadMore() {
  if (!data.value || !data.value.hasMore || loading.value) return
  loading.value = true
  try {
    page.value += 1
    const next = await api.playlist(kind.value, id.value, { mid: mid.value, page: page.value })
    data.value = { ...next, items: (data.value.items || []).concat(next.items || []) }
    seedFromPlaylist({
      kind: kind.value,
      id: id.value,
      mid: mid.value || (data.value && data.value.mid) || 0,
      title: (data.value && data.value.title) || '',
      items: data.value.items || []
    })
  } catch (err) {
    if (!isAborted(err)) toast(err.message || '加载更多失败', 'error')
  } finally {
    loading.value = false
  }
}

onMounted(() => load(true))
watch(() => [route.params.kind, route.params.id, route.query.mid], () => load(true))
</script>

<template>
  <div class="playlist-page page">
    <ErrorCard v-if="error" title="加载失败" :message="error" @retry="load(true)" />

    <template v-else>
      <header v-if="data" class="playlist-hero card">
        <img v-if="data.cover" class="hero-cover" :src="data.cover" :alt="data.title" />
        <div class="hero-body">
          <span class="badge badge-pink">{{ kindLabel }}</span>
          <h1 class="hero-title">{{ data.title }}</h1>
          <p v-if="data.desc" class="hero-desc line-clamp-2">{{ data.desc }}</p>
          <div class="hero-meta">
            <RouterLink v-if="data.owner && data.owner.mid" class="hero-owner" :to="{ name: 'user', params: { mid: data.owner.mid } }">
              {{ data.owner.name }}
            </RouterLink>
            <span>{{ formatCount(data.count) }} 个视频</span>
            <span v-if="data.stat">播放 {{ formatCount(data.stat.view) }}</span>
            <span v-if="queuedCount" class="queued-hint">
              <AppIcon name="playlist" :size="13" />已加入播放队列 {{ queuedCount }} 项
            </span>
            <button class="hero-batch" type="button" @click="showBatch = true">
              <AppIcon name="download" :size="13" />批量下载
            </button>
            <button class="hero-batch" type="button" @click="showBatchAsr = true">
              <AppIcon name="sparkles" :size="13" />批量转写
            </button>
          </div>
        </div>
      </header>

      <VideoGrid v-if="data && data.items && data.items.length" :items="data.items" :history-map="historyMap" />
      <EmptyState v-else-if="loading" icon="playlist" title="正在加载…" />
      <EmptyState v-else icon="playlist" title="播放列表是空的" />

      <BatchDownloadDialog v-if="showBatch" :playlist="batchTarget" @close="showBatch = false" />
      <BatchAsrDialog v-if="showBatchAsr" :playlist="batchTarget" @close="showBatchAsr = false" />

      <div v-if="data && data.hasMore" class="more-row">
        <button class="btn btn-sm" type="button" :disabled="loading" @click="loadMore">
          <span v-if="loading" class="spinner" style="width: 14px; height: 14px" />
          <AppIcon v-else name="chevron-down" :size="14" />
          加载更多
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.playlist-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.playlist-hero {
  display: flex;
  gap: 18px;
  padding: 16px;
  align-items: flex-start;
}
.hero-cover {
  width: 200px;
  height: 120px;
  object-fit: cover;
  border-radius: 12px;
  flex: none;
  background: var(--bg-soft);
}
.hero-body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.hero-title {
  margin: 0;
  font-size: 20px;
}
.hero-desc {
  margin: 0;
  font-size: 13px;
  color: var(--text-weak);
}
.hero-meta {
  display: flex;
  gap: 14px;
  font-size: 12px;
  color: var(--text-weak);
}
.hero-owner {
  color: var(--brand-blue);
  text-decoration: none;
}
.more-row {
  display: flex;
  justify-content: center;
}
.queued-hint {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 1px 9px;
  border-radius: 999px;
  background: var(--green-soft);
  color: var(--green);
  font-size: 11.5px;
  line-height: 20px;
  white-space: nowrap;
}
.hero-batch {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 11px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--panel);
  color: var(--text-1);
  font-size: 11.5px;
  line-height: 20px;
  cursor: pointer;
  transition: border-color 0.16s ease, color 0.16s ease;
}
.hero-batch:hover {
  border-color: var(--blue);
  color: var(--blue);
}
@media (max-width: 768px) {
  .playlist-hero {
    flex-direction: column;
  }
  .hero-cover {
    width: 100%;
    height: 160px;
  }
}
</style>
