<script setup>

import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { formatCount } from '../utils/format'

const props = defineProps({ item: { type: Object, required: true } })
const imgFailed = ref(false)
const isLive = computed(() => Number(props.item.liveStatus) !== 0)
const online = computed(() => (props.item.stat && props.item.stat.online) || 0)
const to = computed(() => ({ name: 'live-room', params: { roomId: props.item.roomId } }))
</script>

<template>
  <RouterLink :to="to" class="live-card">
    <div class="cover-wrap">
      <img
        v-if="item.cover && !imgFailed"
        :src="item.cover"
        :alt="item.title || '直播间封面'"
        loading="lazy"
        @error="imgFailed = true"
      />
      <div v-else class="cover gradient-placeholder" aria-hidden="true" />
      <span class="live-tag">
        <span class="live-dot" />
        {{ isLive ? '直播中' : '未开播' }}
      </span>
      <span class="online-tag">
        <AppIcon name="eye" :size="11" />
        {{ formatCount(online) }}
      </span>
    </div>
    <div class="live-meta">
      <h3 class="live-title line-clamp-2" :title="item.title">{{ item.title || '未命名直播间' }}</h3>
      <p class="live-sub">
        <span class="nowrap">{{ (item.owner && item.owner.name) || '未知主播' }}</span>
        <span v-if="item.area" class="area">{{ item.area }}</span>
      </p>
    </div>
  </RouterLink>
</template>

<style scoped>
.live-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
  transition: transform 0.24s var(--ease);
}
.live-card:hover {
  transform: translateY(-4px);
}
.cover-wrap {
  position: relative;
  aspect-ratio: 16 / 9;
  border-radius: var(--radius);
  overflow: hidden;
  background: var(--bg-hover);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.22);
}
.cover-wrap img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  transition: transform 0.5s var(--ease);
}
.live-card:hover .cover-wrap img {
  transform: scale(1.06);
}
.cover-wrap::after {
  content: '';
  position: absolute;
  inset: 0;
  background: linear-gradient(180deg, rgba(0, 0, 0, 0.28), transparent 40%, rgba(0, 0, 0, 0.5));
  pointer-events: none;
}
.live-tag {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 1px 8px;
  border-radius: 5px;
  background: rgba(251, 114, 153, 0.92);
  color: #fff;
  font-size: 11px;
  line-height: 18px;
}
.live-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #fff;
  animation: blink 1.4s infinite;
}
@keyframes blink {
  50% {
    opacity: 0.35;
  }
}
.online-tag {
  position: absolute;
  right: 8px;
  bottom: 8px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 0 6px;
  border-radius: 5px;
  background: rgba(0, 0, 0, 0.62);
  color: #fff;
  font-size: 11px;
  line-height: 17px;
}
.live-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 0 2px;
  min-width: 0;
}
.live-title {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.45;
}
.live-card:hover .live-title {
  color: var(--primary-strong);
}
.live-sub {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-3);
  min-width: 0;
}
.area {
  flex: none;
  padding: 0 6px;
  border-radius: 4px;
  background: var(--bg-hover);
  font-size: 11px;
  line-height: 17px;
}
</style>
