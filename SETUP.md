# Setup

## 1. Fresh environment (no API key)

```bash
git clone https://github.com/rubianaseem/signal-assignment-ledger.git
cd signal-assignment-ledger
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # nothing to install: Python 3.10+ standard library only
python run_demo.py                     # 4 synthetic days end to end -> outputs/demo_transcript.txt
python run_evals.py                    # outputs/eval_report.md, evals/results.json
python -m evals.failure_suite          # outputs/failure_suite_report.md
python -m unittest discover -s tests -t .
```

## 2. Run it day by day on the sample

Each command reads `sample_*` files and `config/`, and writes to `runs/` (git-ignored).

```bash
python agent.py plan --day 2026-12-07            # propose: decisions, why-notes, review queue, CRM plan
python agent.py show --day 2026-12-07            # read it; copy the plan_sha256
python agent.py approve --day 2026-12-07 --approver revops-lead --sha256 <hash> --release owner:e-05
python agent.py execute --day 2026-12-07         # local mock CRM only: runs/mock_crm.json
python agent.py plan --day 2026-12-08            # days must be planned in order
python agent.py replay-decision --day 2026-12-07 --event-id x05
python agent.py verify --day 2026-12-07          # audit chain, approval chain, plan hash
python agent.py classify-replies --file sample_rep_replies.csv
```

Approvals expire after 24 hours, so `approve` and `execute` on the sample use today's clock. Re-planning a day gives the same plan hash and voids that day's approval. If an op is dead-lettered (for example a 429 that outlasts the retry budget), fix the cause and run `python agent.py replay-dead-letter --day <day> --event-id <id>`. If a signal was dead-lettered at intake because its account was unknown, add the account to the export and run `python agent.py reprocess --day <day> --event-id <id>`; it writes a separate plan that needs its own approval.

## 3. Optional: Claude for reply labels

```bash
pip install -r requirements-optional.txt
cp .env.example .env    # set ANTHROPIC_API_KEY, then: export $(grep -v '^#' .env | xargs)
python agent.py classify-replies --file sample_rep_replies.csv
```

Only rep replies go to the model, and only after the injection screen. If the model's label differs from the keyword label the item is flagged `needs_human_label`. Labels never change an assignee. The demo and evals never call a model.

## 4. Real data sources (read-only exports)

Replace the `sample_` files with exports in the same columns (or keep the prefix and point `--data` at a folder):

| file | from HubSpot | from Salesforce |
|---|---|---|
| `accounts.csv` (account_id, name, parent_id, owner_id, region, segment) | Companies: Record ID, Parent company, Company owner, your region/segment properties | Account: Id, ParentId, OwnerId, territory fields |
| `open_tasks.csv` (task_id, account_id, assignee, opened_on) | Open tasks associated to companies | Open Task records (WhatId = Account) |
| `named_accounts.csv` | Your named-account list (often a property or list) | Account Team or a named-account field |
| `signals.jsonl` | Output of [slice 1](https://github.com/rubianaseem/revenue-signal-router) or any scorer: event_id, received_at, ts, account_id, signal_type, priority, evidence_event_ids, note | same |
| `snapshot_meta.json` | `{"exports": ["<ISO time of each owner export>"]}` | same |

Map rep ids in `config/team.json` (budgets, backups, out-of-office windows) and territories in `config/territories.json` (each version has an `effective_from` date). Owner ids must match your CRM user ids. Use a real `RSR_PII_SALT` for hashing.

## 5. Extending it with Cursor, Claude Code, Codex CLI or Grok

Open the folder and point the assistant at `AGENTS.md` / `CLAUDE.md` first. Good first tasks: a read-only connector that writes `accounts.csv` and `open_tasks.csv` from your CRM; reading out-of-office windows from a calendar export; a different `hierarchy_conflict` policy after your team decides. Rules for any change: do not edit `rsr/` (vendored, hash-pinned) or `evals/cases_v1/` (hash-locked); build `cases_v2` for new behaviour; keep writes behind approval.

## Troubleshooting

- `REFUSED: owner snapshot is ...h old`: re-export accounts and add the export time to `snapshot_meta.json`.
- `plan days in order`: plan the missing day first, or use a new `--runs` folder.
- `not approved` / `plan changed after approval`: run `show`, review, and approve the current hash.
- `cases_v1 does not match`: someone edited the locked eval set; restore it from git.
- Windows: use `py -m venv .venv` and `.venv\Scripts\activate`.
