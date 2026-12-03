SHELL := /bin/bash
PYTHON ?= python3.12
IMAGE ?= bilidock:local
OWNER ?= OWNER
PNPM ?= pnpm

.PHONY: help install dev test check lint fmt build build-image up up-build down logs ps restart clean owner

help: ## 显示所有命令
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## 安装后端与前端依赖
	$(PYTHON) -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
	cd frontend && $(PNPM) install

dev: ## 本地开发：后端 8088 + Vite 5199（需先 make install）
	@echo '后端: http://127.0.0.1:8088  前端: http://127.0.0.1:5199'
	BILIDOCK_DATA_DIR=./data .venv/bin/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8088 --reload & \
	 cd frontend && $(PNPM) dev

test: ## 运行后端离线测试（不联网）
	.venv/bin/python -m pytest -q

lint: ## Ruff 静态检查与格式检查
	.venv/bin/python -m ruff check backend
	.venv/bin/python -m ruff format --check backend

fmt: ## 自动修复 + 格式化
	.venv/bin/python -m ruff check backend --fix
	.venv/bin/python -m ruff format backend

build: ## 构建前端产物 frontend/dist
	cd frontend && $(PNPM) build

check: lint test build ## 提交前自检：lint + 离线测试 + 前端构建

up: ## 用在线镜像启动（compose）
	docker compose up -d

build-image: ## 本地构建镜像
	docker build -t $(IMAGE) .

up-build: ## 用本地源码构建并启动
	docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build

down: ## 停止并移除容器
	docker compose down

logs: ## 查看容器日志
	docker compose logs -f --tail=200 bilidock

ps: ## 查看容器状态
	docker compose ps

restart: ## 重启容器
	docker compose restart bilidock

owner: ## 把镜像/文档里的 owner 占位符换成你的 GitHub 用户名：make owner OWNER=yourname
	@test -n "$(OWNER)" || (echo '用法: make owner OWNER=yourname'; exit 1)
	sed -i.bak -e 's|firice/bilidock|$(OWNER)/bilidock|g' \
	  docker-compose.yml .env.example README.md Dockerfile \
	rm -f docker-compose.yml.bak .env.example.bak README.md.bak Dockerfile.bak
	@echo "已把镜像地址改为 ghcr.io/$(OWNER)/bilidock"


clean: ## 清理本地构建产物（不动数据卷）
	rm -rf frontend/dist .pytest_cache .ruff_cache
	find backend -name __pycache__ -type d -prune -exec rm -rf {} +
