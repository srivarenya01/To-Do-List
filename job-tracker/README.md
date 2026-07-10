# Career-Page Job Tracker

Tracks open roles across company career pages and surfaces the ones that match
[Varenya's portfolio](https://srivarenya01.github.io) (Security / Software /
ML — Summer 2026 internships + new-grad).

## How it works

Career sites don't need scraping — almost all of them are powered by an **ATS**
(Applicant Tracking System) that exposes a **public JSON API**, the same one the
`careers.<company>.com` page calls in the browser. We hit those APIs directly:

| ATS | Endpoint |
|-----|----------|
| Greenhouse | `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` |
| Lever | `https://api.lever.co/v0/postings/{token}?mode=json` |
| Ashby | `https://api.ashbyhq.com/posting-api/job-board/{token}` |
| SmartRecruiters | `https://api.smartrecruiters.com/v1/companies/{token}/postings` |

This is far more reliable than HTML scraping: structured data, no JS rendering,
no anti-bot walls, and one code path per ATS covers thousands of companies.

## Run it

```bash
python3 tracker.py        # polls every company in companies.csv, updates data/
python3 make_digest.py    # builds the shortlist digest from data/matches.csv
```

Pure standard library — no `pip install`.

### Pipeline

1. Load `companies.csv` (`name, ats, token, careers_url`).
2. Poll each ATS API concurrently → normalized job records.
3. Diff against `data/seen.csv` (every job key ever seen). Not seen ⇒ **NEW**.
4. Score each job against `portfolio.json` (role/skill keywords, intern boost,
   disqualifiers for senior/mid-level titles she can't apply to).
5. Write snapshots:
   - `data/jobs.csv` — every open role (the full DB)
   - `data/new_jobs.csv` — only roles new since the last run → **notify on these**
   - `data/matches.csv` — roles scoring ≥ threshold → worth applying

The CSVs are committed, so `git diff` between runs *is* the change history.

## Tuning the match

Edit `portfolio.json`:
- `role_title_patterns` / `skill_keywords` — what counts as a fit
- `internship_patterns` — intern / new-grad detection (title-only, word-boundary)
- `disqualifiers` — title terms that hard-exclude (senior, staff, sales, …)
- `match_threshold` — minimum score to land in `matches.csv`

## Current status

- **32 companies** verified working (see `companies.csv`).
- Baseline run: **5,478 open roles scanned, 822 matched** the portfolio.
- Top 36 matches drafted to Gmail (`srivarenya@tamu.edu`) as a clickable digest.

## Scaling toward 10,000 companies

The engine already handles any number of companies — the only input needed is
more `(ats, token)` rows in `companies.csv`. The realistic path to 10k:

1. **Bulk-import ATS board tokens** from public directories. Greenhouse, Lever
   and Ashby board tokens are enumerable, and there are public GitHub datasets
   listing thousands of companies per ATS. Append them to `companies.csv`.
2. **Validate on ingest** — the tracker already skips tokens that 404, so a
   large seed self-cleans on the first poll.
3. **Run incrementally / on a schedule** — 10k companies is a lot of HTTP; run
   in batches (the poller is already concurrent) and let `data/seen.csv`
   accumulate so each run only reports deltas.

This was **not** auto-populated to 10k in this run: fetching 10k live in one
pass would hammer the APIs and isn't verifiable. The seed is a curated,
verified starting set; growing it is a config change, not a code change.
