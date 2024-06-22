.DEFAULT_GOAL := help
CONFIG ?= config.yaml

.PHONY: help install lint fmt test check run up down logs clean

help: ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

install: ## Create the virtualenv from uv.lock
	uv sync --locked

lint: ## Lint and check formatting
	uv run ruff check .
	uv run ruff format --check .

fmt: ## Auto-fix lint issues and format
	uv run ruff check --fix .
	uv run ruff format .

test: ## Run the test suite
	uv run pytest

check: lint test ## What CI runs

run: ## Run the gateway locally with auto-reload (CONFIG=path/to/config.yaml)
	GATEWAY_CONFIG=$(CONFIG) uv run uvicorn llm_gateway.app:create_app --factory --reload --port 8080

up: ## Start gateway + ollama + prometheus + grafana
	docker compose up -d --build

down: ## Stop the stack (keeps the model volume)
	docker compose down

logs: ## Follow gateway logs
	docker compose logs -f gateway

clean: ## Remove caches and the virtualenv
	rm -rf .venv .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
