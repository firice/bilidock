<script setup>

import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  hasMore: { type: Boolean, default: true },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
  manual: { type: Boolean, default: false }
})
const emit = defineEmits(['load'])
const el = ref(null)
let observer = null
let isIntersecting = false

function trigger(force = false) {
  if (props.disabled || props.loading || !props.hasMore || (props.error && !force)) return
  emit('load')
}

function observe() {
  if (!el.value || typeof IntersectionObserver === 'undefined') return
  observer = new IntersectionObserver(
    (entries) => {
      isIntersecting = entries.some((entry) => entry.isIntersecting)
      if (isIntersecting) trigger()
    },
    { rootMargin: '240px 0px' }
  )
  observer.observe(el.value)
}

onMounted(() => {
  if (!props.manual) observe()
})
onBeforeUnmount(() => {
  if (observer) observer.disconnect()
})
watch(el, () => {
  if (observer) observer.disconnect()
  isIntersecting = false
  if (!props.manual) observe()
})
watch(
  () => [props.loading, props.hasMore, props.disabled],
  () => {
    if (isIntersecting) trigger()
  }
)
</script>

<template>
  <div ref="el" class="sentinel">
    <div v-if="loading" class="sentinel-loading">
      <span class="spinner" />
      <span>加载中…</span>
    </div>
    <template v-else-if="error">
      <p class="sentinel-error">{{ error }}</p>
      <button class="btn btn-sm" type="button" @click="trigger(true)">重新加载</button>
    </template>
    <button v-else-if="hasMore" class="btn btn-sm btn-ghost" type="button" @click="trigger">
      加载更多
      <AppIcon name="chevronDown" :size="14" />
    </button>
    <p v-else-if="!disabled" class="sentinel-end">没有更多了</p>
  </div>
</template>

<style scoped>
.sentinel {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 26px 0 8px;
  min-height: 44px;
}
.sentinel-loading {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--text-2);
  font-size: 13px;
}
.sentinel-error {
  color: #fca5a5;
  font-size: 13px;
}
.sentinel-end {
  color: var(--text-3);
  font-size: 12px;
}
</style>
