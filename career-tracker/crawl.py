#!/usr/bin/env python3
"""
Career-page crawler for Varenya's job search.

Reads career sites from companies.csv (each row = one company + the ATS/API it
uses), calls the ATS's PUBLIC job-board API to fetch every open position, diffs
the result against the last-known snapshot in positions.csv, and reports:
  - NEW positions (never seen before)  -> candidates for notification / drafts
  - CLOSED positions (were open, now gone)
  - MATCHES (positions scoring >= threshold against profile.json)

Supported ATS providers (all have free, unauthenticated JSON job-board APIs
that the companies' own careers.* pages call under the hood):

  greenhouse : https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
  lever      : https://api.lever.co/v0/postings/{token}?mode=json
  ashby      : https://api.ashbyhq.com/posting-api/job-board/{token}
  workable   : https://apply.workable.com/api/v1/widget/accounts/{token}?details=true
  smartrecruiters : https://api.smartrecruiters.com/v1/companies/{token}/postings
  recruitee  : https://{token}.recruitee.com/api/offers/

Designed to be run repeatedly (e.g. by a scheduled routine). It is INCREMENTAL:
it loads the existing DB first, then grows it. Nothing is destructive.
"""

import csv
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
COMPANIES_CSV = os.path.join(HERE, "companies.csv")
POSITIONS_CSV = os.path.join(HERE, "positions.csv")
NEW_CSV = os.path.join(HERE, "new_positions.csv")
MATCHES_CSV = os.path.join(HERE, "matches.csv")
PROFILE = os.path.join(HERE, "profile.json")
STATE = os.path.join(HERE, "crawl_state.json")

TODAY = date.today().isoformat()
UA = "Mozilla/5.0 (compatible; job-tracker/1.0; +https://srivarenya01.github.io)"

POS_FIELDS = [
    "key", "company", "ats", "token", "job_id", "title", "location",
    "department", "url", "updated_at", "first_seen", "last_seen",
    "status", "match_score", "match_reason",
]


