"""The assignment ledger: intake, day-by-day decisions, deferrals and state.

State (JSON, atomic writes) carries what routing needs between days: event ids and content keys already seen,
open tasks, alerts per rep per day, when each rep was last assigned, and pending deferrals. `process_day` is a pure
function of (state before the day, inputs, day), so re-planning a day from the saved "before" state gives the same
plan, and every decision stores its snapshot for replay.
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

from rsr.untrusted import screen
from rsr.util import canonical_json, pii_hash, sha256_text

from .policy import decide
from .world import parse_day, parse_ts


def empty_state(world: dict) -> dict:
    ot = {}
    for t in world["open_tasks"]:
        ot[t["account_id"]] = {"assignee": t["assignee"], "opened_on": t["opened_on"], "task_key": t.get("task_id") or ""}
    return {"seen_ids": [], "seen_content": [], "open_tasks": ot, "alerts": {}, "last": {}, "seq": 0, "deferred": [],
            "days": []}


def task_key(account_id: str, assignee: str, opened_on: str) -> str:
    return "tsk-" + sha256_text(f"{account_id}|{assignee}|{opened_on}")[:16]


def content_key(ev: dict) -> str:
    return canonical_json([ev.get("account_id"), ev.get("signal_type"), sorted(ev.get("evidence_event_ids") or [])])


def decision_key(ev: dict, dup: bool = False) -> str:
    if not ev.get("event_id"):
        return f"row:{ev.get('_row')}"
    return f"{ev['event_id']}@{ev.get('received_at')}" if dup else ev["event_id"]


def snapshot(world: dict, st: dict, ev: dict, day: date) -> dict:
    acct = world["accounts"][ev["account_id"]]
    parent = world["accounts"].get(acct.get("parent_id") or "")
    named = [n for n in world["named"] if n["account_id"] == acct["account_id"] and parse_day(n["effective_from"]) <= day
             and (not n.get("effective_to") or day <= parse_day(n["effective_to"]))]
    dstr = day.isoformat()
    reps = {}
    for rid, r in world["team"]["reps"].items():
        reps[rid] = {"active": r["active"], "ooo_today": any(parse_day(a) <= day <= parse_day(b) for a, b in r["ooo"]),
                     "backup": r["backup"], "budget": r["daily_alert_budget"],
                     "alerts_today": st["alerts"].get(f"{rid}|{dstr}", 0), "last_assigned": st["last"].get(rid, ["", -1])}
    terr = [v for v in world["territories"] if parse_day(v["effective_from"]) <= day]
    t = st["open_tasks"].get(acct["account_id"])
    if t and (day - parse_day(t["opened_on"])).days >= world["policy"]["open_task_window_days"]:
        t = None
    return {"day": dstr, "account": acct, "parent": parent, "named": named, "reps": reps, "open_task": t,
            "territory": terr[-1] if terr else {"version": "none", "rules": []}, "policy": world["policy"]}


def _sig_view(ev: dict) -> dict:
    return {"event_id": ev["event_id"], "priority": ev["priority"], "account_id": ev["account_id"]}


def _apply(st: dict, dec: dict, ev: dict, day: date):
    if dec["action"] != "alert":
        return
    dstr = day.isoformat()
    who = dec["assignee"]
    st["alerts"][f"{who}|{dstr}"] = st["alerts"].get(f"{who}|{dstr}", 0) + 1
    st["seq"] += 1
    st["last"][who] = [dstr, st["seq"]]
    st["open_tasks"][ev["account_id"]] = {"assignee": who, "opened_on": dstr, "task_key": task_key(ev["account_id"], who, dstr)}


def _record(ev, key, day, dec, snap, phase, note_flags):
    t = (snap or {}).get("open_task") or {}
    return {"decision_key": key, "event_id": ev.get("event_id", ""), "row": ev.get("_row"), "day": day.isoformat(), "phase": phase,
            "account_id": ev.get("account_id", ""), "priority": ev.get("priority", ""), "signal_type": ev.get("signal_type", ""),
            "evidence_event_ids": sorted(ev.get("evidence_event_ids") or []), "action": dec["action"], "assignee": dec.get("assignee", ""),
            "reason": dec["reason"], "steps": dec.get("steps", []), "owner_change": dec.get("owner_change"),
            "merge_task_key": t.get("task_key") if dec["action"] == "merge" else None,
            "note_screen": note_flags, "note_sha": pii_hash(str(ev.get("note") or "")) if ev.get("note") else "",
            "decision_hash": dec.get("decision_hash"), "snapshot": snap}


def process_day(world: dict, state: dict, day: date, events: list[dict]) -> tuple[dict, list[dict]]:
    """Return (new_state, decisions). `events` are the raw signals received on `day` (any order)."""
    st = copy.deepcopy(state)
    pol = world["policy"]
    seen_ids, seen_content = set(st["seen_ids"]), set(st["seen_content"])
    out = []
    # 1. deferrals from earlier days, oldest first
    still = []
    for item in st["deferred"]:
        ev, since = item["event"], parse_day(item["since"])
        if (day - since).days > pol["max_defer_days"]:
            out.append(_record(ev, ev["event_id"], day, {"action": "review", "reason": "deferral_expired",
                                                           "steps": [f"deferred since {item['since']}, more than {pol['max_defer_days']} days"]},
                               None, "deferral", []))
            continue
        snap = snapshot(world, st, ev, day)
        dec = decide({**_sig_view(ev), "priority": "normal"}, snap)
        if dec["action"] == "defer":
            still.append(item)
            out.append(_record(ev, ev["event_id"], day, dec, snap, "deferral", []))
            continue
        _apply(st, dec, ev, day)
        out.append(_record(ev, ev["event_id"], day, dec, snap, "deferral", []))
    st["deferred"] = still
    # 2. today's signals in received order
    for ev in sorted(events, key=lambda e: (str(e.get("received_at")), str(e.get("event_id")))):
        eid = ev.get("event_id")
        flags = screen(str(ev.get("note") or ""))
        if "_unparseable" in ev or not eid or parse_ts(ev.get("ts")) is None or ev.get("priority") not in ("high", "normal") \
                or not ev.get("account_id"):
            out.append(_record(ev, decision_key(ev), day, {"action": "dead_letter", "reason": "malformed",
                                                         "steps": ["missing or invalid event_id, ts, priority or account_id"]}, None, "intake", flags))
            continue
        if eid in seen_ids:
            out.append(_record(ev, decision_key(ev, dup=True), day, {"action": "drop", "reason": "duplicate_event_id",
                                                                   "steps": ["event id already processed (webhook redelivery)"]}, None, "intake", flags))
            continue
        seen_ids.add(eid)
        ck = content_key(ev)
        if ck in seen_content:
            out.append(_record(ev, eid, day, {"action": "drop", "reason": "duplicate_content",
                                              "steps": ["same account, signal type and evidence as an earlier signal"]}, None, "intake", flags))
            continue
        if ev["account_id"] not in world["accounts"]:
            out.append(_record(ev, eid, day, {"action": "dead_letter", "reason": "unknown_account",
                                              "steps": [f"account {ev['account_id']} not in the CRM snapshot; replay by event id once it exists"]},
                               None, "intake", flags))
            continue
        seen_content.add(ck)
        age = (day - parse_ts(ev["ts"]).date()).days
        if age > pol["lookback_days"]:
            out.append(_record(ev, eid, day, {"action": "drop", "reason": "stale",
                                              "steps": [f"signal is {age} days old (lookback {pol['lookback_days']})"]}, None, "intake", flags))
            continue
        snap = snapshot(world, st, ev, day)
        dec = decide(_sig_view(ev), snap)
        _apply(st, dec, ev, day)
        out.append(_record(ev, eid, day, dec, snap, "intake", flags))
        if dec["action"] == "defer":
            st["deferred"].append({"event": {k: v for k, v in ev.items() if k != "note"}, "since": day.isoformat()})
    st["seen_ids"], st["seen_content"] = sorted(seen_ids), sorted(seen_content)
    st["days"] = sorted(set(st["days"]) | {day.isoformat()})
    return st, out


def events_by_day(world: dict) -> dict[str, list[dict]]:
    by = {}
    for ev in world["signals"]:
        rt = parse_ts(ev.get("received_at"))
        d = rt.date().isoformat() if rt else "unknown"
        by.setdefault(d, []).append(ev)
    return by


def run_all(world: dict) -> tuple[dict, list[dict]]:
    """Process every received day in order (used by evals and the demo)."""
    st, all_dec = empty_state(world), []
    by = events_by_day(world)
    days = sorted(d for d in by if d != "unknown")
    if days:
        d0, d1 = parse_day(days[0]), parse_day(days[-1])
        cur = d0
        while cur <= d1:
            st, decs = process_day(world, st, cur, by.get(cur.isoformat(), []))
            all_dec.extend(decs)
            cur += timedelta(days=1)
    return st, all_dec


def replay_decision(rec: dict) -> tuple[bool, str]:
    """Recompute a stored decision from its stored snapshot; True if the decision hash matches."""
    if not rec.get("snapshot"):
        return True, "intake decision (no snapshot needed): " + rec["reason"]
    sig = {"event_id": rec["event_id"], "priority": "normal" if rec["phase"] == "deferral" else rec["priority"], "account_id": rec["account_id"]}
    dec = decide(sig, rec["snapshot"])
    ok = dec["decision_hash"] == rec["decision_hash"]
    return ok, f"{dec['action']} {dec['assignee']} {dec['reason']}"
