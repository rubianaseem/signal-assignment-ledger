# AGENTS.md

Instructions for coding agents (Cursor, Codex CLI, Grok, Claude Code).

## Layout
- `sal/world.py` load and validate inputs (fail closed on config errors, stale owner snapshot)
- `sal/policy.py` pure decision function with explanation steps and decision hash
- `sal/engine.py` intake, dedupe, deferrals, day state, replay
- `sal/plan.py` ops, review queue, why-notes, manifest, audit, trace
- `sal/crm.py` local mock CRM with fault injection (no network)
- `sal/replies.py` rep reply labels (optional model; review only)
- `sal/lanes.py`, `sal/metrics.py` baseline and slice 1 comparison lanes and measures
- `sal/runner.py`, `agent.py` CLI steps; `run_demo.py`, `run_evals.py`, `evals/failure_suite.py`
- `rsr/` slice 1 code, vendored unchanged

## Rules
1. Propose, approve, execute stay separate. Approval binds to the plan SHA-256 and a named human in config/approvers.json.
2. Hard controls (ownership, budgets, dedupe, writes) stay deterministic. A model may only label a rep reply and add a human review flag.
3. Do not change locked eval files; add a new versioned set and lock it in its own commit before the code it tests.
4. Every new behaviour gets a failure-suite scenario or unit test. Report only numbers produced by the commands in README.
5. No emojis in docs or output. No real personal data in samples.
