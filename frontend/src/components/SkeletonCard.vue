<script setup>

defineProps({
  count: { type: Number, default: 8 },
  layout: { type: String, default: 'grid' }
})
</script>

<template>
  <div class="skeleton-grid" :class="layout" aria-hidden="true">
    <div v-for="i in count" :key="i" class="skeleton-card">
      <div class="skeleton skeleton-cover" />
      <div class="skeleton skeleton-line" style="width: 92%" />
      <div class="skeleton skeleton-line" style="width: 64%" />
      <div class="skeleton skeleton-line" style="width: 40%" />
    </div>
  </div>
</template>

<style scoped>
.skeleton-grid {
  display: grid;
  gap: 20px;
}
.skeleton-grid.grid {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.skeleton-grid.row {
  grid-template-columns: 1fr;
  gap: 14px;
}
.skeleton-card {
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.skeleton-cover {
  aspect-ratio: 16 / 9;
  border-radius: var(--radius);
}
.skeleton-line {
  height: 12px;
}

@media (max-width: 1199px) {
  .skeleton-grid.grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 767px) {
  .skeleton-grid.grid {
    grid-template-columns: 1fr;
  }
}
</style>
