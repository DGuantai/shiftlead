# Runbook: deploy rollback

- **Owner:** platform on-call
- **Last reviewed:** 2026-09-30

## When

A new version is misbehaving: error rate up, restart loop, wrong results. **Roll back first,
investigate second.**

## Local / Compose

Images are tagged from `SERVICE_VERSION`, so the previous version is still on the machine.

```bash
# 1. Point at the previous version
sed -i 's/^SERVICE_VERSION=.*/SERVICE_VERSION=<previous>/' shopfloor/.env
# 2. Recreate api and worker on the old image, without rebuilding
dc up -d --no-build api worker
# 3. Confirm
dc ps
curl -s localhost:8000/readyz
```

If the old image isn't present locally, check out the previous tag and `make up` (which rebuilds).

## Azure Container Apps (when we're there)

Shift traffic back to the previous revision in the portal or with
`az containerapp ingress traffic set`. Revisions behave differently from Compose: the old
revision may still be running, so this is usually instant. See ADR-0001 on parity gaps.

## Database

**We never roll back migrations** (ADR-0003). Migrations are forward-only and written
expand/contract, so the previous version of the code always works against the current schema.
If you think a migration has to be undone, stop. That is a new forward migration and a
conversation, not a rollback step.

## Restart loops after a deploy

`config.invalid` in the logs means the new version rejected its configuration (exit 78).
Usually a renamed or newly required env var. Rolling back works; so does fixing the variable.
