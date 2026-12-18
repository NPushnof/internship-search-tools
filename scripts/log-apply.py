#!/usr/bin/env python3
"""Record finished applications in queue + submitted-log in one call (replaces hand-written inline python).
  log-apply.py r350@8:28 r351@8:29 r361@8:39="edu HS Diploma/GED" ...      (time = 24h PT, optional; default now)
  log-apply.py --drop r367="DROP - requires references 12/4"            (sets queue submit_by only)
Data folder: --queue/--log, else $JOB_DATA_DIR, else ./data.
Options: --date YYYY-MM-DD  --resume FILE  --dry-run  --queue P  --log P
Only records applications already submitted; submits nothing. Idempotent (skips rows already marked APPLIED or whose link is already in the log). Never overwrites a progressed Status/Stage (Interview / Next Steps, Assessment, Offer, Rejected, Closed, Withdrawn); promotions come from sync-tracker.py --update-log.
Backs up the queue to <data-dir>/backups/ (keeps last 15). Prints one summary line."""
import csv, sys, re, shutil, pathlib, datetime as dt, zoneinfo, argparse
import os
D = pathlib.Path(os.environ.get("JOB_DATA_DIR") or "data")
p = argparse.ArgumentParser(); p.add_argument("items", nargs="*"); p.add_argument("--drop", action="append", default=[])
p.add_argument("--date"); p.add_argument("--resume", default="resume.pdf", help="resume file name recorded in the log"); p.add_argument("--dry-run", action="store_true")
p.add_argument("--queue", default=str(D / "apply-queue.csv")); p.add_argument("--log", default=str(D / "submitted-log.csv"))
a = p.parse_args()
now = dt.datetime.now(zoneinfo.ZoneInfo("America/Los_Angeles")); date = a.date or now.strftime("%F")
md = f"{int(date[5:7])}/{int(date[8:10])}"
rows = list(csv.reader(open(a.queue, newline="", encoding="utf-8"))); H = rows[0]; ix = {h: i for i, h in enumerate(H)}
log = list(csv.reader(open(a.log, newline="", encoding="utf-8"))); LH = log[0]
norm = lambda l: re.sub(r"[?&](embed|utm_[a-z]+|source|ref|src)=[^&]*", "", re.sub(r"/application(?=$|\?)", "", (l or "").lower().rstrip("/"))).rstrip("/?")
logged = {norm(r[LH.index("Link")]) for r in log[1:]}
PROGRESSED_STATUSES = {"Interview / Next Steps", "Assessment", "Offer", "Rejected", "Closed", "Withdrawn"}
def keep_progressed(existing, incoming):
    """Prefer an existing progressed Status/Stage over a fresh Applied/applied write."""
    return existing if (existing or "").strip() in PROGRESSED_STATUSES else incoming
def hm(t):
    if not t: t = now.strftime("%H:%M")
    h, m = map(int, t.split(":")); return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"
done, skip, out = [], [], []
for it in a.items:
    m = re.match(r"r?(\d+)(?:@(\d{1,2}:\d{2}))?(?:=(.*))?$", it, re.S)
    if not m: skip.append(f"{it}:bad-arg"); continue
    n, t, extra = int(m.group(1)), m.group(2), m.group(3)
    if n < 2 or n > len(rows): skip.append(f"r{n}:no-row"); continue
    r = rows[n - 1]; tm = hm(t)
    link = r[ix["link"]].replace("/application", "") if "ashbyhq" in r[ix["link"]] else r[ix["link"]]
    if r[ix["fit_note"]].startswith("APPLIED") or norm(link) in logged: skip.append(f"r{n}:already"); continue
    r[ix["fit_note"]] = f"APPLIED {md} {tm} PT | " + r[ix["fit_note"]]
    note = f"guest {r[ix['ATS']]} {md} {tm} PT; queue r{n}; {r[ix['location']]}; confirmation shown ({a.resume})" + (f"; {extra}" if extra else "")
    src = "new-postings" if "new-postings" in r[ix["fit_note"]] else "list"
    d = dict(Company=r[ix["company"]], Role=r[ix["role"]], Term=r[ix["term"]], **{"Date Applied": date, "Last Update": date}, Link=link, Status="Applied", Notes=note,
             Reply="none", Stage="applied", **{"Resume Version": a.resume}, Source=src, Posted=r[ix["posted"]])
    out.append([d.get(h, "") for h in LH]); logged.add(norm(link)); done.append(n)
for dr in a.drop:
    m = re.match(r"r?(\d+)=(.*)$", dr, re.S)
    if m and 2 <= int(m.group(1)) <= len(rows): rows[int(m.group(1)) - 1][ix["submit_by"]] = m.group(2); done.append(f"drop{m.group(1)}")
    else: skip.append(f"{dr[:12]}:bad-drop")
if not a.dry_run and (out or a.drop):
    bk = pathlib.Path(a.queue).resolve().parent / "backups"; bk.mkdir(exist_ok=True)
    shutil.copy(a.queue, bk / f"apply-queue.csv.{now:%Y%m%d-%H%M%S}")
    for old in sorted(bk.glob("apply-queue.csv.*"))[:-15]: old.unlink()
    with open(a.queue, "w", newline="", encoding="utf-8") as f: csv.writer(f, lineterminator="\r\n").writerows(rows)
    if out:
        with open(a.log, "a", newline="", encoding="utf-8") as f: csv.writer(f).writerows(out)
print(f"{'DRY ' if a.dry_run else ''}logged {len(out)} drops {len(a.drop)} skipped {len(skip)} {' '.join(skip)} | log rows {len(log)-1+len(out)} | ids {done}")
