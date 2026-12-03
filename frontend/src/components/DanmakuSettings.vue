<script setup>

const props = defineProps({
  prefs: { type: Object, required: true }
})
const emit = defineEmits(['change'])

function update(key, value) {
  emit('change', { [key]: value })
}

const percent = (value) => Math.round(Number(value) * 100) + '%'
</script>

<template>
  <div class="danmaku-settings">
    <div class="setting-row">
      <div class="setting-label">
        <span>弹幕开关</span>
        <small>关闭后播放器内不再渲染弹幕</small>
      </div>
      <button
        class="switch"
        type="button"
        role="switch"
        :aria-checked="prefs.danmaku ? 'true' : 'false'"
        aria-label="弹幕开关"
        @click="update('danmaku', !prefs.danmaku)"
      />
    </div>

    <label class="setting-row">
      <div class="setting-label">
        <span>不透明度</span>
        <small>{{ percent(prefs.danmakuOpacity) }}</small>
      </div>
      <input
        class="range"
        type="range"
        min="0.1"
        max="1"
        step="0.05"
        :value="prefs.danmakuOpacity"
        aria-label="弹幕不透明度"
        @input="update('danmakuOpacity', Number($event.target.value))"
      />
    </label>

    <label class="setting-row">
      <div class="setting-label">
        <span>字号</span>
        <small>{{ prefs.danmakuFontSize }} px</small>
      </div>
      <input
        class="range"
        type="range"
        min="12"
        max="48"
        step="1"
        :value="prefs.danmakuFontSize"
        aria-label="弹幕字号"
        @input="update('danmakuFontSize', Number($event.target.value))"
      />
    </label>

    <label class="setting-row">
      <div class="setting-label">
        <span>速度</span>
        <small>{{ Number(prefs.danmakuSpeed).toFixed(1) }}×</small>
      </div>
      <input
        class="range"
        type="range"
        min="0.5"
        max="2"
        step="0.1"
        :value="prefs.danmakuSpeed"
        aria-label="弹幕速度"
        @input="update('danmakuSpeed', Number($event.target.value))"
      />
    </label>

    <label class="setting-row">
      <div class="setting-label">
        <span>显示区域</span>
        <small>屏幕高度的 {{ percent(prefs.danmakuArea) }}</small>
      </div>
      <input
        class="range"
        type="range"
        min="0.2"
        max="1"
        step="0.1"
        :value="prefs.danmakuArea"
        aria-label="弹幕显示区域"
        @input="update('danmakuArea', Number($event.target.value))"
      />
    </label>

    <p class="danmaku-hint">设置会保存在服务器（PUT /api/settings），全端同步。</p>
  </div>
</template>

<style scoped>
.danmaku-settings {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.setting-row {
  display: flex;
  align-items: center;
  gap: 18px;
  padding: 12px 4px;
  border-bottom: 1px solid var(--border);
}
.setting-row:last-of-type {
  border-bottom: none;
}
.setting-label {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: 13px;
}
.setting-label small {
  font-size: 11.5px;
  color: var(--text-3);
}
.setting-row .range {
  flex: 0 0 46%;
  max-width: 220px;
}
.danmaku-hint {
  font-size: 11.5px;
  color: var(--text-3);
  padding: 8px 4px 0;
}
@media (max-width: 520px) {
  .setting-row {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }
  .setting-row .range {
    flex: none;
    max-width: none;
  }
}
</style>
