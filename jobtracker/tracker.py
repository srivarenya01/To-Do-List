#!/usr/bin/env python3
"""
Career-page tracker for Varenya Sri Mudumba.

Crawls the public JSON APIs that company career sites call under the hood
(Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee), stores every open
position in a local SQLite database, and detects which postings are NEW
since the last run. New postings that match the portfolio profile are
flagged so a Gmail draft can be created for them.

Design goals:
  * stdlib only (urllib) so it runs anywhere the proxy env vars are set
  * idempotent: re-running never loses history; jobs get first_seen/last_seen
  * resilient: a dead company slug (404) is recorded and skipped, never fatal
  * incremental: the company list can grow every run; the DB persists

Usage:
  python3 tracker.py            # crawl all companies, update DB, print report
  python3 tracker.py --limit N  # only crawl first N companies (testing)
  python3 tracker.py --report   # print current DB summary, no crawl
"""
import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "jobs.db")
COMPANIES_CSV = os.path.join(HERE, "companies.csv")
NEW_MATCHES_JSON = os.path.join(HERE, "new_matches.json")
UA = "Mozilla/5.0 (compatible; VarenyaJobTracker/1.0)"

# ---------------------------------------------------------------------------
# Portfolio matching profile (derived from srivarenya01.github.io)
# ---------------------------------------------------------------------------
# Varenya: MS CS grad student, targeting Summer 2026 internships in security
# and software development; systems-security x ML; ~1.5 yrs at Zscaler.
ROLE_KEYWORDS = [
    "intern", "internship", "co-op", "coop", "new grad", "new-grad",
    "university grad", "early career", "graduate", "phd", "student",
]
DOMAIN_KEYWORDS = [
    # security
    "security", "malware", "vulnerability", "cryptograph", "appsec",
    "application security", "product security", "threat", "detection",
    "offensive", "red team", "incident", "forensic", "reverse engineer",
    "cyber", "trust and safety", "trust & safety",
    # software / systems
    "software engineer", "software development", "swe", "backend",
    "back-end", "back end", "systems", "platform", "distributed",
    "infrastructure", "site reliability", "sre", "developer", "compiler",
    "operating system", "kernel", "firmware", "embedded", "low level",
    # ml / ai
    "machine learning", "deep learning", " ml ", "ml engineer", "ai ",
    "artificial intelligence", "llm", "genai", "generative ai", "mlops",
    "research engineer", "data engineer",
    # cloud / devops that map to her stack
    "cloud", "devops", "reliability",
]
STRONG_STACK = [
    "rust", "golang", " go ", "c++", "python", "wasm", "grpc",
    "post-quantum", "pki", "tls", "supply chain", "pytorch",
]
NEGATIVE_KEYWORDS = [  # obviously-not-a-fit titles
    "sales", "account executive", "recruiter", "marketing", "designer",
    "accountant", "attorney", "counsel", "nurse", "driver", "warehouse",
    "barista", "customer support", "customer success", "hr ", "people ops",
    "finance manager", "director", "vp ", "vice president", "principal",
    "staff ", "senior manager", "chief",
]


# Word-boundary intern match so "internal"/"internals"/"international" don't
# false-trigger. Covers intern, interns, internship(s), co-op, coop.
_INTERN_RE = re.compile(r"\b(intern|interns|internship|internships|co-?op)\b")


def score_job(title, location=""):
    """Return (score, tier, reasons) for how well a posting fits the profile."""
    t = " " + title.lower() + " "
    loc = (location or "").lower()
    reasons = []

    for neg in NEGATIVE_KEYWORDS:
        if neg in t:
            return 0, "skip", ["negative:" + neg.strip()]

    is_intern = bool(_INTERN_RE.search(t)) or any(
        k in t for k in ["new grad", "new-grad", "early career",
                         "university grad", "university graduate"])
    is_grad = any(k in t for k in ["graduate", "phd", "student", "campus"])
    domain_hits = [k.strip() for k in DOMAIN_KEYWORDS if k in t]
    stack_hits = [k.strip() for k in STRONG_STACK if k in t]

    score = 0
    if is_intern:
        score += 50
        reasons.append("internship")
    if is_grad:
        score += 15
        reasons.append("grad/student")
    if domain_hits:
        score += 20 + 5 * min(len(domain_hits), 4)
        reasons.append("domain:" + ",".join(domain_hits[:4]))
    if stack_hits:
        score += 10 + 3 * len(stack_hits)
        reasons.append("stack:" + ",".join(stack_hits[:4]))
    # security is her primary specialization -> bonus
    if any(k in t for k in ["security", "malware", "cryptograph", "vulnerabilit",
                            "appsec", "threat", "detection"]):
        score += 15
        reasons.append("security-primary")
    # US location preference (she is at TAMU); remote also fine
    if any(k in loc for k in ["united states", "usa", "us-", "remote", ", tx",
                              ", ca", ", wa", ", ny", "texas", "california",
                              "seattle", "san francisco", "new york", "austin"]):
        score += 5
        reasons.append("us/remote")

    if not domain_hits and not is_intern:
        return 0, "skip", ["no-domain-match"]

    # Tiering
    if is_intern and domain_hits:
        tier = "top"          # exactly what she wants: a matching internship
    elif domain_hits and (is_grad or stack_hits):
        tier = "strong"
    elif domain_hits:
        tier = "possible"
    else:
        tier = "skip"
    return score, tier, reasons


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
def http_get(url, timeout=25, retries=2):
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""
        except Exception as e:  # network/timeout
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise last if last else RuntimeError("unreachable")


