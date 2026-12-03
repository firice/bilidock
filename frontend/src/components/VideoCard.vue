<script setup>

import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { openLightbox } from '../store'
import { formatCount, formatDuration } from '../utils/format'

const props = defineProps({
  item: { type: Object, required: true },
  showOwner: { type: Boolean, default: true },
  progress: { type: Number, default: 0 },
  rank: { type: Number, default: 0 },
  layout: { type: String, default: 'grid' }
})

const imgFailed = ref(false)
const cover = computed(() => props.item.cover || '')
const duration = computed(() => Number(props.item.duration) || 0)
const progressPct = computed(() => {
  if (!props.progress || !duration.value) return 0
  return Math.min(100, (props.progress / duration.value) * 100)
})
const badge = computed(() => {
  const list = props.item.badges || []
  return list.length ? list[0] : ''
})
const ownerName = computed(
  () => (props.item.owner && props.item.owner.name) || props.item.owner_name || ''
)
const stat = computed(() => props.item.stat || {})
const to = computed(() => {
  const query = Number(props.item.page) > 1 ? { p: props.item.page } : {}
  return { name: 'video', params: { bvid: props.item.bvid }, query }
})
</script>

<template>
  <RouterLink :to="to" class="video-card" :class="'layout-' + layout">
    <div class="cover-wrap">
      <img
        v-if="cover && !imgFailed"
        class="cover"
        :src="cover"
        :alt="item.title || '视频封面'"
        loading="lazy"
        @error="imgFailed = true"
      />
      <div v-else class="cover gradient-placeholder" aria-hidden="true" />
      <span v-if="rank" class="rank-badge">NO.{{ rank }}</span>
      <span v-else-if="badge" class="corner-badge">{{ badge }}</span>
      <span v-if="duration" class="duration-badge">{{ formatDuration(duration) }}</span>
      <span class="hover-play" aria-hidden="true"><AppIcon name="play" :size="22" /></span>
      <button
        v-if="cover"
        class="cover-zoom"
        type="button"
        title="查看封面大图"
        aria-label="查看封面大图"
        @click.prevent.stop="openLightbox(cover, item.title)"
      >
        <AppIcon name="eye" :size="14" />
      </button>
      <span v-if="progressPct > 0" class="watch-progress" aria-hidden="true">
        <span class="watch-progress-inner" :style="{ width: progressPct + '%' }" />
      </span>
    </div>
    <div class="card-meta">
      <h3 class="card-title line-clamp-2" :title="item.title">{{ item.title || '未命名视频' }}</h3>
      <div class="card-sub">
        <span v-if="showOwner && ownerName" class="card-owner">
          <span class="owner-avatar" aria-hidden="true">
            <AppIcon name="user" :size="11" />
          </span>
          <span class="owner-name">{{ ownerName }}</span>
        </span>
        <span class="card-stat">
          <AppIcon name="play" :size="11" />
          {{ formatCount(stat.view) }}
        </span>
        <span v-if="stat.danmaku" class="card-stat">
          <AppIcon name="danmaku" :size="11" />
          {{ formatCount(stat.danmaku) }}
        </span>
      </div>
    </div>
  </RouterLink>
</template>

<style scoped>
.video-card {
  display: flex;
  flex-direction: column;
  gap: 11px;
  min-width: 0;
  transition: transform 0.34s var(--ease);
}
.video-card:hover {
  transform: translateY(-3px);
}

.cover-wrap {
  position: relative;
  aspect-ratio: 16 / 9;
  border-radius: 14px;
  overflow: hidden;
  background: var(--bg-hover);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.24), 0 10px 24px -16px rgba(0, 0, 0, 0.7);
  transition: box-shadow 0.34s var(--ease);
}
.video-card:hover .cover-wrap {
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.3), 0 22px 44px -20px rgba(0, 0, 0, 0.85);
}
.cover {
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 0.6s var(--ease), filter 0.34s var(--ease);
}
.video-card:hover .cover {
  transform: scale(1.045);
}

.cover-wrap::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(180deg, rgba(0, 0, 0, 0.14) 0%, transparent 32%, transparent 62%, rgba(0, 0, 0, 0.5) 100%);
  opacity: 0.8;
  transition: opacity 0.34s var(--ease);
  pointer-events: none;
}
.video-card:hover .cover-wrap::after {
  opacity: 1;
}

