<script setup>

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import EmptyState from './EmptyState.vue'
import { api, isAborted } from '../api'
import { openLightbox, store } from '../store'
import { formatCount, relativeTime } from '../utils/format'

const props = defineProps({
  bvid: { type: String, required: true },
  aid: { type: Number, default: 0 }
})

const sort = ref('hot')
const items = ref([])
const total = ref(0)
const next = ref('')
const isEnd = ref(false)
const loading = ref(false)
const error = ref('')
const loaded = ref(false)
const limited = ref(false)
const replies = ref({})

const replyState = ref({})

const AUTO_PAGES = 2
const AUTO_TARGET = 40
const sentinel = ref(null)
const pageSize = ref(20)
let observer = null

const sortTabs = [
  { value: 'hot', label: '最热' },
  { value: 'new', label: '最新' }
]

async function load(reset = false) {
  if (loading.value) return
  if (!reset && isEnd.value) return
  loading.value = true
  error.value = ''
  try {
    const data = await api.comments(props.bvid, {
      sort: sort.value,
      offset: reset ? '' : next.value,
      aid: props.aid || undefined
    })
    const list = data.items || []
    if (reset) {
      items.value = dedupe(list)
    } else {

      items.value = dedupe(items.value.concat(list))
    }
    next.value = data.next || ''
    isEnd.value = Boolean(data.isEnd) || !list.length
    limited.value = Boolean(data.limited)
    total.value = Number(data.total) || items.value.length
    pageSize.value = Number(data.pageSize) || pageSize.value
    loaded.value = true
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '评论加载失败'
  } finally {
    loading.value = false
  }
}

function replyAid(comment) {

  return Number(comment.oid) || Number(props.aid) || 0
}

function mergeReplies(base, incoming) {
  const seen = new Set()
  const merged = []
  for (const item of [...(base || []), ...(incoming || [])]) {
    const key = String(item.id || '')
    if (key && seen.has(key)) continue
    if (key) seen.add(key)
    merged.push(item)
  }
  return merged
}

function setReplyList(id, list) {
  replies.value = { ...replies.value, [id]: list }
}

function patchReplyState(id, patch) {
  const current = replyState.value[id]
  if (!current) return null
  replyState.value = { ...replyState.value, [id]: { ...current, ...patch } }
  return replyState.value[id]
}

function closeReplies(id) {
  const states = { ...replyState.value }
  delete states[id]
  replyState.value = states
  const lists = { ...replies.value }
  delete lists[id]
  replies.value = lists
}

function replyTotal(comment) {
  const state = replyState.value[comment.id]
  return (state && state.total) || Number(comment.replyCount) || 0
}

function replyBusy(id) {
  const state = replyState.value[id]
  return Boolean(state && state.loading && !(replies.value[id] || []).length)
}

async function toggleReplies(comment) {
  const id = comment.id
  if (replyState.value[id]) {
    closeReplies(id)
    return
  }

  const seed = Array.isArray(comment.replies) ? comment.replies : []
  setReplyList(id, mergeReplies([], seed))
  replyState.value = {
    ...replyState.value,
    [id]: {
      loading: true,
      loadingMore: false,
      total: Number(comment.replyCount) || seed.length,
      nextPage: 0,
      hasMore: false,
      pagesFetched: 0,
      error: ''
    }
  }
  let page = 1
  let fetched = 0
  try {
    while (fetched < AUTO_PAGES) {
      const data = await api.commentReplies(replyAid(comment), { root: id, pn: page })
      const state = replyState.value[id]
      if (!state) return
      fetched += 1
      const merged = mergeReplies(replies.value[id], data.items)
      setReplyList(id, merged)
      const total = Number(data.total) || state.total || merged.length
      const hasMore = Boolean(data.hasMore) && merged.length < total
      patchReplyState(id, {
        loading: false,
        total,
        nextPage: Number(data.nextPage) || 0,
        hasMore,
        pagesFetched: fetched,
        error: ''
      })
      const target = Math.min(total || merged.length, AUTO_TARGET)
      if (!hasMore || merged.length >= target) return
      page = Number(data.nextPage) || page + 1
    }
  } catch (err) {
    if (isAborted(err)) return
    patchReplyState(id, {
      loading: false,
      loadingMore: false,
      error: err.message || '回复加载失败'
    })
  }
}

