# Shiftlead

The AI platform around Shopfloor. It will hold the Investigator agent and the
read-only tool servers (MCP) it uses to look at the running system.

It is its own uv project, separate from `shopfloor/`: different dependencies,
its own lockfile, its own checks. Nothing here imports Shopfloor code.

## Setup

```bash
cp shiftlead/.env.example shiftlead/.env   # then fill in ANTHROPIC_API_KEY
make sl-sync                               # creates shiftlead/.venv from uv.lock
make sl-config                             # prints the settings (key masked)
```

## Checks

```bash
make sl-lint sl-typecheck sl-test
```

CI runs the same three on any change under `shiftlead/` (job `shiftlead-checks`
in `.github/workflows/shopfloor-ci.yml`, behind `ci-gate`).
