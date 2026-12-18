#!/usr/bin/env python3
"""dupcheck.py <url|id> ... : check whether each posting URL or req id is already in the queue,
the submitted log, or any extra CSV you pass with --known. Prints DUP <file:row,...> or NEW.
Data folder: --data-dir, else $JOB_DATA_DIR, else ./data."""
import sys, csv, re, os, pathlib, argparse

def ids_in(t):
    return {m.lower() for m in re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b\d{6,}\b|\b[A-Z]{1,3}-?\d{5,}\b", t or "", re.I)}

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("urls", nargs="+", help="posting URLs or req ids")
p.add_argument("--data-dir")
p.add_argument("--queue", help="queue CSV (default <data-dir>/apply-queue.csv)")
p.add_argument("--log", help="submitted log CSV (default <data-dir>/submitted-log.csv)")
p.add_argument("--known", action="append", default=[], help="extra CSV to check against (repeatable)")
a = p.parse_args()
D = pathlib.Path(a.data_dir or os.environ.get("JOB_DATA_DIR") or "data")
files = [("queue", pathlib.Path(a.queue or D/"apply-queue.csv")), ("log", pathlib.Path(a.log or D/"submitted-log.csv"))]
files += [(f"known{n}", pathlib.Path(k)) for n, k in enumerate(a.known, 1)]

src = {}
for name, path in files:
    if not path.exists(): continue
    for i, r in enumerate(csv.DictReader(open(path, newline="", encoding="utf-8")), 2):
        blob = " ".join(str(v) for k, v in r.items() if k and re.search(r"link|job_id|role", k, re.I))
        for x in ids_in(blob): src.setdefault(x, set()).add(f"{name}:{i}")
for u in a.urls:
    ids = ids_in(u); hit = sorted(set().union(*[src.get(x, set()) for x in ids])) if ids else []
    print(u[:90], "->", ("DUP " + ",".join(hit)) if hit else "NEW")
