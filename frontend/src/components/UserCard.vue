<script setup>

import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import UserAvatar from './UserAvatar.vue'
import { formatCount } from '../utils/format'

const props = defineProps({
  user: { type: Object, default: () => ({}) },
  compact: { type: Boolean, default: false }
})

const mid = computed(() => props.user.mid || 0)
const name = computed(() => props.user.name || '未知 UP 主')
const to = computed(() => ({ name: 'user', params: { mid: mid.value } }))
const hasStats = computed(() => props.user.fans !== undefined || props.user.archiveCount !== undefined)
</script>

<template>
  <div class="user-panel card" :class="{ compact }">
    <RouterLink v-if="mid" :to="to" class="up-head">
      <UserAvatar :src="user.avatar" :name="name" :size="compact ? 40 : 48" />
      <div class="up-info">
        <p class="up-name">
          <span class="nowrap">{{ name }}</span>
          <span v-if="user.level" class="up-level">LV{{ user.level }}</span>
          <span v-if="user.vip" class="up-vip">大会员</span>
        </p>
        <p class="up-fans">
          <template v-if="hasStats">
            <span>{{ formatCount(user.fans) }} 粉丝</span>
            <span v-if="user.archiveCount" class="dot">·</span>
            <span v-if="user.archiveCount">{{ formatCount(user.archiveCount) }} 投稿</span>
          </template>
          <template v-else-if="user.fans !== undefined">{{ formatCount(user.fans) }} 粉丝</template>
          <template v-else>UP 主</template>
        </p>
      </div>
    </RouterLink>
    <div v-else class="up-head">
      <UserAvatar :src="user.avatar" :name="name" :size="compact ? 40 : 48" />
      <div class="up-info">
        <p class="up-name"><span class="nowrap">{{ name }}</span></p>
        <p class="up-fans">UP 主</p>
      </div>
    </div>

    <p v-if="user.sign && !compact" class="up-sign line-clamp-3">{{ user.sign }}</p>
    <p v-if="user.official" class="up-official">
      <AppIcon name="check" :size="12" />
      {{ user.official }}
    </p>

    <RouterLink v-if="mid" :to="to" class="btn btn-sm up-action">
      进入空间
      <AppIcon name="chevronRight" :size="13" />
    </RouterLink>
  </div>
</template>

<style scoped>
.user-panel {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.user-panel.compact {
  padding: 12px;
  gap: 8px;
}
.up-head {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.up-info {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.up-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14.5px;
  font-weight: 600;
  min-width: 0;
}
.up-level {
  flex: none;
  font-size: 10px;
  color: var(--primary-strong);
  border: 1px solid rgba(251, 114, 153, 0.38);
  border-radius: 4px;
  padding: 0 4px;
  line-height: 15px;
}
.up-vip {
  flex: none;
  font-size: 10px;
  color: #fca5a5;
  background: rgba(251, 114, 153, 0.14);
  border-radius: 4px;
  padding: 0 5px;
  line-height: 15px;
}
.up-fans {
  font-size: 12px;
  color: var(--text-3);
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.dot {
  color: var(--text-3);
}
.up-sign {
  font-size: 12.5px;
  color: var(--text-2);
  line-height: 1.65;
  padding-top: 2px;
  border-top: 1px dashed var(--border);
}
.up-official {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  color: var(--blue);
}
.up-action {
  align-self: flex-start;
}
</style>
