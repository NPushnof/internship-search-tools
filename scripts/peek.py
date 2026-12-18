#!/usr/bin/env python3
"""Print only the rows you need instead of opening a whole CSV.
  peek.py q 350-355 [363 ...]   queue rows (spreadsheet row numbers): company | role | term | ATS | posted | submit_by | link | fit_note[:200]
  peek.py log -5                last 5 submitted-log rows (company | role | date | status | stage)
  peek.py log 10                first 10 submitted-log rows
  peek.py find <text>           queue + log rows containing text (case-insensitive)
Data folder: $JOB_DATA_DIR, else ./data."""
import csv, sys, re, os, pathlib
D = pathlib.Path(os.environ.get("JOB_DATA_DIR") or "data")
rd = lambda p: list(csv.reader(open(p, newline="", encoding="utf-8")))
def spans(args):
    for x in args:
        m = re.match(r"(\d+)(?:-(\d+))?$", x)
        if m: yield from range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1)
def q(n, r, H):
    g = lambda k: r[H.index(k)] if k in H and H.index(k) < len(r) else ""
    print(f"r{n} | {g('company')} | {g('role')} | {g('term')} | {g('ATS')} | {g('posted')} | {g('submit_by')} | {g('link')} | {g('fit_note')[:200]}")
def logr(r):
    g = lambda i: r[i] if i < len(r) else ""
    print(" | ".join([g(0), g(1), g(3), g(6), g(9)]))
if len(sys.argv) < 3: sys.exit(__doc__)
cmd, args = sys.argv[1], sys.argv[2:]
if cmd == "q":
    rows = rd(D / "apply-queue.csv")
    for n in spans(args):
        if 2 <= n <= len(rows): q(n, rows[n - 1], rows[0])
elif cmd == "log":
    rows = rd(D / "submitted-log.csv"); k = int(args[0])
    for r in (rows[1:][k:] if k < 0 else rows[1:k]): logr(r)
elif cmd == "find":
    t = " ".join(args).lower(); rows = rd(D / "apply-queue.csv")
    for i, r in enumerate(rows[1:], 2):
        if t in " ".join(r).lower(): q(i, r, rows[0])
    lp = D / "submitted-log.csv"
    if lp.exists():
        for r in rd(lp)[1:]:
            if t in " ".join(r).lower(): print("LOG | " + " | ".join(r[:2] + r[3:4] + r[6:7]))
else:
    sys.exit(__doc__)
