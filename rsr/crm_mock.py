"""A local mock CRM (JSON file). Nothing here talks to a real CRM.

It behaves like the parts of a CRM API that break naive executors:
  - Idempotency-Key: a repeated key returns the stored result and writes nothing.
  - 429 with Retry-After, injected per op and attempt.
  - "lost ack": the write commits but the client sees a timeout.
  - crash after commit: the write commits, then the process dies before the executor checkpoints.
  - permanent 400 for invalid payloads (e.g. an unknown owner) -> dead letter.
`effects` records every applied write with its natural op key, so tests can count duplicate effects.
"""
from __future__ import annotations

from pathlib import Path

from .util import read_json, write_json


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"429 retry after {retry_after}s")
        self.retry_after = retry_after


class LostAck(Exception):
    pass


class PermanentError(Exception):
    pass


class Crash(BaseException):
    """Simulates the process dying (not caught by `except Exception`)."""


class MockCRM:
    def __init__(self, path, valid_owners: set[str], faults: dict | None = None):
        self.path = Path(path)
        self.valid_owners = valid_owners
        self.faults = faults or {}
        self.attempts: dict[str, int] = {}
        if not self.path.exists():
            write_json(self.path, {"accounts": {}, "tasks": [], "idempotency": {}, "effects": [], "seq": 0})

    def _state(self):
        return read_json(self.path)

    def apply(self, op: dict, idempotency_key: str | None) -> dict:
        n = self.attempts[op["op_id"]] = self.attempts.get(op["op_id"], 0) + 1
        f = self.faults.get(op["op_id"], {})
        if n <= f.get("rate_limit_times", 0):
            raise RateLimited(f.get("retry_after", 1.0))
        if f.get("always_429"):
            raise RateLimited(f.get("retry_after", 1.0))
        st = self._state()
        if idempotency_key and idempotency_key in st["idempotency"]:
            return {**st["idempotency"][idempotency_key], "deduplicated": True}
        p = op["payload"]
        if op["type"] in ("update_owner", "create_task") and p.get("owner_id") not in self.valid_owners:
            raise PermanentError(f"400 unknown owner {p.get('owner_id')}")
        st["seq"] += 1
        rec_id = f"crm-{st['seq']:05d}"
        if op["type"] == "create_task":
            st["tasks"].append({"id": rec_id, **p})
        elif op["type"] == "create_account":
            st["accounts"][p["proposed_account_key"]] = {"id": rec_id, **p}
        else:  # upsert_signal_summary, update_owner
            st["accounts"].setdefault(p["account_id"], {}).update({k: v for k, v in p.items() if k != "account_id"})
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
        for e in self._state()["effects"]:
            if e["op_key"] in seen:
                dup += 1
            seen.add(e["op_key"])
        return dup
