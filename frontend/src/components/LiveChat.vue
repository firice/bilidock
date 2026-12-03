<script setup>

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { toast } from '../store'

const props = defineProps({
  roomId: { type: [Number, String], required: true }
})

const messages = ref([])
const connected = ref(false)
const error = ref('')
const onlineText = ref('')
const hideEnter = ref(localStorage.getItem('bilidock.hideEnter') === '1')
const listEl = ref(null)
const paused = ref(false)
let socket = null
let retry = 0
let retryTimer = null

function wsUrl() {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return protocol + '//' + window.location.host + '/ws/live/' + encodeURIComponent(String(props.roomId))
}

function connect() {
  close()
  error.value = ''
  try {
    socket = new WebSocket(wsUrl())
  } catch (err) {
    error.value = '无法建立 WebSocket 连接'
    return
  }
  socket.onopen = () => {
    connected.value = true
    retry = 0
  }
  socket.onmessage = (event) => {
    let data = null
    try {
      data = JSON.parse(event.data)
    } catch {
      return
    }
    handle(data)
  }
  socket.onerror = () => {
    error.value = '弹幕连接异常'
  }
  socket.onclose = () => {
    connected.value = false
    if (retry < 5) {
      retry += 1
      if (retryTimer) clearTimeout(retryTimer)
      retryTimer = setTimeout(() => {
        retryTimer = null
        connect()
      }, 2000 * retry)
    }
  }
}

function handle(data) {
  if (!data || !data.type) return
  if (data.type === 'connected') {
    connected.value = true
    return
  }
  if (data.type === 'error') {
    error.value = data.message || '弹幕服务异常'
    return
  }
  if (data.type === 'online') {
    if (data.text) onlineText.value = String(data.text)
    return
  }
  if (data.type === 'enter') {
    if (hideEnter.value) return
    if (messages.value.length > 200) return
  }
  messages.value.push({ ...data, key: Date.now() + '-' + Math.random().toString(36).slice(2, 7) })
  if (messages.value.length > 300) messages.value.splice(0, messages.value.length - 300)
  scrollToBottom()
}

function scrollToBottom() {
  if (paused.value) return
  nextTick(() => {
    if (listEl.value) listEl.value.scrollTop = listEl.value.scrollHeight
  })
}

function close() {
  if (retryTimer) {
    clearTimeout(retryTimer)
    retryTimer = null
  }
  if (socket) {
    socket.onclose = null
    try {
      socket.close()
    } catch {

    }
    socket = null
  }
  connected.value = false
}

function colorOf(item) {
  const value = Number(item.color) || 16777215
  if (value === 16777215) return 'var(--text)'
  return '#' + value.toString(16).padStart(6, '0')
}

function toggleEnter() {
  hideEnter.value = !hideEnter.value
  localStorage.setItem('bilidock.hideEnter', hideEnter.value ? '1' : '0')
  if (hideEnter.value) messages.value = messages.value.filter((item) => item.type !== 'enter')
}

const count = computed(() => messages.value.length)

const idleLong = ref(false)
let idleTimer = null
function armIdleTimer() {
  idleLong.value = false
  if (idleTimer) clearTimeout(idleTimer)
  idleTimer = setTimeout(() => {
    idleLong.value = messages.value.length === 0
  }, 12000)
}
watch(connected, (value) => {
  if (value) armIdleTimer()
})
const emptyHint = computed(() => {
  if (idleLong.value) {
    return onlineText.value
      ? '上游没有推送任何弹幕（该直播间可能关闭了弹幕）。当前' + onlineText.value
      : '上游没有推送任何弹幕（该直播间可能关闭了弹幕）'
  }
  return '等待弹幕…（B 站未开播或尚未有人发言时可能没有消息）'
})

onMounted(connect)
watch(() => props.roomId, connect)
onBeforeUnmount(() => {
  if (idleTimer) clearTimeout(idleTimer)
  close()
})
</script>

