"""Task-level measures against the labels. Every number in the README comes from here via run_evals.py."""
from __future__ import annotations

from datetime import date

from .world import parse_day


def _unavailable(world, rep, day):
    r = world["team"]["reps"].get(rep)
    if not r or not r["active"]:
        return True
    d = parse_day(day)
    return any(parse_day(a) <= d <= parse_day(b) for a, b in r["ooo"])


def score_lane(world, labels: dict, first: dict, tasks: list[dict], window_days: int) -> dict:
    m = {"decisions": len(labels), "exact": 0, "wrong_owner_alerts": 0, "alerted_when_label_not_alert": 0,
         "alerts_to_unavailable_rep": 0, "high_total": 0, "missed_high": 0, "review_items": 0, "new_tasks": len(tasks),
         "missing_keys": 0}
    for k, lab in labels.items():
        got = first.get(k)
        if got is None:
            m["missing_keys"] += 1
            continue
        la, ga = lab["action"], got["action"]
        if (ga, got["assignee"]) == (la, lab["assignee"]):
            m["exact"] += 1
        if ga == "review":
            m["review_items"] += 1
        delivered = ga in ("alert", "merge")
        if delivered:
            if la in ("alert", "merge", "defer"):
                if got["assignee"] != lab["assignee"]:
                    m["wrong_owner_alerts"] += 1
            else:
                m["alerted_when_label_not_alert"] += 1
            if _unavailable(world, got["assignee"], got["day"]):
                m["alerts_to_unavailable_rep"] += 1
        if lab["priority"] == "high" and la in ("alert", "merge", "review"):
            m["high_total"] += 1
            ok = (la in ("alert", "merge") and delivered and got["assignee"] == lab["assignee"]) or (la == "review" and ga == "review")
            m["missed_high"] += not ok
    # fatigue: alerts per rep-day vs budget (normal priority beyond budget is a violation; high is counted separately)
    per, over_normal_days, high_over = {}, set(), 0
    for t in tasks:
        k = (t["assignee"], t["day"])
        per[k] = per.get(k, 0) + 1
        budget = world["team"]["reps"].get(t["assignee"], {}).get("daily_alert_budget", 0)
        if per[k] > budget:
            if t["priority"] == "high":
                high_over += 1
            else:
                over_normal_days.add(k)
    m["rep_days_over_budget_normal"] = len(over_normal_days)
    m["high_alerts_over_budget"] = high_over
    m["max_alerts_one_rep_day"] = max(per.values()) if per else 0
    # duplicate open tasks: a new task on an account that already has an open task from this lane (any rep) in window
    open_, dup, two_reps = {}, 0, 0
    for t in sorted(tasks, key=lambda t: t["day"]):
        prev = open_.get(t["account_id"])
        if prev and (date.fromisoformat(t["day"]) - date.fromisoformat(prev["day"])).days < window_days:
            dup += 1
            two_reps += prev["assignee"] != t["assignee"]
        open_[t["account_id"]] = t
    m["duplicate_open_tasks"] = dup
    m["same_account_two_reps"] = two_reps
    m["exact_rate"] = round(m["exact"] / max(1, m["decisions"]), 4)
    return m
