"""Comparison lanes, run on the same inputs, day by day.

baseline : the common setup. Every signal row whose account exists alerts: the CRM owner if set (active or not, in office
           or not), otherwise plain round robin over the first matching territory pool. One new task per signal.
           No named accounts, no parent check, no budgets, no dedupe.
slice1   : my slice 1 router (rsr/routing.py, vendored unchanged) run once per day with the same intake as slice 5.
           It knows inactive owners, parent/child conflicts and per-run capacity, but not OOO, named accounts, open
           tasks or territory versions (it gets the version effective that day). One new task per routed signal.
slice5   : this repo's ledger (sal/engine.py).
Each lane returns {decision_key: {"action", "assignee", "day", "priority", "account_id"}} for first decisions, and a
list of task creations for fatigue and duplicate counts.
"""
from __future__ import annotations

from rsr.routing import Router

from .engine import decision_key, events_by_day, run_all
from .world import parse_day


def _days(world):
    by = events_by_day(world)
    return by, sorted(d for d in by if d != "unknown")


def lane_slice5(world):
    st, decs = run_all(world)
    first = {d["decision_key"]: {k: d[k] for k in ("action", "assignee", "day", "priority", "account_id", "reason")}
             for d in decs if d["phase"] == "intake"}
    final = {d["decision_key"]: d for d in decs if d["phase"] == "deferral"}
    tasks = [{"account_id": d["account_id"], "assignee": d["assignee"], "day": d["day"], "priority": d["priority"],
              "key": d["decision_key"]} for d in decs if d["action"] == "alert"]
    return first, tasks, final, decs


def lane_baseline(world):
    by, days = _days(world)
    rr, first, tasks, seen = {}, {}, [], set()
    for d in days:
        day = parse_day(d)
        terr = [v for v in world["territories"] if parse_day(v["effective_from"]) <= day][-1]
        for ev in sorted(by[d], key=lambda e: (str(e.get("received_at")), str(e.get("event_id")))):
            eid = ev.get("event_id")
            key = decision_key(ev, dup=bool(eid) and eid in seen)
            if eid:
                seen.add(eid)
            a = world["accounts"].get(ev.get("account_id") or "")
            if not a:
                first[key] = {"action": "dead_letter", "assignee": "", "day": d, "priority": ev.get("priority", ""), "account_id": ev.get("account_id", "")}
                continue
            who = a.get("owner_id") or ""
            if not who:
                for r in sorted(terr["rules"], key=lambda r: r["order"]):
                    if all(str(a.get(k, "")).lower() == str(v).lower() for k, v in (r.get("match") or {}).items()):
                        pool = [p for p in r["pool"] if p != "review"]
                        if pool:
                            i = rr.get((terr["version"], r["order"]), 0)
                            who = pool[i % len(pool)]
                            rr[(terr["version"], r["order"])] = i + 1
                        break
            if not who:
                first[key] = {"action": "review", "assignee": "", "day": d, "priority": ev.get("priority", ""), "account_id": a["account_id"]}
                continue
            first[key] = {"action": "alert", "assignee": who, "day": d, "priority": ev.get("priority", ""), "account_id": a["account_id"]}
            tasks.append({"account_id": a["account_id"], "assignee": who, "day": d, "priority": ev.get("priority", ""), "key": key})
    return first, tasks


def lane_slice1(world):
    """Slice 1's Router per day. Intake (dedupe, malformed, unknown, stale) reuses slice 5's decisions so only routing differs."""
    _, decs = run_all(world)
    intake_only = {d["decision_key"]: d for d in decs if d["phase"] == "intake"}
    accounts = {k: {"owner_id": v.get("owner_id") or None, "region": v.get("region"), "segment": v.get("segment")}
                for k, v in world["accounts"].items()}
    first, tasks = {}, []
    by_day = {}
    for k, d in intake_only.items():
        by_day.setdefault(d["day"], []).append(d)
    for day in sorted(by_day):
        terr = [v for v in world["territories"] if parse_day(v["effective_from"]) <= parse_day(day)][-1]
        cfg = {"review_queue": "revops_review",
               "owners": [{"id": rid, "active": r["active"], "capacity": r["daily_alert_budget"]} for rid, r in world["team"]["reps"].items()],
               "territory_rules": [{"order": r["order"], "match": r.get("match") or {},
                                    "owners": [("revops_review" if p == "review" else p) for p in r["pool"]]} for r in terr["rules"]]}
        router = Router(cfg, accounts)
        for d in by_day[day]:
            if d["reason"] in ("malformed", "duplicate_event_id", "duplicate_content", "unknown_account", "stale"):
                first[d["decision_key"]] = {"action": d["action"], "assignee": "", "day": day, "priority": d["priority"], "account_id": d["account_id"]}
                continue
            parent = world["accounts"][d["account_id"]].get("parent_id") or None
            r = router.route(d["account_id"], parent if parent in accounts else None, set())
            if r["decision"] == "route":
                first[d["decision_key"]] = {"action": "alert", "assignee": r["owner"], "day": day, "priority": d["priority"], "account_id": d["account_id"]}
                tasks.append({"account_id": d["account_id"], "assignee": r["owner"], "day": day, "priority": d["priority"], "key": d["decision_key"]})
            else:
                first[d["decision_key"]] = {"action": "review", "assignee": "", "day": day, "priority": d["priority"], "account_id": d["account_id"]}
    return first, tasks
