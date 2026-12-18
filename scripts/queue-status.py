#!/usr/bin/env python3
"""queue-status.py - list the queue rows that are ready to apply and count why the rest are not.
A row is actionable if it is not already in the submitted log (or the tracker export), not dropped,
on hold, or off-cycle, and does not need an account, essay, references, or assessment first.
Prints one JSON object. No network.
Data folder: --data-dir, else $JOB_DATA_DIR, else ./data."""
import csv, re, json, collections, pathlib, argparse, os

def norm(s):
    return re.sub(r"\s+", " ", (s or "").lower().strip())

def strip_ids(s):
    s = norm(s)
    s = re.sub(r"\s*\((?:gh|ashby|lever|workday|oracle|jr|r-?)[^)]*\)\s*$", "", s, flags=re.I)
    s = re.sub(r"\s*\([0-9a-f-]{6,}\)\s*$", "", s, flags=re.I)
    return s.strip()

def collect_ids(*texts):
    ids = set()
    for t in texts:
        if not t: continue
        for m in re.finditer(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", t, re.I):
            ids.add(m.group(0).lower())
        for m in re.finditer(r"\d{6,}", t):
            ids.add(m.group(0))
    return ids

def collect_links(*texts):
    out = set()
    for t in texts:
        if not t: continue
        for m in re.finditer(r"https?://\S+", t):
            out.add(m.group(0).lower().rstrip("/").rstrip(").,;"))
    return out

def load_pairs(path):
    p = pathlib.Path(path) if path else None
    exact, loose, ids, links = set(), set(), set(), set()
    if not p or not p.exists() or not p.read_text(encoding="utf-8").strip():
        return exact, loose, ids, links
    with p.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        c = r.get("Company") or r.get("company")
        role_v = r.get("Role") or r.get("role")
        exact.add((norm(c), norm(role_v)))
        loose.add((norm(c), strip_ids(role_v)))
        fields = [role_v, r.get("Link") or r.get("link") or "", r.get("Notes") or ""]
        ids |= collect_ids(*fields)
        links |= collect_links(*fields)
    return exact, loose, ids, links

p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("--data-dir")
p.add_argument("--queue", help="default <data-dir>/apply-queue.csv")
p.add_argument("--log", help="default <data-dir>/submitted-log.csv")
p.add_argument("--tracker", help="optional tracker export CSV (default <data-dir>/tracker-sheet.csv if it exists)")
p.add_argument("--hold", action="append", default=[], help="queue rows on hold, e.g. 12 or 20-24 (repeatable)")
p.add_argument("--manual-tag", default="manual", help="submit_by text meaning the row is left for a person to submit (default: manual)")
a = p.parse_args()

D = pathlib.Path(a.data_dir or os.environ.get("JOB_DATA_DIR") or "data")
QUEUE = a.queue or str(D / "apply-queue.csv")
LOG = a.log or str(D / "submitted-log.csv")
TRACKER = a.tracker or str(D / "tracker-sheet.csv")

t_exact, t_loose, t_ids, t_links = load_pairs(TRACKER)
l_exact, l_loose, l_ids, l_links = load_pairs(LOG)

hold_rows = set()
for h in a.hold:
    for x, y in re.findall(r"(\d+)(?:-(\d+))?", h):
        x = int(x); y = int(y) if y else x
        hold_rows.update(range(x, y + 1))

with open(QUEUE, newline="", encoding="utf-8") as f:
    qrows = list(csv.DictReader(f))

actionable = []
reason_n = collections.Counter()
manual_re = re.compile(r"\b" + re.escape(a.manual_tag.lower()) + r"\b")
for i, r in enumerate(qrows, start=2):
    reasons = []
    company, role = r.get("company") or "", r.get("role") or ""
    sb = (r.get("submit_by") or "").lower()
    ats = (r.get("ATS") or "").lower()
    essay = (r.get("essay_check") or "").lower()
    ev = (r.get("essay_verified") or "").lower()
    fit = (r.get("fit_note") or "").lower()
    link = (r.get("link") or "").lower()
    blob = " ".join([sb, ats, essay, ev, fit, link])
    k = (norm(company), norm(role)); kl = (norm(company), strip_ids(role))
    qids = collect_ids(role, r.get("job_id") or "", r.get("link") or "")
    qlinks = collect_links(r.get("link") or "")
    if k in t_exact or kl in t_loose or qids & t_ids or qlinks & t_links:
        reasons.append("in_tracker")
    if k in l_exact or kl in l_loose or qids & l_ids or qlinks & l_links:
        reasons.append("in_log")
    if re.search(r"drop|exclud|closed|none\s*[\u2013-]\s*(dropped|closed|excluded)", sb) or re.search(r"\bdrop\b|excluded|on hold", fit):
        reasons.append("drop_excluded")
    term = (r.get("term") or "").lower()
    if re.search(r"\bhold\b", sb) or i in hold_rows:
        reasons.append("on_hold")
    if re.search(r"winter|spring 2027|jan(?:uary)? 2027|fall/winter|fall 2027|off-cycle", term) and "summer 2027" not in term:
        reasons.append("offcycle_hold")
    if manual_re.search(sb):
        reasons.append("submit_by_manual")
    if "lever" in ats or "jobs.lever.co" in link:
        reasons.append("lever")
    if re.search(r"account|sign[- ]?in|log ?in|signs in", sb) or re.search(r"needs? (an )?account|account required|sign-in required|login required|form not viewable without account|unverified \(form behind login\)", blob):
        reasons.append("account_signin")
    if re.search(r"essay required|required essay|cover letter required|required cover letter", essay) and "no essay" not in essay:
        reasons.append("essay")
    if "unverified" in essay:
        reasons.append("essay_unverified")
    if re.search(r"references? required|needs? ref", blob) and "no references" not in ev and "optional references" not in essay:
        reasons.append("references")
    if re.search(r"\bassessment\b|culture index", blob) and "no assessment" not in blob:
        reasons.append("assessment")
    for x in reasons:
        reason_n[x] += 1
    if not reasons:
        actionable.append({"row": i, "company": company, "role": role, "ATS": r.get("ATS") or "", "submit_by": r.get("submit_by") or "", "posted": r.get("posted") or "", "term": r.get("term") or ""})

print(json.dumps({"queue_n": len(qrows), "actionable_n": len(actionable), "actionable": actionable, "reason_n": dict(reason_n), "hold_rows_n": len(hold_rows), "hold_rows": sorted(hold_rows)}, ensure_ascii=False))
