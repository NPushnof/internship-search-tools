#!/usr/bin/env python3
"""new-postings.py - poll company ATS boards for FRESH intern/co-op ME/aero postings.
Usage:
  new-postings.py                      # core+broad boards, last 48h, dedup vs queue/log/seen, write out/new-postings-<ts>.csv
  new-postings.py --hours 24           # tighter window
  new-postings.py --since-days 7       # past-week fallback (first run after a gap)
  new-postings.py --core               # curated list only (fast); --no-workday to skip Workday
  new-postings.py --dry-run            # do not update seen.json
  new-postings.py --discover FILE      # test slugs from FILE (one per line) on GH/Lever/Ashby, merge hits into watchlist.json broad[]
  new-postings.py --append-queue       # also append the new rows to apply-queue.csv (backup *.bak-<date> made first)
Output CSV uses apply-queue.csv columns; fit_note carries variant, ghost signals, tools, citizenship, term. Nothing is submitted.
Prints one JSON summary line. Exit 0 always unless fatal."""
import argparse, csv, json, re, sys, time, datetime as dt, pathlib, urllib.request, urllib.parse, concurrent.futures as cf, shutil

# Data folder: --data-dir, else $JOB_DATA_DIR, else ./data (relative to where you run it).
DATA = pathlib.Path("data")
QUEUE = LOG = WL = SEEN = OUT = None
def set_paths(data_dir=None):
    global DATA, QUEUE, LOG, WL, SEEN, OUT
    DATA = pathlib.Path(data_dir or __import__("os").environ.get("JOB_DATA_DIR") or "data")
    QUEUE, LOG = DATA/"apply-queue.csv", DATA/"submitted-log.csv"
    WL, SEEN, OUT = DATA/"watchlist.json", DATA/"seen.json", DATA/"out"
set_paths()
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
NOW = dt.datetime.now(dt.timezone.utc)

# Companies to skip / push to the bottom come from watchlist.json ("exclusions", "deprioritized").
NEVER = re.compile(r"(?!)")
EXCL, DEPRI = NEVER, NEVER
def co_pattern(names):
    names = [re.escape(n.strip()).replace(r"\ ", r"\s*-?").replace(r"\-", r"[\s-]*") for n in names or [] if n and n.strip()]
    return re.compile(r"\b(?:" + "|".join(names) + r")\b", re.I) if names else NEVER
def load_company_lists(wl):
    global EXCL, DEPRI
    EXCL = co_pattern(wl.get("exclusions"))
    DEPRI = co_pattern(wl.get("deprioritized"))
