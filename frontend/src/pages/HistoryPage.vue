<script setup>

import { computed, onMounted } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import { clearHistory, loadHistory, removeHistory, store, toast } from '../store'
import { formatDuration, relativeTime } from '../utils/format'

const items = computed(() => store.history)
const stats = computed(() => {
  const list = items.value
  const watched = list.reduce((sum, item) => sum + (Number(item.progress) || 0), 0)
  const total = list.reduce((sum, item) => sum + (Number(item.duration) || 0), 0)
  const finished = list.filter((item) => item.duration && item.progress / item.duration > 0.92).length
  return { count: list.length, watched, total, finished }
})

function progressOf(item) {
  const duration = Number(item.duration) || 0
  const progress = Number(item.progress) || 0
  if (!duration) return 0
  return Math.min(100, Math.round((progress / duration) * 100))
}

async function remove(item) {
  await removeHistory(item.bvid)
}

async function clearAll() {
  if (!window.confirm('确定清空全部观看历史？')) return
  await clearHistory()
}

function to(item) {

  return {
    name: 'video',
    params: { bvid: item.bvid },
    query: item.page && item.page > 1 ? { p: item.page } : {}
  }
}

onMounted(() => loadHistory())
</script>

<template>
  <div class="history-page page">
    <header class="page-head">
      <h1 class="page-title"><AppIcon name="history" :size="20" />观看历史</h1>
      <button v-if="items.length" class="btn btn-sm btn-danger" type="button" @click="clearAll">清空</button>
    </header>

    <div v-if="items.length" class="history-stats">
      <span class="stat-chip">共 {{ stats.count }} 条记录</span>
      <span v-if="store.historyTotal > stats.count" class="stat-chip muted">
        （服务端共 {{ store.historyTotal }} 条，已加载 {{ stats.count }}）
      </span>
      <span class="stat-chip">已看 {{ formatDuration(stats.watched) }}</span>
      <span class="stat-chip">视频总时长 {{ formatDuration(stats.total) }}</span>
      <span v-if="stats.finished" class="stat-chip">看完 {{ stats.finished }} 个</span>
    </div>

    <ul v-if="items.length" class="history-list">
      <li v-for="item in items" :key="item.bvid + '-' + item.cid" class="history-item card">
        <RouterLink class="history-link" :to="to(item)">
          <img v-if="item.cover" :src="item.cover" :alt="item.title" loading="lazy" />
          <span v-else class="gradient-placeholder" />
          <span class="history-info">
            <span class="history-title line-clamp-2">{{ item.title || item.bvid }}</span>
            <span class="history-sub">{{ item.owner_name || '' }}</span>
            <span class="history-sub">
              {{ formatDuration(item.progress) }} / {{ formatDuration(item.duration) }} ·
              {{ relativeTime(item.updated_at) }}
            </span>
            <span v-if="item.duration" class="history-bar">
              <span :style="{ width: progressOf(item) + '%' }" />
            </span>
          </span>
        </RouterLink>
        <button class="btn-icon history-del" type="button" aria-label="删除记录" @click="remove(item)">
          <AppIcon name="trash" :size="15" />
        </button>
      </li>
    </ul>

    <EmptyState v-else icon="history" title="还没有观看记录" description="播放过的视频会自动记录进度。" />
  </div>
</template>

<style scoped>
.history-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.page-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  font-size: 20px;
}
.history-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.stat-chip {
  padding: 5px 10px;
  border-radius: 999px;
  background: var(--bg-soft);
  color: var(--text-2);
  font-size: 12px;
}
.history-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(380px, 1fr));
  gap: 14px;
}
.history-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px;
}
.history-link {
  display: flex;
  gap: 12px;
  flex: 1;
  min-width: 0;
  text-decoration: none;
  color: var(--text);
}
.history-link img,
.history-link .gradient-placeholder {
  width: 132px;
  height: 76px;
  object-fit: cover;
  border-radius: 8px;
  flex: none;
}
.history-info {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  flex: 1;
}
.history-title {
  font-size: 13px;
  line-height: 1.4;
}
.history-sub {
  font-size: 11px;
  color: var(--text-weak);
}
.history-bar {
  display: block;
  height: 3px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.12);
  overflow: hidden;
  margin-top: 4px;
}
.history-bar span {
  display: block;
  height: 100%;
  background: var(--brand-pink);
}
.history-del {
  flex: none;
}
</style>
