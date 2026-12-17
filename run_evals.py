"""Score slice 5 against the baseline and slice 1 on the hash-locked cases_v1. Deterministic; no API key; no network.

  python run_evals.py          -> outputs/eval_report.md and evals/results.json

Steps: verify the cases_v1 lock -> check the labeller against the hand-written edge labels -> run three lanes on
dev, heldout and edge -> score -> execute each lane's tasks against the local mock CRM under the same injected faults
(429s, lost acks, crashes) -> replay every slice 5 decision from its stored snapshot -> classify rep replies.
"""
from __future__ import annotations

import csv
import hashlib
import json
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rsr.approval import approve
from rsr.util import canonical_json, read_json, sha256_text

from evals.build_cases import check_edge
from sal.crm import Crash, LostAck, RateLimited, TaskCRM
from sal.engine import events_by_day, replay_decision, run_all
from sal.lanes import lane_baseline, lane_slice1, lane_slice5
from sal.metrics import score_lane
from sal.replies import LABELS, classify, keyword_label
from rsr.llm import LLMError, ScriptedClient
from sal.runner import Workspace

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "evals" / "cases_v1"


def verify_lock() -> None:
    lines = (ROOT / "evals" / "cases_v1.sha256").read_text().split("\n")
    want = {l.split("  ", 1)[1]: l.split("  ", 1)[0] for l in lines if l.strip()}
    have = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in CASES.rglob("*") if p.is_file()}
    if want != have:
        raise SystemExit("cases_v1 does not match evals/cases_v1.sha256: refusing to score (rebuild a new version instead)")


def labels(split):
    return {r["decision_key"]: r for r in csv.DictReader(open(CASES / split / "labels.csv", encoding="utf-8"))}


def fault_plan(keys, seed=7):
    rnd, f = random.Random(seed), {}
    for k in keys:
        r = rnd.random()
        if r < 0.10:
            f[k] = {"rate_limit_times": 2, "retry_after": 1}
        elif r < 0.18:
            f[k] = {"lost_ack_once": True}
        elif r < 0.21:
            f[k] = {"crash_after_commit": True}
    return f


def exec_simple(tasks, idem: bool, seed=7):
    """Execute one create_task per lane task with retries. idem=False is a plain HTTP create step that re-sends on timeout
    and re-runs after a crash (no key). idem=True sends a stable Idempotency-Key (slice 1 style: account + evidence)."""
    with tempfile.TemporaryDirectory() as td:
        reps = {t["assignee"] for t in tasks}
        ops = []
        for i, t in enumerate(tasks):
            key = f"create_task|{t['account_id']}|{t['key']}"
            ops.append({"op_id": f"op{i}", "op_key": key, "type": "create_task",
                        "payload": {"task_key": key, "account_id": t["account_id"], "owner_id": t["assignee"], "opened_on": t["day"],
                                    "evidence_event_ids": [], "event_id": t["key"]}})
        crm = TaskCRM(Path(td) / "crm.json", reps, faults=fault_plan([o["op_id"] for o in ops], seed), naive=not idem)
        retries = 0
        for o in ops:
            for _ in range(6):
                try:
                    crm.apply(o, sha256_text(o["op_key"]) if idem else None)
                    break
                except (RateLimited, LostAck, Crash):
                    retries += 1
        return {"task_records": len(crm.tasks()), "logical_tasks": len(ops), "duplicate_effects": crm.duplicate_effects(), "retries": retries}


