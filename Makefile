.PHONY: install dev api ui test lint build deploy

install:
	pip install -r requirements.txt pytest ruff
	cd frontend && npm ci

api:            ## FastAPI on :8000 in demo mode (no credentials needed)
	APP_MODE=demo python -m backend

ui:             ## Vite dev server on :5173, proxies /api to :8000
	cd frontend && npm run dev

test:
	pytest
	cd frontend && npm test

lint:
	ruff check . && ruff format --check .
	cd frontend && npm run typecheck

build:
	cd frontend && npm run build

deploy: build   ## Deploy to your dev workspace (needs `databricks auth login`)
	databricks bundle deploy -t dev && databricks bundle run lakehouse_copilot -t dev