<template>
  <section class="live-chat card">
    <header class="chat-head">
      <span class="chat-title">
        <AppIcon name="danmaku" :size="15" />实时弹幕
      </span>
      <span class="chat-tools">
        <span v-if="onlineText" class="chat-online">{{ onlineText }}</span>
        <button
          class="chat-toggle"
          type="button"
          :title="hideEnter ? '显示进房消息' : '隐藏进房消息'"
          @click="toggleEnter"
        >
          {{ hideEnter ? '进房消息已隐藏' : '隐藏进房消息' }}
        </button>
        <span class="chat-status" :class="{ on: connected }">
          {{ connected ? '已连接' : '连接中…' }}
        </span>
      </span>
    </header>
    <p v-if="error" class="chat-error">{{ error }}</p>
    <div ref="listEl" class="chat-list" @scroll="paused = listEl.scrollHeight - listEl.scrollTop - listEl.clientHeight > 40">
      <p v-if="!count" class="chat-empty muted small">{{ emptyHint }}</p>
      <div v-for="item in messages" :key="item.key" class="chat-item" :class="item.type">
        <template v-if="item.type === 'danmaku'">
          <span class="chat-user">{{ item.user }}</span>
          <span class="chat-text" :style="{ color: colorOf(item) }">{{ item.text }}</span>
        </template>
        <template v-else-if="item.type === 'superchat'">
          <span class="chat-tag sc">SC ¥{{ item.price }}</span>
          <span class="chat-user">{{ item.user }}</span>
          <span class="chat-text">{{ item.text }}</span>
        </template>
        <template v-else-if="item.type === 'gift'">
          <span class="chat-tag gift">礼物</span>
          <span class="chat-user">{{ item.user }}</span>
          <span class="chat-text">{{ item.text }}</span>
        </template>
        <template v-else>
          <AppIcon name="user" :size="12" class="chat-enter-icon" />
          <span class="chat-text weak">{{ item.text }}</span>
        </template>
      </div>
    </div>
    <footer class="chat-foot">
      <span class="muted small">{{ count }} 条</span>
      <button class="btn btn-sm btn-ghost" type="button" @click="connect">重连</button>
    </footer>
  </section>
</template>

<style scoped>
.live-chat {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 360px;
  overflow: hidden;
}
.chat-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 14px;
  border-bottom: 1px solid var(--border);
}
.chat-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
}
.chat-tools {
  display: flex;
  align-items: center;
  gap: 10px;
}
.chat-online {
  font-size: 11px;
  color: var(--text-weak);
}
.chat-toggle {
  border: 0;
  background: transparent;
  color: var(--text-2);
  font-size: 11px;
  cursor: pointer;
  padding: 2px 6px;
  border-radius: 6px;
}
.chat-toggle:hover {
  background: var(--bg-soft);
  color: var(--text);
}
.chat-enter-icon {
  color: var(--text-weak);
  margin-right: 4px;
}
.chat-status {
  font-size: 11px;
  color: var(--text-weak);
}
.chat-status.on {
  color: #4ade80;
}
.chat-list {
  flex: 1;
  overflow-y: auto;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
  min-height: 240px;
}
.chat-item {
  line-height: 1.5;
  word-break: break-word;
}
.chat-user {
  color: var(--brand-blue);
  margin-right: 6px;
  font-size: 12px;
}
.chat-tag {
  display: inline-block;
  margin-right: 6px;
  padding: 0 5px;
  border-radius: 4px;
  font-size: 10px;
  background: rgba(251, 114, 153, 0.16);
  color: #f9a8c4;
}
.chat-tag.sc {
  background: rgba(255, 180, 0, 0.18);
  color: #fbbf24;
}
.chat-error {
  margin: 8px 12px 0;
  font-size: 12px;
  color: #fca5a5;
}
.chat-empty {
  margin: 20px 0;
  text-align: center;
}
.chat-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 12px;
  border-top: 1px solid var(--border);
}
</style>
