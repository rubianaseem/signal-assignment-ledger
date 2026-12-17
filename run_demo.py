"""End-to-end demo on the synthetic sample (4 days). Deterministic: fixed clocks, no API key, no network.

Shows: propose -> refused execute without approval -> refused agent approver -> named human approves the plan hash and
releases one held owner change -> execute against the local mock CRM with injected 429s, a lost ack and a crash ->
resume with 0 duplicates -> next days merge into open tasks, cover out-of-office reps and defer over-budget alerts ->
a decision replayed from its stored snapshot -> rep replies classified into review items (keyword fallback, no model).
Writes outputs/demo/ (runs, mock CRM) and outputs/demo_transcript.txt.
"""
from __future__ import annotations

import csv
import io
import json
import shutil
import sys
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path

from rsr.approval import ApprovalError
from rsr.util import read_json

from sal.crm import Crash
from sal.replies import classify, review_item
from sal.runner import Workspace

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "outputs" / "demo"
DAYS = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]


def at(day, h):
    return datetime.fromisoformat(f"{day}T{h:02d}:00:00+00:00")


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    ws = Workspace(ROOT, ROOT / "config", OUT, "sample_")
    p = print
    p("signal-assignment-ledger demo (synthetic data, local mock CRM, no API key)\n")
    for i, day in enumerate(DAYS):
        now = at(day, 18)
        m = ws.plan(day, clock=lambda: now)
        p(f"== {day}: plan {m['plan_sha256'][:16]}...  {json.dumps(m['counts'], sort_keys=True)}  held={m['held_items']}")
        for row in csv.DictReader(open(ws.run_dir(day) / "routed_actions.csv")):
            p(f"  {row['decision_key']:<26} {row['action']:<11} {row['assignee'] or '-':<10} {row['reason']}"
              + ("  [note withheld: instruction-like]" if row["note_screened"] else ""))
        if i == 0:
            try:
                ws.execute(day, now)
            except ApprovalError as exc:
                p(f"  execute before approval -> REFUSED: {exc}")
            try:
                ws.approve(day, m["plan_sha256"], "routing-agent", now)
            except ApprovalError as exc:
                p(f"  approve as 'routing-agent' -> REFUSED: {exc}")
        release = ["owner:e-05"] if i == 0 else []
        rec = ws.approve(day, m["plan_sha256"], "revops-lead", now, release)
        p(f"  approved by {rec['approver_name']} (named human), released: {', '.join(release) or 'none'}")
        plan = read_json(ws.run_dir(day) / "crm_upsert_plan.json")
        faults = {}
        if i == 0:
            tasks = [o for o in plan["ops"] if o["type"] == "create_task"]
            faults = {tasks[0]["op_id"]: {"rate_limit_times": 2, "retry_after": 2},
                      tasks[1]["op_id"]: {"lost_ack_once": True}, tasks[2]["op_id"]: {"crash_after_commit": True}}
            crm = ws.crm(faults)
            try:
                ws.execute(day, now, crm=crm)
            except Crash:
                p("  execute: process crashed after a commit (injected); resuming from checkpoint")
            stats = ws.execute(day, now, crm=crm)
            log = (ws.run_dir(day) / "audit.log").read_text().splitlines()
            p(f"  audit: {sum('op_retry' in x for x in log)} retries logged (two 429s with Retry-After, one timeout after commit)")
        else:
            stats = ws.execute(day, now)
        p(f"  execute: {json.dumps(stats, sort_keys=True)}")
        p(f"  verify: {json.dumps(ws.verify(day), sort_keys=True)}")
    crm = ws.crm()
    tasks = crm.tasks()
    p(f"\nmock CRM after 4 days: {len(tasks)} tasks, {crm.duplicate_effects()} duplicate effects, "
      f"owners changed: {json.dumps(crm.state()['owners'], sort_keys=True)}")
    for t in tasks:
        p(f"  {t['task_key'][:12]} {t['account_id']} {t['owner_id']:<10} opened {t['opened_on'] or '(pre-existing)'} signals {','.join(t['signal_ids'])}")
    p("\nreplay decision x20 from its stored snapshot:")
    for row in ws.replay_decision("2026-12-09", "x20"):
        p(f"  {row[0]}: stored {row[1]} {row[2]} {row[3]} -> replay {'IDENTICAL' if row[4] else 'DIFFERENT'}")
    p("\nwhy-note for x20 (rep-facing, deterministic):")
    p("  " + (ws.run_dir("2026-12-09") / "why_notes" / "x20.md").read_text().replace("\n", "\n  ").rstrip())
    p("\nrep replies -> review items (keyword fallback; no ANTHROPIC_API_KEY used in the demo):")
    for r in csv.DictReader(open(ROOT / "sample_rep_replies.csv", encoding="utf-8")):
        it = review_item(r, classify(r["text"], client=None))
        p(f"  {r['reply_id']} {it['label']:<16} {it['source']:<17} screened={it['screened']} action_taken={it['action_taken']}")


if __name__ == "__main__":
    buf = io.StringIO()
    with redirect_stdout(buf):
        main()
    text = buf.getvalue()
    (ROOT / "outputs").mkdir(exist_ok=True)
    (ROOT / "outputs" / "demo_transcript.txt").write_text(text, encoding="utf-8")
    sys.stdout.write(text)
