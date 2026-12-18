#!/usr/bin/env python3
# wdverify.py: slow sequential Workday CXS job-detail check. Input lines: "<tag> <public workday url>". 15s spacing; 429 -> sleep 60, one retry.
import json, sys, time, re, urllib.request, html
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/120", "Accept": "application/json"}
def api(u):
    m = re.match(r'https://([^.]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([^/]+)(/job/.+)$', u.strip())
    return f"https://{m.group(1)}.{m.group(2)}.myworkdayjobs.com/wday/cxs/{m.group(1)}/{m.group(3)}{m.group(4)}" if m else None
out = open(sys.argv[2], 'a')
for line in open(sys.argv[1]):
    if not line.strip(): continue
    tag, url = line.split(None, 1); a = api(url)
    res = {"tag": tag, "url": url.strip()}
    if not a: res["status"] = "bad-url"; out.write(json.dumps(res) + "\n"); out.flush(); continue
    for attempt in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(a, headers=UA), timeout=30) as r:
                d = json.loads(r.read()); g = d.get("jobPostingInfo", {})
                desc = re.sub(r'\s+', ' ', re.sub('<[^>]+>', ' ', html.unescape(g.get("jobDescription", ""))))
                res.update(status="open" if g.get("canApply", True) else "closed", title=g.get("title"), loc=g.get("location"), posted=g.get("postedOn"), start=g.get("startDate"), canApply=g.get("canApply"),
                           cover=bool(re.search(r'cover letter|essay|writing sample|transcript', desc, re.I)), coverctx=(re.search(r'.{0,80}(cover letter|essay|writing sample|transcript).{0,80}', desc, re.I) or [None])[0] if re.search(r'cover letter|essay|writing sample|transcript', desc, re.I) else "",
                           cit=bool(re.search(r'U\.?S\.? citizen', desc)), desc=desc[:1500])
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt == 0: time.sleep(60); continue
            res["status"] = f"HTTP {e.code}"; break
        except Exception as e: res["status"] = "err " + str(e)[:80]; break
    out.write(json.dumps(res) + "\n"); out.flush(); time.sleep(15)
