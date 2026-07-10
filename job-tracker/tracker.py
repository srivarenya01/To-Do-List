#!/usr/bin/env python3
"""
Career-page job tracker for Varenya Sri Mudumba.

Idea (as requested): career sites are powered by ATS platforms that expose
public JSON APIs. Instead of scraping fragile HTML, we hit the same APIs the
career sites themselves call:

    Greenhouse       https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true
    Lever            https://api.lever.co/v0/postings/{token}?mode=json
    Ashby            https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true
    SmartRecruiters  https://api.smartrecruiters.com/v1/companies/{token}/postings

Pipeline per run:
  1. Load companies.csv (name, ats, token, careers_url).
  2. Poll each company's ATS API concurrently -> normalised job records.
  3. Diff against data/seen.csv (every job key ever seen). Anything not seen = NEW.
  4. Score every job against portfolio.json. Jobs over threshold = MATCH.
  5. Write snapshots: data/jobs.csv (all open), data/new_jobs.csv (new this run),
     data/matches.csv (new + matching -> worth an application).
  6. Print a summary the caller (Claude) uses to notify + create Gmail drafts.

Pure stdlib: no pip install required.
"""
import csv
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
os.makedirs(DATA, exist_ok=True)

COMPANIES_CSV = os.path.join(HERE, "companies.csv")
PORTFOLIO_JSON = os.path.join(HERE, "portfolio.json")
SEEN_CSV = os.path.join(DATA, "seen.csv")
JOBS_CSV = os.path.join(DATA, "jobs.csv")
NEW_CSV = os.path.join(DATA, "new_jobs.csv")
MATCHES_CSV = os.path.join(DATA, "matches.csv")

UA = "Mozilla/5.0 (compatible; job-tracker/1.0; +https://srivarenya01.github.io)"
TIMEOUT = 25
NOW = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

