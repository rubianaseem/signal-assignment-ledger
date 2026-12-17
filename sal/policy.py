"""Pure routing decision. decide(signal, snapshot) -> decision with an explanation chain.

The snapshot holds everything the decision may look at (account, parent, named entries, rep states for the day,
open task, territory version, policy). It is stored with the decision, so any decision can be replayed later
and must give the same decision hash. Nothing in here reads signal text: notes never influence routing.
"""
from __future__ import annotations

from rsr.util import canonical_json, sha256_text


def _avail(reps, rid):
    r = reps.get(rid or "")
    return bool(r) and r["active"] and not r["ooo_today"]


def _active(reps, rid):
    r = reps.get(rid or "")
    return bool(r) and r["active"]


def decide(sig: dict, snap: dict) -> dict:
    reps, pol, acct = snap["reps"], snap["policy"], snap["account"]
    high = sig["priority"] == "high"
    steps: list[str] = []
    owner_change = None

    def out(action, assignee, reason):
        d = {"action": action, "assignee": assignee or "", "reason": reason, "steps": steps,
             "owner_change": owner_change if action in ("alert", "merge", "defer") else None}
        d["decision_hash"] = sha256_text(canonical_json({"sig": sig["event_id"], "snap": snap, "d": d}))
        return d

    def open_holder():
        t = snap.get("open_task")
        if t and _avail(reps, t["assignee"]):
            return t["assignee"]
        if t:
            steps.append(f"open task held by {t['assignee']} who is unavailable today; not merged")
        return None

    crm_owner = acct.get("owner_id") or ""
    parent = snap.get("parent") or {}
    p_owner = parent.get("owner_id") or ""
    responsible, reason = None, None
    if snap["named"]:
        n = snap["named"][0]
        responsible, reason = n["owner_id"], "named_account"
        steps.append(f"named account list: {n['owner_id']} (effective {n['effective_from']} to {n.get('effective_to') or 'open'})")
        if not _active(reps, responsible):
            steps.append(f"named owner {responsible} is inactive or unknown")
            return out("review", "", "owner_inactive")
        if crm_owner != responsible:
            owner_change = {"from": crm_owner, "to": responsible, "why": "named_account_mismatch"}
            steps.append(f"CRM owner '{crm_owner or 'none'}' differs from named owner: owner change proposed, held")
    elif crm_owner:
        steps.append(f"CRM owner {crm_owner}")
        if not _active(reps, crm_owner):
            steps.append(f"{crm_owner} is inactive or not on the team")
            return out("review", "", "owner_inactive")
        if p_owner and _active(reps, p_owner) and p_owner != crm_owner:
            steps.append(f"parent {parent.get('account_id')} owned by {p_owner}; policy hierarchy_conflict={pol['hierarchy_conflict']}")
            if pol["hierarchy_conflict"] == "review":
                return out("review", "", "hierarchy_conflict")
            if pol["hierarchy_conflict"] == "parent_wins":
                owner_change = {"from": crm_owner, "to": p_owner, "why": "parent_wins"}
                responsible, reason = p_owner, "hierarchy_parent_wins"
            else:
                responsible, reason = crm_owner, "hierarchy_child_wins"
        else:
            responsible, reason = crm_owner, "crm_owner"
    else:
        steps.append("no CRM owner")
        if p_owner and _active(reps, p_owner):
            responsible, reason = p_owner, "inherit_parent"
            owner_change = {"from": "", "to": p_owner, "why": "inherit_parent"}
            steps.append(f"parent {parent.get('account_id')} owned by {p_owner}: inherit, owner change held")
        else:
            h = open_holder()
            if h:
                steps.append(f"open task with {h}: merge evidence")
                return out("merge", h, "open_task_exists")
            terr = snap["territory"]
            rule = None
            for r in sorted(terr["rules"], key=lambda r: r["order"]):
                if all(str(acct.get(k, "")).lower() == str(v).lower() for k, v in (r.get("match") or {}).items()):
                    rule = r
                    break
            if rule is None or not [p for p in rule["pool"] if p != "review"]:
                steps.append(f"{terr['version']}: no territory rule with reps matches region={acct.get('region')} segment={acct.get('segment')}")
                return out("review", "", "no_territory")
            elig, skipped = [], []
            for p in rule["pool"]:
                if p == "review":
                    continue
                r = reps[p]
                if not _avail(reps, p):
                    skipped.append(f"{p} {'inactive' if not r['active'] else 'out of office'}")
                elif r["alerts_today"] >= r["budget"]:
                    skipped.append(f"{p} at budget {r['alerts_today']}/{r['budget']}")
                else:
                    elig.append(p)
            if skipped:
                steps.append(f"{terr['version']} rule {rule['order']} skipped: " + "; ".join(skipped))
            if not elig:
                return out("review", "", "no_eligible_rep")
            elig.sort(key=lambda p: (-(reps[p]["budget"] - reps[p]["alerts_today"]), reps[p]["last_assigned"], p))
            pick = elig[0]
            steps.append(f"{terr['version']} rule {rule['order']}: most spare budget among {', '.join(elig)} (ties: assigned longest ago) -> {pick}")
            responsible, reason = pick, f"territory:{terr['version']}:rule{rule['order']}"
            owner_change = {"from": "", "to": pick, "why": "territory_assignment"}
    assignee = responsible
    if not _avail(reps, responsible):
        b = reps[responsible]["backup"]
        steps.append(f"{responsible} is out of office today")
        if b and _avail(reps, b):
            assignee, reason = b, "ooo_cover"
            steps.append(f"backup {b} covers; no owner change")
        else:
            steps.append(f"backup {b or 'none'} unavailable")
            return out("review", "", "owner_unavailable")
    h = open_holder()
    if h:
        steps.append(f"open task with {h} (opened {snap['open_task']['opened_on']}): merge evidence, no new alert")
        return out("merge", h, "open_task_exists")
    r = reps[assignee]
    if r["alerts_today"] >= r["budget"]:
        if not high:
            steps.append(f"{assignee} at daily budget {r['alerts_today']}/{r['budget']}: defer normal priority to tomorrow")
            return out("defer", assignee, "over_budget")
        steps.append(f"{assignee} at daily budget {r['alerts_today']}/{r['budget']} but high priority is never deferred")
    return out("alert", assignee, reason)
