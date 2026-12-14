<script setup>

import { computed, onMounted, reactive, ref } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import ConfirmDialog from '../components/ConfirmDialog.vue'
import AsrEngineSettings from '../components/AsrEngineSettings.vue'
import { api } from '../api'
import { loadHealth, login, loadFavorites, loadHistory, loadSettings, logout, savePrefs, store, toast } from '../store'
import { QUALITY_CHOICES, DEFAULT_PREFS } from '../store'
import { formatBytes } from '../utils/format'
import { useConfirm } from '../composables/useConfirm'

const cookie = reactive({ sessdata: '', bili_jct: '', dede_user_id: '', buvid3: '', raw: '' })
const busy = ref(false)
const error = ref('')

const user = computed(() => store.user)
const health = computed(() => store.health || {})
const asrMeta = computed(() => (store.settings && store.settings.asr) || {})
const prefs = computed(() => store.prefs)
const sponsorCategories = [
  { key: 'sponsor', label: '推广内容' },
  { key: 'selfpromo', label: '自我推广' },
  { key: 'interaction', label: '互动提醒' },
  { key: 'intro', label: '片头' },
  { key: 'outro', label: '片尾' },
  { key: 'preview', label: '预览 / 精华片段' },
  { key: 'filler', label: '填充内容' },
  { key: 'music_offtopic', label: '离题音乐' },
  { key: 'poi_highlight', label: '精彩片段' },
  { key: 'exclusive_access', label: '独家内容' },
  { key: 'chapter', label: '章节' }
]
const sponsorServerInput = ref('')
const sponsorServerError = ref('')

const qualityChoices = QUALITY_CHOICES
const languages = computed(() => asrMeta.value.languages || [])
const translateTargets = computed(() => asrMeta.value.translateTargets || [])

const asrEngine = ref(null)

async function onAsrSaved() {
  await loadSettings()
  await loadHealth()
  if (asrEngine.value) asrEngine.value.syncFromProps()
}

async function doLogin() {
  busy.value = true
  error.value = ''
  try {
    const payload = cookie.raw
      ? { cookie: cookie.raw }
      : {
          sessdata: cookie.sessdata.trim(),
          bili_jct: cookie.bili_jct.trim(),
          dede_user_id: cookie.dede_user_id.trim(),
          buvid3: cookie.buvid3.trim()
        }
    if (!payload.cookie && !payload.sessdata) throw new Error('请填写 SESSDATA')
    const info = await login(payload)
    toast('登录成功：' + ((info && info.name) || '已登录'), 'success')
    Object.keys(cookie).forEach((key) => {
      cookie[key] = ''
    })
  } catch (err) {
    error.value = err.message || '登录失败'
  } finally {
    busy.value = false
  }
}

async function doLogout() {
  if (!window.confirm('确定退出 B 站账号？')) return
  try {
    await logout()
    toast('已退出登录', 'success')
  } catch (err) {
    toast(err.message || '退出失败', 'error')
  }
}

function update(patch) {
  savePrefs(patch, { silent: true })
}

function toggleSponsorCategory(key) {
  const selected = prefs.value.sponsorCategories || []
  const next = selected.includes(key) ? selected.filter((item) => item !== key) : [...selected, key]
  update({ sponsorCategories: next })
}

function addSponsorServer() {
  const endpoint = sponsorServerInput.value.trim().replace(/\/+$/, '')
  if (!/^https?:\/\/[^\s]+$/i.test(endpoint)) {
    sponsorServerError.value = '请输入完整的 HTTP 或 HTTPS 地址'
    return
  }
  const current = prefs.value.sponsorServers || []
  if (current.some((item) => item.toLowerCase() === endpoint.toLowerCase())) {
    sponsorServerError.value = '这个服务器地址已经在列表中'
    return
  }
  if (current.length >= 10) {
    sponsorServerError.value = '最多管理 10 个服务器地址'
    return
  }
  sponsorServerError.value = ''
  sponsorServerInput.value = ''
  update({ sponsorServers: [...current, endpoint] })
}

function moveSponsorServer(index, direction) {
  const next = [...(prefs.value.sponsorServers || [])]
  const target = index + direction
  if (target < 0 || target >= next.length) return
  ;[next[index], next[target]] = [next[target], next[index]]
  update({ sponsorServers: next })
}

