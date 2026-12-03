<script setup>

import { onBeforeUnmount, onMounted, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { closeLightbox, lightbox } from '../store'

function onKeydown(event) {
  if (event.key === 'Escape' && lightbox.value) closeLightbox()
}

onMounted(() => window.addEventListener('keydown', onKeydown))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  document.body.style.overflow = ''
})

watch(
  () => lightbox.value,
  (value) => {
    document.body.style.overflow = value ? 'hidden' : ''
  }
)
</script>

<template>
  <Transition name="lb">
    <div v-if="lightbox" class="lightbox" role="dialog" aria-modal="true" @click.self="closeLightbox">
      <div class="lb-stage" @click.self="closeLightbox">
        <img :src="lightbox.src" :alt="lightbox.alt" />
      </div>
      <div class="lb-bar">
        <span class="lb-hint">{{ lightbox.alt }}</span>
        <a class="btn btn-sm" :href="lightbox.src" target="_blank" rel="noreferrer">查看原图</a>
        <button class="btn btn-sm btn-primary" type="button" @click="closeLightbox">
          <AppIcon name="close" :size="14" /> 关闭
        </button>
      </div>
    </div>
  </Transition>
</template>

<style scoped>
.lightbox {
  position: fixed;
  inset: 0;
  z-index: 300;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 16px;
  padding: 40px 32px 24px;
  background: rgba(0, 0, 0, 0.82);
  backdrop-filter: blur(18px) saturate(140%);
  -webkit-backdrop-filter: blur(18px) saturate(140%);
}
.lb-stage {
  flex: 1;
  min-height: 0;
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}
.lb-stage img {
  max-width: 100%;
  max-height: 100%;
  border-radius: var(--radius-lg);
  box-shadow: 0 30px 90px -30px rgba(0, 0, 0, 0.95), 0 0 0 1px rgba(255, 255, 255, 0.09);
  object-fit: contain;
  background: #000;
}
.lb-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px 8px 16px;
  border-radius: var(--radius-pill);
  background: var(--material-thick);
  box-shadow: 0 0 0 1px var(--border);
}
.lb-hint {
  max-width: 46vw;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-footnote);
  color: var(--text-2);
}
.lb-enter-active,
.lb-leave-active {
  transition: opacity 0.2s var(--ease);
}
.lb-enter-from,
.lb-leave-to {
  opacity: 0;
}
.lb-enter-active .lb-stage img {
  animation: lb-in 0.28s var(--ease);
}
@keyframes lb-in {
  from {
    transform: scale(0.94);
    opacity: 0;
  }
}
@media (max-width: 640px) {
  .lightbox {
    padding: 16px 12px 12px;
  }
  .lb-hint {
    display: none;
  }
}
</style>
