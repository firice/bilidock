# API 与 ASR 指南

BiliDock 的完整 OpenAPI 文档由运行中的 FastAPI 自动生成：

- `GET /docs`：Swagger UI。
- `GET /redoc`：ReDoc。
- `GET /openapi.json`：OpenAPI 3 schema。
- `GET /api-docs`：项目提供的 API 文档入口。

本文列出 AI 转写常用接口。接口地址默认是 `http://127.0.0.1:3090`，响应为 JSON；错误通常使用 HTTP 4xx/5xx 和 `detail` 或 `error` 字段。

API 认证默认开启。浏览器会自动完成会话初始化；可信的 Agent/REST 客户端可在每个请求中用 `X-BiliDock-App-Token` 携带数据目录中的 `app.token`，无需浏览器 Cookie 或 CSRF 令牌。需要使用会话模式时，先请求 `GET /api/auth/bootstrap` 获取 CSRF Cookie 和令牌，再用应用令牌和 `X-CSRF-Token` 请求 `POST /api/auth/session`，之后复用返回的会话 Cookie 和 CSRF 令牌访问其他接口。签名后的 `/img`、`/media`、`/media/hls` 和 `/api/cast/...` 只依靠 URL 签名，供图片、播放器和外部投屏设备直接访问。

CLI 客户端的源码入口是 `backend/app/cli.py`。从仓库根目录运行时，请把 `backend` 放入 Python 模块路径；它会读取 `BILIDOCK_APP_TOKEN`，或读取 `BILIDOCK_DATA_DIR/app.token`（默认 `./data/app.token`）：

```bash
PYTHONPATH=backend BILIDOCK_URL=http://127.0.0.1:8088 BILIDOCK_DATA_DIR=./data \
  .venv/bin/python -m app.cli formats BV... --json
```

`--token` 可覆盖自动读取的令牌。除 `health` 外，CLI 命令均通过 `X-BiliDock-App-Token` 访问受保护接口。

## 任务流程

### `POST /api/asr/upload`

上传音频并创建后台转写任务。使用 `multipart/form-data`，字段包括 `file`、`language`、`model`、`translateTo`、`translateModel`、`summary`、`skipSilence` 和 `skipSponsor`。上传接口由浏览器保持等待，任务本身在后台执行；没有总任务超时。

### `POST /api/asr/jobs`

从 B 站视频音轨或允许的音频 URL 创建任务。JSON 字段包括：

```json
{
  "source": "bilibili",
  "bvid": "BV...",
  "cid": 123,
  "language": "auto",
  "model": "",
  "translateTo": "",
  "translateModel": "",
  "summary": false,
  "skipSilence": false,
  "skipSponsor": false
}
```

`source` 也可以是 `url`，此时必须提供通过服务端 URL 校验的 `url`。成功响应返回任务对象和 `id`；任务状态通过下面的接口查询。

### `GET /api/asr/jobs?limit=50`

返回最近任务列表。列表结果会省略 `segments` 和 `translatedSegments` 数组，并附带 `hasSegments` / `hasSummary` 标记；完整字幕段需要读取任务详情。

### `GET /api/asr/jobs/{job_id}`

返回完整任务详情，包括 `result.segments`、可选的 `result.translatedSegments`、`result.summary`、`result.summaryModel`、`result.translationModel`、转写模型信息、`summaryError` 和 `translationError`。摘要或翻译失败不会使已经完成的字幕变成失败。

### `POST /api/asr/jobs/{job_id}/cancel`

取消排队或正在运行的任务。完成或失败的任务不能恢复。

### `DELETE /api/asr/jobs/{job_id}`

删除任务及其关联的临时数据。

### `GET /api/asr/jobs/{job_id}/events`

以 Server-Sent Events 推送任务进度。事件中包含阶段、进度和消息。

### `GET /api/asr/jobs/{job_id}/subtitle?format=srt&translated=0`

下载 `srt`、`vtt`、`ass`、`txt` 或 `json` 字幕。`translated=1` 下载译文；没有译文时返回错误。

### `GET /api/asr/jobs/{job_id}/audio`

读取任务保存的音频（如果配置允许保留音频）。

## 模型与设置接口

### `GET /api/settings`

返回 ASR 设置、可用引擎和模型目录。界面将三种用途分开显示：

- **转写模型**：把音频转换为字幕，例如本地模型、讯飞或 OpenAI 兼容 ASR 模型。
- **摘要与章节模型**：根据字幕生成摘要、要点和章节。配置字段是 `asr.openai.chatModel`，实际使用模型会回写到任务的 `summaryModel`。
- **翻译模型**：只在任务指定目标语言时生成译文，字段是 `asr.translate.model`；实际使用模型会回写到 `translationModel`。OpenAI 兼容 provider 必须配置此模型 ID，不会借用摘要模型。

摘要使用主 OpenAI Key 时走 `BILIDOCK_OPENAI_BASE_URL` 和 `BILIDOCK_OPENAI_CHAT_MODEL`；没有主 Key 时，B 站模式会从 Index-Translate 自动选择摘要模型，OpenAI provider 则复用其 API 凭据但仍使用独立的 `openai_chat_model`。两种情况都不复用 `translate_model`。翻译请求使用独立的翻译模型；如填写了翻译专用地址或 Key，则优先使用该配置，否则回退到主 OpenAI 地址和 Key。

返回的 `asr.openai.timeout` 默认 300 秒，`asr.translate.timeout` 默认 120 秒；两者都可在设置页面修改，也可通过环境变量 `BILIDOCK_OPENAI_TIMEOUT` 和 `BILIDOCK_TRANSLATE_TIMEOUT` 设置。OpenAI 转写连接建立超时为 30 秒，对话请求（包括 OpenAI 兼容翻译）为 20 秒，Index-Translate 和免 Key 直连 provider 为 15 秒；模型发现连接建立超时为 10 秒。其他在线 ASR provider 默认请求上限为 120 秒、连接上限为 15 秒；讯飞 WebSocket 建连超时为 20 秒，结束帧后的等待上限为 30 秒。

### `POST /api/settings/asr`

保存 ASR 引擎、转写模型、OpenAI 兼容地址与摘要模型、翻译 provider / 模型 / 地址 / Key 和 timeout。保存后立即生效；Key 在响应中只返回掩码。

### `POST /api/asr/openai/models` 与 `GET /api/asr/openai/models`

读取 OpenAI 兼容服务的 `/v1/models`。POST 可临时传 `baseUrl` 和 `apiKey`，不会保存；GET 使用已保存配置。请求固定最多等待 20 秒，连接建立最多 10 秒。

### `GET /api/asr/translate/models`

读取 B 站 Index-Translate 可用模型和自动推荐（可用 `?refresh=1` 强制刷新）；OpenAI 兼容 provider 返回已配置的独立翻译模型；其他 provider 返回其固定 provider 信息。

## 超时、重试和失败处理

- ASR 上传、OpenAI 兼容 ASR、在线 ASR 和模型发现没有整任务自动重试；任务没有可修改的重试次数设置。
- B 站 Index-Translate 和 OpenAI 兼容翻译批次最多请求 2 次。Index-Translate 失败后按段降级；免 Key 直连 provider 在批量请求失败时也会按段兜底。OpenAI 兼容批次失败后不逐条重试。最终无法翻译的条目保留原文。
- 摘要只请求 1 次；摘要失败会在 `summaryError` 中显示，字幕和译文仍然保留。
- timeout 是单次网络请求上限，不是整个任务上限。

更多字段和非 ASR 路由请以运行实例的 `/openapi.json` 为准。
