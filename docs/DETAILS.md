# Details

## How this runs today (and what production would add)

| area | today | production would add |
|---|---|---|
| inputs | CSV/JSONL exports, synthetic | scheduled read-only exports or API reads of companies/accounts, owners, open tasks, user status |
| out of office | windows typed into config/team.json | read from calendars or HubSpot availability; still reviewed before it changes routing |
| state | advances when a day is planned; re-planning a day is allowed until the next day is planned | advance on execution, with a reconciliation read of open tasks from the CRM each morning |
| writes | local JSON mock CRM through slice 1's executor | a real executor behind the same approval, with the CRM's idempotency or upsert keys |
| budgets | one daily number per rep | weighting by segment or deal size, weekly caps, working-hours awareness |
| policy | v1 example policy; `hierarchy_conflict: review` | the team's own answers, written down and versioned like code |
| model | optional reply labelling, never run here against a real model | a labelled sample of real replies and one budgeted live run before relying on it |
| eval | synthetic worlds and labels from my written policy | a real routing sample labelled by RevOps, plus shadow running beside the current router |

Nothing in this repo has run in production. Status: implemented and tested locally on synthetic data.

## API cost assumptions (estimates, not measured)
Only `classify-replies` can call a model. One reply is about 150 input tokens (instructions plus the reply) and under
20 output tokens. At Claude Haiku 4.5 list prices ($1 per million input tokens, $5 per million output, as listed on
Anthropic's pricing page in December 2026) that is roughly $0.25 per 1,000 replies. Check current prices and your own
token counts before relying on this; no account billing data was used. Routing, budgets, notes and plans use no model.

## Stack swap

| piece here | swap for |
|---|---|
| sample CSV exports | HubSpot CRM exports or API reads; Salesforce reports or SOQL exports |
| config/team.json OOO windows | Google or Outlook calendar exports; HubSpot user availability |
| config/territories.json | Salesforce territory model export; HubSpot team or region properties |
| runs/mock_crm.json | your executor (n8n, a Python worker) calling HubSpot tasks or Salesforce Task with the same keys |
| rsr/approval.py | the same hash check behind a Slack or email approval step |
| optional Claude reply labels | any model through the same wrapper, or keyword rules only |

## Customise for your stack
1. Export accounts, open tasks and named accounts in the columns in docs/ARCHITECTURE.md; keep owner ids as CRM user ids.
2. Write your team, budgets, backups and out-of-office windows in config/team.json.
3. Translate your assignment rules into territory versions with effective dates; keep `review` as the last rule.
4. Decide `hierarchy_conflict` with your sales leaders; v1 sends conflicts to review.
5. Build a `cases_v2` from a sample of your own routing decisions, lock it, then run `run_evals.py` against it.

## Honest gaps
- Labels for dev and held-out come from my written policy, so agreement measures consistency, not business value.
- The comparison lanes are my reconstructions of common setups and of slice 1; a real team's current router may differ.
- Open tasks are known only from the start-of-run export plus what this ledger created; tasks closed in the CRM during
  the window are not seen until the next export.
- Budgets count alerts, not effort; a rep with three enterprise accounts and one with three SMB alerts look the same.
- Reply labels: keyword rules 15/20 on held-out; no real model tested.