function removeSponsorServer(index) {
  const next = [...(prefs.value.sponsorServers || [])]
  next.splice(index, 1)
  update({ sponsorServers: next })
}

async function copy(text, label) {
  try {
    await navigator.clipboard.writeText(text)
    toast(label + '已复制', 'success')
  } catch {
    toast('复制失败', 'error')
  }
}

const apiBase = computed(() => window.location.origin)

const storage = ref(null)
const storageError = ref('')
const pending = ref('')
const confirm = useConfirm()

async function loadStorage() {
  try {
    storage.value = await api.storage()
    storageError.value = ''
  } catch (err) {
    storageError.value = err.message || '读取存储信息失败'
  }
}

async function refreshState() {
  await Promise.allSettled([loadStorage(), loadHistory(), loadFavorites()])
}

async function runAction(id, task, successText) {
  if (pending.value) return null
  pending.value = id
  try {
    const result = await task()
    await refreshState()
    toast(typeof successText === 'function' ? successText(result) : successText, 'success')
    return result || {}
  } catch (err) {
    toast(err.message || '操作失败', 'error')
    return null
  } finally {
    pending.value = ''
  }
}

function describe(item) {
  if (!item.count) return item.label + ' 目前是空的'
  const size = item.bytes ? '（' + formatBytes(item.bytes) + '）' : ''
  return '确定清除' + item.label + '？共 ' + item.count + ' 项' + size + '，操作无法恢复。'
}

async function clearScope(item) {
  const ok = await confirm.ask({ title: '清除' + item.label, message: describe(item), confirmText: '清除', danger: true })
  if (!ok) return
  await runAction('clear-' + item.id, () => api.clearScopes([item.id]), item.label + '已清除')
}

async function clearAll() {
  const ok = await confirm.ask({
    title: '清除全部本地数据',
    message: '包括观看历史、搜索历史、收藏、下载文件、字幕、任务记录与临时缓存。账号登录状态会保留，操作无法恢复。',
    confirmText: '全部清除',
    danger: true
  })
  if (!ok) return
  await runAction('clear-all', () => api.clearScopes(['all']), (res) => res.message || '已清除全部数据')
}

async function doResetSettings() {
  const ok = await confirm.ask({
    title: '一键重置设置',
    message: '把所有偏好设置恢复默认值？账号、历史与下载文件都会保留。',
    confirmText: '重置'
  })
  if (!ok) return
  const result = await runAction('reset-settings', () => api.resetSettings(), '设置已恢复默认')
  if (result && result.prefs) store.prefs = { ...DEFAULT_PREFS, ...result.prefs }
}

async function doResetWebview() {
  const ok = await confirm.ask({
    title: 'WebView 重置',
    message: '会退出 B 站登录、清空服务端 Cookie 与浏览器本地存储，随后自动刷新页面。',
    confirmText: '重置',
    danger: true
  })
  if (!ok) return
  const result = await runAction('reset-webview', () => api.resetWebview(), '登录态已重置，正在刷新…')
  if (!result) return
  try {
    window.localStorage.clear()
    window.sessionStorage.clear()
  } catch {

  }
  try {
    if (window.caches) {
      const keys = await window.caches.keys()
      await Promise.all(keys.map((key) => window.caches.delete(key)))
    }
    if (window.indexedDB && window.indexedDB.databases) {
      const dbs = await window.indexedDB.databases()
      await Promise.all(dbs.filter((db) => db.name).map((db) => window.indexedDB.deleteDatabase(db.name)))
    }
  } catch {

  }
  setTimeout(() => window.location.reload(), 700)
}

async function doFactoryReset() {
  const ok = await confirm.ask({
    title: '恢复出厂设置',
    message: '删除全部本地数据、设置与 B 站登录态（含下载文件），操作无法恢复。',
    confirmText: '恢复出厂',
    danger: true
  })
  if (!ok) return
  const result = await runAction('factory-reset', () => api.factoryReset({ keep_downloads: false }), '已恢复出厂设置')
  if (result) setTimeout(() => window.location.reload(), 900)
}

const totalCount = computed(() => (storage.value ? storage.value.items.reduce((sum, item) => sum + item.count, 0) : 0))

