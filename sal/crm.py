"""Local mock CRM for tasks and owners (a JSON file). Nothing here talks to a real CRM.

Ops: create_task (task_key), append_task_evidence (task_key + event id), update_owner (account).
Faults per op_id like the slice 1 mock: rate_limit_times / always_429 (429 + Retry-After), lost_ack_once (commit then
timeout), crash_after_commit (commit then the process dies), and permanent 400 for an unknown owner.
`naive=True` ignores Idempotency-Key, the way a plain "create task" HTTP step behaves when it retries.
"""
from __future__ import annotations

from pathlib import Path

from rsr.crm_mock import Crash, LostAck, PermanentError, RateLimited
from rsr.util import read_json, write_json

__all__ = ["TaskCRM", "Crash", "LostAck", "PermanentError", "RateLimited"]


class TaskCRM:
    def __init__(self, path, valid_owners: set[str], faults: dict | None = None, naive: bool = False):
        self.path = Path(path)
        self.valid_owners = set(valid_owners)
        self.faults = faults or {}
        self.naive = naive
        self.attempts: dict[str, int] = {}
        if not self.path.exists():
            write_json(self.path, {"tasks": [], "owners": {}, "idempotency": {}, "effects": [], "seq": 0})

    def state(self):
        return read_json(self.path)

    def apply(self, op: dict, idempotency_key: str | None) -> dict:
        n = self.attempts[op["op_id"]] = self.attempts.get(op["op_id"], 0) + 1
        f = self.faults.get(op["op_id"], {})
        if n <= f.get("rate_limit_times", 0) or f.get("always_429"):
            raise RateLimited(f.get("retry_after", 1.0))
        st = self.state()
        if idempotency_key and not self.naive and idempotency_key in st["idempotency"]:
            return {**st["idempotency"][idempotency_key], "deduplicated": True}
        p = op["payload"]
        if op["type"] in ("create_task", "update_owner") and p.get("owner_id") not in self.valid_owners:
            raise PermanentError(f"400 unknown owner {p.get('owner_id')}")
        st["seq"] += 1
        rec_id = f"crm-{st['seq']:05d}"
        if op["type"] == "create_task":  # upsert by task_key: never a second record (naive mode: plain create, like a basic HTTP step)
            hit = [t for t in st["tasks"] if t["task_key"] == p["task_key"]] if not self.naive else []
            if hit:
                hit[0]["evidence"] = sorted(set(hit[0]["evidence"]) | set(p["evidence_event_ids"]))
                hit[0]["signal_ids"].append(p["event_id"])
                rec_id = hit[0]["id"]
            else:
                st["tasks"].append({"id": rec_id, "task_key": p["task_key"], "account_id": p["account_id"], "owner_id": p["owner_id"],
                                    "opened_on": p["opened_on"], "evidence": list(p["evidence_event_ids"]), "signal_ids": [p["event_id"]]})
        elif op["type"] == "append_task_evidence":
            hit = [t for t in st["tasks"] if t["task_key"] == p["task_key"]]
            if not hit and not p.get("external"):
                raise PermanentError(f"409 task {p['task_key']} not found (its create may be dead-lettered); replay it first")
            if not hit:  # task opened in the CRM before this ledger: the mock records a stand-in so evidence is kept
                st["tasks"].append({"id": rec_id, "task_key": p["task_key"], "account_id": p["account_id"], "owner_id": p["owner_id"],
                                    "opened_on": "", "evidence": [], "signal_ids": [], "external": True})
                hit = st["tasks"][-1:]
            hit[0]["evidence"] = sorted(set(hit[0]["evidence"]) | set(p["evidence_event_ids"]))
            hit[0]["signal_ids"].append(p["event_id"])
        elif op["type"] == "update_owner":
            st["owners"][p["account_id"]] = p["owner_id"]
        else:
            raise PermanentError(f"400 unsupported op type {op['type']}")
        result = {"status": "ok", "crm_id": rec_id}
        if idempotency_key:
            st["idempotency"][idempotency_key] = result
        st["effects"].append({"op_key": op["op_key"], "type": op["type"], "crm_id": rec_id})
        write_json(self.path, st)  # committed
        if f.get("lost_ack_once") and n == 1:
            raise LostAck("timeout after commit")
        if f.get("crash_after_commit") and n == 1:
            raise Crash("process died after commit, before checkpoint")
        return {**result, "deduplicated": False}

    def duplicate_effects(self) -> int:
        seen, dup = set(), 0
        for e in self.state()["effects"]:
            dup += e["op_key"] in seen
            seen.add(e["op_key"])
        return dup

    def tasks(self) -> list[dict]:
        return self.state()["tasks"]
