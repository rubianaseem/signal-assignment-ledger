# CLAUDE.md

Context for Claude Code (and any coding assistant) working in this repo.

- Purpose: F1 slice 5 of Rubia Naseem's Signal-to-Action Router. Day-by-day assignment of scored signals to reps with named accounts, hierarchy conflicts, out-of-office backups, budgets, open-task merges, replayable decisions and an idempotent mock CRM plan.
- Read first: README.md, docs/ROUTING_POLICY.md, docs/ARCHITECTURE.md, AGENTS.md.
- Never: write to a real CRM, send messages, call Clay, delete data, add an auto-approve path, let model output change an assignee or release a hold, edit `rsr/` (vendored from revenue-signal-router@12245f2, pinned in VENDORED.sha256) or `evals/cases_v1/` (locked in evals/cases_v1.sha256).
- Always: run `python run_evals.py`, `python -m evals.failure_suite` and `python -m unittest discover -s tests -t .` before proposing a change; report measured numbers only; keep docs free of emojis; keep README under 900 words.
- Standard library only for the core path. The optional Anthropic SDK is imported lazily by the vendored rsr/llm.py.
