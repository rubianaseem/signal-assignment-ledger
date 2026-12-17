"""Deterministic identity resolution: event -> CRM account, or -> human review.

Order (first hit wins, the method is recorded on the event):
  1. account_id from a CRM-sourced event, if the account exists           -> crm_id
  2. business email domain or company domain, exact host                  -> domain
  3. the same host against each account's alias list                      -> alias
  4. registrable domain of a subdomain (app.acme.com -> acme.com)         -> subdomain
  5. personal email (gmail.com ...) with no account id                    -> unresolved: personal_email
  6. anything else                                                        -> unresolved: unknown_domain
No fuzzy name matching: a wrong account is worse than a review item.
Parent/child links come from accounts.csv (parent_account_id), the same shape as my account-hierarchy-agent output.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

PERSONAL = {"gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "hotmail.com", "hotmail.co.uk", "outlook.com",
            "live.com", "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com", "gmx.de", "web.de", "mail.com"}
SECOND_LEVEL = {"co.uk", "org.uk", "ac.uk", "com.au", "co.nz", "co.jp", "com.br", "co.in", "co.za", "com.sg"}


def norm_host(value: str) -> str:
    s = (value or "").strip().lower()
    s = re.sub(r"^[a-z][a-z0-9+.-]*://", "", s)
    s = s.split("@")[-1]
    s = re.split(r"[/?#]", s, maxsplit=1)[0]
    s = s.split(":")[0].strip().strip(".")
    if s.startswith("www."):
        s = s[4:]
    return s


def registrable(host: str) -> str:
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 3 and ".".join(parts[-2:]) in SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def load_accounts(path) -> dict[str, dict]:
    accts = {}
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            row = {k: (v or "").strip() for k, v in row.items()}
            row["aliases"] = [norm_host(a) for a in row.get("domain_aliases", "").split(";") if a.strip()]
            row["open_opportunity"] = row.get("open_opportunity", "").lower() == "true"
            accts[row["account_id"]] = row
    return accts


class Resolver:
    def __init__(self, accounts: dict[str, dict]):
        self.accounts = accounts
        self.by_domain, self.by_alias = {}, {}
        for a in accounts.values():
            if a.get("domain"):
                self.by_domain[norm_host(a["domain"])] = a["account_id"]
            for al in a["aliases"]:
                self.by_alias[al] = a["account_id"]

    def lookup_host(self, host: str):
        if host in self.by_domain:
            return self.by_domain[host], "domain"
        if host in self.by_alias:
            return self.by_alias[host], "alias"
        reg = registrable(host)
        if reg != host:
            if reg in self.by_domain:
                return self.by_domain[reg], "subdomain"
            if reg in self.by_alias:
                return self.by_alias[reg], "subdomain_alias"
        return None, None

    def resolve(self, ev: dict) -> dict:
        aid = str(ev.get("account_id") or "").strip()
        email = str(ev.get("email") or "").strip()
        host = norm_host(email) if "@" in email else ""
        dom = norm_host(ev.get("domain") or "")
        if aid:
            if aid in self.accounts and ev.get("source") == "crm":
                return {"account_id": aid, "method": "crm_id"}
            if aid not in self.accounts:
                return {"account_id": None, "method": "unresolved", "reason": "unknown_account_id", "key": aid}
        candidates = [h for h in (host, dom) if h and h not in PERSONAL]
        for h in candidates:
            found, method = self.lookup_host(h)
            if found:
                return {"account_id": found, "method": method}
        if aid in self.accounts:
            return {"account_id": aid, "method": "account_id_hint"}
        if host in PERSONAL and not dom:
            return {"account_id": None, "method": "unresolved", "reason": "personal_email", "key": host}
        key = registrable(candidates[0]) if candidates else (host or dom or "unknown")
        return {"account_id": None, "method": "unresolved", "reason": "unknown_domain", "key": key}

    def parent_of(self, account_id: str) -> str | None:
        p = self.accounts.get(account_id, {}).get("parent_account_id") or None
        return p if p in self.accounts else None
