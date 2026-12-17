# Fault injector

Breaks the local Shopfloor stack on purpose, one scenario at a time, and puts
it back. The scenarios (what breaks, what it should look like, the correct
diagnosis) are in [`docs/scenarios/`](../docs/scenarios/).

```
make up && make obs-up          # Shopfloor + monitoring running
make fault-inject S=S03         # break it
make obs-alerts                 # watch alerts arrive (Ctrl+C to stop)
make fault-status               # what is currently broken
make fault-reset S=S03          # put it back (S=all resets everything)
```

Add `--dry-run` to see the commands without running them:
`python3 faults/faults.py inject S04 --dry-run`.

| Scenario | How it is injected | How it is reset |
|---|---|---|
| S01 | worker recreated with `WORKER_BATCH_SIZE=abc` | worker recreated from `shopfloor/.env` |
| S02 | api recreated with `CACHE_MAX_ITEMS=0`, plus a k6 product-scan container (`load/product-scan.js`) | scan container removed, api recreated |
| S03 | Toxiproxy latency toxic, 1500 ms, on the `postgres` proxy | toxic deleted |
| S04 | `ALTER USER shopfloor` to a random password (never shown), then app connections dropped | password set back to `POSTGRES_PASSWORD` from `shopfloor/.env` |
| S05 | api removed, then started with the missing tag `9.9.9-missing` | api started with the normal tag |

Rules:
- Local Docker Compose only. Nothing here can reach Azure.
- Nothing in `shopfloor/` is edited: faults come from env vars, Toxiproxy,
  the database and image tags, the same levers a real incident would pull.
- Every reset is safe to run twice, or without an inject first.
- Standard library Python only (python3 on the host); no dependencies.