onMounted(() => {
  if (!store.health) store.health = null
  loadStorage()
})
</script>

<template>
  <div class="settings-page page-narrow">
    <h1 class="page-title"><AppIcon name="settings" :size="20" />设置</h1>

    <section class="card card-pad">
      <div class="section-head">
        <h2>B 站账号</h2>
        <span v-if="store.loggedIn" class="badge badge-blue">已登录</span>
        <span v-else class="badge">未登录</span>
      </div>

      <div v-if="store.loggedIn && user" class="account-row">
        <img v-if="user.avatar" class="account-avatar" :src="user.avatar" :alt="user.name" />
        <div class="account-info">
          <strong>{{ user.name }}</strong>
          <span class="muted small">UID {{ user.mid }}</span>
        </div>
        <button class="btn btn-sm btn-danger" type="button" @click="doLogout">退出登录</button>
      </div>

      <template v-else>
        <p class="hint">
          登录后可解锁 1080P+ 高码率、杜比/Hi-Res 音轨、B 站 CC/AI 字幕与收藏夹。Cookie 只保存在服务端 SQLite，不会上传到任何第三方。
        </p>
        <div class="grid-2">
          <label class="field">
            <span class="field-label">SESSDATA</span>
            <input v-model="cookie.sessdata" class="input" type="password" placeholder="必填" autocomplete="off" />
          </label>
          <label class="field">
            <span class="field-label">bili_jct</span>
            <input v-model="cookie.bili_jct" class="input" type="password" placeholder="可选" autocomplete="off" />
          </label>
          <label class="field">
            <span class="field-label">DedeUserID</span>
            <input v-model="cookie.dede_user_id" class="input" placeholder="可选" autocomplete="off" />
          </label>
          <label class="field">
            <span class="field-label">buvid3</span>
            <input v-model="cookie.buvid3" class="input" placeholder="可选，降低风控" autocomplete="off" />
          </label>
        </div>
        <label class="field">
          <span class="field-label">或直接粘贴整段 Cookie</span>
          <textarea v-model="cookie.raw" class="textarea" rows="2" placeholder="SESSDATA=...; bili_jct=...; buvid3=..." />
        </label>
        <p v-if="error" class="error-text">{{ error }}</p>
        <button class="btn btn-primary" type="button" :disabled="busy" @click="doLogin">
          <span v-if="busy" class="spinner" style="width: 14px; height: 14px" />
          <AppIcon v-else name="user" :size="15" />
          登录
        </button>
      </template>
    </section>

    <section class="card card-pad">
      <div class="section-head"><h2>播放偏好</h2></div>
      <div class="grid-2">
        <label class="field">
          <span class="field-label">默认清晰度</span>
          <select class="select" :value="prefs.quality" @change="update({ quality: Number($event.target.value) })">
            <option v-for="item in qualityChoices" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">默认音轨</span>
          <select class="select" :value="prefs.audioQuality" @change="update({ audioQuality: Number($event.target.value) })">
            <option :value="0">自动（最佳）</option>
            <option :value="30280">192K</option>
            <option :value="30232">132K</option>
            <option :value="30216">64K</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">外观主题</span>
          <select class="select" :value="prefs.theme" @change="update({ theme: $event.target.value })">
            <option value="dark">深色</option>
            <option value="light">浅色</option>
          </select>
        </label>
      </div>

      <div class="switch-row">
        <div>
          <strong>自动播放</strong>
          <small>打开播放页后自动开始</small>
        </div>
        <button class="switch" role="switch" :aria-checked="String(prefs.autoplay !== false)" @click="update({ autoplay: prefs.autoplay === false })" />
      </div>
      <div class="switch-row">
        <div>
          <strong>跳过标记片段</strong>
          <small>自动跳过所选类型的片段，转写时也可跳过</small>
        </div>
        <button class="switch" role="switch" :aria-checked="String(prefs.skipSponsor !== false)" @click="update({ skipSponsor: prefs.skipSponsor === false })" />
      </div>
      <div class="sponsor-settings">
        <div class="sponsor-settings-head">
          <strong>自动跳过类型</strong>
          <small>{{ (prefs.sponsorCategories || []).length }} / {{ sponsorCategories.length }} 项</small>
        </div>
        <div class="sponsor-category-grid">
          <label v-for="item in sponsorCategories" :key="item.key" class="sponsor-category">
            <input
              type="checkbox"
              :checked="(prefs.sponsorCategories || []).includes(item.key)"
              @change="toggleSponsorCategory(item.key)"
            />
            <span>{{ item.label }}</span>
          </label>
        </div>
        <p class="hint sponsor-hint">留空时不会自动跳过任何类别。</p>

        <div class="sponsor-server-head">
          <div>
            <strong>标记服务器</strong>
            <small>按列表顺序尝试；前一个不可用时自动使用下一个</small>
          </div>
          <span class="badge">{{ (prefs.sponsorServers || []).length }} / 10</span>
        </div>
        <div v-if="(prefs.sponsorServers || []).length" class="sponsor-server-list">
          <div v-for="(server, index) in prefs.sponsorServers" :key="server" class="sponsor-server-row">
            <span class="sponsor-server-priority">{{ index + 1 }}</span>
            <code>{{ server }}</code>
            <button class="btn-icon" type="button" :disabled="index === 0" :aria-label="'上移服务器 ' + (index + 1)" title="上移，提高优先级" @click="moveSponsorServer(index, -1)">
              <AppIcon name="chevronUp" :size="15" />
            </button>
            <button class="btn-icon" type="button" :disabled="index === prefs.sponsorServers.length - 1" :aria-label="'下移服务器 ' + (index + 1)" title="下移，降低优先级" @click="moveSponsorServer(index, 1)">
              <AppIcon name="chevronDown" :size="15" />
            </button>
            <button class="btn-icon danger" type="button" :aria-label="'删除服务器 ' + (index + 1)" title="删除服务器" @click="removeSponsorServer(index)">
              <AppIcon name="close" :size="15" />
            </button>
          </div>
        </div>
        <p v-else class="hint sponsor-hint">服务器列表为空，当前不会自动跳过标记片段。</p>
        <form class="sponsor-server-add" @submit.prevent="addSponsorServer">
          <input
            v-model="sponsorServerInput"
            class="input"
            type="url"
            placeholder="https://example.com/api/skipSegments"
            aria-label="添加标记服务器地址"
          />
          <button class="btn btn-sm" type="submit" :disabled="(prefs.sponsorServers || []).length >= 10">
            <AppIcon name="plus" :size="14" />添加服务器
          </button>
        </form>
        <p v-if="sponsorServerError" class="error-text sponsor-error">{{ sponsorServerError }}</p>
      </div>
      <div class="switch-row">
        <div>
          <strong>跳过无声</strong>
          <small>播放时跳过长时间静音段落（首次需分析音轨）</small>
        </div>
        <button class="switch" role="switch" :aria-checked="String(prefs.skipSilence === true)" @click="update({ skipSilence: prefs.skipSilence !== true })" />
      </div>
      <div class="switch-row">
        <div>
          <strong>弹幕</strong>
          <small>默认显示弹幕</small>
        </div>
        <button class="switch" role="switch" :aria-checked="String(prefs.danmaku !== false)" @click="update({ danmaku: prefs.danmaku === false })" />
      </div>
    </section>

    <section class="card card-pad">
      <div class="section-head"><h2>内容过滤</h2></div>
      <p class="hint">
        命中关键词或 UP 主的条目会从首页、排行榜、搜索结果里隐藏。多个词用逗号或换行分隔，大小写不敏感。
      </p>
      <div class="grid-2">
        <label class="field">
          <span class="field-label">屏蔽关键词</span>
          <input
            class="input"
            :value="prefs.blockKeywords"
            placeholder="例如：推广, 带货, 切片"
            @change="update({ blockKeywords: $event.target.value })"
          />
        </label>
        <label class="field">
          <span class="field-label">屏蔽 UP 主</span>
          <input
            class="input"
            :value="prefs.blockUploaders"
            placeholder="例如：某某营销号"
            @change="update({ blockUploaders: $event.target.value })"
          />
        </label>
      </div>
      <p v-if="prefs.blockKeywords || prefs.blockUploaders" class="hint">
        当前已隐藏：关键词 {{ (prefs.blockKeywords || '').trim() || '无' }} · UP 主 {{ (prefs.blockUploaders || '').trim() || '无' }}
      </p>
    </section>

    <section class="card card-pad">
      <div class="section-head">
        <h2>AI 转写（ASR）</h2>
        <span class="badge" :class="health.asr && health.asr.available ? 'badge-blue' : ''">
          {{ health.asr ? (health.asr.available ? '可用' : '不可用') : '未知' }}
        </span>
      </div>
      <p class="hint">
        当前引擎：{{ (asrMeta.provider || (health.asr && health.asr.provider)) || 'xfyun' }} ·
        转写模型：{{ asrMeta.model || (health.asr && health.asr.model) || 'iat' }}
        <template v-if="health.asr && health.asr.reason"> · {{ health.asr.reason }}</template>
      </p>
      <AsrEngineSettings ref="asrEngine" :asr="asrMeta" :health="health" @saved="onAsrSaved" />
      <div class="grid-2">
        <label class="field">
          <span class="field-label">默认语言</span>
          <select class="select" :value="prefs.asrLanguage" @change="update({ asrLanguage: $event.target.value })">
            <option v-for="item in languages" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">默认翻译</span>
          <select class="select" :value="prefs.asrTranslateTo" @change="update({ asrTranslateTo: $event.target.value })">
            <option v-for="item in translateTargets" :key="item.value" :value="item.value">{{ item.label }}</option>
          </select>
        </label>
      </div>
    </section>

    <section class="card card-pad">
      <div class="section-head">
        <h2>数据与重置</h2>
        <span v-if="storage" class="badge">{{ totalCount }} 项本地数据</span>
      </div>
      <p class="hint">
        提供「一键重置 / 各项清除 / WebView 重置」。这里的数据都放在服务端数据目录，换设备或清浏览器缓存都不会丢。
      </p>

      <div v-if="storage" class="storage-meta">
        <span>数据目录 <code>{{ storage.dataDir || '服务端数据目录' }}</code></span>
        <span>数据库 {{ formatBytes(storage.database.bytes) }}</span>
        <span>已占用 {{ formatBytes(storage.totalBytes) }}</span>
        <span>磁盘可用 {{ formatBytes(storage.freeBytes) }}</span>
      </div>
      <p v-if="storageError" class="error-text">{{ storageError }}</p>

      <div v-if="storage" class="storage-list">
        <div v-for="item in storage.items" :key="item.id" class="storage-row">
          <div class="storage-text">
            <strong>{{ item.label }}</strong>
            <small>{{ item.hint }}</small>
          </div>
          <span class="storage-count">
            {{ item.count }} 项<template v-if="item.bytes"> · {{ formatBytes(item.bytes) }}</template>
          </span>
          <button class="btn btn-sm" type="button" :disabled="Boolean(pending)" @click="clearScope(item)">
            <span v-if="pending === 'clear-' + item.id" class="spinner" style="width: 12px; height: 12px" />
            <template v-else>清除</template>
          </button>
        </div>
      </div>

      <div class="action-row">
        <button class="btn btn-sm" type="button" :disabled="Boolean(pending)" @click="clearAll">
          <span v-if="pending === 'clear-all'" class="spinner" style="width: 12px; height: 12px" />
          <template v-else>全部清除</template>
        </button>
        <button class="btn btn-sm" type="button" :disabled="Boolean(pending)" @click="doResetSettings">
          <span v-if="pending === 'reset-settings'" class="spinner" style="width: 12px; height: 12px" />
          <template v-else>一键重置设置</template>
        </button>
        <button class="btn btn-sm" type="button" :disabled="Boolean(pending)" @click="doResetWebview">
          <span v-if="pending === 'reset-webview'" class="spinner" style="width: 12px; height: 12px" />
          <template v-else>WebView 重置</template>
        </button>
        <button class="btn btn-sm btn-danger" type="button" :disabled="Boolean(pending)" @click="doFactoryReset">
          <span v-if="pending === 'factory-reset'" class="spinner" style="width: 12px; height: 12px" />
          <template v-else>恢复出厂设置</template>
        </button>
      </div>
      <p class="hint" style="margin: 12px 0 0">
        「一键重置设置」只恢复播放/弹幕/ASR 偏好；「WebView 重置」清登录态与浏览器缓存；「恢复出厂设置」把上面所有数据一并清空。
      </p>
    </section>

    <section class="card card-pad">
      <div class="section-head"><h2>服务信息</h2></div>
      <dl class="info-list">
        <dt>版本</dt>
        <dd>{{ health.version || (store.settings && store.settings.version) || '1.0.0' }}</dd>
        <dt>ffmpeg</dt>
        <dd>{{ health.ffmpeg ? '已安装' : '未安装（下载/ASR 不可用）' }}</dd>
        <dt>API 地址</dt>
        <dd>
          <code>{{ apiBase }}</code>
          <button
            class="btn-icon"
            type="button"
            aria-label="复制 API 地址"
            title="复制 API 地址"
            @click="copy(apiBase, 'API 地址')"
          ><AppIcon name="copy" :size="14" /></button>
        </dd>
        <dt>接口文档</dt>
        <dd><a :href="apiBase + '/docs'" target="_blank" rel="noopener">Swagger UI</a> · <a :href="apiBase + '/openapi.json'" target="_blank" rel="noopener">OpenAPI</a> · <a :href="apiBase + '/api/agent/manifest'" target="_blank" rel="noopener">Agent 清单</a></dd>
        <dt>CLI</dt>
        <dd>
          <code>docker compose exec bilidock python -m app.cli --help</code>
          <button
            class="btn-icon"
            type="button"
            aria-label="复制 CLI 命令"
            title="复制 CLI 命令"
            @click="copy('docker compose exec bilidock python -m app.cli --help', '命令')"
          ><AppIcon name="copy" :size="14" /></button>
        </dd>
      </dl>
    </section>

    <ConfirmDialog
      :open="confirm.state.open"
      :title="confirm.state.title"
      :message="confirm.state.message"
      :confirm-text="confirm.state.confirmText"
      :cancel-text="confirm.state.cancelText"
      :danger="confirm.state.danger"
      @confirm="confirm.accept()"
      @cancel="confirm.cancel()"
    />

    <p class="foot-note">
      BiliDock 是自托管工具，请遵守 B 站用户协议与著作权法，仅下载你有权访问的内容。项目基于 GPL-3.0 许可。
    </p>
  </div>
