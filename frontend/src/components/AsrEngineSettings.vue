<script setup>

import { computed, onMounted, reactive, ref, watch } from 'vue'
import AppIcon from './AppIcon.vue'
import { api, isAborted } from '../api'
import { toast } from '../store'

const props = defineProps({
  asr: { type: Object, default: null },
  health: { type: Object, default: null }
})
const emit = defineEmits(['saved'])

const form = reactive({
  provider: 'xfyun',
  model: '',
  device: 'auto',
  computeType: 'auto',
  language: 'auto',
  xfyun: { appId: '', apiKey: '', apiSecret: '', host: '' },
  openai: { baseUrl: '', apiKey: '', model: '', chatModel: '', timeout: 300 },
  translate: { provider: 'bilibili', model: '', apiBase: '', apiKey: '', timeout: 120 }
})
const saving = ref(false)
const testing = ref('')
const testResult = reactive({ provider: '', available: null, reason: '', model: '' })
const trModels = ref([])
const trAuto = ref('')
const trError = ref('')
const openaiModels = ref([])
const openaiModelError = ref('')
const openaiModelsLive = ref(false)
const openaiRefreshing = ref(false)

const providers = computed(() => props.asr?.providers || [])
const models = computed(() => props.asr?.models || {})
const notes = computed(() => props.asr?.notes || {})
const retryPolicy = computed(() => props.asr?.retryPolicy || {})
const retryHint = computed(() => {
  const p = retryPolicy.value
  const transcribe = p.asrAutomaticRetry ? '会自动重试' : '不自动重试'
  const summary = p.summaryAutomaticRetry ? '会自动重试' : '不自动重试'
  const attempts = Number(p.translationBatchAttempts) || 2
  const summaryAttempts = Number(p.summaryAttempts) || 1
  const itemFallback = p.translationItemFallback ? 'Index / 免 Key 直连 provider 失败时尝试逐条兜底' : '不逐条兜底'
  const originalFallback = p.failedTranslationKeepsOriginal ? '最终失败条目保留原文' : '最终失败条目不保证保留原文'
  const subtitleFallback = p.failedSummaryKeepsSubtitles ? '失败仍保留字幕' : '失败可能影响字幕'
  return `固定策略（当前不可调）：转写${transcribe}；摘要/章节${summary}；Index / OpenAI 兼容翻译批次最多尝试 ${attempts} 次；${itemFallback}；OpenAI 兼容批次失败不逐条重试；${originalFallback}。摘要最多请求 ${summaryAttempts} 次，${subtitleFallback}。`
})
const current = computed(() => providers.value.find((item) => item.id === form.provider) || null)
const localModels = computed(() => models.value.local || [])
const xfyunVariants = computed(() => models.value.xfyun || [])
const translateOptions = computed(() => props.asr?.translate?.options || [])
const trCurrentDesc = computed(() => {
  const hit = translateOptions.value.find((item) => item.id === form.translate.provider)
  return hit ? hit.desc || '' : ''
})
const openaiTimeout = computed(() => Number(form.openai.timeout) || 300)
const translateTimeout = computed(() => Number(form.translate.timeout) || 120)
const openaiTimeoutHint = computed(() => ['OpenAI 转写和使用主 API Key 的摘要/章节请求：', openaiTimeout.value, ' 秒；连接最多 30 秒（对话连接最多 20 秒）'].join(''))
const translateTimeoutHint = computed(() => ['翻译请求及使用 Index-Translate / 翻译专用 API 的摘要：', translateTimeout.value, ' 秒'].join(''))
const privateEndpointHint = computed(() => props.asr?.allowPrivateAiEndpoints
  ? '已启用私有地址访问；可使用 host.docker.internal 等容器内可达地址。仅用于可信部署。'
  : '默认禁止本地或保留网络地址；Docker 访问宿主机请在 .env 设置 BILIDOCK_ALLOW_PRIVATE_AI_ENDPOINTS=true 后重启。')
