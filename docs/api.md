# BiliDock API 与 CLI 指南

BiliDock 的接口定义以运行实例的 OpenAPI schema 为准。本文补充认证、常用请求字段、错误结构和异步任务流程。

## 文档入口与服务地址

- `GET /openapi.json`：OpenAPI 3 schema。
- `GET /docs`：内置 Swagger UI。
- `GET /api-docs`：BiliDock 的接口速查页面。
- `GET /redoc`：HTTP 307 重定向到 `/api-docs`，当前没有单独部署 ReDoc 页面。

Docker Compose 默认把宿主机 `127.0.0.1:3090` 映射到容器 `8080`。直接运行 Uvicorn 时，应用默认端口是 `8080`；CLI 默认请求 `http://127.0.0.1:8080`，可用 `BILIDOCK_URL` 或 `--api` 修改。

## 认证与错误

认证默认开启。除健康检查、认证 bootstrap/session 和签名媒体请求外，`/api/**` 路由需要认证。机器客户端可使用以下任一种方式：

- 请求头 `X-BiliDock-App-Token: <data-dir>/app.token`。
- 请求头 `Authorization: Bearer <app-token>`。
- `POST /api/auth/session` 的 JSON 字段 `token` 或 `appToken`。

浏览器会话流程是：

1. `GET /api/auth/bootstrap`，取得 `bilidock_session`、`bilidock_csrf` Cookie 和响应中的 `csrfToken`。
2. `POST /api/auth/session`，携带应用令牌、`X-CSRF-Token`（值必须等于 CSRF Cookie）以及同源 `Origin` 或 `Referer`。
3. 后续修改请求继续携带会话 Cookie 和匹配的 `X-CSRF-Token`。

登录 B 站账号使用 `POST /api/auth/cookie`，JSON 字段为 `sessdata`、`bili_jct`、`dede_user_id`、`buvid3` 或完整的 `cookie` 字符串；缺少有效 `SESSDATA` 或校验失败返回 400。`POST /api/auth/logout` 清除登录态，`GET /api/me` 返回当前账号信息。

API 错误统一使用以下结构：

```json
{
  "error": {
    "code": "job_not_found",
    "message": "任务不存在"
  }
}
```

常见状态码包括：400 请求或上游参数错误、401 未登录、403 签名/CSRF/权限错误、404 资源不存在、409 任务或媒体尚未就绪、413 上传过大、422 请求校验失败、502 上游服务失败。

签名 URL 只免除浏览器会话认证，仍然必须通过签名校验和对应的目标主机白名单。通用 `/media`、`/media/hls`、`/img` 使用通用媒体白名单；B 站视频播放链接使用 `/media/bili`，它额外支持 B 站合作 CDN 重定向。

## ASR 任务

### `POST /api/asr/upload`

使用 `multipart/form-data` 上传音视频并创建后台任务。字段包括：`file`、`title`、`language`、`model`、`translateTo`、`translateModel`、`summary`、`skipSponsor`、`skipSilence`。接口会在文件写入并完成基础校验后立即返回排队任务对象，不会等待转写完成。支持的文件后缀包括 mp3、m4a、aac、wav、flac、ogg、opus、mp4、mkv、webm、mov、flv。

### `POST /api/asr/jobs`

从 B 站独立音轨或允许的音频 URL 创建后台任务。

```json
{
  "source": "bilibili",
  "bvid": "BV...",
  "cid": 123,
  "aid": 0,
  "page": 1,
  "duration": 0,
  "bangumi": false,
  "title": "",
  "language": "auto",
  "model": "",
  "translateTo": "",
  "translateModel": "",
  "summary": false,
  "prompt": "",
  "skipSponsor": false,
  "skipSilence": false,
  "silenceDb": -32,
  "silenceMin": 0.8
}
```

`source` 可以是 `bilibili` 或 `url`。`url` 必须通过服务端允许主机和公网地址校验。B 站任务要求同时提供 `bvid` 和 `cid`。接口只创建任务，返回对象中的 `status` 通常是 `queued` 或 `running`。

### `POST /api/asr/batch`

为合集、系列或收藏夹批量创建 ASR 任务。JSON 字段包括 `kind`（season、series、fav）、`id`、`mid`、`limit`（1 至 50）、`language`、`model`、`translateTo`、`translateModel`、`summary` 和 `title`。返回 `count`、`total`、`truncated` 以及每一集的 `jobId`。

### 任务查询与控制

- `GET /api/asr/jobs?limit=50`：返回最近任务。列表中的 `result` 省略字幕数组，并始终带 `hasSegments` 和 `hasSummary` 布尔标记。
- `GET /api/asr/jobs/{job_id}`：返回完整任务，包括 `result.segments`、`result.translatedSegments`、摘要、模型和错误字段。
- `POST /api/asr/jobs/{job_id}/cancel`：取消排队或运行中的任务，返回 `{"ok": true|false}`。
- `DELETE /api/asr/jobs/{job_id}`：删除任务、生成的字幕、保留音频和上传到临时目录的源文件。
- `GET /api/asr/jobs/{job_id}/events`：SSE 进度流，事件名为 `progress` 和 `done`。
- `GET /api/asr/jobs/{job_id}/subtitle?format=srt&translated=0`：下载 srt、vtt、ass、txt 或 json 字幕。字幕还没有生成返回 404 `not_ready`。
- `GET /api/asr/jobs/{job_id}/audio`：仅对已完成且配置了保留音频的 ASR 任务返回 mp3；任务不存在返回 404，任务未完成返回 409 `not_ready`，未保留音频返回 404。