</template>

<style scoped>
.settings-page {
  display: flex;
  flex-direction: column;
  gap: 20px;
  padding-top: 22px;
  max-width: 880px;
  margin: 0 auto;
}

.page-title {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 0 0 2px;
  font-size: var(--fs-display);
  font-weight: 700;
  letter-spacing: -0.032em;
}
.page-title :deep(svg) {
  width: 18px;
  height: 18px;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 14px;
}
.section-head h2 {
  margin: 0;
  font-size: var(--fs-headline);
  font-weight: 650;
  letter-spacing: -0.022em;
}

.hint {
  margin: 0 0 14px;
  font-size: var(--fs-footnote);
  color: var(--text-2);
  line-height: 1.65;
}

.grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 14px;
}

.account-row {
  display: flex;
  align-items: center;
  gap: 14px;
}
.account-avatar {
  width: 46px;
  height: 46px;
  border-radius: 50%;
  object-fit: cover;
  box-shadow: 0 0 0 1px var(--border);
}
.account-info {
  display: flex;
  flex-direction: column;
  gap: 1px;
  flex: 1;
}
.account-info strong {
  font-size: var(--fs-callout);
  font-weight: 620;
}

.error-text {
  color: var(--red);
  font-size: var(--fs-footnote);
  margin: 10px 0 0;
}

.switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 13px 0;
  border-top: 1px solid var(--separator);
}
.switch-row:first-of-type {
  margin-top: 8px;
}
.switch-row div {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.switch-row strong {
  font-size: var(--fs-callout);
  font-weight: 550;
  letter-spacing: -0.01em;
}
.switch-row small {
  color: var(--text-3);
  font-size: var(--fs-caption);
}

.sponsor-settings {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px 0 16px;
  border-top: 1px solid var(--separator);
}
.sponsor-settings-head,
.sponsor-server-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.sponsor-settings-head strong,
.sponsor-server-head strong {
  font-size: var(--fs-body);
  font-weight: 550;
}
.sponsor-settings-head small,
.sponsor-server-head small {
  display: block;
  margin-top: 2px;
  color: var(--text-3);
  font-size: var(--fs-caption);
}
.sponsor-category-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px;
}
.sponsor-category {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 38px;
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  color: var(--text-2);
  font-size: var(--fs-footnote);
  cursor: pointer;
}
.sponsor-category:has(input:checked) {
  border-color: rgba(0, 174, 236, 0.42);
  background: rgba(0, 174, 236, 0.08);
  color: var(--text);
}
.sponsor-category input {
  accent-color: var(--blue);
}
.sponsor-hint {
  margin: 0;
}
.sponsor-server-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sponsor-server-row {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  padding: 6px 8px;
  border-radius: 10px;
  background: rgba(118, 118, 128, 0.08);
}
.sponsor-server-priority {
  display: grid;
  flex: 0 0 22px;
  width: 22px;
  height: 22px;
  place-items: center;
  border-radius: 50%;
  background: var(--bg-soft);
  color: var(--text-3);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.sponsor-server-row code {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--text-2);
  font-family: var(--font-mono);
  font-size: 11px;
}
.sponsor-server-row .btn-icon {
  flex: none;
  width: 30px;
  height: 30px;
}
.sponsor-server-row .btn-icon:disabled {
  opacity: 0.35;
  cursor: default;
}
.sponsor-server-row .btn-icon.danger {
  color: var(--red);
}
.sponsor-server-add {
  display: flex;
  gap: 8px;
}
.sponsor-server-add .input {
  flex: 1;
  min-width: 0;
}
.sponsor-error {
  margin: -4px 0 0;
}

