#!/usr/bin/env python3
"""
Job tracker for Varenya Sri Mudumba (srivarenya01.github.io).

Normalizes raw job-board search payloads into a persistent database
(jobs.json + jobs.csv), deduplicates against what has already been seen,
flags NEW postings, and scores each against the portfolio so the strongest
matches can be turned into Gmail application-reminder drafts.

The actual fetching is done by the Claude routine each run via the Dice /
Indeed MCP tools; this script handles normalization, dedup, persistence and
match scoring so the pipeline is reproducible and the DB grows over time.

Usage:
    python3 build_db.py <dir-with-raw-dice-json> [more dirs/files ...]

Raw Dice payloads are the JSON returned by the Dice search_jobs tool
(objects with a top-level "data" array). Indeed results, which arrive as
markdown, are merged separately via indeed_seed.json if present.
"""
import csv
import glob
import json
import os
import re
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DB_JSON = os.path.join(HERE, "jobs.json")
DB_CSV = os.path.join(HERE, "jobs.csv")
INDEED_SEED = os.path.join(HERE, "indeed_seed.json")

# --- Portfolio profile (drives match scoring) -------------------------------
PORTFOLIO = {
    "roles": [
        "security engineer", "security researcher", "application security",
        "product security", "cloud security", "information security",
        "systems security", "software engineer", "software development engineer",
        "machine learning", "ml engineer", "cryptography", "malware",
        "appsec", "devsecops", "ai security",
    ],
    # Tokens that boost relevance (skills/interests from the portfolio)
    "skills": [
        "python", "c++", "rust", "golang", " go ", "kubernetes", "docker",
        "aws", "gcp", "terraform", "cryptography", "post-quantum", "pqc",
        "malware", "pytorch", "llm", "threat", "sast", "dast", "fuzzing",
        "vulnerability", "reverse engineering", "linux",
    ],
    # Early-career signals — user is actively seeking Summer 2026 internships
    "early_career": ["intern", "internship", "new grad", "new-grad", "entry level",
                     "entry-level", "early career", "associate", "junior", "co-op",
                     "graduate", "university"],
    "senior_negatives": ["senior", "staff", "principal", "lead ", "vp,", "vp ",
                         "director", "manager", "head of", "10+ years", "12 years",
                         "15+ years", "architect"],
    "home_states": ["texas", " tx", "college station", "houston", "austin",
                    "dallas", "san antonio"],
}


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def role_category(title):
    t = title.lower()
    if "research" in t:
        return "Security Researcher"
    if any(k in t for k in ["appsec", "application security"]):
        return "Application Security"
    if any(k in t for k in ["crypto", "cryptograph"]):
        return "Cryptography"
    if any(k in t for k in ["machine learning", "ml ", "ai/ml", " ai ", "data scien"]):
        return "ML / AI"
    if "cloud security" in t:
        return "Cloud Security"
    if "product security" in t:
        return "Product Security"
    if "security" in t:
        return "Security Engineer"
    if any(k in t for k in ["software engineer", "software development", "sde", "developer", "full stack", "backend"]):
        return "Software Engineer"
    return "Other"


def score_match(rec):
    """Return (score, reasons[]). Higher = better fit for the portfolio."""
    score = 0
    reasons = []
    title = (rec.get("title") or "").lower()
    loc = (rec.get("location") or "").lower()
    blob = " ".join(str(rec.get(k, "")) for k in ("title",)).lower()

    if any(r in title for r in PORTFOLIO["roles"]):
        score += 3
        reasons.append("role match")
    if any(s in blob for s in PORTFOLIO["skills"]):
        score += 1
        reasons.append("skill match")
    if any(e in title for e in PORTFOLIO["early_career"]):
        score += 4
        reasons.append("early-career/intern")
    if rec.get("remote"):
        score += 2
        reasons.append("remote")
    if any(h in loc for h in PORTFOLIO["home_states"]):
        score += 2
        reasons.append("Texas/home")
    if rec.get("sponsor"):
        score += 3
        reasons.append("sponsorship-friendly")
    if any(n in title for n in PORTFOLIO["senior_negatives"]):
        score -= 4
        reasons.append("senior (likely out of range)")
    return score, reasons


