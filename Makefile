# Root Makefile. Shopfloor targets; platform targets arrive with their areas.
SHELL := /bin/bash
.DEFAULT_GOAL := help

SF      := shopfloor
COMPOSE ?= docker compose
DC      := $(COMPOSE) --project-directory $(SF) -f $(SF)/compose.yaml
UV      := cd $(SF) && uv run

.PHONY: help up down logs ps migrate load spike test test-integration lint typecheck fmt build env

help: ## List targets
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-18s %s\n", $$1, $$2}'

env: $(SF)/.env

$(SF)/.env:
	cp $(SF)/.env.example $(SF)/.env
	@echo "created $(SF)/.env from .env.example"

up: env ## Build and start the stack, wait until healthy
	$(DC) up -d --build --wait

down: ## Stop the stack (keeps volumes)
	$(DC) down --remove-orphans

logs: ## Follow logs (S=api for one service)
	$(DC) logs -f --tail=100 $(S)

ps: ## Show service status
	$(DC) ps

migrate: env ## Run migrations (idempotent)
	$(DC) build api
	$(DC) run --rm migrate

build: env ## Build images tagged from SERVICE_VERSION
	$(DC) build

load: env ## Steady load, ~20 rps for 2 minutes (k6 in Compose)
	$(DC) --profile load run --rm k6 run /scripts/steady.js

spike: env ## Spike from 20 to 200 rps and back
	$(DC) --profile load run --rm k6 run /scripts/spike.js

test: ## Unit tests
	$(UV) pytest tests/unit

test-integration: ## Integration tests against the running stack (make up first)
	$(UV) pytest tests/integration -v

lint: ## ruff check + format check
	$(UV) ruff check . && uv run ruff format --check .

typecheck: ## mypy --strict
	$(UV) mypy

fmt: ## Format and autofix
	$(UV) ruff format . && uv run ruff check --fix .
