# T2RTD developer commands. Requires: uv, Node 20+, and either Docker or a local
# PostgreSQL 16 + Redis 7 matching the URLs in .env.
.PHONY: help install infra-up infra-down db-setup db-reset context api web test lint eval e2e demo-check

help:
	@grep -E '^[a-z-]+:.*?##' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-12s %s\n", $$1, $$2}'

install: ## Install backend and frontend dependencies
	cd backend && uv sync
	cd frontend && npm ci

infra-up: ## Start this project's Postgres (55432) and Redis (56379) in Docker
	docker compose up -d --wait

infra-down: ## Stop the containers (data volume kept)
	docker compose down

db-setup: ## Create schema, load deterministic seed, create reader role, write expected answers
	cd backend && uv run t2rtd setup-db && uv run t2rtd refresh-context

db-reset: db-setup ## Drop and rebuild the demo data (idempotent)

context: ## Rebuild the versioned semantic context after a schema or business-context change
	cd backend && uv run t2rtd refresh-context

api: ## Run the API on :8000
	cd backend && uv run uvicorn t2rtd.api:app --host 127.0.0.1 --port 8000

web: ## Run the frontend on :5173 (proxies /api to :8000)
	cd frontend && npm run dev

test: ## Backend tests (needs seeded DB + Redis; no model key needed)
	cd backend && uv run pytest -q

lint: ## Ruff + TypeScript type check + oxlint
	cd backend && uv run ruff check src tests
	cd frontend && npx tsc -b && npm run lint

eval: ## Deterministic end-to-end evaluation against the running API
	cd backend && uv run python -m t2rtd.evaluate

e2e: ## Browser walkthrough of the demo flow against running API + web (Playwright)
	cd frontend && node e2e/demo-flow.cjs

demo-check: ## Print reader-role policy facts and planner configuration
	cd backend && uv run t2rtd check