.storage-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin-bottom: 14px;
  font-size: var(--fs-caption);
  color: var(--text-3);
}
.storage-meta code {
  padding: 1px 7px;
  border-radius: 6px;
  background: rgba(120, 120, 128, 0.18);
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--text-2);
}

.storage-list {
  display: flex;
  flex-direction: column;
  border-radius: var(--radius);
  background: rgba(118, 118, 128, 0.08);
  overflow: hidden;
}
.storage-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 13px 16px;
  transition: background var(--dur) var(--ease);
}
.storage-row:hover {
  background: rgba(118, 118, 128, 0.06);
}
.storage-row + .storage-row::before {
  content: '';
  position: absolute;
  top: 0;
  left: 16px;
  right: 0;
  height: 1px;
  background: var(--separator);
}
.storage-text {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.storage-text strong {
  font-size: var(--fs-body);
  font-weight: 550;
  letter-spacing: -0.01em;
}
.storage-text small {
  color: var(--text-3);
  font-size: var(--fs-caption);
}
.storage-count {
  font-size: var(--fs-footnote);
  color: var(--text-3);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.storage-row .btn {
  background: rgba(120, 120, 128, 0.2);
  color: var(--text-2);
}
.storage-row .btn:hover:not(:disabled) {
  background: rgba(120, 120, 128, 0.32);
  color: var(--text);
}

.action-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 18px;
}

.info-list {
  display: grid;
  grid-template-columns: 96px minmax(0, 1fr);
  gap: 0 16px;
  margin: 0;
  font-size: var(--fs-footnote);
}
.info-list dt {
  color: var(--text-3);
  padding: 11px 0;
  border-top: 1px solid var(--separator);
}
.info-list dd {
  margin: 0;
  padding: 11px 0;
  border-top: 1px solid var(--separator);
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  word-break: break-all;
  min-height: 44px;
}
.info-list dt:first-of-type,
.info-list dd:nth-of-type(1) {
  border-top: none;
}
.info-list code {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--text-2);
}
.info-list a {
  color: var(--blue);
  font-weight: 550;
}
.info-list a:hover {
  text-decoration: underline;
}

.grid-2 + .field {
  margin-top: 16px;
}
.card > .btn,
.card > .error-text {
  margin-top: 14px;
}

.foot-note {
  margin: 4px 0 24px;
  font-size: var(--fs-caption);
  color: var(--text-3);
  line-height: 1.7;
}

@media (max-width: 767px) {
  .page-title {
    font-size: 26px;
  }
  .info-list {
    grid-template-columns: 80px minmax(0, 1fr);
  }
  .sponsor-server-add {
    align-items: stretch;
    flex-direction: column;
  }
}
</style>
