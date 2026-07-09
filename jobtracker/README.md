# Career Tracker

Automated job-hunt tracker for **Varenya Sri Mudumba** (MS CS @ TAMU — targeting
Summer 2026 internships / new-grad roles in **security, systems, and ML/SWE**;
profile: [srivarenya01.github.io](https://srivarenya01.github.io)).

It crawls the **public JSON APIs that company career sites call under the hood**
— Greenhouse, Lever, Ashby, SmartRecruiters, Recruitee — stores every open
position in a local SQLite DB, detects which postings are **new** since the last
run, scores each against the portfolio, and surfaces the strong matches so a
Gmail draft can be created for them.

## Files
| file | purpose |
|------|---------|
| `tracker.py` | the crawl + match + diff engine (stdlib only) |
| `companies.csv` | seed list: `provider,slug,name` — the companies to crawl |
| `jobs.db` | SQLite store (companies, jobs, first_seen/last_seen, scores, drafted) |
| `new_matches.json` | latest run's stats + new top/strong matches |
| `draft_shortlist.json` | the roles turned into Gmail drafts this run |

## How it works
1. For each company in `companies.csv`, call its ATS API and normalise every
   posting to `{ext_id, title, location, url}`.
2. Upsert into `jobs`. A posting **not seen before** is `new`; a posting that
   disappears from a successfully-crawled company is marked `is_open=0`.
   (A failed crawl never closes jobs — avoids false "role gone" churn.)
3. `score_job()` ranks each title against Varenya's profile
   (internship/new-grad × security/systems/ML/SWE × US-preferred), producing a
   tier: `top` / `strong` / `possible` / `skip`.
4. New `top`/`strong` postings go to `new_matches.json`; the best MS-level fits
   are drafted in Gmail and flagged `drafted=1` so they're never re-drafted.

## Run it
```bash
python3 tracker.py            # crawl everything, update DB, print report
python3 tracker.py --limit 20 # crawl first 20 companies (testing)
python3 tracker.py --report   # DB summary only, no crawl
```

## Growing the company list
The design scales by **appending rows to `companies.csv`** — the DB persists
across runs, dead slugs are recorded (`companies.status='dead'`) and skipped
cheaply, and only genuinely new postings ever trigger a draft. To expand
coverage toward the 10k-company goal, add more `provider,slug,name` rows
(sources: public Greenhouse/Lever/Ashby board directories). No schema changes
needed.

## Status (first run)
- **183 companies seeded → 96 live** (87 had wrong/placeholder slugs, recorded as `dead`).
- **12,303 open positions** captured as the baseline.
- **125 top/strong matches**; 10 strongest MS-level internship/new-grad roles drafted in Gmail.
