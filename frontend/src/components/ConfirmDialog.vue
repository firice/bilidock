<script setup>

defineProps({
  open: { type: Boolean, default: false },
  title: { type: String, default: '确认操作' },
  message: { type: String, default: '' },
  confirmText: { type: String, default: '确定' },
  cancelText: { type: String, default: '取消' },
  danger: { type: Boolean, default: false }
})
const emit = defineEmits(['confirm', 'cancel'])
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="confirm-mask" @click.self="emit('cancel')">
        <div class="confirm-box" role="dialog" aria-modal="true" :aria-label="title">
          <h3>{{ title }}</h3>
          <p>{{ message }}</p>
          <div class="confirm-actions">
            <button class="btn btn-sm" type="button" @click="emit('cancel')">{{ cancelText }}</button>
            <button
              class="btn btn-sm"
              :class="danger ? 'btn-danger' : 'btn-primary'"
              type="button"
              @click="emit('confirm')"
            >
              {{ confirmText }}
            </button>
          </div>
        </div>
    </div>
  </Teleport>
</template>

<style scoped>
.confirm-mask {
  position: fixed;
  inset: 0;
  z-index: 200;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(0, 0, 0, 0.5);
  backdrop-filter: blur(8px) saturate(140%);
  -webkit-backdrop-filter: blur(8px) saturate(140%);
  animation: mask-in 0.2s var(--ease);
}
@keyframes mask-in {
  from {
    opacity: 0;
  }
}
.confirm-box {
  width: min(400px, 100%);
  padding: 24px;
  border-radius: var(--radius-xl);
  background: var(--material-thick);
  backdrop-filter: blur(30px) saturate(180%);
  -webkit-backdrop-filter: blur(30px) saturate(180%);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-lift);
  animation: box-in 0.26s var(--ease);
}
@keyframes box-in {
  from {
    opacity: 0;
    transform: scale(0.94) translateY(8px);
  }
}
.confirm-box h3 {
  margin: 0 0 10px;
  font-size: var(--fs-headline);
  font-weight: 650;
  letter-spacing: -0.022em;
  text-align: center;
}
.confirm-box p {
  margin: 0 0 22px;
  font-size: var(--fs-footnote);
  line-height: 1.6;
  color: var(--text-2);
  word-break: break-word;
  text-align: center;
}
.confirm-actions {
  display: flex;
  gap: 10px;
}
.confirm-actions .btn {
  flex: 1;
  height: 38px;
  font-size: var(--fs-callout);
  font-weight: 600;
}
</style>
