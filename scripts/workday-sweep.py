#!/usr/bin/env python3
# wdsweep.py: slow sequential Workday CXS intern sweep (6s between calls; 429 -> sleep 30, one retry). Writes JSON lines.
import json, sys, time, re, urllib.request
T = [l.split() for l in open(sys.argv[1]) if l.strip() and not l.startswith('#')]
out = open(sys.argv[2], 'w')
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/120", "Accept": "application/json", "Content-Type": "application/json"}
KEEP = re.compile(r'intern|co-?op', re.I)
def post(url, body):
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r: return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0: time.sleep(30); continue
            return e.code, None
        except Exception as e: return 0, str(e)
    return 429, None
for co, tenant, wd, site, *q in T:
    base = f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    st_total = None; n = 0
    for search in (q or ["intern"]):
        off = 0
        while off < 100:
            s, d = post(base, {"appliedFacets": {}, "limit": 20, "offset": off, "searchText": search.replace('_', ' ')})
            time.sleep(6)
            if s != 200 or not isinstance(d, dict):
                out.write(json.dumps({"co": co, "err": s, "search": search}) + "\n"); out.flush(); break
            jobs = d.get("jobPostings", [])
            for j in jobs:
                if KEEP.search(j.get("title", "")):
                    n += 1
                    out.write(json.dumps({"co": co, "title": j["title"], "loc": j.get("locationsText"), "posted": j.get("postedOn"), "path": j.get("externalPath"), "url": f"https://{tenant}.{wd}.myworkdayjobs.com/en-US/{site}{j.get('externalPath')}", "api": f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{j.get('externalPath')}", "id": (j.get("bulletFields") or [''])[0]}) + "\n"); out.flush()
            off += 20
            if off >= d.get("total", 0): break
    out.write(json.dumps({"co": co, "done": n}) + "\n"); out.flush()
