"""End-to-end planning run: events -> routed_actions.csv, briefs/, approval_queue.json, crm_upsert_plan.json, audit.log.

Planning never writes to a CRM. Execution is a separate, approval-gated step (executor.py).
"""
from __future__ import annotations

import csv
import json
import shutil
from collections import defaultdict
from pathlib import Path

from . import brief as brief_mod
from .audit import AuditLog
from .classify import classify
from .identity import Resolver, load_accounts
from .ingest import ingest, read_events
from .miniyaml import load_file
from .routing import Router
from .scoring import score_account
from .util import canonical_json, iso, pii_hash, sha256_file, sha256_text, write_json

PLAN_VERSION = "plan.v1"


def load_config(config_dir):
    c = Path(config_dir)
    return load_file(c / "rules.yaml"), load_file(c / "owners.yaml"), json.loads((c / "approvers.json").read_text())


def _op(ops, group, typ, payload, source_ids, requires, reasons):
    natural = {"type": typ, "payload": payload, "source_event_ids": sorted(source_ids)}
    op_key = sha256_text(canonical_json(natural))
    ops.append({"op_id": f"op-{len(ops) + 1:04d}", "group": group, "type": typ, "payload": payload,
                "source_event_ids": sorted(source_ids), "requires_approval": requires, "approval_reasons": reasons,
                "op_key": op_key, "idempotency_key": op_key[:40]})


