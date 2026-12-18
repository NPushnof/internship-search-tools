#!/usr/bin/env python3
"""scan-open.py - all OPEN intern/co-op ME/aero-fit postings on watchlist boards + community lists, NO date cutoff, deduped vs queue/log/tracker snapshots.
Usage: scan-open.py [--out FILE]  -> CSV of candidates (not appended anywhere). 12/6 refill tool (pool saturated => age window removed)."""
import importlib.util, sys, csv, json, re, pathlib, argparse, concurrent.futures as cf
T = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("np", T/"new-postings.py"); np_ = importlib.util.module_from_spec(spec); spec.loader.exec_module(np_)
ap = argparse.ArgumentParser(); ap.add_argument("--out", help="output CSV (default <data-dir>/out/scan-open.csv)")
ap.add_argument("--no-lists", action="store_true")
ap.add_argument("--data-dir", help="folder with watchlist.json, apply-queue.csv, submitted-log.csv (default $JOB_DATA_DIR or ./data)")
ap.add_argument("--sr-ids", help="optional file of SmartRecruiters company ids, one per line")
ap.add_argument("--known", action="append", default=[], help="extra CSV of already-seen jobs to dedupe against (repeatable)")
a = ap.parse_args()
np_.set_paths(a.data_dir)
if not a.out:
    (np_.DATA/"out").mkdir(parents=True, exist_ok=True); a.out = str(np_.DATA/"out/scan-open.csv")
wl = json.load(open(np_.WL)); np_.load_company_lists(wl)
boards = wl["core"] + wl["broad"]; seenb = set(); bl = []
for b in boards:
    k = (b["ats"], b["slug"].lower())
    if k not in seenb: seenb.add(k); bl.append(b)
fn = {"greenhouse": np_.f_gh, "lever": np_.f_lv, "ashby": np_.f_ash}
jobs = []
with cf.ThreadPoolExecutor(16) as ex:
    futs = [ex.submit(fn[b["ats"]], b.get("co"), b["slug"]) for b in bl if b["ats"] in fn]
    for f in futs:
        try: jobs += f.result()
        except Exception: pass
if not a.no_lists:
    try: jobs += np_.f_lists()
    except Exception: pass
import urllib.parse
def f_sr(cid):
    out = []
    for q in ("intern", "co-op"):
        off = 0
        while off < 300:
            d = np_.http(f"https://api.smartrecruiters.com/v1/companies/{urllib.parse.quote(cid)}/postings?q={q}&country=us&limit=100&offset={off}")
            if not d or not d.get("content"): break
            for j in d["content"]:
                lc = j.get("location") or {}
                out.append(dict(co=(j.get("company") or {}).get("name") or cid, ats="SmartRecruiters", id=j["id"], title=j["name"], loc=lc.get("fullLocation", ""), posted=np_.parse_ts(j.get("releasedDate")), url=f"https://jobs.smartrecruiters.com/{cid}/{j['id']}", slug=cid))
            off += 100
            if off >= d.get("totalFound", 0): break
    return out
sr_ids = list(wl.get("smartrecruiters", []))
if a.sr_ids: sr_ids += [x.strip() for x in open(a.sr_ids).read().split() if x.strip()]
with cf.ThreadPoolExecutor(12) as ex:
    for r in ex.map(f_sr, sorted(set(sr_ids))): jobs += r
kids, kpairs = np_.known()
def ck(c):
    w = np_.norm(c).split(); w = [x for x in w if x not in ("the",)]; return w[0] if w else ""
def tk(t):
    t = re.sub(r"\((?:gh|ashby|as|r)?\s*[0-9a-z-]{5,}\)", "", t or "", flags=re.I); t = re.sub(r"\b(gh|ashby|lever|jr|r) ?[0-9a-z-]+$", "", np_.norm(t)); return re.sub(r"\b(2027|summer|intern|internship)\b", "", t).strip()
kfuzzy = {(ck(c), tk(r)) for c, r in kpairs}
# extra known-job lists (e.g. a tracker export)
for p in a.known:
    for r in csv.DictReader(open(p, newline="", encoding="utf-8")):
        kids |= np_.ids_in((r.get("Link") or "") + " " + (r.get("Role") or ""))
        kpairs.add((np_.norm(r.get("Company")), re.sub(r"\b(gh|ashby|lever|jr|r) ?[0-9a-z-]+$", "", np_.norm(r.get("Role")))))
        kfuzzy.add((ck(r.get("Company")), tk(r.get("Role"))))
rows = []; st = dict(total=len(jobs), intern=0, ok=0, dupid=0, duppair=0)
for j in jobs:
    if np_.EXCL.search(j["co"] + " " + j["slug"] + " " + j["url"]): continue
    ok, why = np_.title_ok(j["title"], j["loc"])
    if not ok: continue
    st["ok"] += 1
    c = np_.norm(j["co"]); ro = re.sub(r"\b(gh|ashby|lever|jr|r) ?[0-9a-z-]+$", "", np_.norm(j["title"]))
    d = ""
    if np_.ids_in(j["url"] + " " + j["id"]) & kids: d = "dup-id"; st["dupid"] += 1
    elif (c, ro) in kpairs: d = "dup-pair"; st["duppair"] += 1
    elif (ck(j["co"]), tk(j["title"])) in kfuzzy: d = "dup-fuzzy(co first word+title)"; st["duppair"] += 1
    rows.append(dict(co=j["co"], title=j["title"], loc=j["loc"], ats=j["ats"], url=j["url"], id=j["id"], posted=j["posted"].strftime("%F") if j["posted"] else "", dup=d))
rows.sort(key=lambda r: (r["dup"] != "", r["posted"]), reverse=False)
with open(a.out, "w", newline="") as f:
    w = csv.DictWriter(f, list(rows[0].keys())); w.writeheader(); [w.writerow(r) for r in rows]
print(json.dumps(st), a.out)
