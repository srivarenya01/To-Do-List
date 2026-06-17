# Job Tracker — srivarenya01

Automated job-hunting pipeline for **Varenya Sri Mudumba** ([srivarenya01.github.io](https://srivarenya01.github.io)),
run as a scheduled Claude routine. Each run fetches open positions matching the portfolio,
tracks them in a persistent database, flags **new** postings, and drafts Gmail
application-reminders for the strongest matches.

## Portfolio targets (matching criteria)
- **Roles:** Security Engineer, Software Development Engineer, Security Researcher,
  Systems Security Engineer, ML/AI Security, Cryptography.
- **Boosts:** internships / early-career / new-grad (actively seeking **Summer 2026**),
  Texas locations, remote, sponsorship-friendly employers.
- **Penalties:** senior / staff / principal / director titles.

## Files
| File | Purpose |
|------|---------|
| `jobs.json` | Master database (full records, match score, reasons, status, first/last seen). |
| `jobs.csv`  | Same data, spreadsheet-friendly. |
| `build_db.py` | Normalizes raw search payloads, dedupes, scores, persists, reports new postings. |
| `indeed_seed.json` | Indeed results for a run (Indeed returns markdown, not JSON). |

## How a run works
1. Claude queries the **Dice** and **Indeed** MCP job tools across the role keywords above.
2. Raw payloads are passed to `build_db.py`, which:
   - normalizes records (stable IDs: `dice:<guid>` / `indeed:<url>`),
   - merges into `jobs.json`, marking anything not already present as `status: new`,
   - scores each posting against the portfolio,
   - rewrites `jobs.json` + `jobs.csv`.
3. The strongest **new** matches become `[Job Match]` Gmail drafts (deduped by that subject tag).
4. The user is notified only when there are new matches worth acting on.

```bash
python3 build_db.py <dir-with-raw-dice-json> [more dirs/files ...]
```

## Status values
`new` → just discovered · `drafted` → a Gmail draft was created · (old postings are kept and simply re-stamped `last_seen`, never re-notified).

## Scope note (important)
The original goal named "career pages of 10,000 companies." Directly crawling 10k
individual company career sites in a single run is not feasible (tens of thousands of
requests, mostly JS-rendered/anti-bot pages). Instead this pipeline aggregates across
**job boards (Dice, Indeed)** that already index thousands of employers, which covers a
far larger and fresher company universe per run while staying reliable. The database
**grows every run** as new postings appear and new role/keyword queries are added.

## Run log
- **2026-06-17** — First run. Seeded DB with **234** unique postings (Dice + Indeed)
  across Security Engineer, Security Researcher, App Security, ML, Cryptography, and
  SWE/Security internships. All 234 new. Created **13** Gmail drafts for top matches.
