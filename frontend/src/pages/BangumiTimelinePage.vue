<script setup>

import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import { api, isAborted } from '../api'

const route = useRoute()
const router = useRouter()

const TYPES = [
  { value: '1', label: '番剧' },
  { value: '2', label: '国创' },
  { value: '1,2', label: '全部' }
]
const WEEK = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

const data = ref(null)
const loading = ref(true)
const error = ref('')
const types = ref(normaliseTypes(route.query.types))
const activeDate = ref(String(route.query.date || ''))

function normaliseTypes(value) {
  const raw = String(value || '').trim()
  return ['1', '2', '1,2'].includes(raw) ? raw : '1'
}

const days = computed(() => (data.value && data.value.days) || [])
const current = computed(() => {
  if (!days.value.length) return null
  return days.value.find((day) => day.date === activeDate.value) || days.value[0]
})
const episodes = computed(() => (current.value && current.value.episodes) || [])
const totalCount = computed(() => (data.value && data.value.count) || 0)

function dayLabel(day) {
  if (day.isToday) return '今天'
  const index = Number(day.dayOfWeek)
  if (index >= 0 && index <= 6 && Number.isFinite(index)) return WEEK[index]

  if (day.dateTs) {
    const fromTs = new Date(day.dateTs * 1000).getDay()
    if (fromTs >= 0 && fromTs <= 6) return WEEK[fromTs]
  }
  return ''
}

function dayDateText(day) {
  const label = dayLabel(day)
  if (label && !label.startsWith('周')) return ''
  const [, month, date] = String(day.date || '').split('-')
  if (!month || !date) return day.date || ''
  return day.isToday ? day.date : `${Number(month)}/${Number(date)}`
}

function episodeState(item) {
  if (item.delay) return { text: item.delayReason || '延期', tone: 'warn' }
  if (item.published) return { text: '已更新', tone: 'done' }
  return { text: item.pubTime ? item.pubTime.slice(-5) : '待更新', tone: 'pending' }
}

function openSeason(item) {
  if (!item.seasonId) return
  router.push({ name: 'bangumi', params: { seasonId: String(item.seasonId) } })
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await api.bangumiTimeline({ types: types.value, after: 6 })
    if (activeDate.value && !days.value.some((day) => day.date === activeDate.value)) {
      activeDate.value = ''
    }
    if (!activeDate.value && days.value.length) activeDate.value = days.value[0].date
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '时间表加载失败'
  } finally {
    loading.value = false
  }
}

function pickType(value) {
  if (types.value === value) return
  types.value = value
  router.replace({ query: { ...route.query, types: value, date: undefined } })
  load()
}

watch(
  () => route.query.types,
  (value) => {
    const next = normaliseTypes(value)
    if (next !== types.value) {
      types.value = next
      load()
    }
  }
)

onMounted(load)
</script>

