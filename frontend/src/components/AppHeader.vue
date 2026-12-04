<script setup>

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from './AppIcon.vue'
import UserAvatar from './UserAvatar.vue'
import { api, isAborted } from '../api'
import { store, toast } from '../store'
import { formatCount } from '../utils/format'

const router = useRouter()
const route = useRoute()

const navItems = [
  { label: '首页', icon: 'home', to: { name: 'home' } },
  { label: '热门', icon: 'fire', to: { name: 'home', query: { tab: 'popular' } } },
  { label: '排行榜', icon: 'ranking', to: { name: 'home', query: { tab: 'ranking' } } },
  { label: '直播', icon: 'live', to: { name: 'live-list' } },
  { label: '收藏', icon: 'star', to: { name: 'favorites' } },
  { label: '历史', icon: 'history', to: { name: 'history' } },
  { label: '新番', icon: 'clock', to: { name: 'timeline' } },
  { label: 'AI 转写', icon: 'sparkles', to: { name: 'asr' } },
  { label: '下载', icon: 'download', to: { name: 'downloads' } },
  { label: '播放列表', icon: 'playlist', to: { name: 'playlist-queue' } }
]

const keyword = ref('')
const suggestions = ref([])
const suggestOpen = ref(false)
const suggestLoading = ref(false)
const inputEl = ref(null)
const searchShell = ref(null)
const menuOpen = ref(false)
const scrolled = ref(false)
let debounceTimer = null
let suggestController = null

const isHome = computed(() => route.name === 'home')

function navActive(item) {
  if (item.to.name === 'home') {
    if (!isHome.value) return false
    const tab = route.query.tab || 'recommend'
    if (item.label === '首页') return tab === 'recommend'
    if (item.label === '热门') return tab === 'popular'
    if (item.label === '排行榜') return tab === 'ranking'
    return false
  }
  if (item.to.name === 'live-list') return route.name === 'live-list' || route.name === 'live-room'
  return route.name === item.to.name
}

function looksLikeLink(text) {
  const value = String(text || '').trim()
  if (!value) return false
  return (
    /^https?:\/\//i.test(value) ||
    /bilibili\.com|b23\.tv|bili2233\.cn/i.test(value) ||
    /BV[0-9A-Za-z]{10}/.test(value) ||
    /^av\d+$/i.test(value)
  )
}

async function fetchSuggest(term) {
  if (suggestController) suggestController.abort()
  suggestController = new AbortController()
  suggestLoading.value = true
  try {
    const data = await api.searchSuggest(term, { signal: suggestController.signal })
    suggestions.value = (data.items || []).slice(0, 8)
    suggestOpen.value = true
  } catch (err) {
    if (!isAborted(err)) suggestions.value = []
  } finally {
    suggestLoading.value = false
  }
}

watch(keyword, (value) => {
  clearTimeout(debounceTimer)
  const term = value.trim()
  if (!term) {
    suggestions.value = []
    suggestOpen.value = false
    return
  }
  debounceTimer = setTimeout(() => fetchSuggest(term), 250)
})

watch(
  () => route.query.q,
  (value) => {
    if (typeof value === 'string' && value && value !== keyword.value) keyword.value = value
  }
)

function closeSuggest() {
  suggestOpen.value = false
}

function onInputFocus() {
  if (suggestions.value.length) suggestOpen.value = true
}

function fillSuggestion(text) {
  keyword.value = text
  suggestions.value = []
  closeSuggest()
  nextTick(() => {
    if (inputEl.value) inputEl.value.blur()
  })
  submit()
}

async function submit() {
  const text = keyword.value.trim()
  if (!text) return
  closeSuggest()
  if (looksLikeLink(text)) {
    const url = /^https?:\/\//i.test(text) ? text : 'https://' + text
    try {
      const resolved = await api.resolve(url)
      navigateResolved(resolved, text)
      return
    } catch (err) {
      if (!isAborted(err)) {
        toast(`链接解析失败：${err.message}`, 'error')
        router.push({ name: 'search', query: { q: text } })
      }
      return
    }
  }
  router.push({ name: 'search', query: { q: text } })
  if (inputEl.value) inputEl.value.blur()
}