const summaryUsesOpenAi = computed(() => Boolean(
  form.openai.apiKey ||
    props.asr?.openai?.hasKey ||
    (form.translate.provider === 'openai' && (form.translate.apiKey || props.asr?.translate?.hasKey))
))
const summaryModeHint = computed(() => {
  if (form.openai.apiKey || props.asr?.openai?.hasKey) return '摘要 / 章节使用上方独立的摘要模型和主 OpenAI 地址。'
  if (summaryUsesOpenAi.value) return '摘要 / 章节复用翻译专用 API 地址与 Key，但使用这里的摘要模型，不使用翻译模型。'
  if (form.translate.provider === 'bilibili') return '未配置 OpenAI Key 时，摘要走 B 站 Index-Translate 并自动选摘要模型；不会复用翻译模型。'
  if (form.translate.provider === 'openai') return '当前没有摘要凭据；请配置主 OpenAI Key，或为翻译专用接口填写 Key 后使用其摘要模型。'
  return '当前没有摘要凭据；配置上方 OpenAI Key，或切换到免 Key 的 B 站 Index-Translate。'
})

const localCatalog = ref([])
const localDir = ref('')
const ghProxy = ref('')
const downloading = ref('')
const downloadJob = ref('')
const downloadProgress = ref(0)
const downloadStage = ref('')

const credValues = reactive({})
const credMasked = computed(() => props.asr?.credentials || {})

const localEngines = computed(() => providers.value.filter((item) => item.kind === 'local'))
const onlineEngines = computed(() => providers.value.filter((item) => item.kind === 'online'))
const otherEngines = computed(() => providers.value.filter((item) => item.kind === 'none'))

const currentModels = computed(() => models.value[form.provider] || [])
const openaiModelOptions = computed(() => {
  const items = [...openaiModels.value]
  const ids = new Set(items.map((item) => item.id))
  for (const id of [form.openai.model, form.openai.chatModel]) {
    if (id && !ids.has(id)) items.push({ id, note: '当前配置' })
  }
  return items
})
const currentCreds = computed(() => (current.value && current.value.credentials) || [])
const LANG_LABELS = { zh: '中文', en: '英语', ja: '日语', ko: '韩语', yue: '粤语', auto: '自动' }
const langText = (langs) => {
  const list = Array.isArray(langs) ? langs : String(langs || '').split(/[,/\s]+/).filter(Boolean)
  return list.map((item) => LANG_LABELS[item] || item).join(' / ') || '多语种'
}

const isSecretCred = (key) => ['apiKey', 'token', 'apiSecret', 'secretKey', 'appSecret'].includes(key)

function credPlaceholder(cred) {
  const stored = (credMasked.value[form.provider] || {})[cred.key]
  if (stored) return `已配置（${stored}），留空则不修改`
  return cred.placeholder || ''
}

function resetCredentials(provider) {
  Object.keys(credValues).forEach((key) => delete credValues[key])
  const meta = providers.value.find((item) => item.id === provider)
  for (const cred of (meta && meta.credentials) || []) credValues[cred.key] = ''
}

async function loadLocalModels() {
  try {
    const data = await api.localModels()
    localCatalog.value = data.items || []
    localDir.value = data.dir || ''
    ghProxy.value = data.ghProxy || ''
  } catch (err) {
    if (!isAborted(err)) localCatalog.value = []
  }
}

async function downloadModel(modelId) {
  if (downloading.value) return
  downloading.value = modelId
  downloadProgress.value = 0
  downloadStage.value = '提交下载任务'
  try {
    const job = await api.downloadLocalModel(modelId)
    downloadJob.value = job.id
    await pollDownload(job.id)
  } catch (err) {
    toast(err.message || '下载失败', 'error')
  } finally {
    downloading.value = ''
    downloadStage.value = ''
  }
}

