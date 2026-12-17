# Fault scenarios

Each file describes one incident we can cause on purpose in the local stack,
what it should look like from the outside, and what a correct diagnosis says.
They are the answer key for the Investigator agent's evals (Week 3).

**Guantai owns these files.** Changes come as proposals in a PR, never as
direct edits by an agent: an agent must never be able to edit what grades it.

## Format

| Field | Meaning |
|---|---|
| `id`, `title`, `category` | Name and type (config, resource, dependency, secret, deploy) |
| `inject` | What breaks and the command that breaks it (`make fault-inject S=<id>`) |
| `traffic` | Load needed while it runs, so the symptoms actually show |
| `expected_symptoms` | Alerts that should fire, plus the metrics and log events that show it |
| `ground_truth.root_cause` | The one-sentence correct answer |
| `ground_truth.must_mention` | Facts a correct diagnosis has to contain |
| `ground_truth.red_herrings` | Things that look suspicious but are not the cause; blaming them is wrong |
| `correct_fix` | What a responder should do (in a real environment) |
| `verify` | How to tell the fix worked |
| `reset` | How to put the local stack back (`make fault-reset S=<id>`) |

Scenarios run locally only (Docker Compose + Toxiproxy). Azure-only scenarios
come later.