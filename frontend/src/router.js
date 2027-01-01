import { createRouter, createWebHistory } from 'vue-router'

const routes = [
  {
    path: '/',
    name: 'home',
    component: () => import('./pages/HomePage.vue'),
    meta: { title: '首页' }
  },
  {
    path: '/search',
    name: 'search',
    component: () => import('./pages/SearchPage.vue'),
    meta: { title: '搜索' }
  },
  {
    path: '/video/:bvid',
    name: 'video',
    component: () => import('./pages/VideoPage.vue'),
    meta: { title: '播放' }
  },
  {
    path: '/:bvid(BV[a-zA-Z0-9]+)',
    name: 'short-video',
    redirect: (to) => ({ name: 'video', params: { bvid: to.params.bvid }, query: to.query, hash: to.hash })
  },
  {
    path: '/user/:mid',
    name: 'user',
    component: () => import('./pages/UserPage.vue'),
    meta: { title: 'UP 主空间' }
  },
  {
    path: '/playlist/queue',
    name: 'playlist-queue',
    component: () => import('./pages/PlaylistQueuePage.vue'),
    meta: { title: '播放列表' }
  },
  {
    path: '/playlist/:kind/:id',
    name: 'playlist',
    component: () => import('./pages/PlaylistPage.vue'),
    meta: { title: '播放列表' }
  },
  {
    path: '/bangumi/ep/:epId',
    redirect: (to) => ({ name: 'bangumi', params: { seasonId: 'ep:' + to.params.epId } })
  },
  {
    path: '/bangumi/:seasonId',
    name: 'bangumi',
    component: () => import('./pages/BangumiPage.vue'),
    meta: { title: '番剧' }
  },
  {
    path: '/live',
    name: 'live-list',
    component: () => import('./pages/LiveListPage.vue'),
    meta: { title: '直播' }
  },
  {
    path: '/live/:roomId',
    name: 'live-room',
    component: () => import('./pages/LiveRoomPage.vue'),
    meta: { title: '直播间' }
  },
  {
    path: '/favorites',
    name: 'favorites',
    component: () => import('./pages/FavoritesPage.vue'),
    meta: { title: '收藏' }
  },
  {
    path: '/history',
    name: 'history',
    component: () => import('./pages/HistoryPage.vue'),
    meta: { title: '历史' }
  },
  {
    path: '/settings',
    name: 'settings',
    component: () => import('./pages/SettingsPage.vue'),
    meta: { title: '设置' }
  },
  {
    path: '/asr',
    name: 'asr',
    component: () => import('./pages/AsrPage.vue'),
    meta: { title: 'AI 转写' }
  },
  {
    path: '/timeline',
    name: 'timeline',
    component: () => import('./pages/BangumiTimelinePage.vue'),
    meta: { title: '新番时间表' }
  },
  {
    path: '/downloads',
    name: 'downloads',
    component: () => import('./pages/DownloadsPage.vue'),
    meta: { title: '下载' }
  },
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('./pages/NotFoundPage.vue'),
    meta: { title: '页面不存在' }
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior(to, from, savedPosition) {
    if (savedPosition) return savedPosition
    if (to.hash) return { el: to.hash, behavior: 'smooth', top: 76 }
    return { top: 0 }
  }
})

router.afterEach((to) => {
  const base = 'BiliDock'
  const title = to.meta && to.meta.title
  document.title = title ? `${title} · ${base}` : base
})

export default router