<template>
  <div class="timeline-page page">
    <header class="timeline-head">
      <div>
        <h1 class="page-title">新番时间表</h1>
        <p class="page-sub">番剧与国创的更新安排；点封面进详情，未登录也能看。</p>
      </div>
      <div class="segmented">
        <button
          v-for="item in TYPES"
          :key="item.value"
          type="button"
          class="segmented-item"
          :class="{ active: types === item.value }"
          @click="pickType(item.value)"
        >
          {{ item.label }}
        </button>
      </div>
    </header>

    <ErrorCard v-if="error" :message="error" @retry="load" />

    <div v-if="loading" class="day-strip">
      <span v-for="n in 7" :key="n" class="day-pill skeleton" />
    </div>

    <template v-else-if="days.length">
      <div class="day-strip">
        <button
          v-for="day in days"
          :key="day.date"
          type="button"
          class="day-pill"
          :class="{ active: current && day.date === current.date, today: day.isToday }"
          @click="activeDate = day.date"
        >
          <span class="day-name">{{ dayLabel(day) || day.date }}</span>
          <span v-if="dayDateText(day)" class="day-date">{{ dayDateText(day) }}</span>
          <span v-if="day.episodes.length" class="day-count">{{ day.episodes.length }}</span>
        </button>
      </div>

      <p class="timeline-meta">
        近 {{ days.length }} 天共 {{ totalCount }} 部更新，当前显示 {{ current ? current.date : '' }}
      </p>

      <div v-if="episodes.length" class="ep-grid">
        <article
          v-for="item in episodes"
          :key="item.seasonId + '-' + item.epId"
          class="ep-card"
          @click="openSeason(item)"
        >
          <div class="ep-cover">
            <img v-if="item.cover" :src="item.cover" :alt="item.title" loading="lazy" />
            <span class="ep-state" :class="episodeState(item).tone">{{ episodeState(item).text }}</span>
          </div>
          <div class="ep-body">
            <h3 class="ep-title">{{ item.title }}</h3>
            <p class="ep-sub">
              <span v-if="item.pubIndex">{{ item.pubIndex }}</span>
              <span v-if="item.pubTime">{{ item.pubTime }}</span>
            </p>
          </div>
        </article>
      </div>

      <EmptyState v-else title="这天没有更新" hint="换一天看看，或切到「全部」" />
    </template>

    <EmptyState v-else-if="!error" title="暂时没有时间表数据" hint="稍后再试" />

    <p v-if="!loading && days.length" class="timeline-foot">
      <AppIcon name="clock" :size="13" /> 数据来自 B 站番剧时间表接口
    </p>
  </div>
</template>

<style scoped>
.timeline-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}
.timeline-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.segmented {
  display: inline-flex;
  gap: 4px;
  padding: 4px;
  border-radius: 14px;
  background: var(--panel);
  border: 1px solid var(--border);
}
.segmented-item {
  border: 0;
  background: transparent;
  color: var(--text-2);
  font-size: 13px;
  padding: 7px 14px;
  border-radius: 11px;
  cursor: pointer;
}
.segmented-item.active {
  background: var(--blue-soft);
  color: var(--blue);
  font-weight: 600;
}
.day-strip {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding-bottom: 4px;
}
.day-pill {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  min-width: 74px;
  padding: 9px 12px;
  border-radius: 14px;
  border: 1px solid var(--border);
  background: var(--panel);
  color: var(--text-2);
  cursor: pointer;
  position: relative;
}
.day-pill.today {
  border-color: var(--blue);
}
.day-pill.active {
  background: var(--blue-soft);
  border-color: var(--blue);
  color: var(--blue);
}
.day-pill.skeleton {
  height: 58px;
  background: var(--panel);
  opacity: 0.5;
}
.day-name {
  font-size: 13px;
  font-weight: 600;
}
.day-date {
  font-size: 11px;
  color: var(--text-weak);
}
.day-count {
  position: absolute;
  top: 4px;
  right: 6px;
  font-size: 10px;
  color: var(--text-weak);
}
.timeline-meta {
  margin: 0;
  font-size: 12px;
  color: var(--text-weak);
}
.ep-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 14px;
}
.ep-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  cursor: pointer;
  transition: transform 0.18s ease;
}
.ep-card:hover {
  transform: translateY(-2px);
}
.ep-cover {
  position: relative;
  aspect-ratio: 3 / 4;
  border-radius: 14px;
  overflow: hidden;
  background: var(--panel);
}
.ep-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.ep-state {
  position: absolute;
  left: 8px;
  bottom: 8px;
  font-size: 11px;
  padding: 3px 8px;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.55);
  color: #fff;
  max-width: calc(100% - 16px);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ep-state.done {
  background: rgba(52, 211, 153, 0.85);
}
.ep-state.warn {
  background: rgba(251, 191, 36, 0.85);
  color: #201500;
}
.ep-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.ep-sub {
  margin: 0;
  display: flex;
  gap: 8px;
  font-size: 11px;
  color: var(--text-weak);
}
.timeline-foot {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: 11px;
  color: var(--text-weak);
}
</style>