def http_get_json(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# ---------- ATS adapters: each returns list of dicts {job_id,title,location,department,url,updated_at} ----------

def norm(s):
    return (s or "").strip()


def fetch_greenhouse(token):
    d = http_get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=false")
    out = []
    for j in d.get("jobs", []):
        out.append({
            "job_id": str(j.get("id")),
            "title": norm(j.get("title")),
            "location": norm((j.get("location") or {}).get("name")),
            "department": norm(", ".join(x.get("name", "") for x in j.get("departments", []) if x)),
            "url": norm(j.get("absolute_url")),
            "updated_at": norm(j.get("updated_at")),
        })
    return out


def fetch_lever(token):
    d = http_get_json(f"https://api.lever.co/v0/postings/{token}?mode=json")
    out = []
    for j in (d if isinstance(d, list) else []):
        cats = j.get("categories") or {}
        out.append({
            "job_id": str(j.get("id")),
            "title": norm(j.get("text")),
            "location": norm(cats.get("location")),
            "department": norm(cats.get("team") or cats.get("department")),
            "url": norm(j.get("hostedUrl")),
            "updated_at": norm(str(j.get("createdAt", ""))),
        })
    return out


def fetch_ashby(token):
    d = http_get_json(f"https://api.ashbyhq.com/posting-api/job-board/{token}")
    out = []
    for j in d.get("jobs", []):
        out.append({
            "job_id": str(j.get("id") or j.get("jobId")),
            "title": norm(j.get("title")),
            "location": norm(j.get("location")),
            "department": norm(j.get("department") or j.get("team")),
            "url": norm(j.get("jobUrl") or j.get("applyUrl")),
            "updated_at": norm(j.get("publishedAt") or j.get("updatedAt") or ""),
        })
    return out


def fetch_workable(token):
    d = http_get_json(f"https://apply.workable.com/api/v1/widget/accounts/{token}?details=true")
    out = []
    for j in d.get("jobs", []):
        loc = j.get("location") or {}
        loc_s = ", ".join(x for x in [loc.get("city"), loc.get("country")] if x)
        out.append({
            "job_id": str(j.get("shortcode") or j.get("id")),
            "title": norm(j.get("title")),
            "location": norm(loc_s),
            "department": norm(j.get("department")),
            "url": norm(j.get("url") or j.get("application_url")),
            "updated_at": norm(j.get("published_on") or ""),
        })
    return out


def fetch_smartrecruiters(token):
    d = http_get_json(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=100")
    out = []
    for j in d.get("content", []):
        loc = j.get("location") or {}
        loc_s = ", ".join(x for x in [loc.get("city"), loc.get("country")] if x)
        out.append({
            "job_id": str(j.get("id")),
            "title": norm(j.get("name")),
            "location": norm(loc_s),
            "department": norm((j.get("department") or {}).get("label")),
            "url": norm(f"https://jobs.smartrecruiters.com/{token}/{j.get('id')}"),
            "updated_at": norm(j.get("releasedDate") or ""),
        })
    return out


def fetch_recruitee(token):
    d = http_get_json(f"https://{token}.recruitee.com/api/offers/")
    out = []
    for j in d.get("offers", []):
        out.append({
            "job_id": str(j.get("id")),
            "title": norm(j.get("title")),
            "location": norm(j.get("location")),
            "department": norm(j.get("department")),
            "url": norm(j.get("careers_url") or j.get("url")),
            "updated_at": norm(j.get("published_at") or ""),
        })
    return out


ADAPTERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "workable": fetch_workable,
    "smartrecruiters": fetch_smartrecruiters,
    "recruitee": fetch_recruitee,
}


# ---------- matching ----------

def load_profile():
    with open(PROFILE) as f:
        return json.load(f)


_PAT_CACHE = {}


def contains(text, term):
    """Word-boundary-aware substring test so 'intern' does NOT match
    'internal'/'internals'/'international', 'sre' does not match inside words,
    etc. Terms with non-word chars (c++, co-op) fall back gracefully."""
    pat = _PAT_CACHE.get(term)
    if pat is None:
        esc = re.escape(term)
        left = r"\b" if term[:1].isalnum() else ""
        right = r"\b" if term[-1:].isalnum() else ""
        pat = re.compile(left + esc + right)
        _PAT_CACHE[term] = pat
    return pat.search(text) is not None


def score(title, department, prof):
    t = (title + " " + department).lower()
    for bad in prof["exclude_terms"]:
        if contains(t, bad):
            return 0, ""
    role_hit, role_pts, role_name = False, 0, ""
    for term, pts in prof["role_terms"].items():
        if contains(t, term):
            role_hit = True
            if pts > role_pts:
                role_pts, role_name = pts, term
    if not role_hit:
        return 0, ""
    elig_pts, elig_name = 0, ""
    for term, pts in prof["eligibility_terms"].items():
        if contains(t, term) and pts > elig_pts:
            elig_pts, elig_name = pts, term
    bonus = sum(pts for term, pts in prof["bonus_terms"].items() if contains(t, term))
    total = role_pts + elig_pts + bonus
    reason = f"role='{role_name}'({role_pts})"
    if elig_name:
        reason += f" elig='{elig_name}'({elig_pts})"
    if bonus:
        reason += f" bonus+{bonus}"
    return total, reason


# ---------- db ----------

def load_positions():
    db = {}
    if os.path.exists(POSITIONS_CSV):
        with open(POSITIONS_CSV, newline="") as f:
            for row in csv.DictReader(f):
                db[row["key"]] = row
    return db


def write_csv(path, rows, fields):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})


def load_companies():
    comps = []
    with open(COMPANIES_CSV, newline="") as f:
        for row in csv.DictReader(f):
            if not row.get("token") or not row.get("ats"):
                continue
            if row["ats"] not in ADAPTERS:
                continue
            comps.append(row)
    return comps


