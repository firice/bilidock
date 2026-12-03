<script setup>

import AppIcon from './AppIcon.vue'
import { removeToast, store } from '../store'

const icons = { success: 'check', error: 'alert', warning: 'alert', info: 'info' }

function handleAction(item) {
  if (item.action && typeof item.action.run === 'function') item.action.run()
  removeToast(item.id)
}
</script>

<template>
  <div class="toast-host" role="status" aria-live="polite">
    <TransitionGroup name="toast">
      <div
        v-for="item in store.toasts"
        :key="item.id"
        class="toast"
        :class="'toast-' + item.type"
      >
        <AppIcon :name="icons[item.type] || 'info'" :size="18" class="toast-icon" />
        <span class="toast-message">{{ item.message }}</span>
        <button v-if="item.action" class="toast-action" type="button" @click="handleAction(item)">
          {{ item.action.label }}
        </button>
        <button class="toast-close" type="button" aria-label="关闭提示" @click="removeToast(item.id)">
          <AppIcon name="close" :size="13" />
        </button>
      </div>
    </TransitionGroup>
  </div>
</template>

<style scoped>
.toast-host {
  position: fixed;
  left: 50%;
  bottom: 28px;
  transform: translateX(-50%);
  z-index: 300;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  width: max-content;
  max-width: min(440px, calc(100vw - 32px));
  pointer-events: none;
}

.toast {
  pointer-events: auto;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 46px;
  padding: 10px 12px 10px 14px;
  border-radius: var(--radius);
  background: var(--material-thick);
  backdrop-filter: blur(30px) saturate(180%);
  -webkit-backdrop-filter: blur(30px) saturate(180%);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-lift);
  color: var(--text);
  font-size: var(--fs-footnote);
  line-height: 1.5;
  max-width: 100%;
}

.toast-icon {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  color: var(--blue);
  background: var(--blue-soft);
}
.toast-success .toast-icon {
  color: var(--green);
  background: var(--green-soft);
}
.toast-error .toast-icon {
  color: var(--red);
  background: var(--red-soft);
}
.toast-warning .toast-icon {
  color: var(--orange);
  background: rgba(255, 159, 10, 0.16);
}

.toast-message {
  flex: 1;
  word-break: break-word;
  font-weight: 500;
}

.toast-action {
  flex: none;
  padding: 0 4px;
  color: var(--primary-strong);
  font-size: var(--fs-caption);
  font-weight: 620;
  white-space: nowrap;
}

.toast-close {
  flex: none;
  width: 22px;
  height: 22px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  color: var(--text-3);
  transition: background var(--dur) var(--ease), color var(--dur) var(--ease);
}
.toast-close:hover {
  background: var(--bg-hover);
  color: var(--text);
}

.toast-enter-active,
.toast-leave-active {
  transition: opacity 0.26s var(--ease), transform 0.26s var(--ease);
}
.toast-enter-from {
  opacity: 0;
  transform: translateY(14px) scale(0.96);
}
.toast-leave-to {
  opacity: 0;
  transform: translateY(8px) scale(0.98);
}

@media (max-width: 767px) {
  .toast-host {
    bottom: 20px;
    max-width: calc(100vw - 24px);
  }
}
</style>
