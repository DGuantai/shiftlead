# ADR-0001 — Monorepo, local-first development and evaluation

- **Status:** Accepted
- **Date:** 2026-12-03 (amended 2026-12-12: how CI is scoped per area, see Decision and Validation)
- **Deciders:** repo owner

## Context

The repository holds five areas that change together but must not import each other:

| Area | Produces | Consumes |
|---|---|---|
| `shopfloor/` (the brownfield app) | logs, metrics, behaviour under fault | config, env vars |
| `observability/` | collectors, dashboards, alerts | shopfloor's telemetry |
| `faults/` | injected failures | scenario specs (`docs/scenarios/*.yaml`) |
| `shiftlead/` (the agent platform) | investigations, proposed changes, PRs | telemetry, scenario specs, shopfloor's code |
| `infra/` | Azure environments | images built from the other areas |

The coupling is through **contracts**, not code: a scenario spec is read by the fault injector
*and* by the eval harness; telemetry is produced by shopfloor and consumed by an observability
tool layer; a future change agent edits shopfloor and is validated by the same CI that
validates human changes. A contract change that lands in one area but not its consumers is the
failure mode we most want to make impossible to merge.

There is one developer. Evaluations will run every scenario many times (tens to hundreds of
runs per change to an agent), so a run must be **cheap** (no per-run cloud cost), **fast**
(seconds to bring up, not minutes), and **resettable** (a known-good state between runs).

## Decision drivers

1. A contract change and all its consumers can be reviewed and merged atomically.
2. An eval run costs nothing marginal and resets to a known state in under a minute.
3. The images that are evaluated locally are byte-identical to the images deployed to Azure.
4. An agent can never weaken the checks that grade it.
5. One person can operate the whole thing.

## Options considered

### Repository layout

| Option | For | Against |
|---|---|---|
| A. **Monorepo** with top-level boundaries | Atomic contract changes; one CI; one place for ADRs; an agent's PR and the evals that grade it live side by side | CI must be path-filtered or every change runs everything; boundaries are enforced by convention and review, not by repo permissions |
| B. Polyrepo (one repo per area) | Hard permission boundaries; independent release cadence | Contract changes become multi-repo choreography; versioning scenario specs across repos is a project in itself; heavy for one developer |
| C. Hybrid (app in its own repo, platform in another) | Closest to the real brownfield situation (another team owns the app) | The change agent and its evals need cross-repo checkout and credentials from day one; doubles CI and secrets surface before there is anything to protect |

### Primary environment

| Option | For | Against |
|---|---|---|
| D. **Docker Compose locally first**, Azure later | Zero marginal cost per eval run; `down -v && up` resets state; Toxiproxy and fault tooling are trivial to wire in; works offline | Parity gaps with Azure (see below); local resources limit scale tests |
| E. Azure from day one | Real managed services and identity from the start | Each eval run costs money and minutes; resets are slow (database restore, revision rollout); one developer spends time on cloud plumbing instead of the platform |
| F. Kubernetes locally (kind/k3d) | Closer to some production estates | Not our target (Azure Container Apps); adds an orchestration layer that no decision needs yet |

## Decision

- A **single monorepo** with the top-level boundaries `shopfloor/`, `observability/`, `faults/`,
  `shiftlead/`, `evals/`, `infra/` and `docs/`. No area imports another area's code. Shared
  artefacts are files with a documented schema (scenario specs, dashboards as code, ADRs).
- **Docker Compose is the primary environment** for development, fault injection and evals.
  Azure Container Apps is a later deployment target for the same images.
- **CI is scoped per area.** Each area's heavy jobs run only when that area (or its own
  workflow file) changes. A workflow does this either with an `on: paths:` filter or, when it
  must report a required status on every PR, with a `changes` job that decides which jobs run
  and an always-run gate job (`if: always()`) that fails unless every job succeeded or was
  skipped on purpose. `shopfloor-ci.yml` uses the second form, and its `ci-gate` job is the
  required status check on `main`: a workflow skipped by `on: paths:` reports no status at all,
  so a required check on it would block unrelated PRs forever. A contract file (for example
  `docs/scenarios/**`) triggers the workflows of every area that reads it.
