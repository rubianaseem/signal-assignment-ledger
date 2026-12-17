"""Ingest and validate events, then dedupe by event id and by content hash.

Every event ends in exactly one bucket, and each bucket is written to the audit log:
  accepted | duplicate_id | duplicate_content | stale | rejected (schema, future date) -> dead letter
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from .util import canonical_json, parse_dt, sha256_text

CONTENT_FIELDS = ("source", "type", "ts", "email", "domain", "account_id", "url", "text", "topic", "actor_owner_id")
SOURCES = {"product", "web", "intent", "crm", "jobs", "form"}


def read_events(path) -> tuple[list[dict], list[dict]]:
    """Return (events, parse_errors). A malformed JSON line is a parse error, not a crash."""
    events, errors = [], []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError("not an object")
            obj["_line"] = n
            events.append(obj)
        except ValueError as exc:
            errors.append({"line": n, "reason": f"invalid_json: {exc}"[:120]})
    return events, errors


def content_hash(ev: dict) -> str:
    core = {k: (str(ev.get(k)).strip().lower() if ev.get(k) not in (None, "") else None) for k in CONTENT_FIELDS}
    return sha256_text(canonical_json(core))


def validate(ev: dict, known_types: set[str]) -> str | None:
    if not str(ev.get("event_id") or "").strip():
        return "missing_event_id"
    if parse_dt(ev.get("ts")) is None:
        return "bad_timestamp"
    if ev.get("source") not in SOURCES:
        return "unknown_source"
    if ev.get("type") not in known_types:
        return "unknown_type"
    if not any(str(ev.get(k) or "").strip() for k in ("email", "domain", "account_id")):
        return "no_identifier"
    return None


def ingest(raw: list[dict], rules: dict, as_of, audit=None) -> dict:
    known = set(rules["signals"]) | set(rules.get("free_text_types", []))
    stale_cut = as_of - timedelta(days=rules["stale_after_days"])
    future_cut = as_of + timedelta(hours=rules["future_tolerance_hours"])
    seen_ids, seen_content = {}, {}
    out = {"accepted": [], "duplicate_id": [], "duplicate_content": [], "stale": [], "rejected": []}

    def log(bucket, ev, **extra):
        if audit:
            audit.append({"event": f"ingest_{bucket}", "event_id": str(ev.get("event_id") or f"line{ev.get('_line')}"), **extra})

    for ev in raw:
        why = validate(ev, known)
        if why:
            out["rejected"].append({**ev, "_reason": why})
            log("rejected", ev, reason=why)
            continue
        ts = parse_dt(ev["ts"])
        if ts > future_cut:
            out["rejected"].append({**ev, "_reason": "future_timestamp"})
            log("rejected", ev, reason="future_timestamp")
            continue
        eid = str(ev["event_id"]).strip()
        ch = content_hash(ev)
        if eid in seen_ids:
            same = seen_ids[eid] == ch
            out["duplicate_id"].append({**ev, "_reason": "same_id" if same else "id_collision_different_content"})
            log("duplicate_id", ev, same_content=same)
            continue
        if ch in seen_content:
            out["duplicate_content"].append({**ev, "_reason": f"same_content_as:{seen_content[ch]}"})
            log("duplicate_content", ev, duplicate_of=seen_content[ch])
            seen_ids[eid] = ch
            continue
        seen_ids[eid], seen_content[ch] = ch, eid
        ev = {**ev, "event_id": eid, "_ts": ts, "_hash": ch}
        if ts < stale_cut:
            out["stale"].append(ev)
            log("stale", ev, age_days=round((as_of - ts).total_seconds() / 86400, 1))
            continue
        out["accepted"].append(ev)
        log("accepted", ev)
    return out
