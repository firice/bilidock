<script setup>

import { onMounted, ref } from 'vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import LiveCard from '../components/LiveCard.vue'
import SkeletonCard from '../components/SkeletonCard.vue'
import AppIcon from '../components/AppIcon.vue'
import { api, isAborted } from '../api'

const items = ref([])
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    const data = await api.liveFeed()
    items.value = data.items || []
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '直播列表加载失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="live-page page">
    <header class="page-head">
      <h1 class="page-title"><AppIcon name="live" :size="20" />正在直播</h1>
      <button class="btn btn-sm" type="button" :disabled="loading" @click="load">
        <AppIcon name="refresh" :size="14" />刷新
      </button>
    </header>

    <ErrorCard v-if="error" title="加载失败" :message="error" @retry="load" />

    <div v-if="loading" class="live-grid">
      <SkeletonCard v-for="index in 8" :key="index" />
    </div>
    <div v-else-if="items.length" class="live-grid">
      <LiveCard v-for="item in items" :key="item.roomId" :item="item" />
    </div>
    <EmptyState v-else icon="live" title="暂时没有推荐直播" description="稍后再来看看，或直接输入直播间号。" />
  </div>
</template>

<style scoped>
.live-page {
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
.live-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 16px;
}
</style>
