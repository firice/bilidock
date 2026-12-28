
const DEFAULT_TIMEOUT = 15000
const CSRF_HEADER = 'X-CSRF-Token'
const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

let csrfToken = ''
let authBootstrapPromise = null

export class ApiError extends Error {
  constructor(message, { code = 'error', status = 0, data = null } = {}) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.status = status
    this.data = data
  }
}

export function isAborted(err) {
  return Boolean(err) && (err.name === 'AbortError' || err.code === 'aborted')
}

function apiErrorFromResponse(res, data) {
  const info = data && data.error ? data.error : {}
  const fallback = res.status === 401 ? '需要登录后才能访问' : '请求失败（HTTP ' + res.status + '）'
  return new ApiError(info.message || fallback, {
    code: info.code || 'http_error',
    status: res.status,
    data
  })
}

export async function initializeAuth({ refresh = false } = {}) {
  if (csrfToken && !refresh) return { authenticated: true, csrfToken }
  if (authBootstrapPromise) return authBootstrapPromise

  authBootstrapPromise = (async () => {
    const res = await fetch('/api/auth/bootstrap', {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'application/json' }
    })
    let data = null
    try {
      data = await res.json()
    } catch {
      data = null
    }
    if (!res.ok) throw apiErrorFromResponse(res, data)
    const nextToken = String((data && data.csrfToken) || '')
    if (!nextToken) {
      throw new ApiError('应用认证初始化失败：未收到 CSRF 令牌', { code: 'auth_bootstrap' })
    }
    csrfToken = nextToken
    return data
  })()

  try {
    return await authBootstrapPromise
  } finally {
    authBootstrapPromise = null
  }
}

export function currentCsrfToken() {
  return csrfToken
}

function buildQuery(params) {
  if (!params) return ''
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    search.append(key, String(value))
  }
  const text = search.toString()
  return text ? '?' + text : ''
}

export async function request(path, options = {}) {
  const {
    method = 'GET',
    body,
    params,
    signal,
    timeout = DEFAULT_TIMEOUT,
    headers = {},
    raw = false
  } = options
  const methodUpper = String(method || 'GET').toUpperCase()
  const needsAuth = path.startsWith('/api/') && !['/api/health', '/api/auth/bootstrap'].includes(path)
  if (needsAuth) await initializeAuth()

  const controller = new AbortController()
  let timedOut = false
  let timer = null
  if (timeout > 0) {
    timer = setTimeout(() => {
      timedOut = true
      controller.abort()
    }, timeout)
  }
  const onAbort = () => controller.abort()
  if (signal) {
    if (signal.aborted) controller.abort()
    else signal.addEventListener('abort', onAbort, { once: true })
  }

  const init = {
    method,
    headers: { Accept: 'application/json', ...headers },
    credentials: 'same-origin',
    signal: controller.signal
  }
  if (needsAuth && UNSAFE_METHODS.has(methodUpper)) {
    init.headers[CSRF_HEADER] = csrfToken
  }
  if (body !== undefined && body !== null) {
    if (body instanceof FormData) {
      init.body = body
    } else {
      init.headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(body)
    }
  }

  try {
    const res = await fetch(path + buildQuery(params), init)
    if (!res.ok) {
      let data = null
      try {
        data = await res.json()
    } catch {
      data = null
    }
      throw apiErrorFromResponse(res, data)
    }
    if (raw) return res
    const contentType = res.headers.get('content-type') || ''
    if (contentType.includes('application/json')) return await res.json()
    return await res.text()
  } catch (err) {
    if (err instanceof ApiError) throw err
    if (controller.signal.aborted) {
      if (timedOut) {
        throw new ApiError('请求超时，请确认后端服务是否可用', { code: 'timeout' })
      }
      const abortErr = new Error('请求已取消')
      abortErr.name = 'AbortError'
      abortErr.code = 'aborted'
      throw abortErr
    }
    throw new ApiError(err && err.message ? `网络错误：${err.message}` : '网络错误', { code: 'network' })
  } finally {
    if (timer) clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onAbort)
  }
}

const get = (path, params, options) => request(path, { ...options, params })
const post = (path, body, options) => request(path, { ...options, method: 'POST', body })
const put = (path, body, options) => request(path, { ...options, method: 'PUT', body })
const del = (path, params, options) => request(path, { ...options, method: 'DELETE', params })

const enc = encodeURIComponent

