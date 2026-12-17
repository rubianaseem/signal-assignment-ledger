"""Rep-facing "why you got this" note. Deterministic template that cites event ids and the decision steps.

Signal notes are never copied in: a screened note is shown only as "withheld (instruction-like text)", and a clean
note is not shown either, because it can contain personal data. Reps open the CRM record for detail.
"""
from __future__ import annotations


def why_note(rec: dict, account_name: str) -> str:
    verb = {"alert": "New task", "merge": "Added to your open task"}.get(rec["action"], rec["action"])
    lines = [f"# {verb}: {account_name}", "",
             f"- Assigned to: {rec['assignee']}  (reason: {rec['reason']})",
             f"- Priority: {rec['priority']}  | signal: {rec['signal_type']}  | signal id: {rec['event_id']}",
             f"- Evidence event ids: {', '.join(rec['evidence_event_ids']) or 'none'}", "", "Why you got this:"]
    lines += [f"{i}. {s}" for i, s in enumerate(rec["steps"], 1)]
    if rec.get("note_screen"):
        lines += ["", "Signal note withheld: it contained instruction-like text and was treated as data."]
    lines += ["", "Not yours, out of office or already working it? Reply to the alert; a person reviews every reply.",
              "Generated deterministically by signal-assignment-ledger (no model)."]
    return "\n".join(lines) + "\n"
