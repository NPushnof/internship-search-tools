#!/usr/bin/env python3
"""verify-posting.py <url> ...  : open/closed check + required-form-field dump for Greenhouse and Ashby postings (JSON lines).
Greenhouse: boards-api ?questions=true. Ashby: non-user-graphql ApiJobPosting applicationForm. Others: HTTP status only.
Output per url: status, title, loc, desc (first 1500 chars plain), pay, required fields (label|type), essay flag."""
import sys, re, json, html, urllib.request, urllib.parse
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/120", "Accept": "application/json"}
def get(url, data=None, hdr=None):
    h = dict(UA); h.update(hdr or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=25) as r: return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e: return e.code, ""
    except Exception as e: return 0, str(e)
def plain(s): return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(s or "")))).strip()
Q = """query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) { id title locationName employmentType descriptionHtml applicationForm { sections { title fieldEntries { ... on FormFieldEntry { isRequired field } } } } } }"""
def gh(url):
    m = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([^/?&]+)/jobs/(\d+)", url) or re.search(r"(?:for=)([^&]+).*token=(\d+)", url)
    if not m: m2 = re.search(r"gh_jid=(\d+)", url); return dict(url=url, status="need-slug")
    slug, jid = m.group(1), m.group(2)
    s, b = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{jid}?questions=true")
    if s != 200: return dict(url=url, status=f"HTTP {s} (closed/404)")
    d = json.loads(b); req = []; essay = []
    for q in d.get("questions", []):
        types = [f.get("type") for f in q.get("fields", [])]
        if q.get("required"):
            req.append(f"{q['label'][:90]}|{','.join(types)}")
            if "textarea" in types or re.search(r"cover letter", q["label"], re.I) and "input_file" in types: essay.append(q["label"][:90])
    for q in d.get("questions", []):
        if re.search(r"cover letter", q.get("label", ""), re.I) and q.get("required") and q["label"][:90] not in essay: essay.append(q["label"][:90])
    desc = plain(d.get("content"))
    return dict(url=url, status="open", ats="Greenhouse", title=d["title"], loc=(d.get("location") or {}).get("name"), updated=d.get("updated_at"), first_pub=d.get("first_published"), req=req, essay=essay, desc=desc[:6000], pay=(re.findall(r"\$\s?[\d,.]+k?\s*(?:-|to|–)\s*\$?\s?[\d,.]+k?[^.]{0,20}", desc) or [""])[0])
def ash(url):
    m = re.search(r"ashbyhq\.com/([^/?]+)/([0-9a-f-]{36})", url)
    if not m: return dict(url=url, status="need-slug")
    s, b = get("https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting", json.dumps({"operationName": "ApiJobPosting", "variables": {"organizationHostedJobsPageName": m.group(1), "jobPostingId": m.group(2)}, "query": Q}).encode(), {"content-type": "application/json"})
    try: jp = json.loads(b)["data"]["jobPosting"]
    except Exception: return dict(url=url, status=f"HTTP {s} bad")
    if not jp: return dict(url=url, status="NOT FOUND (closed/unlisted)")
    req = []; essay = []; allf = []
    for sec in (jp.get("applicationForm") or {}).get("sections", []):
        for fe in sec.get("fieldEntries", []):
            f = fe.get("field") or {}; lab = f.get("title") or f.get("humanReadablePath") or str(f)[:60]; t = f.get("type")
            allf.append(f"{'*' if fe.get('isRequired') else ''}{lab[:80]}|{t}")
            if fe.get("isRequired"):
                req.append(f"{lab[:90]}|{t}")
                if t in ("LongText",) or re.search(r"cover letter", lab, re.I): essay.append(lab[:90])
    desc = plain(jp.get("descriptionHtml"))
    return dict(url=url, status="open", ats="Ashby", title=jp["title"], loc=jp.get("locationName"), emp=jp.get("employmentType"), req=req, optional=[x for x in allf if not x.startswith("*")][:12], essay=essay, desc=desc[:6000], pay=(re.findall(r"\$\s?[\d,.]+k?\s*(?:-|to|–)\s*\$?\s?[\d,.]+k?[^.]{0,20}", desc) or [""])[0])
def sr(url):
    m = re.search(r"smartrecruiters\.com/([^/?]+)/(\d+)", url)
    if not m: return dict(url=url, status="need-slug")
    s, b = get(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{m.group(2)}")
    if s != 200: return dict(url=url, status=f"HTTP {s} (closed/404)")
    d = json.loads(b); secs = (d.get("jobAd") or {}).get("sections") or {}
    desc = plain(" ".join((v or {}).get("text", "") for v in secs.values()))
    lc = d.get("location") or {}
    return dict(url=url, status="open" if d.get("active", True) else "INACTIVE", ats="SmartRecruiters", title=d.get("name"), loc=lc.get("fullLocation"), released=d.get("releasedDate"), emp=(d.get("typeOfEmployment") or {}).get("label"), req=[], essay=[], desc=desc[:6000], pay=(re.findall(r"\$\s?[\d,.]+k?\s*(?:-|to|–)\s*\$?\s?[\d,.]+k?[^.]{0,20}", desc) or [""])[0], note="SR form/screening Qs not exposed by API: check at apply time")
def other(url):
    s, b = get(url, hdr={"Accept": "text/html"}); return dict(url=url, status=f"HTTP {s}", ats="other", len=len(b))
def run(u):
    try: r = gh(u) if "greenhouse" in u or "gh_jid" in u else ash(u) if "ashbyhq" in u else sr(u) if "smartrecruiters" in u else other(u)
    except Exception as e: r = dict(url=u, status="ERR " + str(e)[:80])
    return r
if __name__ == "__main__":
    for u in sys.argv[1:]: print(json.dumps(run(u), ensure_ascii=False))
