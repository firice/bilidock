<script setup>

import AppIcon from './AppIcon.vue'

defineProps({
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  icon: { type: String, default: '' },
  moreText: { type: String, default: '' },
  moreTo: { type: [String, Object], default: null }
})
</script>

<template>
  <div class="section-header">
    <div class="section-heading">
      <span v-if="icon" class="section-icon"><AppIcon :name="icon" :size="18" /></span>
      <h2 class="section-title">{{ title }}</h2>
      <span v-if="subtitle" class="section-subtitle">{{ subtitle }}</span>
      <slot name="extra" />
    </div>
    <div class="section-actions">
      <slot name="actions" />
      <RouterLink v-if="moreTo && moreText" :to="moreTo" class="section-more">
        {{ moreText }}
        <AppIcon name="chevronRight" :size="14" />
      </RouterLink>
    </div>
  </div>
</template>

<style scoped>
.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
}
.section-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.section-icon {
  color: var(--primary);
  display: inline-flex;
}
.section-title {
  font-size: 19px;
  font-weight: 700;
  letter-spacing: 0.2px;
}
.section-subtitle {
  font-size: 12px;
  color: var(--text-3);
  padding-top: 4px;
}
.section-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
}
.section-more {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  font-size: 13px;
  color: var(--text-2);
  transition: color 0.16s var(--ease);
}
.section-more:hover {
  color: var(--primary);
}
</style>
