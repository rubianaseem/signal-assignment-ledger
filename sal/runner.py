"""Operator steps used by agent.py and run_demo.py: plan -> show -> approve -> execute -> replay -> verify.

Propose, approve and execute are separate commands. Approval and execution reuse slice 1's code unchanged
(rsr/approval.py, rsr/executor.py): a named human approves the SHA-256 of crm_upsert_plan.json; editing the plan voids
it; agent/model/service identities are refused; there is no auto-approve flag. Execution writes only to a local
JSON mock CRM (runs/mock_crm.json).
"""
from __future__ import annotations

import copy
import json
from datetime import timedelta
from pathlib import Path

from rsr import approval as rsr_approval
from rsr import executor as rsr_executor
from rsr.audit import AuditLog, verify
from rsr.util import canonical_json, read_json, sha256_file, sha256_text, write_json

from .crm import TaskCRM
from .engine import empty_state, events_by_day, process_day, replay_decision
from .plan import write_run
from .world import check_snapshot, load_world, parse_day, parse_ts


class PlanError(Exception):
    pass


class Workspace:
    def __init__(self, data_dir=".", config_dir="config", runs_dir="runs", prefix="sample_"):
        self.data_dir, self.config_dir, self.prefix = Path(data_dir), Path(config_dir), prefix
        self.runs = Path(runs_dir)
        self.state_dir = self.runs / "state"

    def world(self):
        return load_world(self.data_dir, prefix=self.prefix, config_dir=self.config_dir)

    def run_dir(self, day: str) -> Path:
        return self.runs / day

    def input_hashes(self):
        out = {}  # relative names only, so manifests are the same on any machine
        for label, d, pat in (("data", self.data_dir, f"{self.prefix}*"), ("config", self.config_dir, "*.json")):
            for p in sorted(d.glob(pat)):
                if p.is_file():
                    out[f"{label}/{p.name}"] = sha256_file(p)
        return out

    def state_before(self, day: str, world) -> dict:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        before = self.state_dir / f"before-{day}.json"
        if before.exists():
            return read_json(before)  # re-planning a day starts from the same state
        afters = sorted(p.name[6:16] for p in self.state_dir.glob("after-*.json"))
        if not afters:
            st = empty_state(world)
        else:
            last = afters[-1]
            if last >= day:
                raise PlanError(f"{day} is before the last planned day {last}; re-plan only the latest day or start a new runs dir")
            if (parse_day(day) - parse_day(last)).days != 1:
                raise PlanError(f"plan days in order: last planned day is {last}, next is {(parse_day(last) + timedelta(days=1)).isoformat()}")
            st = read_json(self.state_dir / f"after-{last}.json")
        write_json(before, st)
        return st

    def plan(self, day: str, clock, check_fresh: bool = True) -> dict:
        world = self.world()
        evs = events_by_day(world).get(day, [])
        if check_fresh:
            times = [parse_ts(e.get("received_at")) for e in evs if parse_ts(e.get("received_at"))]
            as_of = max(times) if times else parse_ts(day + "T00:00:00Z")
            check_snapshot_day(world, as_of)
        afters = sorted(p.name[6:16] for p in self.state_dir.glob("after-*.json")) if self.state_dir.exists() else []
        if afters and afters[-1] > day:
            raise PlanError(f"later day {afters[-1]} already planned; cannot re-plan {day}")
        st = self.state_before(day, world)
        new_state, decs = process_day(world, st, parse_day(day), evs)
        m = write_run(self.run_dir(day), day=day, decisions=decs, world=world, input_hashes=self.input_hashes(),
                      state_before_sha=sha256_text(canonical_json(st)), clock=clock)
        write_json(self.state_dir / f"after-{day}.json", new_state)
        return m

    def approvers(self):
        return read_json(self.config_dir / "approvers.json")

    def approve(self, day, sha, approver, now, held=None):
        return rsr_approval.approve(self.run_dir(day), sha, approver, now, self.approvers(), held)

    def crm(self, faults=None, naive=False):
        world = self.world()
        valid = {rid for rid, r in world["team"]["reps"].items() if r["active"]}
        return TaskCRM(self.runs / "mock_crm.json", valid, faults=faults, naive=naive)

    def execute(self, day, now, faults=None, sleep=lambda s: None, crm=None):
        return rsr_executor.execute(self.run_dir(day), crm or self.crm(faults), now, sleep=sleep)

    def replay_dead_letter(self, day, event_id, now, sleep=lambda s: None):
        return rsr_executor.replay(self.run_dir(day), self.crm(), now, event_id, sleep=sleep)

    def replay_decision(self, day, event_id):
        recs = [json.loads(x) for x in (self.run_dir(day) / "decisions.jsonl").read_text().splitlines() if x.strip()]
        hits = [r for r in recs if r["event_id"] == event_id]
        if not hits:
            raise PlanError(f"no decision for {event_id} on {day}")
        return [(r["decision_key"], r["action"], r["assignee"], r["reason"], *replay_decision(r)) for r in hits]

    def reprocess(self, day, event_id, clock):
        """Re-run an intake dead letter (e.g. unknown account, now added) as a separate plan needing its own approval."""
        world = self.world()
        dl = self.run_dir(day) / "ingest_dead_letter.jsonl"
        recs = [json.loads(x) for x in dl.read_text().splitlines() if x.strip()] if dl.exists() else []
        if not any(r["event_id"] == event_id for r in recs):
            raise PlanError(f"{event_id} is not in {day}'s intake dead letter")
        ev = next(e for e in events_by_day(world).get(day, []) if e.get("event_id") == event_id)
        afters = sorted(p.name[6:16] for p in self.state_dir.glob("after-*.json"))
        last = afters[-1]
        st = read_json(self.state_dir / f"after-{last}.json")
        st2 = copy.deepcopy(st)
        st2["seen_ids"] = [x for x in st2["seen_ids"] if x != event_id]
        new_state, decs = process_day(world, st2, parse_day(last), [ev])
        decs = [d for d in decs if d["phase"] == "intake"]
        new_state["deferred"] = st["deferred"] + [d for d in new_state["deferred"] if d["event"].get("event_id") == event_id]
        run = self.runs / f"{last}-replay-{event_id}"
        m = write_run(run, day=last, decisions=decs, world=world, input_hashes=self.input_hashes(),
                      state_before_sha=sha256_text(canonical_json(st)), clock=clock)
        write_json(self.state_dir / f"after-{last}.json", new_state)
        return run, m, decs

    def verify(self, day):
        run = self.run_dir(day)
        res = {"audit": verify(run / "audit.log")}
        if (run / "approvals.jsonl").exists():
            res["approvals"] = verify(run / "approvals.jsonl")
        res["plan_matches_manifest"] = sha256_file(run / "crm_upsert_plan.json") == read_json(run / "manifest.json")["plan_sha256"]
        return res


def check_snapshot_day(world, as_of):
    meta = world.get("snapshot_meta") or {}
    exports = sorted(e for e in meta.get("exports", []) if parse_ts(e) and parse_ts(e) <= as_of)
    world2 = dict(world, snapshot_meta={"exported_at": exports[-1]} if exports else meta)
    check_snapshot(world2, as_of)


def audit_note(run_dir, now, record):
    AuditLog(Path(run_dir) / "audit.log", clock=lambda: now).append(record)