async function pollDownload(jobId) {
  for (let i = 0; i < 600; i += 1) {
    const job = await api.modelJob(jobId)
    downloadProgress.value = Math.round((job.progress || 0) * 100)
    downloadStage.value = job.stage || ''
    if (job.status === 'done') {
      toast('模型下载完成，可直接选择使用', 'success')
      await loadLocalModels()
      emit('saved')
      return
    }
    if (job.status === 'error' || job.status === 'cancelled') {
      toast(job.message || '下载失败', 'error')
      return
    }
    await new Promise((resolve) => setTimeout(resolve, 1200))
  }
}

const trTesting = ref(false)
const trTestResult = ref(null)
const trProvider = ref('')

async function testTranslate() {
  trTesting.value = true
  trTestResult.value = null
  try {
    trTestResult.value = await api.testTranslate()
  } catch (err) {
    trTestResult.value = { ok: false, error: err.message || '请求失败' }
  } finally {
    trTesting.value = false
  }
}
const languageOptions = computed(() => props.asr?.languages || [
  { value: 'auto', label: '自动检测' },
  { value: 'zh', label: '中文' },
  { value: 'en', label: '英语' },
  { value: 'ja', label: '日语' },
  { value: 'ko', label: '韩语' }
])

function syncFromProps() {
  const a = props.asr
  if (!a) return
  form.provider = a.provider || 'xfyun'
  form.model = a.model || ''
  resetCredentials(form.provider)
  form.device = a.device || 'auto'
  form.computeType = a.computeType || 'auto'
  form.language = a.language || 'auto'
  const x = a.xfyun || {}
  form.xfyun.appId = x.appId || ''
  form.xfyun.apiKey = ''
  form.xfyun.apiSecret = ''
  form.xfyun.host = x.host || ''
  const o = a.openai || {}
  form.openai.baseUrl = o.baseUrl || ''
  form.openai.apiKey = ''
  form.openai.model = o.model || 'whisper-1'
  form.openai.chatModel = o.chatModel || ''
  form.openai.timeout = o.timeout || 300
  const t = a.translate || {}
  form.translate.provider = t.provider || 'bilibili'
  form.translate.model = t.model || ''
  form.translate.apiBase = t.apiBase || ''
  form.translate.apiKey = ''
  form.translate.timeout = Number(t.timeout) || 120
}

async function pick(provider) {
  form.provider = provider
  const meta = providers.value.find((item) => item.id === provider)
  const list = (meta && meta.models) || []
  const stillValid = list.some((item) => item.id === form.model)
  if (!stillValid) form.model = list.length ? list[0].id : ''
  if (meta && meta.id === 'xfyun') form.model = 'iat'
  resetCredentials(provider)
  if (meta && meta.kind === 'local') loadLocalModels()
  if (provider === 'openai' && form.openai.baseUrl) refreshOpenAiModels()
}

async function save() {
  saving.value = true
  try {
    const creds = {}
    for (const cred of currentCreds.value) {
      const value = (credValues[cred.key] || '').trim()
      if (!value) continue
      creds[cred.key] = value
    }
    const payload = {
      provider: form.provider,
      credentials: Object.keys(creds).length ? { [form.provider]: creds } : {},
      device: form.device,
      computeType: form.computeType,
      language: form.language,
      xfyun: { appId: form.xfyun.appId, host: form.xfyun.host },
      openai: {
        baseUrl: form.openai.baseUrl,
        model: form.openai.model,
        chatModel: form.openai.chatModel,
        timeout: Number(form.openai.timeout) || 300
      },
      translate: {
        provider: form.translate.provider,
        model: form.translate.model,
        apiBase: form.translate.apiBase,
        timeout: Number(form.translate.timeout) || 120
      }
    }
    if (form.provider === 'openai') payload.model = form.openai.model
    else if (form.provider !== 'xfyun') payload.model = form.model
    else payload.model = 'iat'

    if (form.xfyun.apiKey) payload.xfyun.apiKey = form.xfyun.apiKey
    if (form.xfyun.apiSecret) payload.xfyun.apiSecret = form.xfyun.apiSecret
    if (form.openai.apiKey) payload.openai.apiKey = form.openai.apiKey
    if (form.translate.apiKey) payload.translate.apiKey = form.translate.apiKey
    await api.saveAsrSettings(payload)
    form.xfyun.apiKey = ''
    form.xfyun.apiSecret = ''
    form.openai.apiKey = ''
    form.translate.apiKey = ''
    resetCredentials(form.provider)
    toast('转写与翻译配置已保存，下一次任务立即生效', 'success')
    emit('saved')
  } catch (err) {
    toast(err.message || '保存失败', 'error')
  } finally {
    saving.value = false
  }
}

