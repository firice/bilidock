# BiliDock

> 一个自托管的 B 站网页客户端，用 Docker 跑起来就能用。

[![build](https://github.com/firice/bilidock/actions/workflows/ci.yml/badge.svg)](https://github.com/firice/bilidock/actions/workflows/ci.yml)
[![stars](https://img.shields.io/github/stars/firice/bilidock?style=flat-square&color=4f8cff&label=stars&v=2)](https://github.com/firice/bilidock/stargazers)
[![forks](https://img.shields.io/github/forks/firice/bilidock?style=flat-square&color=8b5cf6&label=forks&v=2)](https://github.com/firice/bilidock/forks)
[![issues](https://img.shields.io/github/issues/firice/bilidock?style=flat-square&label=issues&v=2)](https://github.com/firice/bilidock/issues)
[![last commit](https://img.shields.io/github/last-commit/firice/bilidock?style=flat-square&label=last%20commit&v=3)](https://github.com/firice/bilidock/commits)
[![license](https://img.shields.io/github/license/firice/bilidock?style=flat-square&color=34d399)](LICENSE)
[![image](https://img.shields.io/badge/ghcr.io-image-4f8cff?style=flat-square&logo=docker&logoColor=white)](https://github.com/firice/bilidock/pkgs/container/bilidock)
[![platform](https://img.shields.io/badge/platform-amd64%20%7C%20arm64-lightgrey?style=flat-square)](https://github.com/firice/bilidock/pkgs/container/bilidock)
[![linux.do](https://img.shields.io/badge/community-linux.do-0f172a?style=flat-square)](https://linux.do)

## 界面预览

截图来自真实运行实例（暗色主题）。

| 首页 | 播放页 |
| --- | --- |
| ![首页](docs/screenshots/home.jpg) | ![播放页](docs/screenshots/watch.jpg) |

| 搜索 | 下载 |
| --- | --- |
| ![搜索](docs/screenshots/search.jpg) | ![批量下载](docs/screenshots/batch-download.jpg) |

| 语音转字幕 | 新番时间表 |
| --- | --- |
| ![AI 转写](docs/screenshots/asr.jpg) | ![新番时间表](docs/screenshots/timeline.jpg) |

| 直播 | 设置 |
| --- | --- |
| ![直播](docs/screenshots/live.jpg) | ![设置](docs/screenshots/settings.jpg) |

## 快速开始

```bash
cp .env.example .env
docker compose pull
docker compose up -d
open http://127.0.0.1:3090
```

数据默认落在仓库目录下的 `./data`，换机器时把整个目录拷过去即可。`./data` 和 `.env` 可能包含应用令牌、密钥、B 站 Cookie、任务文件和字幕，只应放在受限权限目录；备份或迁移时不要把它们上传到仓库、镜像构建上下文或公共网盘。
宿主机端口默认只绑定到 `127.0.0.1`，可以在 `.env` 里用 `BILIDOCK_HOST_PORT` 改。
需要从其他设备访问时，请通过反向代理提供 HTTPS，并按需调整端口绑定。

API 认证默认开启（`BILIDOCK_AUTH_DISABLED=false`）。首次启动会在 `./data/app.token` 生成应用令牌；浏览器界面会自动建立会话。直接调用 Agent 或 REST API 的可信客户端可在每个请求中用 `X-BiliDock-App-Token` 携带该令牌；也可以先请求 `/api/auth/bootstrap`，再用应用令牌和 `X-CSRF-Token` 请求 `/api/auth/session`，之后复用会话 Cookie。签名后的图片、媒体和投屏链接不需要浏览器会话。只有在可信的本地开发环境中才应设置 `BILIDOCK_AUTH_DISABLED=true`。

命令行客户端会自动读取 `BILIDOCK_APP_TOKEN`，未设置时读取 `BILIDOCK_DATA_DIR/app.token`（默认 `./data/app.token`）：

```bash
PYTHONPATH=backend BILIDOCK_URL=http://127.0.0.1:8088 BILIDOCK_DATA_DIR=./data \
  .venv/bin/python -m app.cli search 测试 --json
```

也可以显式传入令牌：`PYTHONPATH=backend .venv/bin/python -m app.cli --api http://127.0.0.1:8088 --token "$(cat data/app.token)" info BV...`。`health` 是公开状态接口；其他 CLI 命令在认证开启时都需要应用令牌。

**登录 B 站账号**（可选，登录后能同步自己的收藏夹）：
浏览器登录 bilibili.com → 开发者工具 → Application → Cookies → `https://www.bilibili.com` →
复制 `SESSDATA`（必填）、`bili_jct`、`DedeUserID`，在「设置 → 账号」粘贴保存。登录信息只存在你自己的数据目录里。

从源码构建：

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

本地开发：

```bash
make install
make dev
make test
make lint
```

## 配置

常用项都能在 `.env` 里改，也可以启动后在「设置」页面里直接改（保存即生效，不用重启）。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BILIDOCK_HOST_PORT` | `3090` | 宿主机端口（默认只绑定 `127.0.0.1`） |
| `BILIDOCK_IMAGE` | `ghcr.io/firice/bilidock:latest` | 使用的镜像 |
| `BILIDOCK_AUTH_DISABLED` | `false` | 是否关闭 API 认证；公网部署不要关闭 |
| `BILIDOCK_APP_TOKEN` | 空 | 应用令牌；留空时自动生成并保存到 `data/app.token` |
| `BILIDOCK_TRUST_PROXY_HEADERS` | `false` | 信任反向代理传入的 `X-Forwarded-*`；只在代理会覆盖这些头且容器端口不直接暴露时开启 |
| `BILIDOCK_SESSDATA` | 空 | B 站登录 Cookie |
| `BILIDOCK_ASR_PROVIDER` | `xfyun` | 转写引擎 |
| `BILIDOCK_ASR_MODEL` | `sensevoice` | 离线引擎的模型 |
| `BILIDOCK_ASR_LANGUAGE` | `auto` | 默认转写语言 |
| `BILIDOCK_ASR_WORKERS` | `1` | 后台 ASR 并发任务数 |
| `BILIDOCK_ASR_MAX_UPLOAD_MB` | `512` | 音频上传大小上限 |
| `BILIDOCK_ASR_KEEP_AUDIO` | `false` | 是否保留任务音频 |
| `BILIDOCK_XFYUN_APP_ID` | 空 | 讯飞 APPID；必须通过 `.env` 或设置页配置自己的凭据 |
| `BILIDOCK_OPENAI_BASE_URL` | `https://api.openai.com/v1` | OpenAI 兼容服务地址 |
| `BILIDOCK_OPENAI_API_KEY` | 空 | 用 OpenAI 兼容服务时需要 |
| `BILIDOCK_OPENAI_ASR_MODEL` | `whisper-1` | OpenAI 兼容转写模型 |
| `BILIDOCK_OPENAI_CHAT_MODEL` | `gpt-4o-mini` | 摘要与章节模型 |
| `BILIDOCK_OPENAI_TIMEOUT` | `300` | OpenAI 转写 / 摘要单次请求上限（秒） |
| `BILIDOCK_ALLOW_PRIVATE_AI_ENDPOINTS` | `false` | 允许 AI 接口访问本地 / 私有 / 保留地址；使用 `host.docker.internal` 时显式设为 `true` |
| `BILIDOCK_TRANSLATE_PROVIDER` | `bilibili` | 翻译通道 |
| `BILIDOCK_TRANSLATE_API_BASE` | 空 | 翻译专用 OpenAI 兼容地址 |
| `BILIDOCK_TRANSLATE_API_KEY` | 空 | 翻译专用 API Key |
| `BILIDOCK_TRANSLATE_MODEL` | 空 | B 站模式留空自动推荐；OpenAI 兼容模式必须填写独立翻译模型 ID |
| `BILIDOCK_TRANSLATE_TIMEOUT` | `120` | 翻译单次请求上限（秒） |

### AI 转写中的三个模型

设置页面会明确区分：**转写模型**负责音频转字幕，**摘要与章节模型**负责总结已生成的字幕，**翻译模型**负责目标语言译文。任务详情会显示实际使用的模型。摘要在有主 OpenAI Key 时使用主地址和摘要模型；没有主 Key 时，B 站模式从 Index-Translate 自动选摘要模型，OpenAI 翻译 provider 则复用其 API 凭据但仍使用独立的摘要模型，不会复用翻译模型。翻译专用地址 / Key 可选，未填写时回退到主 OpenAI 配置。

默认会拒绝本地、私有和保留网络地址，以防止服务端请求伪造。若 BiliDock 在 Docker 中，需要访问宿主机上的 OpenAI 兼容服务，可以在 `.env` 显式开启并重启容器：

```dotenv
BILIDOCK_ALLOW_PRIVATE_AI_ENDPOINTS=true
BILIDOCK_OPENAI_BASE_URL=http://host.docker.internal:8000/v1
```

Docker Desktop 通常可直接解析 `host.docker.internal`。Linux Docker Engine 若无法解析该名称，还需要在 Compose 服务中加入 `extra_hosts: ["host.docker.internal:host-gateway"]`。开启后应只连接你信任的内部服务；此开关会影响摘要、章节、转写和翻译使用的 OpenAI 兼容地址。

若通过 HTTPS 反向代理访问 BiliDock，浏览器会发送 HTTPS Origin。确认代理会覆盖 `X-Forwarded-Proto` / `X-Forwarded-Host`，且后端端口只可由该代理访问后，可在 `.env` 设置 `BILIDOCK_TRUST_PROXY_HEADERS=true` 并重启。直接以 `http://localhost:3090` 访问无需开启。

设置页可以修改 OpenAI 和翻译请求 timeout。timeout 只限制单次网络请求，不限制后台任务总时长。转写、模型发现和摘要没有自动重试；Index-Translate / OpenAI 兼容翻译批次最多尝试两次。Index 和免 Key 直连 provider 在适用时会按段兜底；OpenAI 兼容批次失败不逐条重试。最终失败的字幕会保留原文；摘要失败会保留字幕并显示错误。重试次数目前没有可配置项。

API 参考见 [`docs/api.md`](docs/api.md)；运行实例还提供 `/docs`、`/redoc`、`/openapi.json` 和 `/api-docs`。

## Star 曲线

<a href="https://www.star-history.com/#firice/bilidock&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=firice/bilidock&type=Date&theme=dark">
    <img src="https://api.star-history.com/svg?repos=firice/bilidock&type=Date" alt="bilidock 的 Star 数量变化">
  </picture>
</a>

## 致谢

感谢 [PipePipe](https://github.com/InfinityLoop1308/PipePipe) 开源项目 —— 没有它就没有 BiliDock。

感谢 [LINUX DO](https://linux.do) 社区 —— 项目的想法、测试和反馈都来自那里的讨论。

## 免责

本项目仅供个人学习与自托管使用。请遵守[哔哩哔哩用户协议](https://www.bilibili.com/protocal/licence.html)与著作权法，
只下载你**有权访问**的内容，不要公开传播。因使用产生的任何法律与账号风险由使用者自行承担。

## 许可证

[GPL-3.0-or-later](LICENSE)。版权与第三方内容说明见 [NOTICE](NOTICE)。