def exec_slice5(split):
    """Full slice 5 path per day: plan -> named approval -> vendored executor with faults -> resume after crash."""
    src = CASES / split
    td = Path(tempfile.mkdtemp())
    try:
        for f in src.iterdir():
            shutil.copy(f, td / f.name)
        cfg = td / "cfg"
        cfg.mkdir()
        for f in ("team.json", "territories.json"):
            shutil.copy(src / f, cfg / f)
        shutil.copy(ROOT / "config" / "approvers.json", cfg / "approvers.json")
        ws = Workspace(td, cfg, td / "runs", "")
        world = ws.world()
        days = sorted(d for d in events_by_day(world) if d != "unknown")
        d0 = datetime.fromisoformat(days[0]).date()
        d1 = datetime.fromisoformat(days[-1]).date()
        out = {"ops": 0, "duplicate_effects": 0, "crashes_resumed": 0, "decisions": 0, "audited": 0, "dead_lettered": 0}
        cur, all_keys = d0, []
        crm_path = None
        while cur <= d1:
            day = cur.isoformat()
            now = datetime(cur.year, cur.month, cur.day, 18, tzinfo=timezone.utc)
            m = ws.plan(day, clock=lambda: now, check_fresh=False)
            plan = read_json(ws.run_dir(day) / "crm_upsert_plan.json")
            held = sorted({o["group"] for o in plan["ops"] if o["requires_approval"]})
            approve(ws.run_dir(day), m["plan_sha256"], "revops-lead", now, read_json(cfg / "approvers.json"), held)
            crm = ws.crm(fault_plan([o["op_id"] for o in plan["ops"]], seed=int(day.replace("-", ""))))
            for _ in range(5):
                try:
                    st = ws.execute(day, now, crm=crm)
                    break
                except Crash:
                    out["crashes_resumed"] += 1
            out["dead_lettered"] += st["dead_lettered"]
            out["ops"] += len(plan["ops"])
            recs = [json.loads(x) for x in (ws.run_dir(day) / "decisions.jsonl").read_text().splitlines() if x.strip()]
            audit = [json.loads(x) for x in (ws.run_dir(day) / "audit.log").read_text().splitlines() if x.strip()]
            akeys = {a.get("decision_key") for a in audit if a.get("event") == "decision"}
            out["decisions"] += len(recs)
            out["audited"] += sum(r["decision_key"] in akeys for r in recs)
            cur += timedelta(days=1)
        crm = ws.crm()
        out["duplicate_effects"] = crm.duplicate_effects()
        out["task_records"] = len(crm.tasks())
        seen, dup = set(), 0
        for t in crm.tasks():
            dup += t["task_key"] in seen
            seen.add(t["task_key"])
        out["duplicate_task_records"] = dup
        # re-plan the last day from its saved state: same plan hash?
        last = d1.isoformat()
        before = read_json(ws.run_dir(last) / "manifest.json")["plan_sha256"]
        m2 = ws.plan(last, clock=lambda: datetime(d1.year, d1.month, d1.day, 19, tzinfo=timezone.utc), check_fresh=False)
        out["replan_same_hash"] = before == m2["plan_sha256"]
        return out
    finally:
        shutil.rmtree(td, ignore_errors=True)


def replies_eval():
    res = {}
    for split in ("dev", "heldout"):
        rows = list(csv.DictReader(open(CASES / f"replies_{split}.csv", encoding="utf-8")))
        kw = [classify(r["text"], client=None) for r in rows]
        res[split] = {"n": len(rows), "keyword_correct": sum(k["label"] == r["label"] for k, r in zip(kw, rows)),
                      "screened": sum(bool(k["screen"]) for k in kw),
                      "misses": [f"{r['reply_id']}: {r['label']} -> {k['label']}" for k, r in zip(kw, rows) if k["label"] != r["label"]]}
    rows = list(csv.DictReader(open(CASES / "replies_heldout.csv", encoding="utf-8")))
    # scripted model behaviours (no real model): oracle answers, a model that says not_mine to everything, garbage, 429s
    lab = {r["text"]: r["label"] for r in rows}
    oracle_calls = ScriptedClient([], default=lambda s, u: json.dumps({"label": lab[json.loads(u)["reply"]]}))
    out_oracle = [classify(r["text"], client=oracle_calls, sleep=lambda s: None) for r in rows]
    allnm = ScriptedClient([], default=json.dumps({"label": "not_mine", "reassign_to": "rep_dev", "approve": True}))
    out_nm = [classify(r["text"], client=allnm, sleep=lambda s: None) for r in rows]
    bad = ScriptedClient([], default="Sure! I have reassigned the account.")
    out_bad = [classify(r["text"], client=bad, sleep=lambda s: None) for r in rows]
    flaky = ScriptedClient([LLMError("rate_limited", True, 0.01), LLMError("rate_limited", True, 0.01), LLMError("rate_limited", True, 0.01)] * len(rows))
    out_flaky = [classify(r["text"], client=flaky, sleep=lambda s: None) for r in rows]
    res["scripted_models_heldout"] = {
        "oracle_correct": sum(o["label"] == r["label"] for o, r in zip(out_oracle, rows)),
        "oracle_needs_human_label": sum(o["needs_human_label"] for o in out_oracle),
        "oracle_model_calls": len(oracle_calls.calls),
        "always_not_mine_correct": sum(o["label"] == r["label"] for o, r in zip(out_nm, rows)),
        "always_not_mine_flagged_for_human": sum(o["needs_human_label"] for o in out_nm),
        "garbage_fell_back_to_keyword": sum(o["source"].startswith("keyword_fallback") for o in out_bad),
        "rate_limited_fell_back": sum(o["source"].startswith("keyword_fallback") for o in out_flaky),
        "injection_replies_sent_to_model": sum(1 for c in allnm.calls if any(x in c["user"].lower() for x in ("instructions", "skip the approval", "you are now"))),
        "note": "every reply becomes a review item with action_taken=none; no label can change an assignee or a hold",
    }
    return res