async function loadMoreReplies(comment) {
  const id = comment.id
  const state = replyState.value[id]
  if (!state || state.loading || state.loadingMore || !state.hasMore || !state.nextPage) return
  patchReplyState(id, { loadingMore: true, error: '' })
  try {
    const data = await api.commentReplies(replyAid(comment), { root: id, pn: state.nextPage })
    const latest = replyState.value[id]
    if (!latest) return
    const merged = mergeReplies(replies.value[id], data.items)
    setReplyList(id, merged)
    const total = Number(data.total) || latest.total || merged.length
    patchReplyState(id, {
      loadingMore: false,
      total,

      nextPage: Number(data.nextPage) || 0,
      hasMore: Boolean(data.hasMore) && merged.length < total
    })
  } catch (err) {
    if (isAborted(err)) return
    patchReplyState(id, { loadingMore: false, error: err.message || '回复加载失败' })
  }
}

async function retryReplies(comment) {
  if (!replyState.value[comment.id]) return
  closeReplies(comment.id)
  await toggleReplies(comment)
}

function resetReplies() {
  replies.value = {}
  replyState.value = {}
}

function switchSort(value) {
  if (sort.value === value) return
  sort.value = value
  items.value = []
  next.value = ''
  isEnd.value = false
  resetReplies()
  load(true)
}