function navigateResolved(resolved, fallbackText) {
  if (!resolved || !resolved.type) {
    router.push({ name: 'search', query: { q: fallbackText } })
    return
  }
  switch (resolved.type) {
    case 'video':
      router.push({
        name: 'video',
        params: { bvid: resolved.bvid },
        query: resolved.page && Number(resolved.page) > 1 ? { p: resolved.page } : {}
      })
      break
    case 'user':
      router.push({ name: 'user', params: { mid: resolved.mid } })
      break
    case 'bangumi':
      if (resolved.seasonId) router.push({ name: 'bangumi', params: { seasonId: resolved.seasonId } })
      else if (resolved.epId) router.push({ name: 'bangumi', params: { seasonId: 'ep:' + resolved.epId } })
      else router.push({ name: 'search', query: { q: fallbackText } })
      break
    case 'live':
      router.push({ name: 'live-room', params: { roomId: resolved.roomId } })
      break
    case 'playlist':
      router.push({
        name: 'playlist',
        params: { kind: resolved.kind, id: resolved.id },
        query: resolved.mid ? { mid: resolved.mid } : {}
      })
      break
    default:
      router.push({ name: 'search', query: { q: fallbackText } })
  }
}

function onPaste(event) {
  const text = (event.clipboardData || window.clipboardData)?.getData('text') || ''
  if (!looksLikeLink(text)) return
  event.preventDefault()
  keyword.value = text.trim()
  suggestions.value = []
  closeSuggest()
  submit()
}

function onDocumentPointerDown(event) {
  if (searchShell.value && !searchShell.value.contains(event.target)) closeSuggest()
}

function onDocumentKeydown(event) {
  if (event.key === 'Escape') {
    closeSuggest()
    menuOpen.value = false
    return
  }
  const target = event.target
  const typing =
    target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)
  if (event.key === '/' && !typing) {
    event.preventDefault()
    if (inputEl.value) inputEl.value.focus()
  }
}

function onScroll() {
  scrolled.value = window.scrollY > 6
}

onMounted(() => {
  document.addEventListener('pointerdown', onDocumentPointerDown)
  document.addEventListener('keydown', onDocumentKeydown)
  window.addEventListener('scroll', onScroll, { passive: true })
  onScroll()
})

onBeforeUnmount(() => {
  clearTimeout(debounceTimer)
  if (suggestController) suggestController.abort()
  document.removeEventListener('pointerdown', onDocumentPointerDown)
  document.removeEventListener('keydown', onDocumentKeydown)
  window.removeEventListener('scroll', onScroll)
})

function goSettings() {
  menuOpen.value = false
  router.push({ name: 'settings' })
}
</script>

<template>
  <header class="app-header" :class="{ scrolled }">
    <div class="header-inner">
      <RouterLink to="/" class="logo" aria-label="BiliDock 首页">
        <span class="logo-mark"><AppIcon name="play" :size="18" /></span>
        <span class="logo-text">BiliDock</span>
      </RouterLink>

      <nav class="main-nav" aria-label="主导航">
        <RouterLink
          v-for="item in navItems"
          :key="item.label"
          :to="item.to"
          class="nav-item"
          :class="{ active: navActive(item) }"
        >
          {{ item.label }}
        </RouterLink>
      </nav>

      <div ref="searchShell" class="search-shell">
        <form class="search-form" role="search" @submit.prevent="submit">
          <AppIcon name="search" :size="17" class="search-icon" />
          <input
            ref="inputEl"
            v-model="keyword"
            class="search-input"
            type="search"
            placeholder="搜索视频 / UP 主，或粘贴 B 站链接"
            aria-label="搜索"
            autocomplete="off"
            @focus="onInputFocus"
            @paste="onPaste"
            @keydown.esc="closeSuggest"
          />
          <button
            v-if="keyword"
            class="search-clear"
            type="button"
            aria-label="清空搜索"
            @click="keyword = ''"
          >
            <AppIcon name="close" :size="13" />
          </button>
          <kbd class="search-kbd">/</kbd>
        </form>

        <Transition name="fade">
          <div v-if="suggestOpen && (suggestLoading || suggestions.length)" class="suggest-panel">
            <div v-if="suggestLoading && !suggestions.length" class="suggest-status">
              <span class="spinner" style="width: 14px; height: 14px" />
              正在联想…
            </div>
            <button
              v-for="item in suggestions"
              :key="item"
              class="suggest-item"
              type="button"
              @click="fillSuggestion(item)"
            >
              <AppIcon name="search" :size="14" />
              <span class="suggest-text">{{ item }}</span>
            </button>
          </div>
        </Transition>
      </div>

      <div class="header-actions">
        <RouterLink v-if="store.loggedIn && store.user" to="/settings" class="account-chip">
          <UserAvatar :src="store.user.avatar" :name="store.user.name" :size="26" />
          <span class="account-name">{{ store.user.name }}</span>
        </RouterLink>
        <RouterLink v-else to="/settings" class="btn btn-sm btn-primary login-btn">
          <AppIcon name="login" :size="14" />
          登录
        </RouterLink>
        <button class="btn-icon" type="button" aria-label="设置" @click="goSettings">
          <AppIcon name="settings" :size="19" />
        </button>
        <button
          class="btn-icon menu-toggle"
          type="button"
          aria-label="打开菜单"
          :aria-expanded="menuOpen"
          @click="menuOpen = !menuOpen"
        >
          <AppIcon :name="menuOpen ? 'close' : 'menu'" :size="20" />
        </button>
      </div>
    </div>

    <Transition name="drawer">
      <div v-if="menuOpen" class="mobile-drawer">
        <RouterLink
          v-for="item in navItems"
          :key="item.label"
          :to="item.to"
          class="drawer-item"
          :class="{ active: navActive(item) }"
          @click="menuOpen = false"
        >
          <AppIcon :name="item.icon" :size="17" />
          {{ item.label }}
        </RouterLink>
        <RouterLink to="/settings" class="drawer-item" @click="menuOpen = false">
          <AppIcon name="settings" :size="17" />
          设置
        </RouterLink>
        <div v-if="store.loggedIn && store.user" class="drawer-account">
          <UserAvatar :src="store.user.avatar" :name="store.user.name" :size="32" />
          <div>
            <p class="drawer-name">{{ store.user.name }}</p>
            <p class="small weak">已登录 · {{ formatCount(store.user.level || 0) }} 级</p>
          </div>
        </div>
      </div>
    </Transition>
  </header>