async function test() {
  testing.value = form.provider
  try {
    const data = await api.testAsrEngine({ provider: form.provider })
    testResult.provider = data.provider || form.provider
    testResult.available = Boolean(data.available)
    testResult.reason = data.reason || ''
    testResult.model = data.model || ''
    toast(testResult.available ? '引擎可用' : '引擎不可用：' + (testResult.reason || '原因未知'), testResult.available ? 'success' : 'error')
  } catch (err) {
    toast(err.message || '测试失败', 'error')
  } finally {
    testing.value = ''
  }
}

async function loadTranslateModels() {
  try {
    const data = await api.translateModels()
    trModels.value = data.models || []
    trAuto.value = (data.auto && data.auto.model) || ''
    trProvider.value = data.provider || ''
    trError.value = data.live === false && data.error ? data.error : ''
  } catch (err) {
    if (!isAborted(err)) trError.value = err.message || '模型列表不可用'
  }
}

async function refreshOpenAiModels() {
  openaiRefreshing.value = true
  openaiModelError.value = ''
  try {
    const data = await api.openAiModels({ baseUrl: form.openai.baseUrl, apiKey: form.openai.apiKey })
    openaiModels.value = data.models || []
    openaiModelsLive.value = Boolean(data.live)
    openaiModelError.value = data.error || ''
    if (!form.openai.model && openaiModels.value.length) form.openai.model = openaiModels.value[0].id
    if (!form.openai.chatModel && openaiModels.value.length) form.openai.chatModel = openaiModels.value[0].id
  } catch (err) {
    if (!isAborted(err)) openaiModelError.value = err.message || '模型列表不可用'
  } finally {
    openaiRefreshing.value = false
  }
}

watch(
  () => form.translate.provider,
  (value, old) => {
    if (old && value !== old) trTestResult.value = null
    loadTranslateModels()
  }
)

watch(
  () => [
    props.asr && props.asr.provider,
    props.asr && props.asr.model,
    props.asr && props.asr.language,
    props.asr && props.asr.translate && props.asr.translate.provider
  ],
  () => syncFromProps()
)

onMounted(() => {
  syncFromProps()
  loadTranslateModels()
  loadLocalModels()
  if (form.provider === 'openai' && form.openai.baseUrl) refreshOpenAiModels()
})

defineExpose({ syncFromProps })
</script>

