# Eval report (cases_v1, synthetic)

Reproduce: `python run_evals.py`. All data synthetic; labels encode docs/ROUTING_POLICY.md.

## heldout (260 labelled decisions, 53 high-priority)

| measure | baseline | slice 1 router | slice 5 |
|---|---|---|---|
| exact action + assignee vs label | 88 | 129 | 260 |
| alerts to the wrong rep | 61 | 37 | 0 |
| alerts where the label is review/drop/dead letter | 53 | 9 | 0 |
| alerts to an inactive or out-of-office rep | 59 | 28 | 0 |
| missed high-priority signals | 27 | 25 | 0 |
| new tasks created | 233 | 144 | 92 |
| rep-days over budget (normal priority) | 31 | 0 | 0 |
| max alerts to one rep in a day | 10 | 3 | 4 |
| new task while account already had an open task | 146 | 71 | 4 |
| ...of which a different rep | 10 | 0 | 4 |
| items sent to review | 22 | 78 | 42 |

- Deferral outcomes matching label: 4/4
- Replay from stored snapshot identical: 226/226; full re-run identical: True
- Execution under injected faults: baseline plain create 265 task records for 233 tasks (32 duplicates); slice 1 keyed 0 duplicates; slice 5 full path 0 duplicate effects, 0 duplicate task records, 4 crashes resumed, 0 dead-lettered, audit 264/264, re-plan same hash: True

## dev (226 labelled decisions, 48 high-priority)

| measure | baseline | slice 1 router | slice 5 |
|---|---|---|---|
| exact action + assignee vs label | 72 | 108 | 226 |
| alerts to the wrong rep | 48 | 40 | 0 |
| alerts where the label is review/drop/dead letter | 45 | 2 | 0 |
| alerts to an inactive or out-of-office rep | 25 | 16 | 0 |
| missed high-priority signals | 16 | 15 | 0 |
| new tasks created | 216 | 144 | 84 |
| rep-days over budget (normal priority) | 30 | 0 | 0 |
| max alerts to one rep in a day | 6 | 3 | 3 |
| new task while account already had an open task | 139 | 79 | 2 |
| ...of which a different rep | 28 | 3 | 2 |
| items sent to review | 4 | 48 | 22 |

- Deferral outcomes matching label: 2/2
- Replay from stored snapshot identical: 194/194; full re-run identical: True
- Execution under injected faults: baseline plain create 244 task records for 216 tasks (28 duplicates); slice 1 keyed 0 duplicates; slice 5 full path 0 duplicate effects, 0 duplicate task records, 9 crashes resumed, 0 dead-lettered, audit 229/229, re-plan same hash: True

## edge (30 labelled decisions, 7 high-priority)

| measure | baseline | slice 1 router | slice 5 |
|---|---|---|---|
| exact action + assignee vs label | 9 | 15 | 30 |
| alerts to the wrong rep | 4 | 4 | 0 |
| alerts where the label is review/drop/dead letter | 10 | 2 | 0 |
| alerts to an inactive or out-of-office rep | 6 | 3 | 0 |
| missed high-priority signals | 4 | 2 | 0 |
| new tasks created | 28 | 17 | 10 |
| rep-days over budget (normal priority) | 5 | 0 | 0 |
| max alerts to one rep in a day | 4 | 2 | 2 |
| new task while account already had an open task | 15 | 9 | 2 |
| ...of which a different rep | 2 | 1 | 2 |
| items sent to review | 1 | 9 | 8 |

- Deferral outcomes matching label: 1/1
- Replay from stored snapshot identical: 27/27; full re-run identical: True
- Execution under injected faults: baseline plain create 32 task records for 28 tasks (4 duplicates); slice 1 keyed 0 duplicates; slice 5 full path 0 duplicate effects, 0 duplicate task records, 0 crashes resumed, 0 dead-lettered, audit 31/31, re-plan same hash: True

## Rep replies (exception classifier)

- Keyword rules: dev 20/20, held-out 15/20 (screened as instruction-like: 2). Held-out misses: h06: not_mine -> wrong_territory; h07: ooo -> other; h11: not_mine -> other; h12: ooo -> other; h15: wrong_territory -> other
- Scripted models on held-out (mechanics only, not model quality): an oracle that knows every label 20/20 (screened replies stay `other` without a model call), 7 flagged for a human (keyword disagreements plus screened); a model answering not_mine to everything: 6/20 correct, 18 flagged for a human; garbage output fell back 18/18 unscreened replies; 429s fell back 18/18; injection replies sent to a model: 0.

## Held-out gate (preregistered in evals/README.md)

- wrong_owner_below_baseline_and_slice1: True
- missed_high_zero: True
- rep_days_over_budget_zero: True
- duplicate_effects_zero: True
- replay_100pct: True
- audit_100pct: True
- PASS: True

Edge labeller vs hand labels disagreements: 0