</template>

<style scoped>
.app-header {
  position: sticky;
  top: 0;
  z-index: 120;
  background: transparent;
  border-bottom: 1px solid transparent;
  transition: background 0.3s var(--ease), border-color 0.3s var(--ease),
    backdrop-filter 0.3s var(--ease), box-shadow 0.3s var(--ease);
}
.app-header.scrolled {
  background: var(--material);
  backdrop-filter: blur(28px) saturate(180%);
  -webkit-backdrop-filter: blur(28px) saturate(180%);
  border-bottom-color: var(--border);
}

.header-inner {
  max-width: var(--max-width);
  height: var(--header-h);
  margin: 0 auto;
  padding: 0 32px;
  display: flex;
  align-items: center;
  gap: 20px;
}

.logo {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: none;
  transition: opacity var(--dur) var(--ease);
}
.logo:hover {
  opacity: 0.82;
}
.logo-mark {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(160deg, #ff5c7d, #ff375f 55%, #d61f47);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.34), 0 4px 12px -4px rgba(255, 55, 95, 0.7);
}
.logo-text {
  font-size: 17px;
  font-weight: 660;
  letter-spacing: -0.028em;
  color: var(--text);
}

.main-nav {
  display: flex;
  align-items: center;
  gap: 2px;
  flex: none;
  padding: 3px;
  border-radius: var(--radius-pill);
  background: rgba(118, 118, 128, 0.14);
}
[data-theme='light'] .main-nav {
  background: rgba(118, 118, 128, 0.1);
}
.nav-item {
  height: 30px;
  padding: 0 13px;
  border-radius: var(--radius-pill);
  font-size: var(--fs-footnote);
  font-weight: 540;
  color: var(--text-2);
  display: inline-flex;
  align-items: center;
  transition: color var(--dur) var(--ease), background var(--dur) var(--ease);
  white-space: nowrap;
}
.nav-item:hover {
  color: var(--text);
}
.nav-item.active {
  color: var(--text);
  font-weight: 620;
  background: rgba(255, 255, 255, 0.14);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.16);
}
[data-theme='light'] .nav-item.active {
  background: #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
}

