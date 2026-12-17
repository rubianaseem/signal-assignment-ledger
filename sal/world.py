"""Load and validate inputs: accounts, named accounts, open tasks, team, territories, policy, signals.

Config errors fail closed (ConfigError): duplicate rep ids, a backup that is not on the team, a pool member that is
not on the team, bad dates, overlapping territory versions. Signal lines are kept raw; intake validates them.
"""
from __future__ import annotations

import csv
import json
from datetime import date, datetime, timezone
from pathlib import Path


class ConfigError(Exception):
    pass


class StaleSnapshot(Exception):
    pass


DEFAULT_POLICY = {"version": "routing_policy.v1", "lookback_days": 7, "open_task_window_days": 5, "max_defer_days": 2,
                  "hierarchy_conflict": "review", "max_snapshot_age_hours": 24}


def _csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [{k.strip(): (v or "").strip() for k, v in row.items() if k} for row in csv.DictReader(fh)]


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def parse_day(s) -> date:
    try:
        return date.fromisoformat(str(s).strip()[:10])
    except ValueError as exc:
        raise ConfigError(f"bad date {s!r}") from exc


def parse_ts(s):
    try:
        t = datetime.fromisoformat(str(s).strip().replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None


def validate_team(team: dict) -> dict:
    reps = team.get("reps") or []
    ids = [r.get("id") for r in reps]
    if len(ids) != len(set(ids)) or not all(ids):
        raise ConfigError("team: rep ids must be unique and non-empty")
    out = {}
    for r in reps:
        b = r.get("backup") or ""
        if b and b not in ids:
            raise ConfigError(f"team: backup {b!r} of {r['id']} is not on the team")
        if b == r["id"]:
            raise ConfigError(f"team: {r['id']} cannot back up themselves")
        try:
            budget = int(r.get("daily_alert_budget", 0))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"team: budget for {r['id']} is not a number") from exc
        if budget < 0:
            raise ConfigError(f"team: negative budget for {r['id']}")
        wins = []
        for w in r.get("ooo") or []:
            a, b2 = (w["from"], w["to"]) if isinstance(w, dict) else (w[0], w[1])
            a, b2 = parse_day(a), parse_day(b2)
            if b2 < a:
                raise ConfigError(f"team: OOO window ends before it starts for {r['id']}")
            wins.append([a.isoformat(), b2.isoformat()])
        out[r["id"]] = {"id": r["id"], "name": r.get("name", r["id"]), "active": bool(r.get("active")),
                        "daily_alert_budget": budget, "backup": b, "ooo": wins}
    return {"version": team.get("version", "team"), "reps": out}


def validate_territories(terr: dict, team_ids: set[str]) -> list[dict]:
    vers = sorted(terr.get("versions") or [], key=lambda v: str(v.get("effective_from")))
    if not vers:
        raise ConfigError("territories: no versions")
    seen = set()
    for v in vers:
        parse_day(v["effective_from"])
        if v["version"] in seen or str(v["effective_from"]) in {str(x["effective_from"]) for x in vers if x is not v}:
            raise ConfigError(f"territories: duplicate version or effective date {v['version']}")
        seen.add(v["version"])
        for r in v["rules"]:
            for p in r["pool"]:
                if p != "review" and p not in team_ids:
                    raise ConfigError(f"territories: {v['version']} rule {r['order']} pool member {p!r} is not on the team")
    return vers


def load_world(data_dir, *, prefix: str = "", config_dir=None) -> dict:
    """Case dirs hold team.json etc. themselves; the repo root uses sample_* files plus config/."""
    d = Path(data_dir)
    cfg = Path(config_dir) if config_dir else d
    team = validate_team(_json(cfg / "team.json"))
    terr = validate_territories(_json(cfg / "territories.json"), set(team["reps"]))
    pol = dict(DEFAULT_POLICY)
    if (cfg / "policy.json").exists():
        pol.update(_json(cfg / "policy.json"))
    if pol["hierarchy_conflict"] not in ("review", "parent_wins", "child_wins"):
        raise ConfigError("policy: hierarchy_conflict must be review, parent_wins or child_wins")
    accounts = {a["account_id"]: a for a in _csv(d / f"{prefix}accounts.csv")}
    named = _csv(d / f"{prefix}named_accounts.csv")
    for n in named:
        parse_day(n["effective_from"])
        if n.get("effective_to"):
            parse_day(n["effective_to"])
    open_tasks = _csv(d / f"{prefix}open_tasks.csv")
    lines = []
    sig_path = d / f"{prefix}signals.jsonl"
    for i, line in enumerate(sig_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
            if not isinstance(ev, dict):
                raise ValueError
        except ValueError:
            ev = {"_unparseable": line[:200]}
        ev["_row"] = i
        lines.append(ev)
    meta_path = d / f"{prefix}snapshot_meta.json"
    meta = _json(meta_path) if meta_path.exists() else None
    return {"team": team, "territories": terr, "policy": pol, "accounts": accounts, "named": named,
            "open_tasks": open_tasks, "signals": lines, "snapshot_meta": meta}


def check_snapshot(world: dict, as_of: datetime) -> None:
    """Fail closed if the CRM owner snapshot is older than max_snapshot_age_hours at planning time."""
    meta = world.get("snapshot_meta")
    if not meta or not parse_ts(meta.get("exported_at")):
        raise StaleSnapshot("no snapshot_meta.json with exported_at: cannot tell how old the owner data is")
    age = (as_of - parse_ts(meta["exported_at"])).total_seconds() / 3600
    if age > world["policy"]["max_snapshot_age_hours"]:
        raise StaleSnapshot(f"owner snapshot is {age:.1f}h old (max {world['policy']['max_snapshot_age_hours']}h); re-export before routing")