<template>
  <div class="asr-engine">
    <div class="engine-picker">
      <label class="field">
        <span class="field-label">转写引擎</span>
        <select class="select" :value="form.provider" @change="pick($event.target.value)">
          <optgroup label="本地（离线，不上传）">
            <option v-for="item in localEngines" :key="item.id" :value="item.id">{{ item.label }}</option>
          </optgroup>
          <optgroup label="在线（需 Key 或免 Key）">
            <option v-for="item in onlineEngines" :key="item.id" :value="item.id">{{ item.label }}</option>
          </optgroup>
          <optgroup v-if="otherEngines.length" label="其它">
            <option v-for="item in otherEngines" :key="item.id" :value="item.id">{{ item.label }}</option>
          </optgroup>
        </select>
      </label>
      <div v-if="current" class="engine-info">
        <p class="engine-desc">{{ current.desc }}</p>
        <span class="engine-state" :class="current.available === false ? 'off' : 'on'">
          {{ current.available === false ? (current.reason || '不可用') : '可用' }}
        </span>
      </div>
    </div>

    <p v-if="notes[form.provider]" class="engine-note">{{ notes[form.provider] }}</p>

    <div v-if="form.provider === 'local'" class="grid-2">
      <label class="field">
        <span class="field-label">本地转写模型</span>
        <select v-model="form.model" class="select">
          <option v-for="item in currentModels" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </label>
      <label class="field">
        <span class="field-label">设备</span>
        <select v-model="form.device" class="select">
          <option value="auto">自动（有 GPU 用 GPU）</option>
          <option value="cpu">CPU</option>
          <option value="cuda">GPU (CUDA)</option>
        </select>
      </label>
    </div>

    <div v-if="form.provider === 'local'" class="local-models">
      <div class="local-models-head">
        <span class="field-label">模型下载（sherpa-onnx）</span>
        <span class="local-hint">
          GitHub 加速：{{ ghProxy === 'direct' ? '已关闭直连' : ghProxy || 'auto' }}
          <template v-if="localDir"> · 目录 {{ localDir }}</template>
        </span>
      </div>
      <ul class="local-list">
        <li v-for="item in localCatalog" :key="item.id" class="local-item">
          <div class="local-meta">
            <span class="local-name">{{ item.label || item.id }}</span>
            <span class="local-sub">{{ item.langLabels || langText(item.langs) }} · 约 {{ item.sizeMb }} MB</span>
          </div>
          <span v-if="item.installed" class="local-badge on">已下载</span>
          <button
            v-else
            class="btn btn-sm btn-ghost"
            type="button"
            :disabled="Boolean(downloading)"
            @click="downloadModel(item.id)"
          >
            {{ downloading === item.id ? `下载中 ${downloadProgress}%` : '下载' }}
          </button>
        </li>
      </ul>
      <p v-if="downloading" class="local-progress">{{ downloadStage }} {{ downloadProgress }}%</p>
    </div>

    <div v-else-if="form.provider === 'xfyun'" class="grid-2">
      <label class="field">
        <span class="field-label">听写服务</span>
        <select class="select" :value="'iat'" disabled>
          <option v-for="item in xfyunVariants" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </label>
      <label class="field">
        <span class="field-label">APPID</span>
        <input v-model="form.xfyun.appId" class="input" placeholder="100IME" />
      </label>
      <label class="field">
        <span class="field-label">APIKey</span>
        <input
          v-model="form.xfyun.apiKey"
          class="input"
          type="password"
          :placeholder="asr && asr.xfyun && asr.xfyun.hasCredentials ? '已配置（留空则不修改）' : '未配置'"
        />
      </label>
      <label class="field">
        <span class="field-label">APISecret</span>
        <input
          v-model="form.xfyun.apiSecret"
          class="input"
          type="password"
          placeholder="留空则不修改"
        />
      </label>
    </div>

    <template v-else>
      <div v-if="currentModels.length || form.provider === 'openai'" class="grid-2">
        <label class="field">
          <span class="field-label">转写模型</span>
          <select v-if="form.provider !== 'openai'" v-model="form.model" class="select">
            <option v-for="item in currentModels" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
          <select v-else v-model="form.openai.model" class="select">
            <option v-for="item in openaiModelOptions" :key="item.id" :value="item.id">{{ item.id }}<template v-if="item.note"> · {{ item.note }}</template></option>
          </select>
        </label>

      </div>
      <div v-if="currentCreds.length && form.provider !== 'openai'" class="grid-2">
        <label v-for="cred in currentCreds" :key="cred.key" class="field">
          <span class="field-label">{{ cred.label }}</span>
          <input
            v-model="credValues[cred.key]"
            class="input"
            :type="isSecretCred(cred.key) ? 'password' : 'text'"
            :placeholder="credPlaceholder(cred)"
          />
        </label>
      </div>
    </template>

    <section class="llm-block">
      <div class="section-sub"><h3>摘要与章节模型</h3></div>
      <p class="engine-note">{{ summaryModeHint }} 转写模型只负责把音频变成字幕；翻译模型只负责生成译文。三种模型各自独立。</p>
      <div class="grid-2">
        <label class="field">
          <span class="field-label">接口地址</span>
          <input v-model="form.openai.baseUrl" class="input" placeholder="https://api.openai.com/v1" />
          <span class="field-hint">{{ privateEndpointHint }}</span>
        </label>
        <label class="field">
          <span class="field-label">API Key</span>
          <input v-model="form.openai.apiKey" class="input" type="password" :placeholder="asr && asr.openai && asr.openai.hasKey ? '已配置（留空则不修改）' : 'sk-…'" />
        </label>
        <label class="field">
          <span class="field-label">请求超时（秒）</span>
          <input v-model.number="form.openai.timeout" class="input" type="number" min="10" max="3600" step="10" />
          <span class="field-hint">{{ openaiTimeoutHint }}</span>
        </label>
        <label v-if="summaryUsesOpenAi" class="field">
          <span class="field-label">摘要与章节模型</span>
          <select v-if="openaiModelOptions.length" v-model="form.openai.chatModel" class="select">
            <option v-for="item in openaiModelOptions" :key="`chat-${item.id}`" :value="item.id">{{ item.id }}<template v-if="item.note"> · {{ item.note }}</template></option>
          </select>
          <input v-else v-model="form.openai.chatModel" class="input" placeholder="gpt-4o-mini" />
        </label>
        <div v-else class="field model-mode">
          <span class="field-label">摘要与章节模型</span>
          <span>{{ summaryModeHint }}</span>
        </div>
        <div class="field model-refresh">
          <span class="field-label">在线模型列表</span>
          <button class="btn btn-sm btn-ghost" type="button" :disabled="openaiRefreshing" @click="refreshOpenAiModels">
            <AppIcon name="refresh" :size="14" />{{ openaiRefreshing ? '刷新中…' : '从 /v1/models 刷新' }}
          </button>
          <span class="model-refresh-note" :class="{ bad: openaiModelError }">{{ openaiModelError || (openaiModelsLive ? `已读取 ${openaiModels.length} 个模型` : '填写地址与 Key 后刷新') }}</span>
        </div>
      </div>
    </section>

    <div class="engine-actions">
      <label class="field engine-lang">
        <span class="field-label">默认语言</span>
        <select v-model="form.language" class="select">
          <option v-for="item in languageOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </label>
      <button class="btn btn-sm btn-ghost" type="button" :disabled="Boolean(testing)" @click="test">
        <AppIcon name="check" :size="14" />{{ testing ? '测试中…' : '测试当前引擎' }}
      </button>
      <button class="btn btn-sm btn-primary" type="button" :disabled="saving" @click="save">
        <AppIcon name="save" :size="14" />{{ saving ? '保存中…' : '保存并立即生效' }}
      </button>
    </div>

    <p v-if="current && current.available === false && current.reason" class="engine-warn">
      {{ current.label }} 当前不可用：{{ current.reason }}
    </p>

    <div class="translate-block">
      <div class="section-sub"><h3>翻译</h3></div>
      <p class="engine-note">翻译模型只在任务勾选目标语言时使用；它与上面的摘要 / 章节模型互不替代。</p>
      <p class="engine-note">{{ retryHint }}</p>
      <div class="grid-2">
        <label class="field">
          <span class="field-label">翻译引擎</span>
          <select v-model="form.translate.provider" class="select">
            <option v-for="item in translateOptions" :key="item.id" :value="item.id">{{ item.label }}</option>
          </select>
        </label>
        <label class="field">
          <span class="field-label">翻译请求超时（秒）</span>
          <input v-model.number="form.translate.timeout" class="input" type="number" min="10" max="3600" step="10" />
          <span class="field-hint">{{ translateTimeoutHint }}</span>
        </label>
        <label v-if="form.translate.provider === 'bilibili'" class="field">
          <span class="field-label">翻译模型</span>
          <select v-model="form.translate.model" class="select">
            <option value="">自动（{{ trAuto || '引擎默认' }}）</option>
            <option v-for="item in trModels" :key="item.id" :value="item.id">{{ item.id }} · {{ item.note }}</option>
          </select>
        </label>
        <template v-if="form.translate.provider === 'openai'">
          <label class="field">
            <span class="field-label">翻译模型（OpenAI 兼容）</span>
            <input v-model="form.translate.model" class="input" placeholder="输入翻译接口支持的模型 ID" />
          </label>
          <label class="field">
            <span class="field-label">接口地址</span>
            <input v-model="form.translate.apiBase" class="input" placeholder="https://api.example.com/v1" />
            <span class="field-hint">{{ privateEndpointHint }}</span>
          </label>
          <label class="field">
            <span class="field-label">API Key</span>
            <input
              v-model="form.translate.apiKey"
              class="input"
              type="password"
              :placeholder="asr && asr.translate && asr.translate.hasKey ? '已配置（留空则不修改）' : '可留空'"
            />
          </label>
        </template>
      </div>
      <div class="translate-test">
        <button class="btn btn-ghost btn-sm" type="button" :disabled="trTesting" @click="testTranslate">
          <span v-if="trTesting" class="spinner" style="width: 12px; height: 12px" />
          <AppIcon v-else name="sparkles" :size="14" />
          测试翻译
        </button>
        <span v-if="trTestResult" class="translate-result" :class="{ bad: trTestResult.ok === false }">
          {{ trTestResult.ok === false ? '不可用：' + trTestResult.error : '「' + trTestResult.source + '」→ ' + trTestResult.translated }}
        </span>
      </div>
      <p class="engine-note">
        <template v-if="form.translate.provider === 'bilibili'">
          B 站官方开源模型，全部免 Key；模型列表从官方 <code>/models</code> 实时拉取，
          <span v-if="trModels.length">当前推荐 {{ trAuto || '自动' }}（{{ trModels.length }} 个可用模型）</span>
          <span v-else>暂时拿不到模型列表{{ trError ? '：' + trError : '' }}</span>
        </template>
        <template v-else>{{ trCurrentDesc || '免 Key 公共通道' }}</template>
      </p>
    </div>
  </div>
