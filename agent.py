"""signal-assignment-ledger CLI. Propose, approve and execute are separate steps; nothing writes to a real CRM.

  python agent.py plan --day 2026-12-07            # decide and write runs/2026-12-07/ (propose only)
  python agent.py show --day 2026-12-07            # summary, held items, review queue, plan SHA-256
  python agent.py approve --day 2026-12-07 --approver revops-lead --sha256 <hash> [--release owner:e-05]
  python agent.py execute --day 2026-12-07         # local mock CRM only (runs/mock_crm.json)
  python agent.py replay-decision --day 2026-12-09 --event-id x20
  python agent.py replay-dead-letter --day 2026-12-07 --event-id x05
  python agent.py reprocess --day 2026-12-10 --event-id x26   # intake dead letter, after fixing the account
  python agent.py classify-replies --file sample_rep_replies.csv
  python agent.py verify --day 2026-12-07
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime, timezone

from rsr.approval import ApprovalError
from rsr.util import read_json

from sal.replies import classify, review_item
from sal.runner import PlanError, Workspace
from sal.world import ConfigError, StaleSnapshot


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "show", "approve", "execute", "replay-decision", "replay-dead-letter", "reprocess",
                                    "classify-replies", "verify"])
    ap.add_argument("--day")
    ap.add_argument("--data", default=".")
    ap.add_argument("--config", default="config")
    ap.add_argument("--runs", default="runs")
    ap.add_argument("--prefix", default="sample_")
    ap.add_argument("--approver")
    ap.add_argument("--sha256")
    ap.add_argument("--release", action="append", default=[], help="held item to release, e.g. owner:e-05 (repeatable)")
    ap.add_argument("--event-id")
    ap.add_argument("--file")
    a = ap.parse_args(argv)
    now = datetime.now(timezone.utc)
    ws = Workspace(a.data, a.config, a.runs, a.prefix)
    try:
        if a.cmd == "plan":
            m = ws.plan(a.day, clock=lambda: now)
            print(json.dumps({"run": str(ws.run_dir(a.day)), "plan_sha256": m["plan_sha256"], "counts": m["counts"],
                              "held_items": m["held_items"]}, indent=2))
        elif a.cmd == "show":
            run = ws.run_dir(a.day)
            m, q = read_json(run / "manifest.json"), read_json(run / "approval_queue.json")
            for row in csv.DictReader(open(run / "routed_actions.csv")):
                print(f"  {row['decision_key']:<28} {row['action']:<11} {row['assignee'] or '-':<10} {row['reason']}")
            print(f"held (need --release): {', '.join(h['item_id'] + ' -> ' + h['to_owner'] for h in q['held']) or 'none'}")
            print(f"review queue: {len(q['review'])} items; why-notes in {run / 'why_notes'}")
            print(f"plan_sha256: {m['plan_sha256']}")
        elif a.cmd == "approve":
            rec = ws.approve(a.day, a.sha256, a.approver, now, a.release)
            print(f"approved by {rec['approver_name']}; held released: {rec['held_items_approved'] or 'none'}; expires {rec['expires_at']}")
        elif a.cmd == "execute":
            print(json.dumps(ws.execute(a.day, now), indent=2))
        elif a.cmd == "replay-decision":
            for row in ws.replay_decision(a.day, a.event_id):
                print(f"{row[0]}: stored {row[1]} {row[2] or '-'} {row[3]} | replay {'IDENTICAL' if row[4] else 'DIFFERENT'}: {row[5]}")
        elif a.cmd == "replay-dead-letter":
            print(json.dumps(ws.replay_dead_letter(a.day, a.event_id, now), indent=2))
        elif a.cmd == "reprocess":
            run, m, decs = ws.reprocess(a.day, a.event_id, clock=lambda: now)
            print(f"{run}: " + "; ".join(f"{d['decision_key']} {d['action']} {d['assignee'] or '-'} {d['reason']}" for d in decs)
                  + f" | plan_sha256 {m['plan_sha256']} (approve it separately)")
        elif a.cmd == "classify-replies":
            for r in csv.DictReader(open(a.file, encoding="utf-8")):
                print(json.dumps(review_item(r, classify(r["text"]))))
        elif a.cmd == "verify":
            print(json.dumps(ws.verify(a.day), indent=2))
    except (ApprovalError, PlanError, ConfigError, StaleSnapshot) as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
