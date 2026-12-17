# Architecture

```text
 exports (read-only)                         config (versioned)
 accounts.csv  named_accounts.csv            team.json (budgets, backups, OOO)
 open_tasks.csv  snapshot_meta.json          territories.json (effective-dated)
 signals.jsonl (scored by slice 1)           policy.json, approvers.json
        |                                            |
        v                                            v
 [1] load + validate (world.py) -- config error / stale owner snapshot --> REFUSED (nothing written)
        |
 [2] intake (engine.py): malformed -> dead letter | event id seen -> drop | same content -> drop
        |                 unknown account -> dead letter (reprocess by event id) | older than 7 days -> drop
        v
 [3] deferral pass: yesterday's over-budget signals re-decided first; > 2 days -> review
        |
 [4] decide (policy.py, pure): snapshot -> named / CRM owner / hierarchy / parent / open task / territory
        |                       -> availability (OOO -> backup) -> open-task merge -> budget -> action + steps + hash
        v
 [5] plan (plan.py): decisions.jsonl, routed_actions.csv, why_notes/, approval_queue.json (held owner changes,
        |            review items), crm_upsert_plan.json (keyed ops), manifest.json, audit.log, trace.jsonl
        v
 [6] named human approves plan SHA-256 (rsr/approval.py, vendored)       rep replies -> replies.py
        |                                                                 (screen -> keyword or optional Claude)
        v                                                                 -> review items only
 [7] execute (rsr/executor.py, vendored) -> sal/crm.py local mock CRM
        retries with Retry-After, checkpoint per op, dead letter, replay by event id
```

State between days lives in `runs/state/before-<day>.json` and `after-<day>.json`. Planning a day reads the previous day's
`after` file, so the same inputs always give the same plan hash.

## Data contracts

**signals.jsonl** (one JSON object per line)

| field | type | rule |
|---|---|---|
| event_id | string | required; redelivery of a seen id is dropped |
| received_at | ISO 8601 with zone | required; decides the processing day |
| ts | ISO 8601 with zone | required; older than 7 days at receipt -> stale |
| account_id | string | must exist in accounts.csv, else dead letter |
| signal_type | string | part of the content key |
| priority | high or normal | anything else -> dead letter |
| evidence_event_ids | list of strings | cited in why-notes; part of the content key |
| note | string, optional | untrusted; screened; never stored or shown, only hashed |

**accounts.csv**: account_id, name, parent_id, owner_id, region, segment.
**named_accounts.csv**: account_id, owner_id, effective_from, effective_to (blank = open).
**open_tasks.csv**: task_id, account_id, assignee, opened_on.
**team.json**: reps[] with id, name, active, daily_alert_budget, backup, ooo[] ({from, to} or [from, to]).
**territories.json**: versions[] with version, effective_from, rules[] (order, match {field: value}, pool [rep ids or "review"]).

**Decision record** (decisions.jsonl): decision_key, event_id, day, phase (intake or deferral), account_id, priority,
action (alert, merge, defer, review, drop, dead_letter), assignee, reason, steps[], owner_change, merge_task_key,
note_screen[], note_sha, decision_hash, snapshot.

**Plan op** (crm_upsert_plan.json): op_id, op_key, type (create_task, append_task_evidence, update_owner), payload,
idempotency_key = SHA-256(op_key), requires_approval, group (`tasks` or `owner:<account>`), source_event_ids.
Task key = hash(account, assignee, opened day): independent of evidence, so a new signal cannot open a second task.
