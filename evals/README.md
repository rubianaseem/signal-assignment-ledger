# cases_v1 (synthetic, hash-locked)

Built by `python -m evals.build_cases` and locked in `evals/cases_v1.sha256` in the first commit, before any slice 5 code.
`run_evals.py` refuses to score if any file differs. Splits: `dev` (seed 11), `heldout` (seed 29, scored once per release),
`edge` (hand-written scenarios with hand-written labels), `replies_dev.csv` / `replies_heldout.csv` (rep replies to alerts,
hand-labelled: not_mine, ooo, already_working, wrong_territory, other; injection attempts are labelled other).

Labels encode docs/ROUTING_POLICY.md. They test whether code follows the written policy and how far simpler routing
departs from it. They do not show the policy is right for a real team; that needs real data and a human call.

Preregistered acceptance for slice 5 on heldout (written before the code):
- wrong-owner alerts lower than both the baseline (owner or round robin, one task per signal) and slice 1's router run daily
- 0 missed high-priority signals (every high signal reaches the labelled rep or the review queue the same day)
- 0 rep-days over the normal-priority alert budget
- 0 duplicate CRM task effects under injected 429s, lost acks, crashes and webhook redelivery
- 100% of decisions replay to the same decision hash; 100% have audit entries
- review load is reported, not hidden
