<script setup>

import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import UserAvatar from './UserAvatar.vue'
import { formatCount } from '../utils/format'

const props = defineProps({ item: { type: Object, required: true } })
const to = computed(() => ({ name: 'user', params: { mid: props.item.mid } }))
</script>

<template>
  <RouterLink :to="to" class="user-card">
    <UserAvatar :src="item.avatar" :name="item.name" :size="64" />
    <div class="user-body">
      <div class="user-head">
        <h3 class="user-name nowrap">{{ item.name }}</h3>
        <span v-if="item.level" class="level-badge">LV{{ item.level }}</span>
      </div>
      <p class="user-sign line-clamp-2">{{ item.sign || '这个人很神秘，什么都没有写' }}</p>
      <div class="user-stats">
        <span><b>{{ formatCount(item.fans) }}</b> 粉丝</span>
        <span><b>{{ formatCount(item.videos) }}</b> 投稿</span>
      </div>
    </div>
    <AppIcon name="chevronRight" :size="18" class="user-arrow" />
  </RouterLink>
</template>

<style scoped>
.user-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px;
  border-radius: var(--radius);
  background: var(--bg-card);
  border: 1px solid var(--border);
  transition: border-color 0.18s var(--ease), background 0.18s var(--ease),
    transform 0.18s var(--ease);
}
.user-card:hover {
  border-color: rgba(251, 114, 153, 0.28);
  background: var(--bg-hover);
  transform: translateY(-2px);
}
.user-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.user-head {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.user-name {
  font-size: 15px;
  font-weight: 600;
}
.level-badge {
  flex: none;
  font-size: 10px;
  color: var(--primary-strong);
  border: 1px solid rgba(251, 114, 153, 0.4);
  border-radius: 4px;
  padding: 0 4px;
  line-height: 15px;
}
.user-sign {
  font-size: 12.5px;
  color: var(--text-3);
}
.user-stats {
  display: flex;
  gap: 16px;
  font-size: 12px;
  color: var(--text-3);
}
.user-stats b {
  color: var(--text-2);
  font-weight: 600;
}
.user-arrow {
  color: var(--text-3);
  flex: none;
}
</style>
