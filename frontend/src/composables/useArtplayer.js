
import Artplayer from 'artplayer'
import artplayerPluginDanmuku from 'artplayer-plugin-danmuku'
import dashjs from 'dashjs'
import Hls from 'hls.js'
import mpegts from 'mpegts.js'

export const PLAYER_THEME = '#fb7299'

export function danmakuSpeedToDuration(speed) {
  const value = Number(speed) || 1
  return Math.min(10, Math.max(1, 8 / value))
}

export function danmakuMarginBottom(area) {
  const value = Math.min(1, Math.max(0.1, Number(area) || 0.5))
  return `${Math.round((1 - value) * 100)}%`
}

export function useArtplayer() {
  let art = null
  let engine = null

  function disposeEngine() {
    if (!engine) return
    const current = engine
    engine = null
    try {
      current.destroy()
    } catch (err) {
      console.warn('[BiliDock] 释放播放引擎失败', err)
    }
  }

  function mount(container, options = {}) {
    disposeEngine()

    const customType = {
      mpd(video, url, owner) {
        disposeEngine()
        const player = dashjs.MediaPlayer().create()
        engine = { kind: 'dash', player, destroy: () => player.reset() }
        player.on('error', (event) => owner.emit('dash-error', event))
        player.initialize(video, url, Boolean(owner.option.autoplay))
      },
      m3u8(video, url, owner) {
        disposeEngine()
        if (Hls.isSupported()) {
          const hls = new Hls({
            enableWorker: true,

            lowLatencyMode: true,
            liveSyncDurationCount: 3,
            liveMaxLatencyDurationCount: 6,
            maxBufferLength: 20,
            maxMaxBufferLength: 40,
            backBufferLength: 30,
            manifestLoadingMaxRetry: 4,
            levelLoadingMaxRetry: 6,
            fragLoadingMaxRetry: 8,
            fragLoadingRetryDelay: 500
          })
          engine = { kind: 'hls', player: hls, destroy: () => hls.destroy() }
          let recoveries = 0
          hls.on(Hls.Events.ERROR, (_event, data) => {
            if (!data || !data.fatal) return

            if (recoveries < 2) {
              recoveries += 1
              if (data.type === Hls.ErrorTypes.MEDIA_ERROR) {
                hls.recoverMediaError()
              } else {
                hls.startLoad()
              }
              return
            }
            owner.emit('hls-error', { ...data, recoveries })
          })
          hls.on(Hls.Events.MANIFEST_PARSED, () => owner.emit('hls-ready', { levels: hls.levels.length }))
          hls.on(Hls.Events.LEVEL_SWITCHED, () => owner.emit('hls-level', { index: hls.currentLevel }))
          hls.loadSource(url)
          hls.attachMedia(video)
        } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
          video.src = url
          engine = { kind: 'native-hls', destroy: () => {} }
        } else {
          owner.emit('hls-error', { type: 'unsupported', details: '当前浏览器不支持 HLS' })
        }
      },
      audio(video, url) {

        disposeEngine()
        video.src = url
        engine = { kind: 'audio', destroy: () => {} }
      },
      flv(video, url, owner) {
        disposeEngine()
        if (!mpegts.isSupported()) {
          owner.emit('flv-error', { type: 'unsupported', detail: '当前浏览器不支持 FLV' })
          return
        }
        const player = mpegts.createPlayer(
          { type: 'flv', url, isLive: true, hasAudio: true, hasVideo: true },
          { enableStashBuffer: false, liveBufferLatencyChasing: true, lazyLoad: false }
        )
        engine = {
          kind: 'flv',
          player,
          destroy: () => {
            try {
              player.pause()
            } catch {

            }
            try {
              player.unload()
            } catch {

            }
            try {
              player.detachMediaElement()
            } catch {

            }
            try {
              player.destroy()
            } catch {

            }
          }
        }
        player.attachMediaElement(video)
        player.on(mpegts.Events.ERROR, (type, detail) => owner.emit('flv-error', { type, detail }))
        try {
          player.load()
        } catch (err) {
          owner.emit('flv-error', { type: 'load', detail: String(err) })
        }
      }
    }

    const danmaku = options.danmaku || {}
    const plugin = artplayerPluginDanmuku({
      danmuku: [],
      speed: danmakuSpeedToDuration(danmaku.speed),
      opacity: typeof danmaku.opacity === 'number' ? danmaku.opacity : 0.85,
      fontSize: danmaku.fontSize || 25,
      margin: [0, danmakuMarginBottom(danmaku.area)],
      antiOverlap: true,
      synchronousPlayback: false,
      visible: danmaku.enabled !== false,
      emitter: false,
      heatmap: false,
      theme: 'dark'
    })

    art = new Artplayer({
      container,
      url: options.url || '',
      type: options.type || '',
      poster: options.poster || '',
      autoplay: Boolean(options.autoplay),
      volume: 0.7,
      muted: false,
      theme: PLAYER_THEME,
      lang: 'zh-cn',
      id: options.id || '',
      setting: false,
      playbackRate: true,
      aspectRatio: false,
      fullscreen: true,
      fullscreenWeb: true,
      miniProgressBar: true,
      autoOrientation: true,
      airplay: true,
      hotkey: false,
      pip: false,
      autoSize: false,
      autoMini: false,
      autoPlayback: false,
      lock: true,
      backdrop: true,
      playsInline: true,
      screenshot: false,
      moreVideoAttr: { preload: 'auto' },
      customType,
      settings: [],
      controls: [],
      plugins: options.danmaku === false ? [] : [plugin]
    })

    if (typeof window !== 'undefined') window.__bilidockArt = art

    return art
  }

  function destroy() {
    disposeEngine()
    if (art) {
      const instance = art
      art = null
      try {
        instance.destroy()
      } catch (err) {
        console.warn('[BiliDock] 销毁播放器失败', err)
      }
    }
  }

  function getArt() {
    return art
  }

  return { mount, destroy, disposeEngine, getArt, get engineKind() { return engine ? engine.kind : '' } }
}