.duration-badge {
  position: absolute;
  right: 8px;
  bottom: 8px;
  z-index: 2;
  padding: 0 6px;
  border-radius: 6px;
  background: rgba(0, 0, 0, 0.62);
  color: #fff;
  font-size: 11px;
  font-weight: 560;
  font-variant-numeric: tabular-nums;
  line-height: 18px;
  backdrop-filter: blur(10px) saturate(160%);
  -webkit-backdrop-filter: blur(10px) saturate(160%);
}

.corner-badge {
  position: absolute;
  top: 8px;
  right: 8px;
  z-index: 2;
  padding: 0 7px;
  border-radius: 6px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 18px;
  color: #fff;
  background: var(--primary);
  backdrop-filter: blur(10px);
  -webkit-backdrop-filter: blur(10px);
}

.rank-badge {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 2;
  height: 22px;
  padding: 0 8px;
  border-radius: 7px;
  display: inline-flex;
  align-items: center;
  font-size: 11px;
  font-weight: 700;
  color: #fff;
  background: rgba(0, 0, 0, 0.55);
  backdrop-filter: blur(12px) saturate(160%);
  -webkit-backdrop-filter: blur(12px) saturate(160%);
  font-variant-numeric: tabular-nums;
}

.hover-play {
  position: absolute;
  z-index: 3;
  left: 50%;
  top: 50%;
  width: 50px;
  height: 50px;
  margin: -25px 0 0 -25px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(20, 20, 24, 0.5);
  border: 1px solid rgba(255, 255, 255, 0.24);
  color: #fff;
  backdrop-filter: blur(20px) saturate(180%);
  -webkit-backdrop-filter: blur(20px) saturate(180%);
  opacity: 0;
  transform: scale(0.86);
  transition: opacity 0.26s var(--ease), transform 0.26s var(--ease);
}
.hover-play :deep(svg) {
  margin-left: 2px;
}
.video-card:hover .hover-play,
.video-card:focus-visible .hover-play {
  opacity: 1;
  transform: scale(1);
}

.cover-zoom {
  position: absolute;
  z-index: 5;
  top: 8px;
  right: 8px;
  width: 28px;
  height: 28px;
  border: 1px solid rgba(255, 255, 255, 0.22);
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(20, 20, 24, 0.52);
  color: #fff;
  cursor: pointer;
  opacity: 0;
  transform: translateY(-4px);
  backdrop-filter: blur(18px) saturate(170%);
  -webkit-backdrop-filter: blur(18px) saturate(170%);
  transition: opacity 0.22s var(--ease), transform 0.22s var(--ease), background 0.22s var(--ease);
}
.cover-zoom:hover {
  background: rgba(255, 55, 95, 0.9);
  border-color: transparent;
}
.video-card:hover .cover-zoom,
.video-card:focus-within .cover-zoom,
.cover-zoom:focus-visible {
  opacity: 1;
  transform: none;
}

.watch-progress {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 4;
  height: 3px;
  background: rgba(255, 255, 255, 0.2);
}
.watch-progress-inner {
  display: block;
  height: 100%;
  background: var(--primary);
}

.card-meta {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  padding: 0 2px;
}
.card-title {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.46;
  letter-spacing: -0.01em;
  color: var(--text);
  transition: color var(--dur) var(--ease);
}
.video-card:hover .card-title {
  color: var(--primary-strong);
}
.card-sub {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--text-3);
  font-size: 12px;
  min-width: 0;
}
.card-owner {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  max-width: 55%;
}
.owner-avatar {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: rgba(120, 120, 128, 0.28);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--text-3);
  flex: none;
}
.owner-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.card-stat {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  flex: none;
  font-variant-numeric: tabular-nums;
}

.layout-row {
  flex-direction: row;
  gap: 11px;
  align-items: flex-start;
  padding: 6px;
  border-radius: 13px;
  transition: background var(--dur) var(--ease);
}
.layout-row:hover {
  background: var(--bg-hover);
  transform: none;
}
.layout-row .cover-wrap {
  width: 148px;
  flex: none;
  border-radius: 10px;
  box-shadow: none;
}
.layout-row:hover .cover-wrap {
  box-shadow: none;
}
.layout-row .card-meta {
  flex: 1;
  padding-top: 1px;
}
.layout-row .card-title {
  font-size: 13px;
  -webkit-line-clamp: 2;
}
.layout-row .hover-play {
  display: none;
}
.layout-row .duration-badge {
  font-size: 10.5px;
  padding: 0 4px;
  bottom: 5px;
  right: 5px;
}

@media (max-width: 767px) {
  .layout-row .cover-wrap {
    width: 132px;
  }
}
</style>