FIELDS = ["key", "company", "ats", "title", "location", "url",
          "department", "is_intern", "score", "first_seen"]


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def strip_html(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"&[a-z]+;", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# ---- per-ATS adapters: return list of dicts {title, location, url, department, desc} ----

def from_greenhouse(token):
    data = fetch(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
    out = []
    for j in data.get("jobs", []):
        out.append({
            "id": str(j.get("id", "")),
            "title": j.get("title", ""),
            "location": (j.get("location") or {}).get("name", ""),
            "url": j.get("absolute_url", ""),
            "department": "",
            "desc": strip_html(j.get("content", "")),
        })
    return out


def from_lever(token):
    data = fetch(f"https://api.lever.co/v0/postings/{token}?mode=json")
    out = []
    for j in data:
        cats = j.get("categories", {}) or {}
        out.append({
            "id": str(j.get("id", "")),
            "title": j.get("text", ""),
            "location": cats.get("location", ""),
            "url": j.get("hostedUrl", ""),
            "department": cats.get("team", "") or cats.get("department", ""),
            "desc": strip_html(j.get("descriptionPlain", "") or j.get("description", "")),
        })
    return out


def from_ashby(token):
    data = fetch(f"https://api.ashbyhq.com/posting-api/job-board/{token}?includeCompensation=true")
    out = []
    for j in data.get("jobs", []):
        out.append({
            "id": str(j.get("id", "")),
            "title": j.get("title", ""),
            "location": j.get("location", ""),
            "url": j.get("jobUrl", "") or j.get("applyUrl", ""),
            "department": j.get("department", "") or j.get("team", ""),
            "desc": strip_html(j.get("descriptionHtml", "") or j.get("descriptionPlain", "")),
        })
    return out


def from_smartrecruiters(token):
    # postings list is a summary; good enough for title/location matching.
    data = fetch(f"https://api.smartrecruiters.com/v1/companies/{token}/postings?limit=100")
    out = []
    for j in data.get("content", []):
        loc = j.get("location", {}) or {}
        loc_str = ", ".join(x for x in [loc.get("city", ""), loc.get("country", "")] if x)
        out.append({
            "id": str(j.get("id", "")),
            "title": j.get("name", ""),
            "location": loc_str,
            "url": f"https://jobs.smartrecruiters.com/{token}/{j.get('id','')}",
            "department": (j.get("department", {}) or {}).get("label", ""),
            "desc": "",
        })
    return out


ADAPTERS = {
    "greenhouse": from_greenhouse,
    "lever": from_lever,
    "ashby": from_ashby,
    "smartrecruiters": from_smartrecruiters,
}


def load_portfolio():
    with open(PORTFOLIO_JSON) as f:
        return json.load(f)


def score_job(title, desc, pf):
    """Return (score, is_intern). Higher = better fit. 0 if disqualified."""
    t = (title or "").lower()
    d = (desc or "").lower()
    blob = t + " " + d

    for bad in pf["disqualifiers"]:
        if bad in t:            # disqualify on title only (desc mentions are noise)
            return 0, False

    score = 0
    for pat in pf["role_title_patterns"]:
        if re.search(pat, t):
            score += 3
            break
    for kw in pf["skill_keywords"]["high"]:
        if kw in blob:
            score += 2
    for kw in pf["skill_keywords"]["medium"]:
        if kw in blob:
            score += 1

    # intern/new-grad status from TITLE only (desc mentions "internal"/"internet"
    # or a company's "internship program" boilerplate must not flag senior roles)
    is_intern = any(re.search(p, t) for p in pf["internship_patterns"])
    if is_intern:
        score += 4          # she is specifically seeking internships / new-grad

    return score, is_intern


def poll_company(row):
    name, ats, token = row["name"], row["ats"].strip().lower(), row["token"].strip()
    adapter = ADAPTERS.get(ats)
    if not adapter:
        return name, [], f"no adapter for ats='{ats}'"
    try:
        jobs = adapter(token)
        return name, jobs, None
    except urllib.error.HTTPError as e:
        return name, [], f"HTTP {e.code}"
    except Exception as e:
        return name, [], f"{type(e).__name__}: {e}"


def load_seen():
    seen = {}
    if os.path.exists(SEEN_CSV):
        with open(SEEN_CSV, newline="") as f:
            for r in csv.DictReader(f):
                seen[r["key"]] = r.get("first_seen", "")
    return seen


def main():
    with open(COMPANIES_CSV, newline="") as f:
        companies = [r for r in csv.DictReader(f) if r.get("name")]
    pf = load_portfolio()
    seen = load_seen()

    all_jobs, errors, ok = [], [], 0
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(poll_company, r): r for r in companies}
        for fut in as_completed(futs):
            name, jobs, err = fut.result()
            if err:
                errors.append((name, err))
                continue
            ok += 1
            for j in jobs:
                key = f"{name}::{j['id']}"
                score, is_intern = score_job(j["title"], j["desc"], pf)
                all_jobs.append({
                    "key": key, "company": name, "ats": next(
                        (c["ats"] for c in companies if c["name"] == name), ""),
                    "title": j["title"], "location": j["location"], "url": j["url"],
                    "department": j["department"], "is_intern": "yes" if is_intern else "no",
                    "score": score,
                    "first_seen": seen.get(key, NOW),
                })

    new_jobs = [j for j in all_jobs if j["key"] not in seen]
    matches = [j for j in all_jobs if j["score"] >= pf["match_threshold"]]
    new_matches = [j for j in new_jobs if j["score"] >= pf["match_threshold"]]

    # write snapshots
    def write(path, rows):
        rows = sorted(rows, key=lambda r: (-int(r["score"]), r["company"]))
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            for r in rows:
                w.writerow(r)

    write(JOBS_CSV, all_jobs)
    write(NEW_CSV, new_jobs)
    write(MATCHES_CSV, matches)

    # update seen ledger (append newly discovered keys)
    for j in new_jobs:
        seen[j["key"]] = NOW
    with open(SEEN_CSV, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["key", "first_seen"])
        for k, v in seen.items():
            w.writerow([k, v])

    summary = {
        "run_at": NOW,
        "companies_total": len(companies),
        "companies_ok": ok,
        "companies_failed": len(errors),
        "errors": errors,
        "jobs_total": len(all_jobs),
        "new_jobs": len(new_jobs),
        "matches_total": len(matches),
        "new_matches": len(new_matches),
        "top_new_matches": sorted(new_matches, key=lambda r: -int(r["score"]))[:25],
    }
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
