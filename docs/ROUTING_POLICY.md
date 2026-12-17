# Routing policy v1 (routing_policy.v1)

Written before any slice 5 code. The eval labels for `dev` and `heldout` come from a reference labeller
(`evals/build_cases.py::label_world`) that implements this page; the `edge` labels were written by hand from it.
This is my example policy for a synthetic team. Every number here is a config value, not a recommendation.

Signals arrive already scored by slice 1 (account, priority high/normal, evidence event ids). Each received day is
processed in order of `received_at`, then `event_id`. Dates are UTC.

## 1. Intake
1. Missing event id, account id, unparseable `ts` or priority not in {high, normal}: **dead letter (malformed)**.
2. Event id already seen on any earlier delivery: **drop (duplicate_event_id)**. Webhooks redeliver.
3. Same account, signal type and evidence ids as an earlier signal: **drop (duplicate_content)**.
4. Account id not in the CRM snapshot: **dead letter (unknown_account)**, replayable by event id after the account exists.
5. `ts` more than 7 days before the received day: **drop (stale)**, logged.

## 2. Who is responsible (first match wins)
1. **Named account** list entry effective on the day: the named owner. Named owner inactive: **review (owner_inactive)**.
2. **CRM owner** set: inactive or unknown owner: **review (owner_inactive)**. Parent account owned by a different active rep:
   **review (hierarchy_conflict)**. Otherwise the CRM owner.
3. No owner, **parent** has an active owner: the parent's owner (owner change proposed, held for approval).
4. No owner, no parent owner: if an open task exists with an available rep, **merge** into it. Otherwise the
   **territory** version effective on that day, first matching rule. Rule pool only `review`: **review (no_territory)**.
   Among pool reps who are active, not out of office and under today's alert budget, pick the most spare budget;
   ties go to the rep assigned longest ago, then rep id. Nobody eligible: **review (no_eligible_rep)**.

## 3. Availability, fatigue and budget
1. Responsible rep out of office that day: their **backup** if active and available (**ooo_cover**, no owner change).
   Otherwise **review (owner_unavailable)**.
2. An open task (opened within 5 days) on the account, held by an available rep: **merge** the evidence into that task.
   No new alert, no budget used. This stops two reps working the same account.
3. Normal priority and the assignee already has `daily_alert_budget` new alerts today: **defer** to the next day.
   Deferrals are re-decided first thing each day; older than 2 days they go to **review (deferral_expired)**.
4. High priority is never deferred or dropped for budget. It alerts even over budget and is counted.
5. Otherwise **alert**: one new task for the assignee.

## 4. Hard controls (code, not model)
Ownership, budgets, dedupe and writes are deterministic. Owner changes are held items that only a named human can release.
Free text (signal notes, rep replies) is untrusted data: it can never change an assignee, and a model reading it can only
add a review flag. Nothing is written anywhere except a local mock CRM after a named human approves the plan's SHA-256.

## Open questions for a real team (not decided here)
Which side wins a parent/child conflict, how long a task counts as open, and budget sizes are business calls. The
config supports `hierarchy_conflict: review | parent_wins | child_wins`; v1 ships `review`.
