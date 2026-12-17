# signal-assignment-ledger

**Routing a signal is a decision about people: who is out, who is full, who already has the account open. This ledger makes that decision day by day, explains it and can replay it.**

Built by Rubia Naseem, GTM Engineer (12+ yrs CRM/RevOps, HubSpot & Salesforce).

Slice 5 of my Signal-to-Action Router. Earlier slices: [1 routing](https://github.com/rubianaseem/revenue-signal-router), [2 outcome feedback](https://github.com/rubianaseem/signal-outcome-feedback-loop), [3 joint lift](https://github.com/rubianaseem/signal-joint-lift-estimator), [4 label review](https://github.com/rubianaseem/signal-label-review-eval). Slice 1's code is vendored unchanged and hash-checked. Status: implemented and tested locally on synthetic data; no live CRM.

## The problem

Slice 1 routed one batch at a time. It knew inactive owners and capacity, but not who was out, which accounts were named, or that a rep already had the account open. Run daily on my held-out set, it sent 28 alerts to unavailable reps and opened 71 tasks on accounts that already had one.

- HubSpot: "If all users in the assignment pool are away, the [object] Owner or Custom user property will be set to unassigned or (No owner)." ([Knowledge Base](https://knowledge.hubspot.com/workflows/assign-and-rotate-record-owners-using-workflows))
- "no owner when a lead matches no rule ... reassigning by hand when a rep is out" ([@stack_rev on X](https://x.com/stack_rev/status/2125558375001780359))
- "How do you keep several signals from the same account from producing too many alerts?" ([@maguro_tanaka on X](https://x.com/maguro_tanaka/status/2120636868685603003))

## What it does

- **Decides ownership in a written order** ([policy](docs/ROUTING_POLICY.md)): named accounts, CRM owner, parent/child conflicts, parent owner, then effective-dated territories.
- **Respects people**: out-of-office reps go to their backup, inactive owners to review; territory picks skip anyone out or full.
- **Limits alert fatigue**: new evidence joins the open task. Normal alerts over a rep's daily budget wait a day; high priority never waits.
- **Explains and replays every decision** from its stored snapshot, and gives reps a "why you got this" note citing event ids.
- **Plans idempotent CRM writes**: retries, crashes and re-plans cannot create a second task. Dead letters replay by event id.
- **Labels rep replies** ("not mine", "I'm out") as review items: optional Claude, keyword fallback.

## Where each step runs

1. **GitHub** stores the code, configs, synthetic samples and the locked eval set.
2. **Your terminal** (Mac Terminal or the Cursor terminal) runs `agent.py` each day on exported signals, accounts and open tasks. No API key needed.
3. **Optional Claude** runs through the same code only to label rep replies. A label never changes an assignee.
4. **You review** `routed_actions.csv`, `approval_queue.json` and the why-notes, approve the plan hash, then create the tasks or owner changes in HubSpot or Salesforce yourself (or wire the plan to your own executor).
5. **The code performs no CRM writes.** "Execute" writes to a local JSON mock CRM. No sends, no Clay, no deletes.

## Guardrails and human in the loop

- Propose, approve and execute are separate commands. Nothing executes until a named human approves the plan's full SHA-256. Agent identities are refused, approvals expire, edits void them; no auto-approve flag.
- Owner changes stay held until an approver names each one.
- Notes and replies are untrusted data: screened, never sent to a model if instruction-like, and unable to move an assignee.
- Planning refuses an owner snapshot older than 24 hours.

## Quick start

```bash
git clone https://github.com/rubianaseem/signal-assignment-ledger.git
cd signal-assignment-ledger
python3 -m venv .venv && source .venv/bin/activate   # standard library only
python run_demo.py
python run_evals.py
python -m evals.failure_suite
python -m unittest discover -s tests -t .
```

The day-by-day CLI is in [SETUP.md](SETUP.md).

## Example output (from outputs/demo_transcript.txt)

```text
  x11                        alert       rep_dev    crm_owner  [note withheld: instruction-like]
  x28                        defer       rep_dev    over_budget
  x17                        alert       rep_ben    ooo_cover
mock CRM after 4 days: 11 tasks, 0 duplicate effects, owners changed: {"e-05": "rep_ben"}
  x20: stored alert rep_dev territory:terr.v2:rule2 -> replay IDENTICAL
```

Held-out results (`python run_evals.py`, 260 labelled decisions, synthetic):

| | baseline (owner or round robin) | slice 1 router | slice 5 |
|---|---|---|---|
| alerts to the wrong rep | 61 | 37 | 0 |
| alerts to inactive or out-of-office reps | 59 | 28 | 0 |
| missed high-priority signals (of 53) | 27 | 25 | 0 |
| rep-days over budget | 31 | 0 | 0 |
| new tasks on accounts with an open task | 146 | 71 | 4 |
| sent to review | 22 | 78 | 42 |

Under injected 429s, lost acks and crashes a plain create step made 32 duplicate tasks; slice 5 made 0. Labels encode my written policy, so this shows the code follows it, not that the policy suits your team. The 4 repeats are by design (the open task sat with a rep who was out). Keyword reply labels: 15/20 held-out. [Details](docs/EVALUATION.md).

## How this runs today (and what production would add)

Local, synthetic, deterministic. Production needs live read-only owner, calendar and task reads, state that advances on execution, and a real team's policy answers. See [docs/DETAILS.md](docs/DETAILS.md).

## More links

[SETUP.md](SETUP.md) | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | [docs/EVALUATION.md](docs/EVALUATION.md) | [docs/ROUTING_POLICY.md](docs/ROUTING_POLICY.md) | [docs/DETAILS.md](docs/DETAILS.md) | [docs/SOURCES.md](docs/SOURCES.md) | [book-of-business-transfer-agent](https://github.com/rubianaseem/book-of-business-transfer-agent). Original inspiration: [this LinkedIn post](https://lnkd.in/p/eJhCh6P5) (reference only; I did not inspect the repo linked in its comments).