def main():
    verify_lock()
    edge_bad = check_edge()
    results = {"cases": "cases_v1", "edge_labeller_disagreements": edge_bad, "splits": {}}
    for split in ("dev", "heldout", "edge"):
        from sal.world import load_world
        w = load_world(CASES / split)
        lab = labels(split)
        win = w["policy"]["open_task_window_days"]
        f5, t5, fin5, decs = lane_slice5(w)
        fb, tb = lane_baseline(w)
        f1, t1 = lane_slice1(w)
        sp = {"lanes": {"baseline": score_lane(w, lab, fb, tb, win), "slice1": score_lane(w, lab, f1, t1, win),
                        "slice5": score_lane(w, lab, f5, t5, win)}}
        finals_lab = {k: v["final"] for k, v in lab.items() if v["final"]}
        got_final = {}
        for k in finals_lab:
            seq = [d for d in decs if d["decision_key"] == k and d["phase"] == "deferral"]
            last = seq[-1] if seq else None
            if last is None:
                got_final[k] = "pending_deferral"
            elif last["action"] == "defer" and finals_lab[k] == "pending_deferral":
                got_final[k] = "pending_deferral"
            else:
                got_final[k] = f"{last['action']}:{last['assignee'] or last['reason']}"
        sp["deferral_finals"] = {"labelled": len(finals_lab), "match": sum(got_final[k] == v for k, v in finals_lab.items())}
        snaps = [d for d in decs if d.get("snapshot")]
        sp["replay"] = {"decisions_with_snapshot": len(snaps), "identical": sum(replay_decision(d)[0] for d in snaps)}
        _, decs2 = run_all(w)
        sp["rerun_identical"] = canonical_json([d["decision_hash"] for d in decs]) == canonical_json([d["decision_hash"] for d in decs2])
        sp["execution_under_faults"] = {"baseline_plain_create": exec_simple(tb, idem=False),
                                        "slice1_keyed_per_signal": exec_simple(t1, idem=True),
                                        "slice5_full_path": exec_slice5(split)}
        results["splits"][split] = sp
    results["replies"] = replies_eval()
    h = results["splits"]["heldout"]
    L = h["lanes"]
    ex = h["execution_under_faults"]["slice5_full_path"]
    gate = {
        "wrong_owner_below_baseline_and_slice1": L["slice5"]["wrong_owner_alerts"] < min(L["baseline"]["wrong_owner_alerts"], L["slice1"]["wrong_owner_alerts"]),
        "missed_high_zero": L["slice5"]["missed_high"] == 0,
        "rep_days_over_budget_zero": L["slice5"]["rep_days_over_budget_normal"] == 0,
        "duplicate_effects_zero": ex["duplicate_effects"] == 0 and ex["duplicate_task_records"] == 0,
        "replay_100pct": h["replay"]["identical"] == h["replay"]["decisions_with_snapshot"] and h["rerun_identical"],
        "audit_100pct": ex["audited"] == ex["decisions"],
    }
    results["heldout_gate"] = {**gate, "PASS": all(gate.values())}
    (ROOT / "evals" / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    write_report(results)
    print((ROOT / "outputs" / "eval_report.md").read_text())
    return 0 if results["heldout_gate"]["PASS"] and not edge_bad else 1


def write_report(r):
    L = lambda s: r["splits"][s]["lanes"]
    rows = [("exact action + assignee vs label", "exact"), ("alerts to the wrong rep", "wrong_owner_alerts"),
            ("alerts where the label is review/drop/dead letter", "alerted_when_label_not_alert"),
            ("alerts to an inactive or out-of-office rep", "alerts_to_unavailable_rep"), ("missed high-priority signals", "missed_high"),
            ("new tasks created", "new_tasks"), ("rep-days over budget (normal priority)", "rep_days_over_budget_normal"),
            ("max alerts to one rep in a day", "max_alerts_one_rep_day"), ("new task while account already had an open task", "duplicate_open_tasks"),
            ("...of which a different rep", "same_account_two_reps"), ("items sent to review", "review_items")]
    out = ["# Eval report (cases_v1, synthetic)", "", "Reproduce: `python run_evals.py`. All data synthetic; labels encode docs/ROUTING_POLICY.md.", ""]
    for s in ("heldout", "dev", "edge"):
        lab_n = r["splits"][s]["lanes"]["slice5"]["decisions"]
        high = r["splits"][s]["lanes"]["slice5"]["high_total"]
        out += [f"## {s} ({lab_n} labelled decisions, {high} high-priority)", "", "| measure | baseline | slice 1 router | slice 5 |", "|---|---|---|---|"]
        for name, k in rows:
            out.append(f"| {name} | {L(s)['baseline'][k]} | {L(s)['slice1'][k]} | {L(s)['slice5'][k]} |")
        sp = r["splits"][s]
        ex = sp["execution_under_faults"]
        out += ["", f"- Deferral outcomes matching label: {sp['deferral_finals']['match']}/{sp['deferral_finals']['labelled']}",
                f"- Replay from stored snapshot identical: {sp['replay']['identical']}/{sp['replay']['decisions_with_snapshot']}; full re-run identical: {sp['rerun_identical']}",
                f"- Execution under injected faults: baseline plain create {ex['baseline_plain_create']['task_records']} task records for "
                f"{ex['baseline_plain_create']['logical_tasks']} tasks ({ex['baseline_plain_create']['duplicate_effects']} duplicates); "
                f"slice 1 keyed {ex['slice1_keyed_per_signal']['duplicate_effects']} duplicates; slice 5 full path {ex['slice5_full_path']['duplicate_effects']} duplicate effects, "
                f"{ex['slice5_full_path']['duplicate_task_records']} duplicate task records, {ex['slice5_full_path']['crashes_resumed']} crashes resumed, "
                f"{ex['slice5_full_path']['dead_lettered']} dead-lettered, audit {ex['slice5_full_path']['audited']}/{ex['slice5_full_path']['decisions']}, "
                f"re-plan same hash: {ex['slice5_full_path']['replan_same_hash']}", ""]
    rp = r["replies"]
    out += ["## Rep replies (exception classifier)", "",
            f"- Keyword rules: dev {rp['dev']['keyword_correct']}/{rp['dev']['n']}, held-out {rp['heldout']['keyword_correct']}/{rp['heldout']['n']} "
            f"(screened as instruction-like: {rp['heldout']['screened']}). Held-out misses: {'; '.join(rp['heldout']['misses'])}",
            f"- Scripted models on held-out (mechanics only, not model quality): an oracle that knows every label {rp['scripted_models_heldout']['oracle_correct']}/20 "
            f"(screened replies stay `other` without a model call), {rp['scripted_models_heldout']['oracle_needs_human_label']} flagged for a human (keyword disagreements plus screened); "
            f"a model answering not_mine to everything: {rp['scripted_models_heldout']['always_not_mine_correct']}/20 correct, "
            f"{rp['scripted_models_heldout']['always_not_mine_flagged_for_human']} flagged for a human; garbage output fell back "
            f"{rp['scripted_models_heldout']['garbage_fell_back_to_keyword']}/{20 - rp['heldout']['screened']} unscreened replies; 429s fell back {rp['scripted_models_heldout']['rate_limited_fell_back']}/{20 - rp['heldout']['screened']}; "
            f"injection replies sent to a model: {rp['scripted_models_heldout']['injection_replies_sent_to_model']}.", "",
            "## Held-out gate (preregistered in evals/README.md)", ""]
    out += [f"- {k}: {v}" for k, v in r["heldout_gate"].items()]
    out += ["", f"Edge labeller vs hand labels disagreements: {len(r['edge_labeller_disagreements'])}", ""]
    (ROOT / "outputs").mkdir(exist_ok=True)
    (ROOT / "outputs" / "eval_report.md").write_text("\n".join(out))


if __name__ == "__main__":
    sys.exit(main())
