<script setup>

import VideoCard from './VideoCard.vue'
import LiveCard from './LiveCard.vue'
import UserSearchCard from './UserSearchCard.vue'
import BangumiCard from './BangumiCard.vue'

const props = defineProps({
  items: { type: Array, default: () => [] },
  layout: { type: String, default: 'grid' },
  showOwner: { type: Boolean, default: true },
  historyMap: { type: Object, default: null }
})

function componentFor(item) {
  if (!item) return VideoCard
  if (item.type === 'live') return LiveCard
  if (item.type === 'user') return UserSearchCard
  if (item.type === 'bangumi') return BangumiCard
  return VideoCard
}

function keyOf(item, index) {
  if (!item) return index
  return [item.type, item.bvid, item.mid, item.roomId, item.seasonId, index].filter(Boolean).join('-')
}

function cardProps(item) {
  if (!item) return { item }
  if (item.type === 'live' || item.type === 'user' || item.type === 'bangumi') return { item }
  const progress = props.historyMap && props.historyMap[item.bvid] ? props.historyMap[item.bvid] : 0
  return { item, showOwner: props.showOwner, progress, layout: props.layout }
}
</script>

<template>
  <div class="video-grid" :class="layout">
    <component
      :is="componentFor(item)"
      v-for="(item, index) in items"
      :key="keyOf(item, index)"
      v-bind="cardProps(item)"
    />
  </div>
</template>

<style scoped>
.video-grid.grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(248px, 1fr));
  gap: 28px 20px;
}
.video-grid.row {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

@media (max-width: 900px) {
  .video-grid.grid {
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 22px 16px;
  }
}
@media (max-width: 560px) {
  .video-grid.grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 18px 12px;
  }
}
</style>
