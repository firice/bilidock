<script setup>

import { computed, ref, watch } from 'vue'

const props = defineProps({
  src: { type: String, default: '' },
  name: { type: String, default: '' },
  size: { type: Number, default: 40 },
  alt: { type: String, default: '' }
})
const failed = ref(false)
watch(
  () => props.src,
  () => {
    failed.value = false
  }
)
const showImage = computed(() => Boolean(props.src) && !failed.value)
const initial = computed(() => (props.name || '?').trim().slice(0, 1).toUpperCase())
const style = computed(() => ({ width: props.size + 'px', height: props.size + 'px', fontSize: Math.max(12, props.size * 0.4) + 'px' }))
</script>

<template>
  <span class="user-avatar" :style="style" :title="name">
    <img
      v-if="showImage"
      :src="src"
      :alt="alt || name || '头像'"
      loading="lazy"
      @error="failed = true"
    />
    <span v-else class="avatar-fallback">{{ initial }}</span>
  </span>
</template>

<style scoped>
.user-avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: none;
  border-radius: 50%;
  overflow: hidden;
  background: linear-gradient(135deg, #fb7299, #6d5bd0);
  color: #fff;
  font-weight: 600;
  user-select: none;
}
.user-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.avatar-fallback {
  line-height: 1;
}
</style>
