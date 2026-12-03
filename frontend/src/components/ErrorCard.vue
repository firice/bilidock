<script setup>

import AppIcon from './AppIcon.vue'

defineProps({
  title: { type: String, default: '加载失败' },
  message: { type: String, default: '' },
  retrying: { type: Boolean, default: false }
})
defineEmits(['retry'])
</script>

<template>
  <div class="error-card card" role="alert">
    <div class="error-icon">
      <AppIcon name="alert" :size="24" />
    </div>
    <div class="error-body">
      <p class="error-title">{{ title }}</p>
      <p class="error-message">{{ message || '请求后端接口时发生错误，请稍后重试。' }}</p>
    </div>
    <button class="btn btn-sm" type="button" :disabled="retrying" @click="$emit('retry')">
      <span v-if="retrying" class="spinner" style="width: 14px; height: 14px" />
      <AppIcon v-else name="refresh" :size="14" />
      重试
    </button>
  </div>
</template>

<style scoped>
.error-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 18px 20px;
  border-color: rgba(248, 113, 113, 0.22);
  background: linear-gradient(180deg, rgba(248, 113, 113, 0.06), transparent);
}
.error-icon {
  width: 42px;
  height: 42px;
  flex: none;
  border-radius: 50%;
  background: rgba(248, 113, 113, 0.12);
  color: #fca5a5;
  display: flex;
  align-items: center;
  justify-content: center;
}
.error-body {
  flex: 1;
  min-width: 0;
}
.error-title {
  font-weight: 600;
  margin-bottom: 2px;
}
.error-message {
  color: var(--text-2);
  font-size: 13px;
  word-break: break-word;
}
</style>