def normalize_dice(obj):
    out = []
    for j in obj.get("data", []):
        loc = (j.get("jobLocation") or {})
        rec = {
            "id": "dice:" + (j.get("guid") or j.get("id") or ""),
            "source": "Dice",
            "title": j.get("title", "").strip(),
            "company": j.get("companyName", "").strip(),
            "location": (loc.get("displayName") if loc else None) or ("Remote" if j.get("isRemote") else "N/A"),
            "salary": j.get("salary"),
            "employment_type": j.get("employmentType"),
            "workplace": ",".join(j.get("workplaceTypes") or []),
            "remote": bool(j.get("isRemote")),
            "sponsor": bool(j.get("willingToSponsor")),
            "posted_date": j.get("postedDate"),
            "url": j.get("detailsPageUrl"),
        }
        if rec["id"] != "dice:" and rec["title"]:
            out.append(rec)
    return out


def load_indeed_seed():
    if not os.path.exists(INDEED_SEED):
        return []
    with open(INDEED_SEED) as f:
        data = json.load(f)
    out = []
    for j in data:
        rec = {
            "id": "indeed:" + (j.get("url") or j.get("title", "")),
            "source": "Indeed",
            "title": j.get("title", "").strip(),
            "company": j.get("company", "").strip(),
            "location": j.get("location", "N/A"),
            "salary": j.get("salary"),
            "employment_type": j.get("job_type"),
            "workplace": "Remote" if "remote" in (j.get("location") or "").lower() else "",
            "remote": "remote" in (j.get("location") or "").lower(),
            "sponsor": False,
            "posted_date": j.get("posted"),
            "url": j.get("url"),
        }
        out.append(rec)
    return out


def main():
    inputs = sys.argv[1:]
    raw_files = []
    for p in inputs:
        if os.path.isdir(p):
            raw_files += glob.glob(os.path.join(p, "*.txt")) + glob.glob(os.path.join(p, "*.json"))
        elif os.path.isfile(p):
            raw_files.append(p)

    fetched = {}
    for f in raw_files:
        try:
            with open(f) as fh:
                obj = json.load(fh)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(obj, dict) or "data" not in obj:
            continue
        for rec in normalize_dice(obj):
            fetched[rec["id"]] = rec

    for rec in load_indeed_seed():
        fetched[rec["id"]] = rec

    # Load existing DB
    existing = {}
    if os.path.exists(DB_JSON):
        with open(DB_JSON) as f:
            for rec in json.load(f):
                existing[rec["id"]] = rec

    new_ids = []
    run_ts = now_iso()
    for rid, rec in fetched.items():
        if rid in existing:
            existing[rid]["last_seen"] = run_ts
            continue
        score, reasons = score_match(rec)
        rec["category"] = role_category(rec["title"])
        rec["match_score"] = score
        rec["match_reasons"] = reasons
        rec["status"] = "new"
        rec["first_seen"] = run_ts
        rec["last_seen"] = run_ts
        rec["draft_created"] = False
        existing[rid] = rec
        new_ids.append(rid)

    records = list(existing.values())
    records.sort(key=lambda r: (-r.get("match_score", 0), r.get("company", "")))

    with open(DB_JSON, "w") as f:
        json.dump(records, f, indent=2)

    cols = ["id", "source", "category", "title", "company", "location", "salary",
            "employment_type", "workplace", "remote", "sponsor", "match_score",
            "status", "posted_date", "first_seen", "last_seen", "draft_created", "url"]
    with open(DB_CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in records:
            w.writerow(r)

    print(f"DB total: {len(records)} | fetched this run: {len(fetched)} | NEW: {len(new_ids)}")
    print("--- Top new matches ---")
    new_recs = [existing[i] for i in new_ids]
    new_recs.sort(key=lambda r: -r.get("match_score", 0))
    for r in new_recs[:25]:
        print(f"[{r['match_score']:>2}] {r['category']:<20} {r['title'][:55]:<55} | {r['company'][:28]:<28} | {r['location'][:24]} | {','.join(r['match_reasons'])}")


if __name__ == "__main__":
    main()
