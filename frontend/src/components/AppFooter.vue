<script setup>

import { computed } from 'vue'
import AppIcon from './AppIcon.vue'
import { store } from '../store'

const version = computed(() => (store.health && store.health.version) || (store.settings && store.settings.version) || '')
const ffmpegOk = computed(() => Boolean(store.health && store.health.ffmpeg))
const asr = computed(() => (store.health && store.health.asr) || null)
</script>

<template>
  <footer class="app-footer">
    <div class="footer-inner">
      <p class="footer-brand">
        BiliDock
        <span v-if="version" class="footer-version">v{{ version }}</span>
      </p>
      <p class="footer-note">BiliDock · 自托管的 B 站 Web 客户端 · 仅供个人学习使用</p>
      <div class="footer-status">
        <span class="status-item" :class="{ ok: store.health, bad: !store.health }">
          <AppIcon name="dot" :size="10" />
          {{ store.health ? '后端已连接' : '后端未连接' }}
        </span>
        <span v-if="store.health" class="status-item" :class="{ ok: ffmpegOk, bad: !ffmpegOk }">
          ffmpeg {{ ffmpegOk ? '可用' : '缺失' }}
        </span>
        <span v-if="asr" class="status-item" :class="{ ok: asr.available, bad: !asr.available }">
          ASR {{ asr.available ? asr.provider : '不可用' }}
        </span>
      </div>
    </div>
  </footer>
</template>

<style scoped>
.app-footer {
  border-top: 1px solid var(--border);
  background: transparent;
  margin-top: 24px;
}
.footer-inner {
  max-width: var(--max-width);
  margin: 0 auto;
  padding: 26px 32px 34px;
  display: flex;
  align-items: center;
  gap: 18px;
  flex-wrap: wrap;
  color: var(--text-3);
  font-size: var(--fs-caption);
}
.footer-brand {
  font-weight: 620;
  color: var(--text-2);
  font-size: var(--fs-footnote);
  letter-spacing: -0.01em;
}
.footer-version {
  font-weight: 400;
  color: var(--text-3);
  margin-left: 5px;
  font-variant-numeric: tabular-nums;
}
.footer-note {
  flex: 1;
  min-width: 200px;
}
.footer-status {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}
.status-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.status-item.ok {
  color: var(--green);
}
.status-item.bad {
  color: var(--red);
}
@media (max-width: 767px) {
  .footer-inner {
    padding: 20px 16px 28px;
    gap: 8px;
  }
}
</style>