KW = re.compile(r"\b(intern|interns|internship|co-?op|coop)\b", re.I)
FIT = re.compile(r"mechan|aero|astronaut|structur|thermal|fluid|cfd|\bcae\b|\bfea\b|propuls|manufactur|\btest|hardware|stress|dynamics|composit|production|quality|reliab|vehicle|flight|space|launch|materials|process eng|industrial|battery|powertrain|chassis|suspension|motorsport|robot|mechatron|systems engineer|integration|airframe|\bdesign engineer|\bcad\b|propellant|rocket|satellite|spacecraft|payload|\bgnc\b|\buas\b|drone|manufacturing|machin|weld|tooling|fabricat|assembly|nuclear|reactor|energy|hvac|piping|r&d engineer|product engineer|project engineer", re.I)
BAD = re.compile(r"synopsys|sk hynix|cadence|qualcomm|nvidia|\becc\b|memory|\bchip|\brtl\b|verification|silicon|wafer|software|signal proc|\bdsp\b|developer|application dev|quantum|digital|optimization|enterprise|electronic|data integration|infrastructure|data (scien|analy|eng)|marketing|financ|business|legal|recruit|people|human res|electrical|firmware|embedded|phd|supply chain|sales|machine learning|\bml\b|\bai\b|account|product manag|communic|\bux\b|graphic|design (studio|ops)|content|accounting|procurement|\bhr\b|security|cyber|it intern|network|cloud|devops|fpga|rf |analog|asic|semiconductor|biolog|chemist|clinical|pharma|attorney|paralegal|admin|counsel|operations (analyst|intern)|program(me)? manage|project manage|customer|sourcing|buyer|intelligence|strategy|corporate|investor|treasury|tax|audit|real estate|facilit|warehouse|logistic|mba|master|graduate student|undergraduate research", re.I)
NONUS = re.compile(r"\b(gebze|turkey|istanbul|bangalore|tel aviv|ottawa|mississauga|ontario|quebec|calgary|CA-(ON|QC|BC|AB)|CAN---|GBR|canada|united kingdom|\buk\b|india|germany|france|china|japan|mexico|brazil|israel|australia|poland|netherlands|ireland|spain|italy|singapore|korea|taiwan|sweden|switzerland|czech|hungary|romania|argentina|philippines|vietnam|thailand|uae|dubai|london|toronto|vancouver|montreal|berlin|munich|paris|bangalore|pune|hyderabad|chennai|shanghai|beijing|amsterdam)\b", re.I)
USLOC = re.compile(r"united states|\busa?\b|\b(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b|remote", re.I)
TOOLS = ["solidworks","catia","creo","siemens nx","\\bnx\\b","autocad","inventor","fusion 360","ansys","fluent","star-ccm","openfoam","abaqus","nastran","patran","hypermesh","comsol","matlab","simulink","python","labview","gd&t","fea","cfd","dfm","dfa","3d print","additive","composites","machining","cnc","welding","thermal","vibration","wind tunnel","flight test","pid","jira","excel","c\\+\\+","ros2?","minitab","six sigma","lean","pcb","testing","daq","instrumentation","rocket","propulsion","avionics","drone","uav","battery","motorsport","fsae","formula"]
VARIANT_KW = {
 "aero_cfd": ["cfd","aerodynam","fluent","star-ccm","openfoam","wind tunnel","flow","drag","aero","simulation","ansys","propulsion","thermal","flight"],
 "mech_design": ["solidworks","catia","creo","cad","gd&t","fea","structur","stress","design","bracket","assembly","drawing","composites","nastran","abaqus","mechanism","hardware"],
 "mfg_test": ["manufactur","test","dfm","machining","cnc","production","quality","process","fixture","tooling","assembly","daq","instrumentation","validation","lean","weld","line","reliab"],
}

def http(url, data=None, headers=None, timeout=25, retries=1):
    h = {"User-Agent": UA, "Accept": "application/json"}
    if headers: h.update(headers)
    for i in range(retries+1):
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and i < retries: time.sleep(4*(i+1)); continue
            return None
        except Exception:
            if i < retries: time.sleep(1); continue
            return None

def parse_ts(s):
    if not s: return None
    try:
        if isinstance(s, (int, float)): return dt.datetime.fromtimestamp(s/1000, dt.timezone.utc)
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception: return None

