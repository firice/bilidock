SHELL := /bin/bash
PYTHON ?= python3.15
IMAGE ?= bilidock:local
OWNER ?= OWNER
PNPM ?= pnpm

.PHONY: help install dev test check lint fmt build build-image up up-build down logs ps restart clean owner

help:
	@grep -E '^[a-zA-Z_-]+:[[:space:]]*$$' $(MAKEFILE_LIST) | sed 's/:.*$$//'

install:
	$(PYTHON) -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt
	cd frontend && $(PNPM) install

dev:
	@echo '后端: http://127.0.0.1:8088  前端: http://127.0.0.1:5199'
	BILIDOCK_DATA_DIR=./data BILIDOCK_CORS_ORIGINS=http://127.0.0.1:5199,http://localhost:5199 .venv/bin/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8088 --reload & \
	 cd frontend && $(PNPM) dev

test:
	.venv/bin/python -m pytest -q
	cd frontend && $(PNPM) test

lint:
	.venv/bin/python -m ruff check backend
	.venv/bin/python -m ruff format --check backend

fmt:
	.venv/bin/python -m ruff check backend --fix
	.venv/bin/python -m ruff format backend

build:
	cd frontend && $(PNPM) build

check: lint test build

up:
	docker compose up -d

build-image:
	docker build -t $(IMAGE) .

up-build:
	docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=200 bilidock

ps:
	docker compose ps

restart:
	docker compose restart bilidock

owner:
	@test -n "$(OWNER)" || (echo '用法: make owner OWNER=yourname'; exit 1)
	sed -i.bak -e 's|firice/bilidock|$(OWNER)/bilidock|g' \
	  docker-compose.yml .env.example README.md Dockerfile \
	rm -f docker-compose.yml.bak .env.example.bak README.md.bak Dockerfile.bak
	@echo "已把镜像地址改为 ghcr.io/$(OWNER)/bilidock"


clean:
	rm -rf frontend/dist .pytest_cache .ruff_cache
	find backend -name __pycache__ -type d -prune -exec rm -rf {} +