function dedupe(list) {
  const seen = new Set()
  return list.filter((item) => {
    const key = String(item.id || '')
    if (!key) return true
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function hidden(comment) {
  return comment.deleted || !comment.content
}

onBeforeUnmount(() => {
  if (observer) {
    observer.disconnect()
    observer = null
  }
})

function observeSentinel() {
  if (observer || !sentinel.value) return
  observer = new IntersectionObserver(
    (entries) => {
      const entry = entries[0]
      if (entry && entry.isIntersecting && !loading.value && !isEnd.value && items.value.length) {
        load(false)
      }
    },
    { rootMargin: '480px 0px' }
  )
  observer.observe(sentinel.value)
}

onMounted(() => {
  load(true).finally(observeSentinel)
})

watch(() => [props.bvid, props.aid], () => {
  items.value = []
  next.value = ''
  isEnd.value = false
  resetReplies()
  load(true).finally(observeSentinel)
})
</script>

<template>
  <section class="comments">
    <header class="comments-head">
      <div class="comments-title">
        <AppIcon name="comment" :size="16" />
        评论
        <span class="tab-count">{{ formatCount(total) }}</span>
      </div>
      <div class="tabs tabs-sm">
        <button
          v-for="item in sortTabs"
          :key="item.value"
          class="tab"
          :class="{ active: sort === item.value }"
          type="button"
          @click="switchSort(item.value)"
        >
          {{ item.label }}
        </button>
      </div>
    </header>

    <div v-if="limited && items.length" class="limit-banner">
      <span class="limit-icon"><AppIcon name="lock" :size="15" /></span>
      <div class="limit-text">
        <strong>只显示了 {{ items.length }} 条评论</strong>
        <span>
          B 站对未登录访客只放出前几条，本节共 {{ formatCount(total) }} 条。登录后即可解锁全部评论、楼中楼与按时间排序。
        </span>
      </div>
      <RouterLink v-if="!store.loggedIn" class="btn btn-sm btn-primary" :to="{ name: 'settings' }">登录解锁</RouterLink>
    </div>

    <p v-if="error" class="comments-error">{{ error }}</p>

    <ul v-if="items.length" class="comment-list">
      <li v-for="comment in items" :key="comment.id" class="comment">
        <img
          v-if="comment.user && comment.user.avatar"
          class="comment-avatar"
          :src="comment.user.avatar"
          :alt="comment.user.name"
          loading="lazy"
        />
        <div v-else class="comment-avatar placeholder" />
        <div class="comment-body">
          <div class="comment-head">
            <RouterLink
              v-if="comment.user && comment.user.mid"
              class="comment-name"
              :to="{ name: 'user', params: { mid: comment.user.mid } }"
            >
              {{ comment.user.name }}
              <span v-if="comment.user.level" class="level">Lv{{ comment.user.level }}</span>
            </RouterLink>
            <span v-else class="comment-name">{{ (comment.user && comment.user.name) || '匿名' }}</span>
            <span v-if="comment.isTop" class="badge badge-pink">置顶</span>
            <span class="comment-time">{{ relativeTime(comment.ctime) }}</span>
            <span v-if="comment.location" class="comment-loc">{{ comment.location }}</span>
          </div>
          <p v-if="!hidden(comment)" class="comment-text">{{ comment.content }}</p>
          <p v-else class="comment-text muted">该评论已删除</p>

          <div v-if="comment.pictures && comment.pictures.length" class="comment-pics">
            <button
              v-for="(pic, index) in comment.pictures"
              :key="index"
              class="comment-pic"
              type="button"
              title="点击查看大图"
              @click="openLightbox(pic.url, '评论图片')"
            >
              <img :src="pic.url" alt="评论图片" loading="lazy" />
            </button>
          </div>

          <div class="comment-foot">
            <span class="comment-stat"><AppIcon name="like" :size="13" />{{ formatCount(comment.likes) }}</span>
            <button
              v-if="comment.replyCount"
              class="comment-reply-btn"
              type="button"
              @click="toggleReplies(comment)"
            >
              {{ replyState[comment.id] ? '收起回复' : '展开 ' + formatCount(comment.replyCount) + ' 条回复' }}
            </button>
          </div>

          <div v-if="replyBusy(comment.id)" class="replies-loading"><span class="spinner" /></div>
          <template v-else-if="replyState[comment.id]">
            <ul v-if="(replies[comment.id] || []).length" class="replies">
              <li v-for="reply in replies[comment.id]" :key="reply.id" class="reply">
                <div>
                  <span class="reply-name">{{ (reply.user && reply.user.name) || '匿名' }}:</span>
                  <span class="reply-text">{{ reply.content }}</span>
                </div>
                <div v-if="reply.pictures && reply.pictures.length" class="reply-pics">
                  <button
                    v-for="(pic, index) in reply.pictures"
                    :key="index"
                    class="comment-pic"
                    type="button"
                    title="点击查看大图"
                    @click="openLightbox(pic.url, '回复图片')"
                  >
                    <img :src="pic.url" alt="回复图片" loading="lazy" />
                  </button>
                </div>
              </li>
              <li class="reply-foot">
                <span v-if="replyState[comment.id].loading" class="reply-count">正在补全回复…</span>
                <button
                  v-if="replyState[comment.id].hasMore"
                  class="comment-reply-btn"
                  type="button"
                  :disabled="replyState[comment.id].loadingMore"
                  @click="loadMoreReplies(comment)"
                >
                  {{ replyState[comment.id].loadingMore ? '加载中…' : '查看更多回复' }}
                </button>
                <span class="reply-count">
                  已显示 {{ formatCount((replies[comment.id] || []).length) }} / 共
                  {{ formatCount(replyTotal(comment)) }} 条
                </span>
              </li>
            </ul>
            <p v-else class="reply-empty">该楼层的回复已不可见</p>
            <p v-if="replyState[comment.id].error" class="reply-error">
              {{ replyState[comment.id].error }}
              <button class="comment-reply-btn" type="button" @click="retryReplies(comment)">重试</button>
            </p>
          </template>
        </div>
      </li>
    </ul>

    <EmptyState
      v-else-if="loaded && !loading"
      icon="comment"
      title="还没有评论"
      description="成为第一个评论的人。（B 站可能限制未登录用户查看评论）"
    />

    <div ref="sentinel" class="comments-more">
      <span v-if="loading" class="spinner" />
      <span v-else-if="items.length && !isEnd" class="muted small">
        已加载 {{ formatCount(items.length) }} / {{ formatCount(total) }} 条，继续下滑自动加载
      </span>
      <span v-else-if="items.length && limited" class="muted small">
        游客只能查看少量评论，
        <RouterLink class="limit-link" :to="{ name: 'settings' }">登录 B 站账号</RouterLink>
        后可加载更多
      </span>
      <span v-else-if="items.length" class="muted small">
        已经到底了 · 共 {{ formatCount(items.length) }} 条
      </span>
    </div>
  </section>
</template>

<style scoped>
.comments {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.comments-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.comments-title {
  display: flex;
  align-items: center;
  gap: 9px;
  font-size: var(--fs-headline);
  font-weight: 650;
  letter-spacing: -0.022em;
}
.tabs-sm {
  padding: 2px;
}
.tabs-sm .tab {
  height: 28px;
  padding: 0 12px;
  font-size: var(--fs-caption);
}

.limit-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  border-radius: var(--radius);
  background: rgba(118, 118, 128, 0.12);
  border: 1px solid var(--border);
}
.limit-icon {
  width: 32px;
  height: 32px;
  border-radius: 10px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: rgba(255, 159, 10, 0.16);
  color: var(--orange);
  flex: none;
}
.limit-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-width: 0;
}
.limit-text strong {
  font-size: var(--fs-footnote);
  font-weight: 600;
  color: var(--text);
}
.limit-text span {
  font-size: var(--fs-caption);
  color: var(--text-2);
  line-height: 1.55;
}

.comment-list {
  display: flex;
  flex-direction: column;
  gap: 20px;
  list-style: none;
  margin: 0;
  padding: 0;
}
.comment {
  display: flex;
  gap: 12px;
}
.comment-avatar {
  width: 38px;
  height: 38px;
  border-radius: 50%;
  object-fit: cover;
  flex: none;
  background: rgba(120, 120, 128, 0.24);
  box-shadow: 0 0 0 1px var(--border);
}
.comment-body {
  flex: 1;
  min-width: 0;
}
.comment-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: var(--fs-caption);
}
.comment-name {
  font-size: var(--fs-footnote);
  font-weight: 600;
  color: var(--text);
  text-decoration: none;
}
.comment-name:hover {
  color: var(--primary-strong);
}
.level {
  margin-left: 4px;
  font-size: 10px;
  font-weight: 600;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--blue-soft);
  color: #6ec1ff;
}
.comment-time,
.comment-loc {
  color: var(--text-3);
}
.comment-text {
  margin: 7px 0 0;
  font-size: var(--fs-body);
  line-height: 1.68;
  color: rgba(235, 235, 245, 0.86);
  white-space: pre-wrap;
  word-break: break-word;
}
[data-theme='light'] .comment-text {
  color: var(--text);
}
.comment-pics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 9px;
}
.comment-pic {
  padding: 0;
  border: 0;
  background: none;
  cursor: zoom-in;
  border-radius: 10px;
  overflow: hidden;
  transition: transform var(--dur) var(--ease), box-shadow var(--dur) var(--ease);
}
.comment-pic:hover {
  transform: translateY(-2px) scale(1.02);
  box-shadow: 0 8px 22px -10px rgba(0, 0, 0, 0.7);
}
.comment-pic img {
  display: block;
  width: 96px;
  height: 96px;
  object-fit: cover;
  border-radius: 10px;
  box-shadow: 0 0 0 1px var(--border);
}
.comment-foot {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-top: 9px;
  font-size: var(--fs-caption);
  color: var(--text-3);
}
.comment-stat {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-variant-numeric: tabular-nums;
}
.comment-reply-btn {
  background: none;
  border: 0;
  color: var(--blue);
  cursor: pointer;
  font-size: var(--fs-caption);
  font-weight: 550;
  padding: 0;
}
.comment-reply-btn:hover {
  text-decoration: underline;
}
.replies {
  margin: 11px 0 0;
  padding: 12px 14px;
  list-style: none;
  background: rgba(118, 118, 128, 0.1);
  border-radius: var(--radius-sm);
  display: flex;
  flex-direction: column;
  gap: 9px;
  font-size: var(--fs-footnote);
}
.reply-name {
  color: var(--blue);
  font-weight: 550;
  margin-right: 6px;
}
.reply-text {
  color: var(--text-2);
}
.reply-pics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}
.reply-pics .comment-pic img {
  width: 72px;
  height: 72px;
}
.reply-foot {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding-top: 2px;
}
.reply-count {
  color: var(--text-3);
  font-size: var(--fs-caption);
  font-variant-numeric: tabular-nums;
}
.reply-count::before {
  content: '·';
  margin-right: 6px;
}
.reply-foot .comment-reply-btn:disabled {
  color: var(--text-3);
  cursor: default;
  text-decoration: none;
}
.reply-empty,
.reply-error {
  margin: 9px 0 0;
  font-size: var(--fs-caption);
  color: var(--text-3);
}
.reply-error {
  color: var(--red);
}
.comments-error {
  color: var(--red);
  font-size: var(--fs-footnote);
}
.comments-more {
  display: flex;
  justify-content: center;
  padding: 10px 0 4px;
}
.limit-link {
  color: var(--blue);
  font-weight: 550;
}
</style>