# ---------------------------------------------------------------------------
# Provider adapters -> normalized job dicts
#   {ext_id, title, location, url, updated_at}
# ---------------------------------------------------------------------------
def norm(ext_id, title, location, url, updated_at=""):
    return {
        "ext_id": str(ext_id),
        "title": (title or "").strip(),
        "location": (location or "").strip(),
        "url": (url or "").strip(),
        "updated_at": (updated_at or "").strip(),
    }


def fetch_greenhouse(slug):
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=false"
    status, body = http_get(url)
    if status != 200:
        return status, []
    data = json.loads(body or b"{}")
    out = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        out.append(norm(j.get("id"), j.get("title"), loc,
                        j.get("absolute_url"), j.get("updated_at", "")))
    return 200, out


def fetch_lever(slug):
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    status, body = http_get(url)
    if status != 200:
        return status, []
    data = json.loads(body or b"[]")
    out = []
    for j in data:
        cats = j.get("categories") or {}
        out.append(norm(j.get("id"), j.get("text"), cats.get("location", ""),
                        j.get("hostedUrl"), str(j.get("createdAt", ""))))
    return 200, out


def fetch_ashby(slug):
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=false"
    status, body = http_get(url)
    if status != 200:
        return status, []
    data = json.loads(body or b"{}")
    out = []
    for j in data.get("jobs", []):
        out.append(norm(j.get("id"), j.get("title"),
                        j.get("location", ""),
                        j.get("jobUrl") or j.get("applyUrl", ""),
                        j.get("publishedAt", "")))
    return 200, out


def fetch_smartrecruiters(slug):
    out, offset = [], 0
    while True:
        url = (f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
               f"?limit=100&offset={offset}")
        status, body = http_get(url)
        if status != 200:
            return status, out
        data = json.loads(body or b"{}")
        content = data.get("content", [])
        for j in content:
            loc = j.get("location") or {}
            locstr = ", ".join(x for x in [loc.get("city"), loc.get("region"),
                                           loc.get("country")] if x)
            jid = j.get("id")
            out.append(norm(jid, j.get("name"), locstr,
                            f"https://jobs.smartrecruiters.com/{slug}/{jid}",
                            j.get("releasedDate", "")))
        offset += len(content)
        if len(content) < 100 or offset >= data.get("totalFound", offset):
            break
    return 200, out


def fetch_recruitee(slug):
    url = f"https://{slug}.recruitee.com/api/offers/"
    status, body = http_get(url)
    if status != 200:
        return status, []
    data = json.loads(body or b"{}")
    out = []
    for j in data.get("offers", []):
        loc = j.get("location") or ", ".join(
            x for x in [j.get("city"), j.get("country")] if x)
        out.append(norm(j.get("id"), j.get("title"), loc,
                        j.get("careers_url") or j.get("careers_apply_url", ""),
                        j.get("updated_at", "")))
    return 200, out


PROVIDERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "recruitee": fetch_recruitee,
}


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS companies (
        provider TEXT, slug TEXT, name TEXT,
        status TEXT DEFAULT 'unknown',      -- ok | dead | error
        last_http INTEGER, job_count INTEGER DEFAULT 0,
        last_crawled TEXT,
        PRIMARY KEY (provider, slug)
    );
    CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,                 -- provider:slug:ext_id
        provider TEXT, slug TEXT, company TEXT,
        ext_id TEXT, title TEXT, location TEXT, url TEXT,
        score INTEGER, tier TEXT, reasons TEXT,
        first_seen TEXT, last_seen TEXT, is_open INTEGER DEFAULT 1,
        drafted INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS idx_jobs_open ON jobs(is_open);
    CREATE INDEX IF NOT EXISTS idx_jobs_tier ON jobs(tier);
    """)
    return conn


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def crawl(limit=None, sleep=0.15):
    conn = db_connect()
    cur = conn.cursor()
    companies = []
    with open(COMPANIES_CSV, newline="") as f:
        for row in csv.DictReader(f):
            provider = row["provider"].strip().lower()
            slug = row["slug"].strip()
            if provider in PROVIDERS and slug:
                companies.append((provider, slug, row.get("name", slug).strip()))
    if limit:
        companies = companies[:limit]

    run_at = now_iso()
    stats = {"companies": len(companies), "ok": 0, "dead": 0, "error": 0,
             "jobs_seen": 0, "new_jobs": 0, "new_matches": 0}
    new_matches = []
    seen_ids_by_company = {}

    for i, (provider, slug, name) in enumerate(companies, 1):
        try:
            status, jobs = PROVIDERS[provider](slug)
        except Exception as e:
            status, jobs = -1, []
            print(f"[{i}/{len(companies)}] {provider}:{slug} EXC {e}",
                  file=sys.stderr)
        cstatus = "ok" if status == 200 else ("dead" if status in (404, 403)
                                              else "error")
        stats[cstatus] = stats.get(cstatus, 0) + 1
        cur.execute("""INSERT INTO companies(provider,slug,name,status,last_http,
                       job_count,last_crawled) VALUES(?,?,?,?,?,?,?)
                       ON CONFLICT(provider,slug) DO UPDATE SET
                       name=excluded.name,status=excluded.status,
                       last_http=excluded.last_http,job_count=excluded.job_count,
                       last_crawled=excluded.last_crawled""",
                    (provider, slug, name, cstatus, status, len(jobs), run_at))

        current_ids = set()
        for jb in jobs:
            stats["jobs_seen"] += 1
            jid = f"{provider}:{slug}:{jb['ext_id']}"
            current_ids.add(jid)
            score, tier, reasons = score_job(jb["title"], jb["location"])
            existing = cur.execute("SELECT id,drafted FROM jobs WHERE id=?",
                                   (jid,)).fetchone()
            if existing is None:
                stats["new_jobs"] += 1
                cur.execute("""INSERT INTO jobs(id,provider,slug,company,ext_id,
                    title,location,url,score,tier,reasons,first_seen,last_seen,
                    is_open,drafted) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,1,0)""",
                    (jid, provider, slug, name, jb["ext_id"], jb["title"],
                     jb["location"], jb["url"], score, tier,
                     ",".join(reasons), run_at, run_at))
                if tier in ("top", "strong"):
                    stats["new_matches"] += 1
                    new_matches.append({
                        "id": jid, "company": name, "title": jb["title"],
                        "location": jb["location"], "url": jb["url"],
                        "score": score, "tier": tier, "reasons": reasons,
                        "first_seen": run_at})
            else:
                cur.execute("""UPDATE jobs SET last_seen=?,is_open=1,score=?,
                    tier=?,reasons=? WHERE id=?""",
                    (run_at, score, tier, ",".join(reasons), jid))
        seen_ids_by_company[(provider, slug)] = (status, current_ids)
        if i % 25 == 0:
            conn.commit()
            print(f"...{i}/{len(companies)} crawled "
                  f"(jobs={stats['jobs_seen']}, new={stats['new_jobs']})",
                  file=sys.stderr)
        time.sleep(sleep)

    # Mark jobs that vanished from a successfully-crawled company as closed.
    for (provider, slug), (status, current_ids) in seen_ids_by_company.items():
        if status != 200:
            continue  # don't close jobs just because a crawl failed
        rows = cur.execute(
            "SELECT id FROM jobs WHERE provider=? AND slug=? AND is_open=1",
            (provider, slug)).fetchall()
        for r in rows:
            if r["id"] not in current_ids:
                cur.execute("UPDATE jobs SET is_open=0 WHERE id=?", (r["id"],))

    conn.commit()
    new_matches.sort(key=lambda m: m["score"], reverse=True)
    with open(NEW_MATCHES_JSON, "w") as f:
        json.dump({"run_at": run_at, "stats": stats,
                   "new_matches": new_matches}, f, indent=2)
    conn.close()
    return stats, new_matches


def report():
    if not os.path.exists(DB_PATH):
        print("No DB yet.")
        return
    conn = db_connect()
    c = conn.cursor()
    tot = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    opn = c.execute("SELECT COUNT(*) FROM jobs WHERE is_open=1").fetchone()[0]
    comp = c.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
    okc = c.execute("SELECT COUNT(*) FROM companies WHERE status='ok'").fetchone()[0]
    print(f"Companies tracked: {comp} (live: {okc})")
    print(f"Jobs in DB: {tot} (open: {opn})")
    for tier in ("top", "strong", "possible"):
        n = c.execute("SELECT COUNT(*) FROM jobs WHERE tier=? AND is_open=1",
                      (tier,)).fetchone()[0]
        print(f"  {tier:9}: {n}")
    conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--sleep", type=float, default=0.15)
    args = ap.parse_args()
    if args.report:
        report()
    else:
        stats, matches = crawl(limit=args.limit, sleep=args.sleep)
        print(json.dumps(stats, indent=2))
        print(f"\nTop new matches ({min(len(matches),15)} of {len(matches)}):")
        for m in matches[:15]:
            print(f"  [{m['score']:3}] {m['tier']:6} {m['company']}: "
                  f"{m['title']} — {m['location']}")
