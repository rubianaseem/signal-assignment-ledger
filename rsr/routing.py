"""Deterministic routing: who should act on a surfaced account, or why a human must decide.

Rules, in order (each outcome carries a reason code that lands in routed_actions.csv and the audit log):
  - account owner set and active ............................ keep owner (no owner change)
  - owner set but inactive or unknown ...................... REVIEW owner_inactive
  - owner and parent owner both active but different ....... REVIEW parent_child_owner_conflict
  - a CRM activity was logged by a different active rep .... REVIEW activity_owner_conflict
  - no owner, parent has an active owner .................. propose parent owner (owner change, needs approval)
  - no owner, no parent owner .............................. territory rules, first match wins (needs approval)
  - territory catch-all or no capacity left ................ REVIEW
Capacity is the maximum new alerts per rep per run; accounts are routed highest score first.
"""
from __future__ import annotations


class Router:
    def __init__(self, owners_cfg: dict, accounts: dict):
        self.cfg = owners_cfg
        self.owners = {o["id"]: o for o in owners_cfg["owners"]}
        self.review = owners_cfg["review_queue"]
        self.rules = sorted(owners_cfg["territory_rules"], key=lambda r: r["order"])
        self.accounts = accounts
        self.load = {oid: 0 for oid in self.owners}

    def active(self, oid: str | None) -> bool:
        return bool(oid) and oid in self.owners and bool(self.owners[oid].get("active"))

    def has_capacity(self, oid: str) -> bool:
        return self.load.get(oid, 0) < int(self.owners[oid].get("capacity", 0))

    def territory(self, acct: dict) -> tuple[list[str], int]:
        for r in self.rules:
            if all(str(acct.get(k, "")).lower() == str(v).lower() for k, v in (r.get("match") or {}).items()):
                return r["owners"], r["order"]
        return [self.review], -1

    def _take(self, oid):
        self.load[oid] = self.load.get(oid, 0) + 1

    def route(self, account_id: str, parent_id: str | None, activity_owners: set[str]) -> dict:
        a = self.accounts[account_id]
        owner = a.get("owner_id") or None
        parent_owner = self.accounts[parent_id].get("owner_id") if parent_id else None
        others = sorted(o for o in activity_owners if o != owner and self.active(o))
        if owner:
            if not self.active(owner):
                return {"decision": "review", "owner": self.review, "reason": "owner_inactive", "owner_change": False,
                        "detail": f"CRM owner {owner} is inactive or unknown"}
            if parent_owner and self.active(parent_owner) and parent_owner != owner:
                return {"decision": "review", "owner": self.review, "reason": "parent_child_owner_conflict",
                        "owner_change": False, "detail": f"owner {owner}, parent {parent_id} owner {parent_owner}"}
            if others:
                return {"decision": "review", "owner": self.review, "reason": "activity_owner_conflict", "owner_change": False,
                        "detail": f"owner {owner}; activity logged by {', '.join(others)}"}
            if not self.has_capacity(owner):
                return {"decision": "review", "owner": self.review, "reason": "owner_over_capacity", "owner_change": False,
                        "detail": f"{owner} already has {self.load[owner]} alerts this run"}
            self._take(owner)
            return {"decision": "route", "owner": owner, "reason": "existing_owner", "owner_change": False, "detail": ""}
        if parent_owner and self.active(parent_owner):
            if not self.has_capacity(parent_owner):
                return {"decision": "review", "owner": self.review, "reason": "owner_over_capacity", "owner_change": False,
                        "detail": f"parent owner {parent_owner} at capacity"}
            self._take(parent_owner)
            return {"decision": "route", "owner": parent_owner, "reason": "inherit_parent_owner", "owner_change": True,
                    "detail": f"child of {parent_id}"}
        cands, order = self.territory(a)
        for oid in cands:
            if oid == self.review:
                break
            if self.active(oid) and self.has_capacity(oid):
                self._take(oid)
                return {"decision": "route", "owner": oid, "reason": f"territory_rule_{order}", "owner_change": True, "detail": ""}
        return {"decision": "review", "owner": self.review, "reason": "no_territory_owner" if order in (-1, 99) else "territory_at_capacity",
                "owner_change": False, "detail": f"region={a.get('region')} segment={a.get('segment')}"}
