"""Turn a day's decisions into reviewable files and an idempotent CRM plan (propose only; nothing executes here).

Ops and keys:
  alert  -> create_task            op_key create_task|<task_key>   task_key = hash(account, assignee, opened_on)
  merge  -> append_task_evidence   op_key append|<task_key>|<event_id>
  owner change (inherit, territory, named mismatch, parent_wins) -> update_owner, HELD: runs only if a named human
  lists owner:<account> when approving.
Idempotency-Key = SHA-256(op_key). The key does not depend on evidence ids, so new evidence tomorrow lands on the same
open task instead of a second task, and a retry, a resume or a re-plan of the same day cannot create a duplicate.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from rsr.audit import AuditLog
from rsr.util import canonical_json, pii_hash, sha256_file, sha256_text, write_json

from .engine import task_key
from .notes import why_note


def build_ops(decisions: list[dict]) -> list[dict]:
    ops, seen = [], set()

    def add(op_type, op_key, payload, rec, held=False, group="tasks"):
        if op_key in seen:
            return
        seen.add(op_key)
        ops.append({"op_id": "op-" + sha256_text(op_key)[:12], "op_key": op_key, "type": op_type, "payload": payload,
                    "idempotency_key": sha256_text(op_key), "requires_approval": held, "group": group,
                    "decision_key": rec["decision_key"], "source_event_ids": [rec["event_id"]] + rec["evidence_event_ids"]})

    for r in decisions:
        if r["action"] == "alert":
            tk = task_key(r["account_id"], r["assignee"], r["day"])
            add("create_task", f"create_task|{tk}", {"task_key": tk, "account_id": r["account_id"], "owner_id": r["assignee"],
                                                       "opened_on": r["day"], "evidence_event_ids": r["evidence_event_ids"],
                                                       "event_id": r["event_id"], "priority": r["priority"], "reason": r["reason"]}, r)
        elif r["action"] == "merge":
            t = (r.get("snapshot") or {}).get("open_task") or {}
            tk = t.get("task_key") or task_key(r["account_id"], r["assignee"], t.get("opened_on", ""))
            add("append_task_evidence", f"append|{tk}|{r['event_id']}", {"task_key": tk, "account_id": r["account_id"],
                                                                         "owner_id": r["assignee"], "event_id": r["event_id"],
                                                                         "evidence_event_ids": r["evidence_event_ids"],
                                                                         "external": not tk.startswith("tsk-")}, r)
        oc = r.get("owner_change")
        if oc and r["action"] in ("alert", "merge", "defer"):
            add("update_owner", f"owner|{r['account_id']}|{oc['to']}", {"account_id": r["account_id"], "owner_id": oc["to"],
                                                                        "from_owner": oc["from"], "why": oc["why"]},
                r, held=True, group=f"owner:{r['account_id']}")
    return ops


def write_run(run_dir, *, day: str, decisions: list[dict], world: dict, input_hashes: dict, state_before_sha: str,
              clock) -> dict:
    run = Path(run_dir)
    run.mkdir(parents=True, exist_ok=True)
    for stale in ("approvals.jsonl", "checkpoint.json", "dead_letter.jsonl"):
        if (run / stale).exists():  # re-planning voids earlier approvals and progress for this day
            (run / stale).rename(run / f"{stale}.superseded")
    ops = build_ops(decisions)
    plan = {"run_id": f"sal-{day}", "day": day, "policy_version": world["policy"]["version"], "ops": ops}
    write_json(run / "crm_upsert_plan.json", plan)
    with open(run / "decisions.jsonl", "w", encoding="utf-8") as fh:
        for r in decisions:
            fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
    cols = ["decision_key", "day", "phase", "account_id", "priority", "action", "assignee", "reason", "owner_change_to", "note_screened"]
    with open(run / "routed_actions.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(cols)
        for r in decisions:
            wr.writerow([r["decision_key"], r["day"], r["phase"], r["account_id"], r["priority"], r["action"], r["assignee"],
                         r["reason"], (r.get("owner_change") or {}).get("to", ""), "yes" if r["note_screen"] else ""])
    review = [r for r in decisions if r["action"] in ("review", "dead_letter")]
    held = [{"item_id": op["group"], "op_id": op["op_id"], "account_id": op["payload"]["account_id"],
             "to_owner": op["payload"]["owner_id"], "from_owner": op["payload"]["from_owner"], "why": op["payload"]["why"]}
            for op in ops if op["requires_approval"]]
    write_json(run / "approval_queue.json", {"held": held, "review": [
        {"decision_key": r["decision_key"], "account_id": r["account_id"], "priority": r["priority"], "reason": r["reason"],
         "steps": r["steps"]} for r in review]})
    with open(run / "ingest_dead_letter.jsonl", "w", encoding="utf-8") as fh:
        for r in decisions:
            if r["action"] == "dead_letter":
                fh.write(json.dumps({"decision_key": r["decision_key"], "event_id": r["event_id"], "row": r["row"],
                                     "reason": r["reason"]}, sort_keys=True) + "\n")
    notes = run / "why_notes"
    notes.mkdir(exist_ok=True)
    for r in decisions:
        if r["action"] in ("alert", "merge"):
            name = world["accounts"].get(r["account_id"], {}).get("name", r["account_id"])
            (notes / f"{r['event_id']}.md").write_text(why_note(r, name), encoding="utf-8")
    plan_sha = sha256_file(run / "crm_upsert_plan.json")
    counts = {}
    for r in decisions:
        counts[r["action"]] = counts.get(r["action"], 0) + 1
    manifest = {"run_id": plan["run_id"], "day": day, "plan_sha256": plan_sha, "policy_version": world["policy"]["version"],
                "team_version": world["team"]["version"], "inputs_sha256": input_hashes, "state_before_sha256": state_before_sha,
                "counts": counts, "ops": len(ops), "held_items": len(held)}
    write_json(run / "manifest.json", manifest)
    audit = AuditLog(run / "audit.log", clock=clock)
    audit.append({"event": "plan_created", "run_id": plan["run_id"], "plan_sha256": plan_sha, "counts": counts})
    for r in decisions:
        audit.append({"event": "decision", "decision_key": r["decision_key"], "action": r["action"], "assignee": r["assignee"],
                      "reason": r["reason"], "decision_hash": r["decision_hash"], "note_screen": r["note_screen"]})
    with open(run / "trace.jsonl", "w", encoding="utf-8") as fh:  # structured trace, PII hashed, no free text
        for r in decisions:
            fh.write(canonical_json({"day": day, "decision_key": r["decision_key"], "account": r["account_id"], "action": r["action"],
                                     "assignee": r["assignee"], "reason": r["reason"], "steps_n": len(r["steps"]),
                                     "note_sha": r.get("note_sha", "")}) + "\n")
    return manifest


def note_hash(ev: dict) -> str:
    return pii_hash(str(ev.get("note") or "")) if ev.get("note") else ""
