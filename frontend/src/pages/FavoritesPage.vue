<script setup>

import { computed, onMounted } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import VideoGrid from '../components/VideoGrid.vue'
import { store, loadFavorites, removeHistory } from '../store'
import { toast } from '../store'
import { api } from '../api'

const items = computed(() =>
  store.favorites.map((item) => ({
    bvid: item.bvid,
    title: item.title,
    cover: item.cover,
    duration: item.duration,
    owner: { name: item.owner_name || '', mid: 0, avatar: '' },
    stat: {}
  }))
)

async function remove(bvid) {
  try {
    await api.removeFavorite(bvid)
    store.favorites = store.favorites.filter((item) => item.bvid !== bvid)
    toast('已取消收藏', 'success')
  } catch (err) {
    toast(err.message || '操作失败', 'error')
  }
}

onMounted(() => loadFavorites())
</script>

<template>
  <div class="fav-page page">
    <header class="page-head">
      <h1 class="page-title"><AppIcon name="star" :size="20" />我的收藏</h1>
      <span class="muted small">{{ items.length }} 个视频（保存在服务端 SQLite）</span>
    </header>

    <VideoGrid v-if="items.length" :items="items" />
    <EmptyState
      v-else
      icon="star"
      title="还没有收藏"
      description="在播放页点击「收藏」即可加入本地收藏夹。"
    />
  </div>
</template>

<style scoped>
.fav-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.page-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.page-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  font-size: 20px;
}
</style>
