<script setup>

import { computed } from 'vue'
import AppIcon from './AppIcon.vue'

const props = defineProps({
  page: { type: Number, default: 1 },
  totalPages: { type: Number, default: 0 },
  loading: { type: Boolean, default: false }
})
const emit = defineEmits(['update:page'])

const pages = computed(() => {
  const total = props.totalPages
  const current = props.page
  if (!total || total <= 1) return []
  const set = new Set([1, total, current - 1, current, current + 1])
  const list = [...set].filter((n) => n >= 1 && n <= total).sort((a, b) => a - b)
  const out = []
  let prev = 0
  for (const n of list) {
    if (prev && n - prev > 1) out.push('...')
    out.push(n)
    prev = n
  }
  return out
})

function go(target) {
  if (props.loading) return
  if (target < 1 || (props.totalPages && target > props.totalPages) || target === props.page) return
  emit('update:page', target)
}
</script>

<template>
  <nav v-if="totalPages > 1" class="pagination" aria-label="分页">
    <button class="page-btn" type="button" :disabled="page <= 1 || loading" @click="go(page - 1)">
      <AppIcon name="chevronLeft" :size="15" />
      上一页
    </button>
    <template v-for="(item, index) in pages" :key="index">
      <span v-if="item === '...'" class="page-dots">…</span>
      <button
        v-else
        class="page-number"
        :class="{ active: item === page }"
        type="button"
        :aria-current="item === page ? 'page' : undefined"
        :disabled="loading"
        @click="go(item)"
      >
        {{ item }}
      </button>
    </template>
    <button
      class="page-btn"
      type="button"
      :disabled="(totalPages && page >= totalPages) || loading"
      @click="go(page + 1)"
    >
      下一页
      <AppIcon name="chevronRight" :size="15" />
    </button>
  </nav>
</template>

<style scoped>
.pagination {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 28px 0 4px;
  flex-wrap: wrap;
}
.page-btn,
.page-number {
  height: 34px;
  min-width: 34px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-2);
  font-size: 13px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 2px;
  transition: all 0.16s var(--ease);
}
.page-btn:hover:not(:disabled),
.page-number:hover:not(:disabled) {
  color: var(--text);
  border-color: var(--border-strong);
  background: var(--bg-hover);
}
.page-number.active {
  background: var(--primary);
  border-color: transparent;
  color: #fff;
  font-weight: 600;
}
.page-btn:disabled,
.page-number:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.page-dots {
  color: var(--text-3);
  padding: 0 2px;
}
</style>
