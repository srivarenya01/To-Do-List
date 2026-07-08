# career-tracker

Automated job-posting tracker for **Varenya Sri Mudumba** (portfolio:
https://srivarenya01.github.io). Built to be run repeatedly by a scheduled
routine: it crawls companies' career pages via their **public ATS job-board
APIs** (the same JSON APIs that `careers.<company>.com` calls under the hood),
keeps a growing snapshot of every open position, flags **new** postings, and
surfaces roles that **match the portfolio** (security engineering, software/SDE,
cryptography, cloud/infra — intern & new-grad prioritized).

## How it works

```
seed.py        -> writes companies.csv  (candidate career sites + which ATS)
crawl.py       -> hits each ATS API, diffs vs positions.csv, writes:
                    positions.csv      (full growing DB, keyed ats:token:job_id)
                    new_positions.csv  (only postings first seen this run)
                    matches.csv        (open roles scoring >= threshold, best first)
                    crawl_state.json   (run summary)
profile.json   -> the matching rules (role/eligibility/bonus/exclude terms)
```

The crawler is **incremental and non-destructive**: it loads the existing
`positions.csv` first, then grows it. A posting seen before keeps its
`first_seen` date; one that disappears from a company we re-crawled is marked
`closed`. That means on later runs, `new_positions.csv` contains genuinely new
openings — exactly what's worth a notification / a Gmail draft.

### Supported ATS providers (all free, unauthenticated JSON)

| provider | endpoint |
|---|---|
| greenhouse | `boards-api.greenhouse.io/v1/boards/{token}/jobs` |
| lever | `api.lever.co/v0/postings/{token}?mode=json` |
| ashby | `api.ashbyhq.com/posting-api/job-board/{token}` |
| workable | `apply.workable.com/api/v1/widget/accounts/{token}` |
| smartrecruiters | `api.smartrecruiters.com/v1/companies/{token}/postings` |
| recruitee | `{token}.recruitee.com/api/offers/` |

## Usage

```bash
python3 seed.py            # (re)generate companies.csv from the candidate lists
python3 crawl.py           # crawl everything in companies.csv, update the DB
python3 crawl.py 50        # crawl only the first 50 companies (quick test)
python3 crawl.py rescore   # re-score the existing DB after editing profile.json (no network)
```

## Growing toward 10k companies

`companies.csv` is the source of truth for what gets crawled. The scheduled
routine grows it every run — add more `(company, ats, token)` rows (edit the
lists in `seed.py`, or append to the CSV directly). Invalid tokens are cheap:
the crawler makes one request and skips anything that 404s or returns nothing,
so casting a wide net is safe. The goal is to keep expanding coverage while the
DB (`positions.csv`) accumulates history so diffs stay meaningful.

## First run (2026-07-08)

- Seed: 391 candidate boards → **117 valid** company boards crawled live.
- **12,454** open positions captured into `positions.csv`.
- **73 unique matching roles** across **30 companies** (security engineering
  dominates: OpenAI, Anthropic, Stripe, Ramp, Robinhood, Scale AI, Vercel,
  ClickHouse, Writer, Applied Intuition, …). Priority intern/new-grad roles at
  Nuro, Ramp, Stripe, Affirm.
- Gmail drafts created: 1 master digest + individual drafts for the applicable
  intern/new-grad/early-career roles.

> Note: on the first run *every* posting is "new," so no differential
> notification was sent for individual roles — the digest covers the baseline.
> From the next run onward, only genuinely new matching postings are flagged.
