<script setup>

import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import EmptyState from '../components/EmptyState.vue'
import ErrorCard from '../components/ErrorCard.vue'
import Player from '../components/Player.vue'
import DownloadDialog from '../components/DownloadDialog.vue'
import { api, isAborted } from '../api'
import { formatCount, formatDuration } from '../utils/format'

const route = useRoute()
const router = useRouter()

const data = ref(null)
const loading = ref(true)
const error = ref('')
const currentEpId = ref(0)
const downloadOpen = ref(false)

const seasonParam = computed(() => String(route.params.seasonId || ''))
const isEpRoute = computed(() => seasonParam.value.startsWith('ep:'))
const episodes = computed(() => (data.value && data.value.episodes) || [])
const currentEp = computed(() => {
  const list = episodes.value
  if (!list.length) return null
  return list.find((item) => item.epId === currentEpId.value) || list[0]
})

const playDetail = computed(() => {
  if (!currentEp.value || !data.value) return null
  const ep = currentEp.value
  return {
    bvid: ep.bvid,
    title: data.value.title + ' · ' + (ep.longTitle || ep.title),
    cover: ep.cover || data.value.cover,
    owner: data.value.upInfo || { mid: 0, name: '', avatar: '' },
    duration: ep.duration,
    pages: [{ cid: ep.cid, page: 1, part: ep.title, duration: ep.duration }],
    epId: ep.epId
  }
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    if (isEpRoute.value) {
      const epId = Number(seasonParam.value.slice(3))
      const payload = await api.bangumiEp(epId)
      data.value = payload
      currentEpId.value = (payload.currentEp && payload.currentEp.epId) || epId
      if (payload.seasonId) {
        router.replace({ name: 'bangumi', params: { seasonId: payload.seasonId } })
      }
    } else {
      const epQuery = Number(route.query.ep) || 0
      data.value = await api.bangumi(seasonParam.value, epQuery || undefined)
      currentEpId.value = (data.value.currentEp && data.value.currentEp.epId) || (data.value.episodes[0] || {}).epId || 0
    }
  } catch (err) {
    if (!isAborted(err)) error.value = err.message || '番剧加载失败'
  } finally {
    loading.value = false
  }
}

function selectEp(ep) {
  if (!ep || ep.epId === currentEpId.value) return
  currentEpId.value = ep.epId
  router.replace({ query: { ...route.query, ep: ep.epId } })
}

onMounted(load)
watch(() => [route.params.seasonId, route.query.ep], () => load())
</script>

<template>
  <div class="bangumi-page page">
    <ErrorCard v-if="error" title="加载失败" :message="error" @retry="load" />

    <template v-else>
      <div class="bg-layout">
        <div class="bg-main">
          <Player
            v-if="playDetail && playDetail.bvid && currentEp && currentEp.cid"
            :key="currentEp.epId"
            :detail="playDetail"
            :cid="currentEp.cid"
            :ep-id="currentEp.epId"
            bangumi
            :subtitles="[]"
            :start-time="0"
            :autoplay="true"
          />
          <div v-else-if="loading" class="bg-player skeleton" />

          <div v-if="data" class="bg-head card card-pad">
            <h1 class="bg-title">{{ data.title }}</h1>
            <div class="bg-meta">
              <span v-if="data.score" class="score">{{ data.score }}</span>
              <span v-if="data.newEp">{{ data.newEp }}</span>
              <span v-if="data.bgmType">{{ data.bgmType }}</span>
              <span v-if="data.stat && data.stat.view">播放 {{ formatCount(data.stat.view) }}</span>
              <span v-if="(data.styles || []).length">{{ (data.styles || []).join(' / ') }}</span>
            </div>
            <button v-if="currentEp && currentEp.cid" class="btn btn-sm" type="button" @click="downloadOpen = true">
              <AppIcon name="download" :size="15" />下载本集
            </button>
          </div>

          <section v-if="episodes.length" class="episodes card card-pad">
            <div class="episodes-head">
              <span class="panel-title">选集</span>
              <span class="muted small">共 {{ episodes.length }} 集</span>
            </div>
            <div class="ep-grid">
              <button
                v-for="ep in episodes"
                :key="ep.epId"
                class="ep-item"
                :class="{ active: currentEp && ep.epId === currentEp.epId }"
                type="button"
                @click="selectEp(ep)"
              >
                <img v-if="ep.cover" :src="ep.cover" :alt="ep.title" loading="lazy" />
                <span class="ep-title">{{ ep.title }}</span>
                <span class="ep-dur">{{ formatDuration(ep.duration) }}</span>
              </button>
            </div>
          </section>

          <section v-if="data && data.desc" class="card card-pad bg-desc">
            <p>{{ data.desc }}</p>
          </section>
        </div>

        <aside class="bg-aside">
          <div v-if="data" class="card card-pad">
            <div class="aside-title">剧集信息</div>
            <p class="aside-row"><span>类型</span>{{ data.bgmType || '番剧' }}</p>
            <p class="aside-row"><span>地区</span>{{ (data.areas || []).join('、') || '未知' }}</p>
            <p class="aside-row"><span>更新</span>{{ data.newEp || '未知' }}</p>
            <p v-if="data.score" class="aside-row"><span>评分</span>{{ data.score }}（{{ formatCount(data.scoreCount) }} 人）</p>
          </div>
          <EmptyState v-if="!loading && !episodes.length" icon="film" title="没有可播放的剧集" description="可能需要大会员或该番剧已下架。" />
        </aside>
      </div>
    </template>

    <DownloadDialog
      v-if="downloadOpen && playDetail && currentEp && currentEp.cid"
      :detail="playDetail"
      :cid="currentEp.cid"
      :ep-id="currentEp.epId"
      bangumi
      @close="downloadOpen = false"
    />
  </div>
</template>

<style scoped>
.bangumi-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.bg-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 20px;
  align-items: start;
}
.bg-main {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}
.bg-player {
  width: 100%;
  aspect-ratio: 16 / 9;
  border-radius: var(--radius-lg);
}
.bg-title {
  margin: 0 0 8px;
  font-size: 19px;
}
.bg-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-size: 12px;
  color: var(--text-weak);
}
.score {
  color: #fbbf24;
  font-weight: 700;
  font-size: 15px;
}
.episodes-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}
.ep-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(132px, 1fr));
  gap: 10px;
  max-height: 360px;
  overflow-y: auto;
}
.ep-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 6px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-soft);
  color: var(--text);
  cursor: pointer;
  text-align: left;
}
.ep-item.active {
  border-color: var(--brand-pink);
  box-shadow: 0 0 0 1px rgba(251, 114, 153, 0.35);
}
.ep-item img {
  width: 100%;
  aspect-ratio: 16 / 9;
  object-fit: cover;
  border-radius: 6px;
}
.ep-title {
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ep-dur {
  font-size: 11px;
  color: var(--text-weak);
}
.bg-desc p {
  margin: 0;
  font-size: 13px;
  line-height: 1.8;
  color: var(--text-weak);
  white-space: pre-wrap;
}
.bg-aside {
  display: flex;
  flex-direction: column;
  gap: 14px;
  position: sticky;
  top: 76px;
}
.aside-title {
  font-weight: 600;
  margin-bottom: 10px;
}
.aside-row {
  display: flex;
  gap: 10px;
  margin: 0 0 8px;
  font-size: 12px;
  color: var(--text-weak);
}
.aside-row span {
  width: 42px;
  color: var(--text-muted, var(--text-weak));
  opacity: 0.7;
}
@media (max-width: 1100px) {
  .bg-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .bg-aside {
    position: static;
  }
}
</style>
