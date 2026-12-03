# ADR-0005 — Toxiproxy in the local data path for resilience testing

- **Status:** Accepted
- **Date:** 2026-12-03
- **Deciders:** repo owner

## Context

Shopfloor's interesting failures are at its edges: a slow database, a Redis that resets
connections, a network that drops packets. We need to reproduce them **on demand, repeatably,
without changing application code**, both for resilience tests and for incident drills that the
agent platform will later be evaluated on (ADR-0001). The fault must hit the same code path that
a real network fault would hit: the driver's socket, the pool's reconnection logic, our timeouts.

## Decision drivers

1. Faults are injected at runtime with no rebuild, restart or code change.
2. The faulted code path is the production code path.
3. Faults are scriptable and reversible (for automated drills and evals).
4. Nothing fault-related ships to production.

## Options considered

| Option | For | Against |
|---|---|---|
| A. No fault tooling (kill containers by hand) | Nothing to build | Only crash faults; no latency, partitions, slow bandwidth; not scriptable in a repeatable way |
| B. **Toxiproxy** as a TCP proxy in front of Postgres and Redis | Latency, jitter, resets, bandwidth limits, timeouts and full cuts via an HTTP API; per-dependency; reversible instantly; well known | One more container; small latency overhead on every call; only TCP-level faults |
| C. `tc netem` inside containers | Kernel-level, very realistic packet behaviour | Needs `NET_ADMIN` and tooling in app images; per-container not per-dependency; harder to reverse cleanly; differs between Docker Desktop and Linux |
| D. App-level fault flags (`if FAULT_DB_SLOW: sleep()`) | Easy to write | **Pollutes production code** with test branches that can be switched on by mistake; tests a *different* path (our sleep, not the driver's socket); faults only where someone anticipated them |

## Decision

- In Docker Compose, **api and worker reach Postgres and Redis only through Toxiproxy.**
  - proxy `postgres`: listens on `toxiproxy:15432`, upstream `postgres:5432`
  - proxy `redis`: listens on `toxiproxy:16379`, upstream `redis:6379`
- Proxies are created at Toxiproxy startup from `shopfloor/toxiproxy/toxiproxy.json`. Faults
  (toxics: `latency`, `reset_peer`, `bandwidth`, `timeout`, `limit_data`) and full cuts
  (`enabled: false`) are applied at runtime through the Toxiproxy HTTP API on port 8474.
- `DATABASE_URL` and `REDIS_URL` for api and worker point at the proxies. This is plain
  configuration; the application has no idea Toxiproxy exists.
- The `migrate` job and test harnesses connect **directly** to Postgres and Redis, so a fault
  under test never prevents setup or assertions.
- **Toxiproxy exists only in non-production environments** (local Compose, CI). Production
  configuration points straight at the managed services.

## Consequences

### Positive

- Repeatable resilience tests and incident drills: "add 800 ms latency to Postgres" is one HTTP
  call, reversed by another.
- The code under test is exactly the code that runs in production.
- The future fault injector (`faults/`) drives scenarios through a stable API.

### Negative, with mitigations

| Consequence | Mitigation |
|---|---|
| Small latency overhead (an extra hop on every DB and Redis call, well under a millisecond locally) | Accepted; load-test budgets are set with the proxy in place, so they are slightly conservative |
| Toxiproxy is a single point of failure for the local stack | Health-checked in Compose; api/worker depend on it being healthy; a dead proxy is obvious |
| Local behaviour differs from production by one hop | Only latency; connection semantics are unchanged (plain TCP passthrough) |
| Someone could point a production config at a proxy | Production config is reviewed; no Toxiproxy image or config exists in `infra/` |
| Only TCP-level faults | Process faults (kill, OOM) use Docker directly; DNS and TLS faults are out of scope for now |

## Revisit when

- Moving to Azure: evaluate **Azure Chaos Studio** (or an equivalent) for faults against managed
  services, since we will not put a proxy in front of production dependencies.
- We need faults Toxiproxy cannot express (DNS failure, TLS errors, disk full).

## Validation

- [ ] api and worker are configured with Toxiproxy addresses only (no direct `postgres:5432` or
      `redis:6379` in their environment). *Code review of `compose.yaml`; integration test
      `test_readyz_fails_when_postgres_cut` proves the path goes through the proxy.*
- [ ] Disabling the `postgres` proxy makes `/readyz` return 503, and re-enabling it recovers.
      *Integration test `test_readyz_fails_when_postgres_cut`.*
- [ ] A latency toxic on `postgres` raises api latency measurably. *Manual check listed in
      `shopfloor/README.md`.*
- [ ] No Toxiproxy reference exists outside local/CI configuration. *Code review.*