def plan_run(events_path, accounts_path, config_dir, out_dir, as_of, client=None, sleep=None, fresh=True) -> dict:
    out = Path(out_dir)
    if fresh and out.exists():
        for name in ("briefs",):
            shutil.rmtree(out / name, ignore_errors=True)
        for name in ("audit.log", "approvals.jsonl", "checkpoint.json", "dead_letter.jsonl", "crm_state.json"):
            (out / name).unlink(missing_ok=True)
    (out / "briefs").mkdir(parents=True, exist_ok=True)
    rules, owners_cfg, _ = load_config(config_dir)
    audit = AuditLog(out / "audit.log", clock=lambda: as_of)
    run_id = "run-" + sha256_text(sha256_file(events_path) + sha256_file(accounts_path) + rules["version"] + owners_cfg["version"] + iso(as_of))[:12]
    audit.append({"event": "run_started", "run_id": run_id, "rules_version": rules["version"], "owners_version": owners_cfg["version"],
                  "as_of": iso(as_of), "mode": "model" if client else "offline"})

    raw, parse_errors = read_events(events_path)
    for e in parse_errors:
        audit.append({"event": "ingest_rejected", "event_id": f"line{e['line']}", "reason": e["reason"]})
    buckets = ingest(raw, rules, as_of, audit)
    accounts = load_accounts(accounts_path)
    resolver = Resolver(accounts)

    by_account, unresolved = defaultdict(list), defaultdict(list)
    for ev in buckets["accepted"]:
        res = resolver.resolve(ev)
        ev["_resolution"] = res
        audit.append({"event": "identity", "event_id": ev["event_id"], "method": res["method"], "account_id": res["account_id"],
                      "reason": res.get("reason"), "email_hash": pii_hash(ev.get("email", ""))})
        if ev["type"] in rules["free_text_types"]:
            c = classify(ev, client=client, audit=audit, sleep=sleep)
            ev["_label"], ev["_class"] = c["label"], c
            audit.append({"event": "classified", "event_id": ev["event_id"], "label": c["label"], "method": c["method"]})
        if res["account_id"]:
            by_account[res["account_id"]].append(ev)
        else:
            unresolved[(res["reason"], res.get("key"))].append(ev)

    # score every account with signals, route highest score first (capacity is first come, first served)
    scored = {aid: score_account(evs, accounts[aid], rules, as_of) for aid, evs in by_account.items()}
    router = Router(owners_cfg, accounts)
    rows, briefs, ops, held, review = [], {}, [], [], []
    for aid in sorted(scored, key=lambda a: (-scored[a]["score"], a)):
        s, a = scored[aid], accounts[aid]
        audit.append({"event": "scored", "account_id": aid, "score": s["score"], "surface": s["surface"],
                      "distinct_types": s["distinct_types"], "rules_version": s["rules_version"],
                      "counted_event_ids": [r["event_id"] for r in s["contributions"] if r["points"] > 0],
                      "ignored": [[r["event_id"], r["note"]] for r in s["contributions"] if r["points"] == 0]})
        if not s["surface"]:
            rows.append({"account_id": aid, "account_name": a["name"], "decision": "none", "owner": "", "priority": "",
                         "score": s["score"], "signal_types": ";".join(s["distinct_types"]), "reason": "; ".join(s["not_routed_reasons"]),
                         "requires_approval": False, "brief": ""})
            audit.append({"event": "routed", "account_id": aid, "decision": "none", "reason": s["not_routed_reasons"]})
            continue
        acts = {e.get("actor_owner_id") for e in by_account[aid] if e.get("source") == "crm" and e.get("actor_owner_id")}
        r = router.route(aid, resolver.parent_of(aid), acts)
        b = brief_mod.build_brief(a, s, r, client=client, audit=audit, sleep=sleep)
        bpath = f"briefs/{aid}.md"
        (out / bpath).write_text(brief_mod.render_markdown(a, s, r, b), encoding="utf-8")
        audit.append({"event": "brief", "account_id": aid, "source": b["source"], "coverage": b["coverage"],
                      "cited_event_ids": b["cited_event_ids"], "faithful": b["faithful"]})
        briefs[aid] = b
        group = f"acct:{aid}"
        src = b["cited_event_ids"] or [x["event_id"] for x in s["contributions"] if x["points"] > 0]
        reasons = []
        if r["owner_change"]:
            reasons.append(f"owner change ({r['reason']})")
        if b["low_coverage"]:
            reasons.append(f"brief citation coverage {b['coverage']}")
        if r["decision"] == "review":
            review.append({"item_id": group, "account_id": aid, "account_name": a["name"], "reason": r["reason"],
                           "detail": r["detail"], "score": s["score"], "brief": bpath,
                           "action": "decide owner in the CRM yourself; no CRM op is planned"})
        else:
            if r["owner_change"]:
                _op(ops, group, "update_owner", {"account_id": aid, "owner_id": r["owner"], "previous_owner_id": a.get("owner_id") or None,
                                                 "reason": r["reason"]}, src, True, reasons)
            _op(ops, group, "upsert_signal_summary", {"account_id": aid, "signal_score": s["score"], "signal_priority": s["priority"],
                                                      "rules_version": s["rules_version"]}, src, bool(reasons), reasons)
            _op(ops, group, "create_task", {"account_id": aid, "owner_id": r["owner"], "priority": s["priority"],
                                            "subject": f"[{s['priority']}] Signals on {a['name']}: review brief", "brief": bpath},
                src, bool(reasons), reasons)
            if reasons:
                held.append({"item_id": group, "account_id": aid, "account_name": a["name"], "reasons": reasons,
                             "proposed_owner": r["owner"], "score": s["score"], "brief": bpath})
        rows.append({"account_id": aid, "account_name": a["name"], "decision": r["decision"], "owner": r["owner"],
                     "priority": s["priority"], "score": s["score"], "signal_types": ";".join(s["distinct_types"]),
                     "reason": r["reason"] + (f" ({r['detail']})" if r["detail"] else ""), "requires_approval": bool(reasons) or r["decision"] == "review",
                     "brief": bpath})
        audit.append({"event": "routed", "account_id": aid, "decision": r["decision"], "owner": r["owner"], "reason": r["reason"],
                      "owner_change": r["owner_change"], "held": bool(reasons)})

    # unresolved identities: unknown company domains with enough signal become a proposed new account (held)
    id_review = []
    for (reason, key), evs in sorted(unresolved.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        s = score_account(evs, {"icp_tier": "C", "lifecycle": "prospect"}, rules, as_of)
        proposal = reason == "unknown_domain" and s["surface"]
        id_review.append({"reason": reason, "key": key if reason != "personal_email" else "personal email domain",
                          "event_ids": ";".join(e["event_id"] for e in evs), "score_if_new_account": s["score"],
                          "proposed_new_account": proposal})
        audit.append({"event": "identity_review", "reason": reason, "key_hash": pii_hash(str(key)) if reason == "personal_email" else key,
                      "event_ids": [e["event_id"] for e in evs], "proposed_new_account": proposal})
        if proposal:
            group = f"new:{key}"
            src = [r["event_id"] for r in s["contributions"] if r["points"] > 0]
            _op(ops, group, "create_account", {"proposed_account_key": key, "domain": key, "owner_id": None,
                                               "signal_score": s["score"], "rules_version": rules["version"]}, src, True, ["new account create"])
            held.append({"item_id": group, "account_id": None, "account_name": key, "reasons": ["new account create"],
                         "proposed_owner": None, "score": s["score"], "brief": ""})
            rows.append({"account_id": "", "account_name": key, "decision": "review", "owner": owners_cfg["review_queue"],
                         "priority": s["priority"], "score": s["score"], "signal_types": ";".join(s["distinct_types"]),
                         "reason": "unknown_domain_new_account", "requires_approval": True, "brief": ""})
            audit.append({"event": "routed", "account_id": None, "domain": key, "decision": "review", "reason": "unknown_domain_new_account"})

    plan = {"plan_version": PLAN_VERSION, "run_id": run_id, "as_of": iso(as_of), "rules_version": rules["version"],
            "owners_version": owners_cfg["version"], "inputs_sha256": {"events": sha256_file(events_path), "accounts": sha256_file(accounts_path)},
            "note": "MOCK plan. Nothing here has been written to any CRM.", "ops": ops}
    write_json(out / "crm_upsert_plan.json", plan)
    for op in ops:
        audit.append({"event": "op_planned", "op_id": op["op_id"], "type": op["type"], "group": op["group"],
                      "requires_approval": op["requires_approval"], "idempotency_key": op["idempotency_key"]})
    write_json(out / "approval_queue.json", {"run_id": run_id, "held": held, "review": review,
                                             "how_to_approve": "python agent.py approve --run-dir <dir> --sha256 <plan hash> --approver <name> [--held acct:ID ...]"})
    fields = ["account_id", "account_name", "decision", "owner", "priority", "score", "signal_types", "reason", "requires_approval", "brief"]
    with open(out / "routed_actions.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    with open(out / "identity_review.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["reason", "key", "event_ids", "score_if_new_account", "proposed_new_account"])
        w.writeheader()
        w.writerows(id_review)
    with open(out / "ingest_dead_letter.jsonl", "w", encoding="utf-8") as fh:
        for ev in buckets["rejected"]:
            fh.write(json.dumps({"event_id": ev.get("event_id"), "line": ev.get("_line"), "reason": ev["_reason"]}, sort_keys=True) + "\n")
        for e in parse_errors:
            fh.write(json.dumps({"event_id": None, "line": e["line"], "reason": e["reason"]}, sort_keys=True) + "\n")
    plan_sha = sha256_file(out / "crm_upsert_plan.json")
    manifest = {"run_id": run_id, "plan_sha256": plan_sha, "as_of": iso(as_of), "rules_version": rules["version"],
                "counts": {k: len(v) for k, v in buckets.items()} | {"parse_errors": len(parse_errors), "accounts_scored": len(scored),
                                                                     "ops": len(ops), "held_items": len(held), "review_items": len(review)}}
    write_json(out / "manifest.json", manifest)
    audit.append({"event": "plan_written", "run_id": run_id, "plan_sha256": plan_sha, "ops": len(ops), "held": len(held), "review": len(review)})
    return {"manifest": manifest, "rows": rows, "scored": scored, "briefs": briefs, "buckets": buckets, "by_account": by_account,
            "unresolved": unresolved, "plan": plan, "router_load": router.load}