def rescore():
    """Re-score every position already in positions.csv against profile.json
    and rewrite positions.csv + matches.csv. No network access."""
    prof = load_profile()
    threshold = prof["match_threshold"]
    db = load_positions()
    for row in db.values():
        sc, reason = score(row.get("title", ""), row.get("department", ""), prof)
        row["match_score"], row["match_reason"] = str(sc), reason
    write_csv(POSITIONS_CSV, list(db.values()), POS_FIELDS)
    matches = [r for r in db.values()
               if r.get("status") in ("new", "open") and int(r.get("match_score") or 0) >= threshold]
    matches.sort(key=lambda r: int(r["match_score"]), reverse=True)
    write_csv(MATCHES_CSV, matches, POS_FIELDS)
    print(f"Rescored {len(db)} positions -> {len(matches)} matches (threshold {threshold})")
    for r in matches[:40]:
        print(f"  [{r['match_score']:>2}] {r['company']:<20} {r['title'][:55]:<55} {r['location'][:30]}")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "rescore":
        rescore()
        return
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 100000
    prof = load_profile()
    threshold = prof["match_threshold"]
    db = load_positions()          # existing snapshot (key -> row)
    companies = load_companies()[:limit]

    print(f"Loaded {len(db)} existing positions; crawling {len(companies)} companies...", flush=True)

    seen_keys = set()
    crawled_tokens = set()
    new_rows, all_current = [], []
    ok, empty, fail = 0, 0, 0

    for i, c in enumerate(companies, 1):
        ats, token, company = c["ats"], c["token"], c.get("company") or c["token"]
        try:
            jobs = ADAPTERS[ats](token)
        except urllib.error.HTTPError as e:
            fail += 1
            continue
        except Exception:
            fail += 1
            continue
        crawled_tokens.add((ats, token))
        if not jobs:
            empty += 1
            continue
        ok += 1
        for j in jobs:
            key = f"{ats}:{token}:{j['job_id']}"
            seen_keys.add(key)
            sc, reason = score(j["title"], j["department"], prof)
            prev = db.get(key)
            if prev:
                row = dict(prev)
                row["last_seen"] = TODAY
                row["status"] = "open"
                row["location"] = j["location"] or row.get("location", "")
                row["match_score"], row["match_reason"] = str(sc), reason
            else:
                row = {
                    "key": key, "company": company, "ats": ats, "token": token,
                    "job_id": j["job_id"], "title": j["title"], "location": j["location"],
                    "department": j["department"], "url": j["url"], "updated_at": j["updated_at"],
                    "first_seen": TODAY, "last_seen": TODAY, "status": "new",
                    "match_score": str(sc), "match_reason": reason,
                }
                new_rows.append(row)
            db[key] = row
            all_current.append(row)
        if i % 25 == 0:
            print(f"  ..{i}/{len(companies)} (ok={ok} empty={empty} fail={fail})", flush=True)
        time.sleep(0.05)

    # mark closed: previously-open jobs at companies we DID crawl this run but no longer see
    closed = 0
    for key, row in db.items():
        ats, token = row["ats"], row["token"]
        if (ats, token) in crawled_tokens and key not in seen_keys and row.get("status") != "closed":
            row["status"] = "closed"
            row["last_seen"] = row.get("last_seen", TODAY)
            closed += 1

    # persist full DB
    write_csv(POSITIONS_CSV, list(db.values()), POS_FIELDS)

    # new positions this run
    write_csv(NEW_CSV, new_rows, POS_FIELDS)

    # matches (open only, score >= threshold), best first
    matches = [r for r in db.values()
               if r.get("status") in ("new", "open") and int(r.get("match_score") or 0) >= threshold]
    matches.sort(key=lambda r: int(r["match_score"]), reverse=True)
    write_csv(MATCHES_CSV, matches, POS_FIELDS)

    new_matches = [r for r in new_rows if int(r.get("match_score") or 0) >= threshold]

    state = {
        "last_run": datetime.utcnow().isoformat() + "Z",
        "companies_in_seed": len(companies),
        "companies_ok": ok, "companies_empty": empty, "companies_fail": fail,
        "total_positions_tracked": len(db),
        "new_this_run": len(new_rows),
        "closed_this_run": closed,
        "total_matches_open": len(matches),
        "new_matches_this_run": len(new_matches),
    }
    with open(STATE, "w") as f:
        json.dump(state, f, indent=2)

    print("\n=== SUMMARY ===")
    print(json.dumps(state, indent=2))
    print(f"\nTop new matches this run ({len(new_matches)}):")
    for r in sorted(new_matches, key=lambda r: int(r["match_score"]), reverse=True)[:30]:
        print(f"  [{r['match_score']:>2}] {r['company']:<22} {r['title']:<55} {r['location']}")


if __name__ == "__main__":
    main()
