# Internship Search Tools

Python scripts I used for my Summer 2027 internship search. They find new internship postings on company job boards, filter them down to mechanical/aerospace roles, skip ones I already have, and keep my application queue and tracker in sync. Everything is standard-library Python 3, no packages needed.

Nothing here submits applications. The scripts only read public job board APIs and read/write local CSV files.

## Setup

All scripts read from a data folder. By default that is `./data`, or set `JOB_DATA_DIR`, or pass `--data-dir`. To try them with the example files:

```
cp -r examples data
```

Files in the data folder:

| File | What it is |
|---|---|
| `watchlist.json` | Company boards to check (Greenhouse, Lever, Ashby, Workday, SmartRecruiters), plus `exclusions` and `deprioritized` company lists |
| `apply-queue.csv` | Postings found, one per row |
| `submitted-log.csv` | Applications already submitted |
| `tracker-sheet.csv` | Optional export of a tracker spreadsheet |
| `seen.json` | Created by `new-postings.py` so the same posting isn't reported twice |

## Scripts

**`scripts/new-postings.py`** checks every board in the watchlist (in parallel) plus the Simplify and vanshb03 community internship lists, keeps intern/co-op postings from the last 48 hours that match ME/aero keywords, drops excluded companies, non-US locations, and anything already in the queue, log, or seen list. For the ones left it pulls the description to check for required essays and flags likely ghost postings (broken page, closed, reposted under a new id). Writes `data/out/new-postings-<time>.csv`.
```
python3 scripts/new-postings.py                  # last 48h
python3 scripts/new-postings.py --hours 24
python3 scripts/new-postings.py --since-days 7   # after a gap
python3 scripts/new-postings.py --core           # only the curated boards
python3 scripts/new-postings.py --dry-run        # don't update seen.json
python3 scripts/new-postings.py --append-queue   # also add the rows to apply-queue.csv
python3 scripts/new-postings.py --discover examples/slugs.txt   # test company slugs and add the ones that exist to the watchlist
```

**`scripts/scan-open.py`** same boards, but with no date limit, so it lists every open intern posting that fits. Marks duplicates against the queue/log instead of dropping them. Also checks SmartRecruiters companies from the watchlist.
```
python3 scripts/scan-open.py
python3 scripts/scan-open.py --known data/tracker-sheet.csv
```

**`scripts/verify-posting.py`** takes posting URLs and reports if each is still open, plus title, location, pay, required form fields, and essay/cover letter questions. Works for Greenhouse, Ashby, and SmartRecruiters; other sites just get an HTTP status.
```
python3 scripts/verify-posting.py <url> [<url> ...]
```

**`scripts/workday-sweep.py`** searches Workday career sites for intern/co-op postings. Workday rate-limits, so it goes one request at a time with 6 s between calls. Input file lines are `Company tenant wdN site [search]`.
```
python3 scripts/workday-sweep.py examples/workday-boards.txt out/workday.jsonl
```

**`scripts/workday-verify.py`** checks Workday posting URLs: open/closed, location, posted date, and whether the description mentions a cover letter, essay, or citizenship. Input lines are `<tag> <workday url>`. 15 s between calls.
```
python3 scripts/workday-verify.py urls.txt out/workday-verify.jsonl
```

**`scripts/dupcheck.py`** checks if a URL or req id is already in the queue, log, or another CSV.
```
python3 scripts/dupcheck.py https://boards.greenhouse.io/acmeaero/jobs/4000001 4000004
```

**`scripts/queue-status.py`** goes through the queue and lists the rows that are ready to apply. It counts why the others aren't: already in the log/tracker, dropped, on hold, off-cycle term, needs an account, essay, references, or assessment.
```
python3 scripts/queue-status.py
python3 scripts/queue-status.py --hold 12 --hold 20-24
```

**`scripts/log-apply.py`** records finished applications. It marks the queue row APPLIED and adds a row to the submitted log in one step. Safe to run twice (already-logged rows are skipped) and it backs up the queue first.
```
python3 scripts/log-apply.py r2@10:15 r5 --dry-run
python3 scripts/log-apply.py --drop r6="DROP - closed"
```
Row numbers are spreadsheet row numbers, so the header is row 1.

**`scripts/sync-tracker.py`** compares the submitted log with an export of a tracker spreadsheet and writes a plan of rows to append and cells to update. It never writes to the sheet itself and never downgrades a status (e.g. it won't write Applied over Interview). Running it again on a synced sheet gives an empty plan.
```
python3 scripts/sync-tracker.py --sheet data/tracker-sheet.csv --log data/submitted-log.csv --no-old-tracker --out-dir out/sync-plan
```

**`scripts/peek.py`** prints just the rows you ask for from the queue or log.
```
python3 scripts/peek.py q 2-4
python3 scripts/peek.py log -5
python3 scripts/peek.py find propulsion
```

**`scripts/pace.py`** usage pacing. Give it the percent of a weekly usage limit already used and it compares that to a straight line toward 95% by the weekly reset, then prints WIDEN, ON, TRIM, or HOLD and the budget per day left.
```
python3 scripts/pace.py 40
python3 scripts/pace.py 40 --write data/usage-mode.md
```

**`scripts/ops-status.py`** one summary: usage mode, applications this week and today, how many queue rows are actionable, and the last new-postings run. `--audit` adds duplicate and consistency checks on the log.
```
python3 scripts/ops-status.py
python3 scripts/ops-status.py --audit
```

## Notes

- Keyword filters (`FIT`, `BAD`) in `new-postings.py` are set up for mechanical/aerospace internships. Change them for a different field.
- The example CSVs are made up.