# ---------- fetchers: return list of dict(title,loc,posted(datetime|None),url,id,desc,pay,extra)
def f_gh(co, slug):
    d = http(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    if not d or not d.get("jobs"): return []
    return [dict(co=co or j.get("company_name") or slug, ats="Greenhouse", id=str(j["id"]), title=j["title"], loc=(j.get("location") or {}).get("name", ""),
                 posted=parse_ts(j.get("first_published") or j.get("updated_at")), updated=parse_ts(j.get("updated_at")), url=j["absolute_url"], slug=slug) for j in d["jobs"]]
def f_lv(co, slug):
    d = http(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not isinstance(d, list): return []
    out = []
    for j in d:
        c = j.get("categories") or {}; sr = j.get("salaryRange") or {}
        pay = f"{sr.get('min')}-{sr.get('max')} {sr.get('interval','')}" if sr else ""
        out.append(dict(co=co or slug, ats="Lever", id=j["id"], title=j["text"], loc=c.get("location", "") or "", posted=parse_ts(j.get("createdAt")), url=j["hostedUrl"], slug=slug,
                        desc=j.get("descriptionPlain", "") + "\n" + " ".join(x.get("text","")+" "+re.sub("<[^>]+>"," ",x.get("content","")) for x in j.get("lists", [])), pay=pay))
    return out
def f_ash(co, slug):
    d = http(f"https://api.ashbyhq.com/posting-api/job-board/{urllib.parse.quote(slug)}?includeCompensation=true")
    if not d or not d.get("jobs"): return []
    out = []
    for j in d["jobs"]:
        if j.get("isListed") is False: continue
        comp = ((j.get("compensation") or {}).get("compensationTierSummary")) or ""
        out.append(dict(co=co or slug, ats="Ashby", id=j["id"], title=j["title"], loc=j.get("location", "") or "", posted=parse_ts(j.get("publishedAt")), url=j["jobUrl"], slug=slug,
                        desc=j.get("descriptionPlain", ""), pay=comp))
    return out
def f_wd(co, tenant, wd, site, hours):
    base = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    out, off = [], 0
    maxdays = max(1, int(hours/24)+1)
    while off < 100:
        d = http(base, data=json.dumps({"appliedFacets": {}, "limit": 20, "offset": off, "searchText": "intern"}).encode(), headers={"Content-Type": "application/json", "Accept-Language": "en-US"}, retries=2)
        time.sleep(0.8)
        if not d or not d.get("jobPostings"): break
        stop = False
        for j in d["jobPostings"]:
            po = j.get("postedOn", "") or ""
            m = re.search(r"(\d+)\+? Days? Ago", po)
            days = 0 if "Today" in po else 1 if "Yesterday" in po else int(m.group(1)) if m else 99
            if days > maxdays: stop = True; continue
            rid = (j.get("bulletFields") or [""])[0]
            out.append(dict(co=co, ats="Workday", id=rid or j["externalPath"], title=j["title"], loc=j.get("locationsText", ""), posted=NOW - dt.timedelta(days=days),
                            url=f"https://{tenant}.{wd}.myworkdayjobs.com/en-US/{site}{j['externalPath']}", slug=tenant, wdapi=f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{j['externalPath']}"))
        if stop: break
        off += 20
    return out

def f_lists():
    """community GitHub intern lists (Simplify, vanshb03): entries newest-first by date_posted"""
    out = []
    for name, url in (("Simplify", "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json"),
                      ("vanshb03", "https://raw.githubusercontent.com/vanshb03/Summer2027-Internships/dev/.github/scripts/listings.json")):
        d = http(url, timeout=90)
        for x in d or []:
            if not x.get("active", True) or not x.get("is_visible", True): continue
            terms = " ".join(x.get("terms") or [x.get("season") or ""])
            if terms and "2027" not in terms: continue
            host = re.sub(r"^https?://([^/]+)/.*", r"\1", x["url"])
            out.append(dict(co=x["company_name"], ats="List:" + name + "->" + host.split(".")[-2 if len(host.split(".")) > 1 else 0], id=x["id"], title=x["title"], loc="; ".join(x.get("locations") or []),
                            posted=parse_ts(x["date_posted"]*1000), url=x["url"].split("?utm")[0], slug=name.lower()))
    return out

# ---------- dedup sets
def norm(s): return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
def ids_in(t):
    return {m.lower() for m in re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b\d{6,}\b|\b[A-Z]{1,3}-?\d{5,}\b", t or "", re.I)}
def known():
    ids, pairs = set(), set()
    for p, ck, rk in ((QUEUE, "company", "role"), (LOG, "Company", "Role")):
        if not p.exists(): continue
        for r in csv.DictReader(open(p, newline="", encoding="utf-8")):
            blob = " ".join(str(v) for v in r.values())
            ids |= ids_in((r.get("link") or r.get("Link") or "") + " " + (r.get(rk) or "") + " " + (r.get("job_id") or ""))
            c = norm(r.get(ck)); ro = re.sub(r"\b(gh|ashby|lever|jr|r) ?[0-9a-z-]+$", "", norm(r.get(rk)))
            pairs.add((c, ro))
    return ids, pairs

def title_ok(title, loc):
    if not KW.search(title): return False, "not intern"
    if BAD.search(title): return False, "bad role"
    if not FIT.search(title): return False, "no fit kw"
    y = re.findall(r"20(2\d)", title)
    if y and "27" not in y and not re.search(r"2028", title): return False, "wrong year"
    if re.search(r"\b(fall|autumn)\s*(20)?26\b|\bsummer\s*(20)?26\b|\bspring\s*(20)?26\b", title, re.I): return False, "wrong year"
    if loc and NONUS.search(loc) and not re.search(r"united states|\busa\b", loc, re.I): return False, "non-US"
    return True, ""

def details(j):
    """fill desc/pay/essay info for survivors; returns signals list"""
    sig = []; desc = j.get("desc", "") or ""
    j["essay"] = "unverified"
    if j["ats"] == "Greenhouse":
        d = http(f"https://boards-api.greenhouse.io/v1/boards/{j['slug']}/jobs/{j['id']}?questions=true")
        if d is None:
            sig.append("detail-404/broken"); 
        else:
            desc = re.sub(r"<[^>]+>", " ", re.sub(r"&lt;.*?&gt;", " ", (d.get("content") or "").replace("&amp;", "&")))
            import html; desc = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(d.get("content") or "")))
            req_txt = [q["label"] for q in d.get("questions", []) if q.get("required") and any(f.get("type") in ("textarea",) for f in q.get("fields", []))]
            cl = [q for q in d.get("questions", []) if re.search(r"cover letter", q.get("label",""), re.I) and q.get("required")]
            j["essay"] = ("ESSAY: " + "; ".join(req_txt)[:120]) if (req_txt or cl) else "none required (GH ?questions=true)"
            m = re.search(r"\$\s?[\d,.]+k?\s*(?:-|to|–)\s*\$?\s?[\d,.]+k?(?:\s*/?\s*(?:hr|hour|yr|year))?", desc)
            j["pay"] = j.get("pay") or (m.group(0) if m else "")
            if not j.get("loc") and d.get("location"): j["loc"] = d["location"].get("name", "")
    if j["ats"] == "Workday" and j.get("wdapi"):
        time.sleep(0.8); d = http(j["wdapi"], headers={"Accept-Language": "en-US"}, retries=2)
        if d and d.get("jobPostingInfo"):
            import html; i = d["jobPostingInfo"]
            desc = html.unescape(re.sub(r"<[^>]+>", " ", i.get("jobDescription", "")))
            if i.get("canApply") is False: sig.append("cannot-apply/closed")
            if i.get("location") and not j["loc"]: j["loc"] = i["location"]
            m = re.search(r"\$\s?[\d,.]+k?\s*(?:-|to|–)\s*\$?\s?[\d,.]+k?(?:\s*/?\s*(?:hr|hour|yr|year))?", desc); j["pay"] = j.get("pay") or (m.group(0) if m else "")
    j["desc"] = desc = re.sub(r"\s+", " ", desc).strip()
    if desc and len(desc) < 500: sig.append("vague-desc")
    return sig

def fit_note(j, ghost):
    d = (j.get("desc") or ""); dl = d.lower()
    tools = [t.replace("\\b", "").replace("\\+", "+") for t in TOOLS if re.search(r"(?<![a-z])" + t + r"(?![a-z])", dl)][:8]
    scores = {k: sum(1 for w in ws if w in (dl + " " + j["title"].lower())) for k, ws in VARIANT_KW.items()}
    var = max(scores, key=scores.get) if any(scores.values()) else "mech_design"
    cit = "US-citizen/ITAR" if re.search(r"u\.?s\.? citizen|itar|export (control|licen)|u\.?s\.? person", dl) else ""
    term = re.search(r"(summer|fall|winter|spring)\s*(20)?2[6-8]|june\s*[-–]\s*(aug|sep)\w*|\d{2}\s*weeks?|12[- ]week", dl)
    rep = re.search(r"report(?:s|ing)? (?:directly )?to ([^.,;]{3,50})", d, re.I)
    import html as _h; d = _h.unescape(re.sub(r"<[^>]+>", " ", _h.unescape(d))); d = re.sub(r"(?i)date posted:\s*[\d-]+|\s+", " ", d).strip()
    opening = re.sub(r"^(about (us|the company|[a-z ]{0,20}))\s*", "", d[:400], flags=re.I)[:140]
    parts = [f"variant={var}", f"tools={','.join(tools) or 'n/a'}"]
    if term: parts.append("term=" + term.group(0))
    if cit: parts.append(cit)
    if rep: parts.append("reports=" + rep.group(1).strip())
    real = [g for g in ghost if g != "no-desc"]
    if real: parts.append("GHOST-SIGNALS=" + "+".join(real))
    if "no-desc" in ghost: parts.append("desc NOT fetched: read posting")
    parts.append("opening: " + opening)
    return "NEW POSTING (new-postings.py); " + " | ".join(parts)

def run(a):
    wl = json.load(open(WL)); load_company_lists(wl)
    seen = json.load(open(SEEN)) if SEEN.exists() else {"ids": {}, "titles": {}}
    kids, kpairs = known()
    hours = a.since_days*24 if a.since_days else a.hours
    cutoff = NOW - dt.timedelta(hours=hours)
    jobs = []
    tasks = []
    boards = [dict(b, tier="core") for b in wl["core"]] + ([] if a.core else [dict(b, tier="broad") for b in wl["broad"]])
    core_keys = {(b["ats"], b["slug"].lower()) for b in wl["core"]}
    boards = [b for b in boards if b["tier"] == "core" or (b["ats"], b["slug"].lower()) not in core_keys]
    fn = {"greenhouse": f_gh, "lever": f_lv, "ashby": f_ash}
    with cf.ThreadPoolExecutor(a.threads) as ex:
        futs = [ex.submit(fn[b["ats"]], b.get("co"), b["slug"]) for b in boards if b["ats"] in fn]
        for f in futs:
            try: jobs += f.result()
            except Exception: pass
    if not a.no_workday:
        for w in wl.get("workday", []):
            try: jobs += f_wd(w["co"], w["tenant"], w["wd"], w["site"], hours)
            except Exception: pass
    if not a.no_lists:
        try: jobs += f_lists()
        except Exception: pass
    stats = dict(boards=len(boards)+(0 if a.no_workday else len(wl.get("workday", []))), jobs_total=len(jobs), fresh=0, role_ok=0, dup=0, excl=0, already_seen=0, ghost_skip=0)
    fresh = []; run_ids = set()
    for j in jobs:
        if j["posted"] is None or j["posted"] < cutoff: continue
        stats["fresh"] += 1
        if EXCL.search(j["co"] + " " + j["slug"]): stats["excl"] += 1; continue
        ok, why = title_ok(j["title"], j["loc"])
        if not ok: continue
        stats["role_ok"] += 1
        key = f"{j['ats']}:{j['slug']}:{j['id']}"
        if key in seen["ids"] and not a.ignore_seen: stats["already_seen"] += 1; continue
        c = norm(j["co"]); ro = re.sub(r"\b(gh|ashby|lever|jr|r) ?[0-9a-z-]+$", "", norm(j["title"]))
        if ids_in(j["url"] + " " + j["id"]) & kids or (c, ro) in kpairs:
            stats["dup"] += 1; seen["ids"][key] = NOW.strftime("%F") + " dup"; continue
        uid = ids_in(j["url"] + " " + j["id"])
        if uid and uid & run_ids: continue
        run_ids |= uid
        fresh.append((key, j))
    rows, skipped = [], []
    for key, j in fresh:
        sig = details(j)
        age = (NOW - j["posted"]).days
        if age > 60: sig.append("age>60d")
        tk = norm(j["co"]) + "|" + norm(j["title"])
        th = seen["titles"].setdefault(tk, {})
        if isinstance(th, list): th = seen["titles"][tk] = {x: "2026-11-29" for x in th}
        today = NOW.strftime("%F")
        prev = [x for x, d0 in th.items() if x != j["id"] and (NOW - dt.datetime.fromisoformat(d0).replace(tzinfo=dt.timezone.utc)).days >= 7]
        if prev: sig.append("reposted(prev id " + prev[0] + ")")
        th.setdefault(j["id"], today)
        if not j.get("desc") and j["ats"] != "Workday": sig.append("no-desc")
        j["ghost"] = sig
        seen["ids"][key] = NOW.strftime("%F")
        if len([s for s in sig if not s.startswith("no-desc")]) >= 2 or "detail-404/broken" in sig or "cannot-apply/closed" in sig:
            stats["ghost_skip"] += 1; skipped.append((j, sig)); continue
        loc = j["loc"] or ""
        deprio = " | DEPRIORITIZED" if DEPRI.search(j["co"]) else ""
        term = "Summer 2027" if re.search(r"summer.{0,6}2027|2027 summer", j["title"] + (j.get("desc") or "")[:600], re.I) else ("Off-cycle?" if re.search(r"winter|spring|fall|co-?op", j["title"], re.I) else "unstated")
        rows.append(dict(company=j["co"], role=j["title"], location=loc, term=term, pay=j.get("pay", ""), link=j["url"], job_id=f"{j['ats'][:2].upper()} {j['id']}", ATS=j["ats"],
                         posted=j["posted"].strftime("%F"), essay_check=j.get("essay", "unverified"), essay_verified="yes - GH ?questions=true " + NOW.strftime("%-m/%-d") if j["ats"] == "Greenhouse" and j.get("essay", "").startswith("none") else "no (verify form)",
                         fit_note=fit_note(j, sig) + deprio, submit_by="", company_size=""))
    rows.sort(key=lambda r: ("DEPRIORITIZED" in r["fit_note"], r["posted"]), reverse=False)
    ts = NOW.astimezone().strftime("%Y-%m-%d_%H%M")
    OUT.mkdir(exist_ok=True)
    cols = ["company","role","location","term","pay","link","job_id","ATS","posted","essay_check","essay_verified","fit_note","submit_by","company_size"]
    outp = OUT / f"new-postings-{ts}.csv"
    with open(outp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols); w.writeheader(); w.writerows(rows)
    if skipped:
        with open(OUT / f"ghost-skipped-{ts}.txt", "w") as f:
            for j, s in skipped: f.write(f"{j['co']} | {j['title']} | {j['url']} | {s}\n")
    if a.append_queue and rows:
        shutil.copy(QUEUE, str(QUEUE) + ".bak-" + NOW.astimezone().strftime("%Y-%m-%d-%H%M"))
        with open(QUEUE, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, cols); [w.writerow(r) for r in rows]
    if not a.dry_run: json.dump(seen, open(SEEN, "w"))
    print(json.dumps(dict(stats, new_rows=len(rows), window_h=hours, out=str(outp), appended=bool(a.append_queue and rows), companies=sorted({r["company"] for r in rows})[:30]), ensure_ascii=False))

def discover(path, threads):
    wl = json.load(open(WL)); have = {(b["ats"], b["slug"].lower()) for b in wl["core"] + wl["broad"]}
    slugs = sorted({x.strip() for x in open(path).read().split() if x.strip()})
    def probe(s):
        hits = []
        for ats, f in (("greenhouse", f_gh), ("lever", f_lv), ("ashby", f_ash)):
            if (ats, s.lower()) in have: continue
            try: r = f(None, s)
            except Exception: r = []
            if r: hits.append(dict(ats=ats, slug=s, co=r[0]["co"] if ats == "greenhouse" and r[0]["co"] != s else s, n=len(r)))
        return hits
    new = []
    with cf.ThreadPoolExecutor(threads) as ex:
        for h in ex.map(probe, slugs): new += h
    wl["broad"] += new
    json.dump(wl, open(WL, "w"), indent=0)
    print(json.dumps(dict(probed=len(slugs), new_boards=len(new), broad_total=len(wl["broad"]))))

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--hours", type=int, default=48); p.add_argument("--since-days", type=int)
    p.add_argument("--core", action="store_true"); p.add_argument("--no-workday", action="store_true")
    p.add_argument("--dry-run", action="store_true"); p.add_argument("--ignore-seen", action="store_true")
    p.add_argument("--append-queue", action="store_true"); p.add_argument("--threads", type=int, default=16)
    p.add_argument("--discover"); p.add_argument("--no-lists", action="store_true")
    p.add_argument("--data-dir", help="folder with watchlist.json, seen.json, apply-queue.csv, submitted-log.csv (default $JOB_DATA_DIR or ./data)")
    a = p.parse_args(); set_paths(a.data_dir)
    discover(a.discover, a.threads) if a.discover else run(a)