- **The same images run locally and in the cloud.** Images are built once from multi-stage
  Dockerfiles and tagged from `SERVICE_VERSION`; environments differ only in configuration.
- **12-factor configuration.** All behaviour that differs between environments is set by
  environment variables, validated at startup (ADR-0004). No config files baked per
  environment, no environment-name branches in code.
- **An agent must never be able to edit the tests, scenarios, evals or policies that grade or
  constrain it.** Enforced by two independent mechanisms:
  1. `CODEOWNERS` assigns `docs/adr/`, `docs/scenarios/`, `evals/`, `shiftlead/policies/`,
     every `tests/` directory and `.github/` to the human owner, with branch protection
     requiring code-owner review.
  2. A CI check (`guard-agent-paths`) fails any PR authored by an agent identity that touches a
     path outside an explicit allowlist (initially `shopfloor/api/src/**`,
     `shopfloor/worker/src/**`, `shopfloor/common/src/**`). CODEOWNERS alone is not enough:
     a human approving in a hurry is the failure mode the CI check exists for.

## Consequences

### Positive

- A scenario spec, the fault that implements it, and the eval that grades it change in one PR.
- An eval run is `make reset && make inject S=…`: no cloud cost, a few seconds of setup.
- An agent's proposed change runs through exactly the CI a human change does.

### Negative, with mitigations

| Consequence | Mitigation |
|---|---|
| Every push could run every area's CI | Per-area scoping (`on: paths:` or a `changes` job feeding an always-run gate); contract paths fan out explicitly |
| Boundaries are convention, not repo permissions | No cross-area imports (each area is its own Python project); CODEOWNERS; review |
| **Parity gap: revisions.** Container Apps rolls out revisions with traffic splitting; Compose replaces containers in place. Rollback drills locally do not exercise revision behaviour | Keep the rollback runbook explicit about both; validate revision behaviour in the Azure environment before trusting a rollback drill result |
| **Parity gap: identity.** Locally we use passwords from `.env`; in Azure, managed identity and Key Vault. Auth failures and token expiry cannot be reproduced locally | Connection strings are opaque env vars in code, so swapping auth mode is config-only; add a cloud smoke test at the Azure move |
| **Parity gap: telemetry backend.** Locally logs go to stdout and metrics are scraped from `/metrics`; in Azure, Azure Monitor ingests them with different latency and retention | Stable event names and metric names are the contract (ADR-0004); the observability layer adapts, the app does not |
| Local resources cap load tests (one laptop) | Load tests check relative behaviour (p95 under a budget, queue drains) rather than absolute capacity |
| The agent guard depends on recognising agent identities | Agents run under dedicated bot identities only; the guard fails closed on unknown bot authors |

## Revisit when

- The platform must operate on repositories other than this one (the hybrid option becomes
  the real situation and cross-repo access has to be designed anyway).
- Parity bugs (a behaviour that passed locally and failed in Azure) cost more time than the
  local-first loop saves. Track them with a `parity` label; two in a quarter triggers review.

## Validation

- [ ] Every workflow in `.github/workflows/` is scoped to its area and its own file, either
      with an `on: paths:` filter or with a `changes` job feeding an always-run gate job.
      A docs-only PR skips `shopfloor-ci`'s `checks` and `build-and-integration` jobs and
      `ci-gate` still passes. *CI review, manual check listed in `shopfloor/README.md`.*
- [ ] `docker compose up --wait` brings the full Shopfloor stack to healthy from an empty
      Docker host with no cloud credentials. *CI integration job.*
- [ ] The image deployed is the image tested: CI builds `shopfloor-api:${SERVICE_VERSION}` and
      `shopfloor-worker:${SERVICE_VERSION}` from the same Dockerfiles Compose uses.
      *CI build job.*
- [ ] No Python project imports another area's package (`shopfloor` packages depend only on
      `shopfloor-common`). *`uv sync` resolution, manual check.*
- [ ] Before any agent identity gets write access: `CODEOWNERS` covers the protected paths and
      `guard-agent-paths` blocks an agent PR touching `evals/`. *Manual check, gate for the
      first agent; listed as a known gap in `shopfloor/README.md` until then.*
