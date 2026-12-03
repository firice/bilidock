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
cp .env.example .env      # 复制一份配置
docker compose pull       # 拉取镜像
docker compose up -d      # 启动
# 打开 http://localhost:3090
```

数据默认落在仓库目录下的 `./data`，换机器时把整个目录拷过去即可；
宿主机端口可以在 `.env` 里用 `BILIDOCK_HOST_PORT` 改。

**登录 B 站账号**（可选，登录后能同步自己的收藏夹）：
浏览器登录 bilibili.com → 开发者工具 → Application → Cookies → `https://www.bilibili.com` →
复制 `SESSDATA`（必填）、`bili_jct`、`DedeUserID`，在「设置 → 账号」粘贴保存。登录信息只存在你自己的数据目录里。

从源码构建：

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

本地开发：

```bash
make install   # 安装依赖
make dev       # 后端 :8088 + 前端 :5199
make test      # 离线测试
make lint      # 静态检查
```

## 配置

常用项都能在 `.env` 里改，也可以启动后在「设置」页面里直接改（保存即生效，不用重启）。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BILIDOCK_HOST_PORT` | `3090` | 宿主机端口 |
| `BILIDOCK_IMAGE` | `ghcr.io/firice/bilidock:latest` | 使用的镜像 |
| `BILIDOCK_SESSDATA` | 空 | B 站登录 Cookie |
| `BILIDOCK_ASR_PROVIDER` | `xfyun` | 转写引擎 |
| `BILIDOCK_ASR_MODEL` | `sensevoice` | 离线引擎的模型 |
| `BILIDOCK_XFYUN_APP_ID` | `100IME` | 讯飞 APPID |
| `BILIDOCK_OPENAI_BASE_URL` | OpenAI | 兼容 `/v1` 的服务地址 |
| `BILIDOCK_OPENAI_API_KEY` | 空 | 用 OpenAI 兼容服务时需要 |
| `BILIDOCK_TRANSLATE_PROVIDER` | `bilibili` | 翻译通道 |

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
