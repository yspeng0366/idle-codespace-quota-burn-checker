# idle-codespace-quota-burn-checker

Offline pure functions that audit whether a cloud dev instance
(codespace, cloud IDE box, free-tier VM) is **idle but still running** —
burning quota nobody is using — and separate that from normal use and
from already-shut-down instances.

The classic leak: an instance is left `running`, the owner has not yet
decided whether to stop it, and "pending" quietly burns quota for days.
This checker flags that case on its own (`decision_pending_burning`)
instead of letting it hide inside a generic idle count.

You supply one structured snapshot per instance (epoch seconds;
`None` = unknown):

| Field | Meaning |
|---|---|
| `instance_id` | Label only; never used in the verdict |
| `state` | `running` / `shutdown` / `starting` / `stopping` / `unknown` (required) |
| `last_activity_at` | Last real activity, epoch seconds; `None` = unknown |
| `now` | Judgement time, epoch seconds (required) |
| `idle_timeout_minutes` | Idle threshold in minutes (required, example values in config) |
| `expected_state` | Optional: `running` / `shutdown` — what it *should* be |
| `owner_decision` | Optional: `pending` / `stop` / `keep` / `none` (default `none`) |
| `burn_rate_per_hour` | Optional example rate for the burned-quota estimate |
| `active_window_minutes` | Optional; activity within this window counts as in use (example default 5, capped below half the timeout) |

## Verdicts

| Verdict | Meaning |
|---|---|
| `decision_pending_burning` | Running, idle beyond the timeout, and still waiting on the owner's decision — flagged separately because it is the easiest leak to ignore |
| `idle_burning` | Running and idle beyond the timeout |
| `active_in_use` | Running, activity inside the active window |
| `running_within_grace` | Running, idle but not yet beyond the timeout (equality with the timeout is still grace) |
| `shutdown_ok` | Already shut down — not burning, whatever the activity fields say |
| `insufficient_evidence` | Malformed record, transient/unknown state, future activity timestamp, or **missing `last_activity_at`** — never treated as idle or safe |

Each result also carries `stop_candidate` (bool), `idle_minutes`,
`estimated_burned`, and short `reasons` codes. `summarize()` aggregates
a list: per-verdict counts, `blocking`
(`idle_burning` + `decision_pending_burning` + `insufficient_evidence`),
`stop_candidates`, and `total_estimated_burned`.

Iron rules:

- **Missing activity is never idle.** A running instance with no
  `last_activity_at` is `insufficient_evidence`, however long it has
  been up. Uptime is not idleness.
- **`stop_candidate` is only a flag.** This code never stops or deletes
  anything. Stopping or deleting an instance requires the owner's
  explicit decision, taken outside this module — even when
  `owner_decision` is already `stop`, the result is a flag, not an
  action. `owner_decision: keep` suppresses the flag but the verdict
  still reports the burn honestly.
- **Estimates are example-rate estimates.** `estimated_burned` is
  `burn_rate_per_hour × hours idle beyond the timeout`, using a rate
  the caller supplies. It is a triage number, not a bill, and it is
  `None` when no rate was supplied.
- Transient states (`starting` / `stopping` / `unknown`) are
  `insufficient_evidence`, never idle and never safe.
- Strict input handling: unknown fields are refused without echoing
  their names, booleans are not numbers, non-finite and absurd values
  cannot crash or overflow the judgement, and `summarize()` survives
  dirty input.

## How this differs from neighbours

- A **free-hosting idle-suspension checker** judges the risk that a
  free host will suspend you for inactivity. This judges the opposite
  direction: a running instance costing *you* quota while idle.
- An **audit-ledger heartbeat checker** ages delegation-ledger entries
  by heartbeat. This never looks at ledgers; it judges one instance
  snapshot against its own activity clock.
- A **dispatch-queue stale watcher** ages queued tasks. This has no
  queue; the unit is a running machine and the scarce resource is
  quota.
- Vendor auto-stop timers act inside one provider. This is offline and
  provider-neutral: it only classifies snapshots you already have, and
  it deliberately cannot act on them.

## Layout

- `src/idle_codespace_quota_burn.py` — `check_instance()`, `summarize()`
- `tests/test_idle_codespace_quota_burn.py` — unittest suite
- `config.example.yaml` — example record and example thresholds

No third-party dependencies. Run tests with
`python3 -m unittest discover -s tests`.
