# CLAUDE.md — shiftlead

## What this repo is
**Shiftlead** is an AI shift lead for brownfield systems: an agent platform that investigates incidents, proposes fixes and ships changes with evals and approvals. It is wrapped around an existing, non-AI-native application. 
- `shopfloor/` is the **brownfield app**. It stands in for a company's existing production system. It was built in one pass from `SHOPFLOOR_BUILD_PROMPT.md`.
- Everything else (`shiftlead/`, `observability/`, `faults/`, `evals/`, `infra/`) is **Shiftlead**, the AI platform that gets adopted around it. This is where the real work and learning happen.

The owner is an experienced DevOps engineer moving into senior AI engineering / AI platform engineering. The goal is deep, defensible understanding of agent orchestration, evals and observability.

## Brownfield rule
After the initial build, treat `shopfloor/` like another team's code:
- The platform must work **around** it: config, env vars, Toxiproxy, zero-code instrumentation, sidecars, wrappers.
- Changes to `shopfloor/` happen only through small, justified PRs, as an outside platform team would make them. Call out any such change explicitly.
- Never add AI or agent code inside `shopfloor/`.

## How to work with me on the platform
- Before writing more than ~100 lines in `shiftlead/`, `evals/` or `observability/`, give a short plan (files, approach, trade-offs) and wait for my go.
- I own the contracts: ADRs, scenario specs, eval rubrics, policies. If code needs a contract change, stop and propose it.
- Explain non-obvious decisions in commit messages.
- Ask before adding a dependency.
- Never write secrets to files: `.env` (gitignored) locally, Key Vault / managed identity in Azure.
- **Agents must never be able to edit the tests, scenarios, evals or policies that grade or constrain them.**

## Stack and constraints
- Python 3.12, `uv`, FastAPI, psycopg 3, redis-py, pytest, ruff, mypy (strict on new code)
- **Docker Compose locally. No Kubernetes.** Azure for cloud: Container Apps, PostgreSQL Flexible Server, Key Vault, managed identities, Azure Monitor
- Terraform (azurerm); GitHub Actions with OIDC to Azure, no stored secrets
- Agents: LangGraph + Claude models (tiered); MCP for tools; Langfuse + OpenTelemetry for agent tracing

## Layout
- `shopfloor/`: brownfield app (api, worker, common, migrations, loadtest, compose.yaml)
- `observability/`: OTel collector, Grafana LGTM, dashboards and alerts as code
- `faults/`: fault injector driven by `docs/scenarios/*.yaml`
- `shiftlead/`: agents, MCP servers, model gateway, policy gate
- `evals/`: eval harness, datasets, graders, reports
- `infra/terraform/`: Azure
- `docs/`: ADRs, scenarios, runbooks, assessments

## Commands
- `make up` / `make down` / `make load` / `make spike`
- `make test` / `make test-integration` / `make lint` / `make typecheck`
- Later: `make inject S=S01` / `make verify S=S01` / `make reset` / `make eval`