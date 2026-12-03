<script setup>

import { computed, ref } from 'vue'
import AppIcon from './AppIcon.vue'
import { formatCount } from '../utils/format'

const props = defineProps({ item: { type: Object, required: true } })
const imgFailed = ref(false)
const to = computed(() => ({ name: 'bangumi', params: { seasonId: props.item.seasonId } }))
const score = computed(() => Number(props.item.score) || 0)
const stat = computed(() => props.item.stat || {})
const kind = computed(() => (props.item.badges && props.item.badges.find(Boolean)) || '番剧')
</script>

<template>
  <RouterLink :to="to" class="bangumi-card">
    <div class="cover-wrap">
      <img
        v-if="item.cover && !imgFailed"
        :src="item.cover"
        :alt="item.title || '番剧封面'"
        loading="lazy"
        @error="imgFailed = true"
      />
      <div v-else class="cover gradient-placeholder" aria-hidden="true" />
      <span v-if="score" class="score-badge">{{ score.toFixed(1) }}</span>
      <span class="kind-badge">{{ kind }}</span>
    </div>
    <div class="bm-meta">
      <h3 class="line-clamp-2 bm-title" :title="item.title">{{ item.title }}</h3>
      <p class="bm-sub">
        <span v-if="item.extra && item.extra.desc" class="line-clamp-1">{{ item.extra.desc }}</span>
        <span v-else-if="stat.view" class="row" style="gap: 4px">
          <AppIcon name="play" :size="11" />{{ formatCount(stat.view) }}
        </span>
      </p>
    </div>
  </RouterLink>
</template>

<style scoped>
.bangumi-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
  transition: transform 0.24s var(--ease);
}
.bangumi-card:hover {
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
.bangumi-card:hover .cover-wrap img {
  transform: scale(1.06);
}
.score-badge {
  position: absolute;
  right: 8px;
  bottom: 8px;
  z-index: 2;
  padding: 1px 7px;
  border-radius: 5px;
  background: rgba(0, 0, 0, 0.66);
  color: #ffd166;
  font-size: 12px;
  font-weight: 600;
  line-height: 17px;
}
.kind-badge {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 2;
  padding: 1px 7px;
  border-radius: 5px;
  background: rgba(0, 174, 236, 0.9);
  color: #fff;
  font-size: 11px;
  line-height: 17px;
}
.bm-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  padding: 0 2px;
}
.bm-title {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.45;
}
.bangumi-card:hover .bm-title {
  color: var(--primary-strong);
}
.bm-sub {
  font-size: 12px;
  color: var(--text-3);
  min-width: 0;
}
</style>