export const api = {
  initializeAuth,

  health: (options) => get('/api/health', null, options),
  getSettings: (options) => get('/api/settings', null, options),
  savePrefs: (prefs) => put('/api/settings', prefs),

  asrSettings: (options) => get('/api/settings', null, options),
  saveAsrSettings: (payload) => post('/api/settings/asr', payload),
  testAsrEngine: (payload) => post('/api/settings/asr/test', payload || {}),
  testTranslate: () => post('/api/settings/translate/test', {}, { timeout: 30000 }),
  openAiModels: (payload, options) => post('/api/asr/openai/models', payload || {}, { timeout: 25000, ...options }),
  savedOpenAiModels: (options) => get('/api/asr/openai/models', null, { timeout: 25000, ...options }),
  login: (payload) => post('/api/auth/cookie', payload),
  logout: () => post('/api/auth/logout'),
  me: (options) => get('/api/me', null, options),

  storage: (options) => get('/api/system/storage', null, { timeout: 10000, ...options }),
  clearScopes: (scopes) => post('/api/system/clear', { scopes }, { timeout: 60000 }),
  resetSettings: () => post('/api/system/reset-settings'),
  resetWebview: () => post('/api/system/reset-webview'),
  factoryReset: (options = {}) => post('/api/system/factory-reset', options, { timeout: 60000 }),
  searchHistory: (options) => get('/api/search/history', null, { timeout: 8000, ...options }),
  recordSearch: (q, type = 'video') => post('/api/search/history', { q, type }, { timeout: 8000 }),
  clearSearchHistory: () => del('/api/search/history'),

  history: (options) => get('/api/history', null, { timeout: 8000, ...options }),
  addHistory: (entry) => post('/api/history', entry, { timeout: 8000 }),
  removeHistory: (bvid) => del(`/api/history/${enc(bvid)}`),
  clearHistory: () => del('/api/history'),
  favorites: (options) => get('/api/favorites', null, { timeout: 8000, ...options }),
  addFavorite: (item) => post('/api/favorites', item),
  removeFavorite: (bvid) => del(`/api/favorites/${enc(bvid)}`),

  recommend: (page = 1, options) => get('/api/feed/recommend', { page }, { timeout: 20000, ...options }),
  popular: (page = 1, options) => get('/api/feed/popular', { page }, { timeout: 20000, ...options }),
  ranking: (rid = 0, options) => get('/api/feed/ranking', { rid }, { timeout: 20000, ...options }),
  liveFeed: (options) => get('/api/feed/live', null, { timeout: 20000, ...options }),

  search: (params, options) => get('/api/search', params, { timeout: 20000, ...options }),
  searchSuggest: (q, options) => get('/api/search/suggest', { q }, { timeout: 8000, ...options }),
  searchOptions: (options) => get('/api/search/options', null, options),

  video: (bvid, p = 1, options) => get(`/api/video/${enc(bvid)}`, { p }, { timeout: 20000, ...options }),
  playurl: (bvid, { cid, qn, epId, bangumi = false }, options) =>
    get(`/api/video/${enc(bvid)}/playurl`, { cid, qn, ep_id: epId, bangumi: bangumi ? 1 : 0 }, { timeout: 25000, ...options }),
  formats: (bvid, { cid, qn, audio, page = 1, epId, bangumi = false } = {}, options) =>
    get(`/api/video/${enc(bvid)}/formats`, { cid, qn, audio, page, ep_id: epId, bangumi: bangumi ? 1 : 0 }, { timeout: 25000, ...options }),
  mpd: (bvid, { cid, qn, audio, epId, bangumi = false }) =>
    `/api/video/${enc(bvid)}/mpd${buildQuery({ cid, qn, audio, ep_id: epId, bangumi: bangumi ? 1 : 0 })}`,
  streamUrl: (bvid, { cid, type = 'audio', qn, audioQn, page = 1, epId, bangumi = false } = {}) =>
    `/api/video/${enc(bvid)}/stream${buildQuery({ cid, type, qn, audioQn, page, ep_id: epId, bangumi: bangumi ? 1 : 0 })}`,
  related: (bvid, options) => get(`/api/video/${enc(bvid)}/related`, null, { timeout: 20000, ...options }),
  danmaku: (bvid, cid, options) =>
    get(`/api/video/${enc(bvid)}/danmaku`, { cid }, { timeout: 20000, ...options }),
  videoshot: (bvid, options) => get(`/api/video/${enc(bvid)}/videoshot`, null, options),
  sponsor: (bvid, options) => get(`/api/video/${enc(bvid)}/sponsor`, null, options),
  silence: (bvid, { cid, noiseDb, minSeconds } = {}) =>
    get(
      `/api/video/${enc(bvid)}/silence`,
      { cid, noiseDb, minSeconds },
      { timeout: 180000 }
    ),
  comments: (bvid, { sort = 'hot', offset = '', aid } = {}, options) =>
    get(`/api/video/${enc(bvid)}/comments`, { sort, offset, aid }, { timeout: 20000, ...options }),
  commentReplies: (aid, { root, pn = 1 }, options) =>
    get(`/api/comments/${enc(aid)}/replies`, { root, pn }, { timeout: 20000, ...options }),
  subtitles: (bvid, { cid, aid }, options) =>
    get(`/api/video/${enc(bvid)}/subtitles`, { cid, aid }, { timeout: 20000, ...options }),
  subtitleUrl: (bvid, lan, { cid, aid }) =>
    `/api/video/${enc(bvid)}/subtitle/${enc(lan)}.srt${buildQuery({ cid, aid })}`,

  user: (mid, options) => get(`/api/user/${enc(mid)}`, null, { timeout: 20000, ...options }),
  userVideos: (mid, { page = 1, order = 'pubdate', lastAid = 0 } = {}, options) =>
    get(`/api/user/${enc(mid)}/videos`, { page, order, lastAid }, { timeout: 20000, ...options }),
  userPlaylists: (mid, options) =>
    get(`/api/user/${enc(mid)}/playlists`, null, { timeout: 20000, ...options }),
  playlist: (kind, id, { mid = 0, page = 1 } = {}, options) =>
    get(`/api/playlist/${enc(kind)}/${enc(id)}`, { mid, page }, { timeout: 20000, ...options }),
  favFolders: (options) => get('/api/fav/folders', null, { timeout: 20000, ...options }),

  bangumi: (seasonId, ep, options) =>
    get(`/api/bangumi/${enc(seasonId)}`, ep ? { ep } : null, { timeout: 20000, ...options }),
  bangumiEp: (epId, options) => get(`/api/bangumi/ep/${enc(epId)}`, null, { timeout: 20000, ...options }),
  bangumiTimeline: ({ types = '1', before = 0, after = 6 } = {}, options) =>
    get('/api/bangumi/timeline', { types, before, after }, { timeout: 20000, ...options }),

  progressive: (bvid, { cid, qn, epId } = {}) =>
    get(`/api/video/${enc(bvid)}/progressive`, { cid, qn, ep_id: epId }, { timeout: 20000 }),

  castOptions: (bvid, { cid, epId, bangumi = false } = {}) =>
    get(`/api/video/${enc(bvid)}/cast/options`, { cid, ep_id: epId, bangumi: bangumi ? 1 : 0 }, { timeout: 30000 }),
  playlists: (options) => get('/api/playlists', null, { timeout: 15000, ...options }),
  createPlaylist: (payload) => post('/api/playlists', payload),
  playlistDetail: (id, options) => get(`/api/playlists/${enc(id)}`, null, { timeout: 15000, ...options }),
  updatePlaylist: (id, payload) => request(`/api/playlists/${enc(id)}`, { method: 'PATCH', body: payload }),
  deletePlaylist: (id) => del(`/api/playlists/${enc(id)}`),
  addPlaylistItem: (id, item) => post(`/api/playlists/${enc(id)}/items`, item),
  removePlaylistItem: (id, bvid, { cid = 0, ep = '' } = {}) => del(`/api/playlists/${enc(id)}/items/${enc(bvid)}`, { cid, ep }),
  live: (roomId, options) =>
    get(`/api/live/${enc(roomId)}`, options && options.qn ? { qn: options.qn } : null, {
      timeout: 20000,
      ...options
    }),
  liveDanmakuInfo: (roomId, options) =>
    get(`/api/live/${enc(roomId)}/danmaku-info`, null, { timeout: 12000, ...options }),

  resolve: (url, options) => get('/api/resolve', { url }, { timeout: 15000, ...options }),

  createDownloadJob: (payload) => post('/api/download/jobs', payload),
  createDownloadBatch: (payload) => post('/api/download/batch', payload, { timeout: 30000 }),
  downloadJob: (id, options) =>
    get(`/api/download/jobs/${enc(id)}`, null, { timeout: 8000, ...options }),
  cancelDownloadJob: (id) => post(`/api/download/jobs/${enc(id)}/cancel`),
  deleteDownloadJob: (id) => del(`/api/download/jobs/${enc(id)}`),
  downloadFileUrl: (id) => `/api/download/jobs/${enc(id)}/file`,

  translateModels: (options) => get('/api/asr/translate/models', null, { timeout: 20000, ...options }),
  asrJobs: (options) => get('/api/asr/jobs', null, { timeout: 12000, ...options }),
  asrJob: (id, options) => get(`/api/asr/jobs/${enc(id)}`, null, { timeout: 15000, ...options }),
  asrCreate: (payload) => post('/api/asr/jobs', payload),
  asrBatch: (payload) => post('/api/asr/batch', payload, { timeout: 120000 }),
  asrUpload: (formData) => request('/api/asr/upload', { method: 'POST', body: formData, timeout: 0 }),
  asrCancel: (id) => post(`/api/asr/jobs/${enc(id)}/cancel`),
  asrDelete: (id) => del(`/api/asr/jobs/${enc(id)}`),
  asrEventsUrl: (id) => `/api/asr/jobs/${enc(id)}/events`,
  asrSubtitleUrl: (id, format = 'srt', translated = 0) =>
    `/api/asr/jobs/${enc(id)}/subtitle?format=${enc(format)}&translated=${translated ? 1 : 0}`,
  asrAudioUrl: (id) => `/api/asr/jobs/${enc(id)}/audio`,

  localModels: (options) => get('/api/asr/local-models', null, { timeout: 20000, ...options }),
  downloadLocalModel: (model) => post('/api/asr/local-models/download', { model }),
  modelJob: (id, options) => get(`/api/asr/local-models/jobs/${enc(id)}`, null, { timeout: 0, ...options }),

  downloadJobs: ({ limit = 200, ...options } = {}) =>
    get('/api/download/jobs', { limit }, { timeout: 12000, ...options })
}
