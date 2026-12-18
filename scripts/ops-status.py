#!/usr/bin/env python3
"""One-call status for the application pipeline (instead of reading the queue, log, and usage files).
  ops-status.py            usage mode, weekly count, today's count, queue actionable/holds, last new-postings run
  ops-status.py --audit    adds checks (duplicate links/roles in the log, excluded companies, queue rows marked
                           APPLIED but missing from the log, missing columns, 1-in-5 sample of today's rows)
No network. The week runs from --week-start (default Wednesday).
Data folder: --data-dir, else $JOB_DATA_DIR, else ./data."""
import csv, sys, re, json, subprocess, pathlib, datetime as dt, zoneinfo, glob, os, argparse

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("--audit", action="store_true")
p.add_argument("--data-dir")
p.add_argument("--usage-file", help="file written by pace.py --write (default <data-dir>/usage-mode.md)")
p.add_argument("--weekly-quota", type=int, default=40)
p.add_argument("--week-start", default="wed", choices=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])
p.add_argument("--exclude", action="append", default=[], help="company to flag in the audit if it shows up in the log (repeatable); defaults to watchlist.json exclusions")
p.add_argument("--tz", default="America/Los_Angeles")
a = p.parse_args()

D = pathlib.Path(a.data_dir or os.environ.get("JOB_DATA_DIR") or "data")
PT = zoneinfo.ZoneInfo(a.tz)
now = dt.datetime.now(PT); today = now.date()
wd = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].index(a.week_start)
wk0 = today - dt.timedelta(days=(today.weekday() - wd) % 7)
rd = lambda q: list(csv.DictReader(open(q, newline="", encoding="utf-8")))
log, q = rd(D / "submitted-log.csv"), rd(D / "apply-queue.csv")
dates = [r["Date Applied"] for r in log]
wk = sum(d >= wk0.isoformat() for d in dates); td = sum(d == today.isoformat() for d in dates)
mode_p = pathlib.Path(a.usage_file) if a.usage_file else D / "usage-mode.md"
mode = mode_p.read_text().strip() if mode_p.exists() else "MODE ? (no usage file; run pace.py --write)"
try:
    cmd = [sys.executable, str(pathlib.Path(__file__).resolve().parent / "queue-status.py"), "--data-dir", str(D)]
    c = json.loads(subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout)
    act = f"actionable {c['actionable_n']} of {c['queue_n']}; holds {c['hold_rows_n']}; " + ",".join(f"{k}:{v}" for k, v in sorted(c['reason_n'].items(), key=lambda x: -x[1])[:5])
except Exception as e:
    act = f"actionable ? ({e.__class__.__name__})"
outs = sorted(glob.glob(str(D / "out/new-postings-*.csv")))
last = (os.path.basename(outs[-1])[13:-4] + f" rows {sum(1 for _ in open(outs[-1])) - 1}") if outs else "none"
print(mode)
print(f"week {wk}/{a.weekly_quota} (since {wk0:%-m/%-d}; ends {(wk0 + dt.timedelta(days=6)):%a %-m/%-d}) today {td} total {len(log)}")
print(act)
print(f"last new-postings {last}")
if a.audit:
    excl = a.exclude
    wl = D / "watchlist.json"
    if not excl and wl.exists():
        excl = json.load(open(wl)).get("exclusions", [])
    EX = re.compile("|".join(re.escape(x) for x in excl), re.I) if excl else None
    norm = lambda s: re.sub(r"\s+", " ", (s or "").lower().strip())
    lk = lambda l: re.sub(r"[?&](embed|utm_[a-z]+|source|ref|src)=[^&]*", "", re.sub(r"/application(?=$|\?)", "", (l or "").lower().rstrip("/"))).rstrip("/?")
    seen, probs = {}, []
    for i, r in enumerate(log, 2):
        for k in (lk(r["Link"]), (norm(r["Company"]), norm(r["Role"]))):
            if k in seen and seen[k] != i: probs.append(f"dup log r{i}~r{seen[k]} {r['Company']} | {r['Role'][:40]}")
            seen.setdefault(k, i)
        if EX and EX.search(r["Company"]): probs.append(f"excluded co in log r{i} {r['Company']} ({r['Date Applied']})")
        if r["Date Applied"] == today.isoformat() and not (r["Resume Version"] and r["Source"] and r["Posted"]):
            probs.append(f"missing col log r{i} {r['Company']}")
    ll = {lk(r["Link"]) for r in log}
    for i, r in enumerate(q, 2):
        if r["fit_note"].startswith("APPLIED") and lk(r["link"]) not in ll:
            probs.append(f"queue r{i} APPLIED but not in log {r['company']}")
    print(f"audit: {len(probs)} issues"); [print(" -", x) for x in probs[:25]]
    tr = [(i, r) for i, r in enumerate(log, 2) if r["Date Applied"] == today.isoformat()][::5]
    print("sample 1-in-5 today: " + "; ".join(f"t{i} {r['Company']}" for i, r in tr))