</template>

<style scoped>
.translate-test {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
  flex-wrap: wrap;
}

.model-refresh {
  align-items: flex-start;
}
.model-refresh-note {
  font-size: 11px;
  color: var(--text-weak);
  line-height: 1.5;
}
.model-refresh-note.bad {
  color: var(--danger, #ff6b6b);
}
.translate-result {
  font-size: 12.5px;
  color: var(--text-2);
}

.translate-result.bad {
  color: var(--danger, #ff6b6b);
}

.asr-engine {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.engine-picker {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.engine-info {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.local-models {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border: 1px dashed var(--border);
  border-radius: 12px;
}
.local-models-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}
.local-hint {
  font-size: 11px;
  color: var(--text-weak);
}
.local-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.local-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.local-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.local-name {
  font-size: 12px;
  color: var(--text-1);
}
.local-sub {
  font-size: 11px;
  color: var(--text-weak);
}
.local-badge.on {
  font-size: 11px;
  color: var(--green, #34d399);
}
.local-progress {
  margin: 0;
  font-size: 11px;
  color: var(--text-weak);
}
.engine-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-radius: 12px;
  border: 1px solid var(--border);
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: var(--text-2);
}
.engine-card.active {
  border-color: var(--blue);
  background: var(--blue-soft);
}
.engine-card.unavailable {
  opacity: 0.72;
}
.engine-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-1);
}
.engine-desc {
  font-size: 11px;
  color: var(--text-weak);
  line-height: 1.45;
}
.engine-state {
  font-size: 11px;
}
.engine-state.on {
  color: var(--green, #34d399);
}
.engine-state.off {
  color: #fbbf24;
}
.engine-note {
  margin: 0;
  font-size: 11px;
  color: var(--text-weak);
  line-height: 1.55;
}
.engine-warn {
  margin: 0;
  font-size: 12px;
  color: #fbbf24;
}
.engine-actions {
  display: flex;
  align-items: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}
.engine-lang {
  min-width: 150px;
}
.translate-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px dashed var(--border);
}
.section-sub h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
}
</style>
