"""Versioned, deterministic scoring with recency decay, per-signal caps and an account cap.

Every accepted event gets a contribution row (weight, age, decay, capped contribution), so the brief and
the audit log can say exactly why an account was routed and why a signal counted for nothing.
"""
from __future__ import annotations


def signal_type(ev: dict) -> str:
    return ev.get("_label") or ev["type"]


def score_account(events: list[dict], account: dict, rules: dict, as_of) -> dict:
    sig = rules["signals"]
    per_type, rows = {}, []
    for ev in sorted(events, key=lambda e: (e["_ts"], e["event_id"])):
        st = signal_type(ev)
        if st == "quarantined" or st not in sig:
            rows.append({"event_id": ev["event_id"], "signal": st, "weight": 0, "age_days": None, "decay": 0, "points": 0.0,
                         "note": "quarantined" if st == "quarantined" else "unknown_signal"})
            continue
        age = max(0.0, (as_of - ev["_ts"]).total_seconds() / 86400)
        decay = 0.5 ** (age / rules["half_life_days"])
        raw = sig[st]["weight"] * decay
        used = per_type.get(st, 0.0)
        pts = max(0.0, min(raw, sig[st]["cap"] - used)) if sig[st]["weight"] > 0 else 0.0
        per_type[st] = used + pts
        note = "counted" if pts > 0 else ("zero_weight" if sig[st]["weight"] == 0 else "type_cap_reached")
        rows.append({"event_id": ev["event_id"], "signal": st, "weight": sig[st]["weight"], "age_days": round(age, 1),
                     "decay": round(decay, 3), "points": round(pts, 2), "note": note})
    base = sum(per_type.values())
    icp = rules["icp_multiplier"].get(account.get("icp_tier") or "C", min(rules["icp_multiplier"].values()))
    life = rules["lifecycle_multiplier"].get(account.get("lifecycle") or "prospect", 1.0)
    total = min(rules["account_cap"], base * icp * life)
    distinct = sorted(t for t, v in per_type.items() if v > 0)
    th = rules["thresholds"]
    reasons = []
    if total < th["route"]:
        reasons.append(f"score {total:.1f} below route threshold {th['route']}")
    if len(distinct) < rules["min_distinct_signal_types"]:
        reasons.append(f"{len(distinct)} distinct signal type(s); {rules['min_distinct_signal_types']} needed")
    surface = not reasons
    return {"score": round(total, 1), "base": round(base, 1), "icp_multiplier": icp, "lifecycle_multiplier": life,
            "distinct_types": distinct, "surface": surface,
            "priority": ("high" if total >= th["high"] else "normal") if surface else None,
            "not_routed_reasons": reasons, "contributions": rows, "rules_version": rules["version"]}


def baseline_score(events: list[dict], rules: dict) -> float:
    """Static threshold baseline: fixed points per event, no dedupe, no decay, no caps, no multipliers."""
    return float(sum(rules["signals"].get(signal_type(e), {"weight": 0})["weight"] for e in events))
