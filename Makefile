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

# ---- Terraform (Azure) ----
ENV ?= dev
TF  := terraform -chdir=infra/terraform
export ARM_SUBSCRIPTION_ID ?= $(shell az account show --query id -o tsv 2>/dev/null)

.PHONY: tf-init tf-plan tf-apply tf-output tf-destroy
tf-init:     ## Connect Terraform to its remote state (once, or after backend/provider changes)
	$(TF) init -upgrade -backend-config=backend.hcl

# CI decides which image runs (deploy-dev workflow); Terraform owns the rest.
# So plan with the image tag that is live right now: Terraform then never
# rolls a deploy back. Falls back to image_tag in $(ENV).tfvars when nothing
# is deployed yet (a fresh environment).
tf-plan:     ## Show what would change and save the plan
	@TAG=$$(az containerapp show -g rg-shopfloor-$(ENV) -n api \
	    --query "properties.template.containers[0].image" -o tsv 2>/dev/null | sed 's/.*://'); \
	if [ -n "$$TAG" ]; then echo "Planning with the live image tag $$TAG"; set -- -var "image_tag=$$TAG"; fi; \
	$(TF) plan -var-file=$(ENV).tfvars "$$@" -out=$(ENV).tfplan

tf-apply:    ## Apply exactly the plan you just reviewed
	$(TF) apply $(ENV).tfplan

tf-output:   ## Print outputs (URLs, names)
	$(TF) output

tf-destroy:  ## Tear the environment down (asks for confirmation)
	$(TF) destroy -var-file=$(ENV).tfvars

	
# --- observability (local monitoring: Prometheus, Alertmanager, Grafana) ---
OBS := $(COMPOSE) -f observability/compose.yaml
PROMTOOL := docker run --rm -v $(CURDIR)/observability/prometheus:/rules:ro -w /rules \
	--entrypoint promtool prom/prometheus:v3.17.0

.PHONY: obs-up obs-down obs-ps obs-reload obs-test obs-alerts
obs-up:      ## Start the monitoring stack next to Shopfloor (make up first)
	@docker network inspect shopfloor_default >/dev/null 2>&1 || \
	    { echo "Shopfloor isn't running. Run make up first."; exit 1; }
	$(OBS) up -d --wait
	@echo "Prometheus: http://localhost:9090   Alertmanager: http://localhost:9093   Grafana: http://localhost:3000"

obs-down:    ## Stop the monitoring stack (keeps its data)
	$(OBS) down

obs-ps:      ## Show monitoring containers
	$(OBS) ps

obs-reload:  ## Make Prometheus re-read its config and alert rules
	curl -fsS -X POST http://localhost:9090/-/reload && echo "reloaded"

obs-test:    ## Check alert rules and run their unit tests (no stack needed)
	$(PROMTOOL) check rules alerts.yml
	$(PROMTOOL) test rules alerts.test.yml

obs-alerts:  ## Follow alerts as the webhook stub receives them
	$(OBS) logs -f --no-log-prefix webhook-stub


# --- faults (local fault injection; scenarios in docs/scenarios/) ----------
FAULTS := python3 faults/faults.py

.PHONY: fault-inject fault-reset fault-status
fault-inject: ## Break something on purpose: make fault-inject S=S03
	@test -n "$(S)" || { echo "usage: make fault-inject S=S01 (S01..S05)"; exit 1; }
	$(FAULTS) inject $(S)

fault-reset: ## Put it back: make fault-reset S=S03, or S=all
	$(FAULTS) reset $(or $(S),all)

fault-status: ## Show which scenarios are currently injected
	@$(FAULTS) status

# --- shiftlead (the AI platform; its own uv project in shiftlead/) ---------
SL := cd shiftlead && uv run

.PHONY: sl-sync sl-test sl-lint sl-typecheck sl-fmt sl-config
sl-sync:      ## Install Shiftlead's dependencies (after changing pyproject.toml)
	cd shiftlead && uv sync

sl-test:      ## Shiftlead unit tests
	$(SL) pytest

sl-lint:      ## Shiftlead ruff check + format check
	$(SL) ruff check . && uv run ruff format --check .

sl-typecheck: ## Shiftlead mypy --strict
	$(SL) mypy

sl-fmt:       ## Format and autofix Shiftlead code
	$(SL) ruff format . && uv run ruff check --fix .

sl-config:    ## Show the settings Shiftlead would use (secrets masked)
	$(SL) python -m shiftlead

.PHONY: sl-mcp-docker sl-smoke-docker
sl-mcp-docker:   ## Run the docker-readonly MCP server on stdio (an MCP client starts this)
	$(SL) python -m shiftlead.mcp_servers.docker_readonly

sl-smoke-docker: ## Start docker-readonly like a real client would and call every tool
	$(SL) python -m shiftlead.mcp_servers.smoke docker

.PHONY: sl-mcp-obs sl-smoke-obs
sl-mcp-obs:      ## Run the observability MCP server on stdio (an MCP client starts this)
	$(SL) python -m shiftlead.mcp_servers.observability

sl-smoke-obs:    ## Start the observability server like a real client would and call every tool
	$(SL) python -m shiftlead.mcp_servers.smoke obs