### 模型与设置

- `GET /api/settings`：返回 `asr` 设置、可用 provider、模型、超时和重试策略。摘要模型字段是 `asr.openai.chatModel`，翻译模型字段是 `asr.translate.model`。
- `POST /api/settings/asr`：保存 ASR、摘要、翻译 provider 和模型配置。密钥传空字符串表示不修改，显式传 null 才清空；响应返回掩码后的密钥。
- `POST /api/settings/asr/test`：只探测本地引擎条件，不发网络请求。
- `GET /api/asr/openai/models`：读取已保存 OpenAI 兼容配置的 `/v1/models`。
- `POST /api/asr/openai/models`：临时读取指定 `baseUrl` 和 `apiKey` 的 `/v1/models`，不会保存配置。
- `GET /api/asr/translate/models?refresh=1`：读取当前翻译 provider 的模型列表。
- `GET /api/asr/local-models`、`POST /api/asr/local-models/download`、`GET /api/asr/local-models/jobs/{job_id}`：查询、下载和轮询本地模型。

## 视频、音频和播放接口

- `GET /api/video/{bvid}?p=1`：视频详情。
- `GET /api/video/{bvid}/formats`：列出 DASH 视频/音频流和 progressive 流。`cid` 可选；`sizes=1`（默认）会进行 Range 大小探测，`sizes=0` 只返回估算值。
- `GET /api/video/{bvid}/audio`：返回最佳音频的元数据和签名播放 URL，不直接返回音频文件。没有音频时返回 404 `no_audio`。
- `GET /api/video/{bvid}/stream?type=audio|video|video-only`：302 重定向到签名播放 URL。DASH 视频无法提供 muxed 流时返回 409 `needs_merge`，应创建下载任务。
- `GET /api/video/{bvid}/progressive`：返回单文件 progressive MP4 的 JSON 元数据和签名 URL。
- `GET /api/video/{bvid}/playurl`：播放地址信息。
- `GET /api/video/{bvid}/mpd`：MPD 播放描述。
- `GET /api/video/{bvid}/danmaku?cid=...`、`/comments?aid=...`、`/subtitles?cid=...&aid=...`、`/sponsor`、`/silence?cid=...`：弹幕、评论、字幕和跳过片段接口。字幕接口同时需要视频 `cid` 和 `aid`；缺少参数会返回 422。
- `GET /api/comments/{aid}/replies?root=...&pn=1&ps=20&pages=1`：读取评论楼中楼回复。

B 站视频返回的播放 URL 使用 `/media/bili` 签名代理；普通媒体 URL 使用 `/media`。播放器会保留 Range、Content-Range 和 Accept-Ranges 响应头。

## 下载任务

### `POST /api/download/jobs`

单个下载任务字段包括 `bvid`、`cid`、`qn`、`audioQn`、`type`、`title`、`page`、`ep`、`epId`、`bangumi`、`format`、`lang` 和 `aid`。`type` 可选：`video`、`merged`、`vonly`、`audio`、`mixed`、`hls`、`subtitle`、`danmaku`。

### `POST /api/download/batch`

批量下载可以提交 `items` 数组，或提交 `kind`（season、series、fav）、`id`、`mid`、`limit`。公共字段包括 `qn`、`audioQn` 和 `type`。返回 `count`、`total`、`truncated` 和 `jobs`。

- `GET /api/download/jobs?limit=50`：任务列表；完成任务带 `downloadUrl`。
- `GET /api/download/jobs/{job_id}`：任务详情；完成任务带 `downloadUrl`。
- `POST /api/download/jobs/{job_id}/cancel`：取消任务。
- `DELETE /api/download/jobs/{job_id}`：删除任务及已经生成的文件。
- `GET /api/download/jobs/{job_id}/file`：下载完成文件。任务未完成返回 409 `not_ready`，文件被删除返回 404 `missing`。

## 媒体、认证外的系统接口

- `GET /api/health`：服务、ffmpeg 和 ASR provider 状态。
- `GET /api/system/storage`：数据目录、数据库和可清理范围的统计。
- `POST /api/system/clear`：按 `scopes` 清理 history、search、favorites、downloads、subtitles、jobs、cache。
- `POST /api/system/reset-settings`、`/reset-webview`、`/factory-reset`：重置设置、B 站登录态或全部本地数据。
- `GET/POST/DELETE /api/history`、`GET/POST/DELETE /api/favorites`：本地历史和收藏。

## CLI

CLI 入口是 `backend/app/cli.py`。它优先读取 `--token`、`BILIDOCK_APP_TOKEN`，然后读取 `BILIDOCK_DATA_DIR/app.token`。除 `health` 外均使用 `X-BiliDock-App-Token`：

```bash
PYTHONPATH=backend BILIDOCK_URL=http://127.0.0.1:8088 BILIDOCK_DATA_DIR=./data \
  .venv/bin/python -m app.cli formats BV... --json
```

`asr` 命令默认等待最多 7200 秒；`download` 默认等待最多 3600 秒。`--wait=false` 只创建任务并立即输出任务对象。

更多接口和精确 schema 请以运行实例的 `/openapi.json` 为准。
