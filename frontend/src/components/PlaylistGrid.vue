<script setup>

import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  mid: { type: [Number, String], default: 0 }
})

function toOf(item) {
  return {
    name: 'playlist',
    params: { kind: item.type, id: item.id },
    query: { mid: item.mid || props.mid || undefined }
  }
}
const failed = ref({})
function onError(key) {
  failed.value = { ...failed.value, [key]: true }
}
</script>

<template>
  <div class="playlist-grid">
    <RouterLink v-for="item in items" :key="item.type + '-' + item.id" :to="toOf(item)" class="playlist-card">
      <div class="pl-cover">
        <img
          v-if="item.cover && !failed[item.type + item.id]"
          :src="item.cover"
          :alt="item.title || '合集封面'"
          loading="lazy"
          @error="onError(item.type + item.id)"
        />
        <div v-else class="gradient-placeholder pl-cover-fallback" aria-hidden="true">
          <AppIcon name="folder" :size="30" />
        </div>
        <span class="pl-count">
          <AppIcon :name="item.type === 'season' ? 'folder' : 'list'" :size="11" />
          {{ item.count || (item.items && item.items.length) || 0 }} 个视频
        </span>
        <span class="pl-kind">{{ item.type === 'season' ? '合集' : '系列' }}</span>
      </div>
      <div class="pl-meta">
        <h3 class="line-clamp-2 pl-title">{{ item.title || '未命名合集' }}</h3>
        <p v-if="item.desc" class="pl-desc line-clamp-1">{{ item.desc }}</p>
      </div>
    </RouterLink>
  </div>
</template>

<style scoped>
.playlist-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(248px, 1fr));
  gap: 24px 20px;
}
@media (max-width: 900px) {
  .playlist-grid {
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 20px 16px;
  }
}
@media (max-width: 560px) {
  .playlist-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px 12px;
  }
}
.playlist-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
  transition: transform 0.22s var(--ease);
}
.playlist-card:hover {
  transform: translateY(-3px);
}
.pl-cover {
  position: relative;
  aspect-ratio: 16 / 9;
  border-radius: var(--radius);
  overflow: hidden;
  background: var(--bg-hover);
}
.pl-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 0.5s var(--ease);
}
.playlist-card:hover .pl-cover img {
  transform: scale(1.05);
}
.pl-cover-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--text-3);
}
.pl-count {
  position: absolute;
  right: 8px;
  bottom: 8px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 0 7px;
  border-radius: 5px;
  background: rgba(0, 0, 0, 0.66);
  color: #fff;
  font-size: 11px;
  line-height: 18px;
}
.pl-kind {
  position: absolute;
  left: 8px;
  top: 8px;
  padding: 0 7px;
  border-radius: 5px;
  background: rgba(0, 174, 236, 0.9);
  color: #fff;
  font-size: 11px;
  line-height: 18px;
}
.pl-meta {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.pl-title {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.45;
}
.playlist-card:hover .pl-title {
  color: var(--primary-strong);
}
.pl-desc {
  font-size: 12px;
  color: var(--text-3);
}
@media (max-width: 1199px) {
  .playlist-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 767px) {
  .playlist-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