.search-shell {
  position: relative;
  flex: 1;
  max-width: 460px;
  margin: 0 auto;
}
.search-form {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 10px 0 13px;
  border-radius: var(--radius-pill);
  background: rgba(118, 118, 128, 0.16);
  border: 1px solid transparent;
  transition: background 0.2s var(--ease), box-shadow 0.2s var(--ease);
}
[data-theme='light'] .search-form {
  background: rgba(118, 118, 128, 0.1);
}
.search-form:hover {
  background: rgba(118, 118, 128, 0.22);
}
.search-form:focus-within {
  background: rgba(118, 118, 128, 0.18);
  box-shadow: 0 0 0 3.5px var(--primary-ring);
}
.search-icon {
  color: var(--text-3);
}
.search-input {
  flex: 1;
  min-width: 0;
  height: 100%;
  background: transparent;
  border: none;
  outline: none;
  font-size: var(--fs-footnote);
}
.search-input::placeholder {
  color: var(--text-3);
}
.search-input::-webkit-search-cancel-button {
  display: none;
}
.search-clear {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--text-3);
  background: rgba(120, 120, 128, 0.28);
  transition: color var(--dur) var(--ease), background var(--dur) var(--ease);
}
.search-clear:hover {
  color: var(--text);
  background: rgba(120, 120, 128, 0.42);
}
.search-kbd {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-3);
  border-radius: 5px;
  padding: 1px 5px;
  line-height: 15px;
  font-family: var(--font-mono);
  background: rgba(120, 120, 128, 0.2);
}

.suggest-panel {
  position: absolute;
  top: calc(100% + 10px);
  left: 0;
  right: 0;
  z-index: 60;
  padding: 6px;
  border-radius: var(--radius);
  background: var(--material-thick);
  backdrop-filter: blur(28px) saturate(180%);
  -webkit-backdrop-filter: blur(28px) saturate(180%);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-lift);
  max-height: 380px;
  overflow-y: auto;
}
.suggest-item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 11px;
  border-radius: 9px;
  color: var(--text-2);
  font-size: var(--fs-footnote);
  text-align: left;
  transition: background var(--dur) var(--ease), color var(--dur) var(--ease);
}
.suggest-item:hover {
  background: var(--bg-hover);
  color: var(--text);
}
.suggest-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.suggest-status {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 11px;
  color: var(--text-3);
  font-size: var(--fs-caption);
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex: none;
}
.account-chip {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 32px;
  padding: 0 11px 0 4px;
  border-radius: var(--radius-pill);
  background: var(--bg-hover);
  transition: background var(--dur) var(--ease);
}
.account-chip:hover {
  background: rgba(255, 255, 255, 0.11);
}
[data-theme='light'] .account-chip:hover {
  background: rgba(120, 120, 128, 0.18);
}
.account-name {
  font-size: var(--fs-caption);
  font-weight: 550;
  color: var(--text-2);
  max-width: 96px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.login-btn {
  gap: 6px;
  font-weight: 600;
}
.menu-toggle {
  display: none;
}

.mobile-drawer {
  display: none;
}

@media (max-width: 1180px) {
  .nav-item {
    padding: 0 10px;
  }
  .header-inner {
    gap: 14px;
    padding: 0 22px;
  }
}

@media (max-width: 1024px) {
  .main-nav {
    display: none;
  }
  .menu-toggle {
    display: inline-flex;
  }
  .mobile-drawer {
    display: flex;
    flex-direction: column;
    padding: 8px 16px 18px;
    gap: 2px;
    background: var(--material-thick);
    backdrop-filter: blur(28px) saturate(180%);
    -webkit-backdrop-filter: blur(28px) saturate(180%);
    border-bottom: 1px solid var(--border);
    box-shadow: var(--shadow);
  }
  .drawer-item {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 12px 12px;
    border-radius: 10px;
    color: var(--text-2);
    font-size: var(--fs-callout);
    font-weight: 500;
    transition: background var(--dur) var(--ease), color var(--dur) var(--ease);
  }
  .drawer-item:hover,
  .drawer-item.active {
    background: var(--bg-hover);
    color: var(--text);
  }
  .drawer-item.active {
    color: var(--primary);
  }
  .drawer-account {
    display: flex;
    align-items: center;
    gap: 11px;
    margin-top: 10px;
    padding: 12px 12px 4px;
    border-top: 1px solid var(--separator);
  }
  .drawer-name {
    font-size: var(--fs-footnote);
    font-weight: 600;
  }
  .drawer-enter-active,
  .drawer-leave-active {
    transition: opacity 0.24s var(--ease), transform 0.24s var(--ease);
  }
  .drawer-enter-from,
  .drawer-leave-to {
    opacity: 0;
    transform: translateY(-10px);
  }
}

@media (max-width: 767px) {
  .header-inner {
    padding: 0 16px;
    gap: 10px;
    height: 56px;
  }
  .logo-text {
    display: none;
  }
  .logo-mark {
    width: 28px;
    height: 28px;
    border-radius: 8px;
  }
  .search-kbd,
  .account-name {
    display: none;
  }
  .search-form {
    height: 34px;
    padding-left: 12px;
  }
  .account-chip {
    padding: 0 4px;
    background: transparent;
  }
}
</style>
