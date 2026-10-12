"""Find which hiring system (ATS) each untagged company in config.ISRAELI_COMPANIES uses.

Usage:  python tools/discover_ats.py [out.json] [--sectors-skip Industrial,Pharma]
Two signals per company:
  1. slug probes against public job-board APIs (Greenhouse, Lever, Ashby,
     SmartRecruiters, Workable, Recruitee, Personio, Breezy, BambooHR)
  2. a crawl of the homepage + career pages for links to any known ATS
Slug-guess hits are only trusted when the board has Israel-based jobs, so a
different company that happens to own the same slug is not tagged by mistake.
"""
import concurrent.futures as cf
import json
import re
import sys
from urllib.parse import urlparse

import requests

sys.path.insert(0, ".")
from config import ISRAELI_COMPANIES  # noqa: E402

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
     "Accept": "application/json, text/html;q=0.9"}
IL = re.compile(r"israel|tel[ -]?aviv|herzl|ramat[ -]?gan|petah|petach|haifa|jerusalem|netanya|raanana|ra'anana|"
                r"rehovot|holon|bnei|givat|kfar|yokneam|beer|be'er|hod hasharon|rishon|\bIL\b|ישראל|תל אביב", re.I)
TAG_KEYS = ("greenhouse", "lever", "comeet", "ashby", "bamboohr", "smartrecruiters", "workday")
NOISE = {"ltd", "inc", "group", "israel", "technologies", "technology", "tech", "the", "company",
         "labs", "corp", "co", "global", "holdings", "software", "solutions", "systems", "capital"}
CAREER_PATHS = ["", "/careers", "/careers/", "/jobs", "/company/careers", "/about/careers", "/career",
                "/join-us", "/company/jobs", "/about-us/careers", "/en/careers"]


def get(url, **kw):
    try:
        return requests.get(url, headers=H, timeout=5, **kw)
    except Exception:
        return None


def slugs(name, url):
    base = re.sub(r"\(.*?\)", " ", name.lower())
    base = re.sub(r"[^a-z0-9 &.-]", "", base.replace("&", " "))
    words = [w for w in re.split(r"[ .-]+", base) if w]
    core = [w for w in words if w not in NOISE] or words
    out = ["".join(core), "-".join(core), "".join(words), "-".join(words)]
    host = urlparse(url or "").netloc.lower().removeprefix("www.")
    if host:
        parts = host.split(".")
        out.append(parts[-3] if len(parts) > 2 and parts[-2] in ("co", "com") else parts[-2] if len(parts) > 1 else parts[0])
    seen, res = set(), []
    for s in out:
        if s and len(s) > 2 and s not in seen:
            seen.add(s)
            res.append(s)
    return res[:5]


def has_il(texts):
    return any(IL.search(t or "") for t in texts)


def probe_api(ats, s):
    """Return (n_jobs, n_israel) or None."""
    try:
        if ats == "greenhouse":
            r = get(f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs")
            if r is not None and r.status_code == 200:
                jobs = r.json().get("jobs", [])
                return len(jobs), sum(has_il([(j.get("location") or {}).get("name", "")]) for j in jobs)
        elif ats == "lever":
            r = get(f"https://api.lever.co/v0/postings/{s}?mode=json")
            if r is not None and r.status_code == 200 and isinstance(r.json(), list):
                jobs = r.json()
                return len(jobs), sum(has_il([(j.get("categories") or {}).get("location", "")]) for j in jobs)
        elif ats == "ashby":
            r = get(f"https://api.ashbyhq.com/posting-api/job-board/{s}")
            if r is not None and r.status_code == 200:
                jobs = r.json().get("jobs", [])
                return len(jobs), sum(has_il([j.get("location", ""), json.dumps(j.get("secondaryLocations", ""))]) for j in jobs)
        elif ats == "smartrecruiters":
            r = get(f"https://api.smartrecruiters.com/v1/companies/{s}/postings?limit=100")
            if r is not None and r.status_code == 200:
                jobs = r.json().get("content", [])
                return len(jobs), sum(has_il([(j.get("location") or {}).get("city", ""), (j.get("location") or {}).get("country", "")]) for j in jobs)
        elif ats == "workable":
            r = get(f"https://apply.workable.com/api/v1/widget/accounts/{s}")
            if r is not None and r.status_code == 200:
                jobs = r.json().get("jobs", [])
                return len(jobs), sum(has_il([j.get("city", ""), j.get("country", "")]) for j in jobs)
        elif ats == "recruitee":
            r = get(f"https://{s}.recruitee.com/api/offers/")
            if r is not None and r.status_code == 200:
                jobs = r.json().get("offers", [])
                return len(jobs), sum(has_il([j.get("location", ""), j.get("country", "")]) for j in jobs)
        elif ats == "breezy":
            r = get(f"https://{s}.breezy.hr/json")
            if r is not None and r.status_code == 200 and isinstance(r.json(), list):
                jobs = r.json()
                return len(jobs), sum(has_il([json.dumps(j.get("location", ""))]) for j in jobs)
        elif ats == "personio":
            r = get(f"https://{s}.jobs.personio.de/xml")
            if r is not None and r.status_code == 200 and "<position" in r.text:
                locs = re.findall(r"<office>(.*?)</office>", r.text)
                return r.text.count("<position>"), sum(has_il([x]) for x in locs)
    except Exception:
        return None
    return None


API_ATS = ["greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee", "breezy", "personio"]

PAGE_PATTERNS = {
    "greenhouse": r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)",
    "lever": r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9_.-]+)",
    "ashby": r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)",
    "smartrecruiters": r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_.-]+)",
    "workable": r"apply\.workable\.com/([A-Za-z0-9_-]+)",
    "recruitee": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.recruitee\.com",
    "personio": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.jobs\.personio\.(?:de|com)",
    "breezy": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.breezy\.hr",
    "bamboohr": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.bamboohr\.com/(?:careers|jobs)",
    "teamtailor": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.teamtailor\.com",
    "comeet_url": r"comeet\.com/jobs/([A-Za-z0-9_-]+)/([0-9A-F.]+)",
    "workday": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.wd(\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)",
    "successfactors": r"([A-Za-z0-9-]+)\.successfactors\.(?:com|eu)|career\d*\.successfactors",
    "icims": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.icims\.com",
    "taleo": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.taleo\.net",
    "eightfold": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.eightfold\.ai",
    "oracle_hcm": r"([A-Za-z0-9-]+)\.fa\.[a-z0-9]+\.oraclecloud\.com",
    "jobvite": r"jobs\.jobvite\.com/([A-Za-z0-9_-]+)",
    "jazzhr": r"(?<![A-Za-z0-9-])([A-Za-z0-9-]{2,40})\.applytojob\.com",
}
PAGE_LITERAL = {
    "greenhouse": "greenhouse.io", "lever": "lever.co", "ashby": "ashbyhq.com",
    "smartrecruiters": "smartrecruiters.com", "workable": "workable.com", "recruitee": "recruitee.com",
    "personio": "personio.", "breezy": "breezy.hr", "bamboohr": "bamboohr.com", "teamtailor": "teamtailor.com",
    "comeet_url": "comeet.com/jobs/", "workday": "myworkdayjobs.com", "successfactors": "successfactors.",
    "icims": "icims.com", "taleo": "taleo.net", "eightfold": "eightfold.ai", "oracle_hcm": "oraclecloud.com",
    "jobvite": "jobvite.com", "jazzhr": "applytojob.com",
}
SKIP_SLUGS = {"embed", "js", "careers", "jobs", "www", "api", "cdn", "static", "assets", "boards", "apply", "login"}


def crawl(name, url, career_url):
    found = {}
    cands = []
    if career_url:
        cands.append(career_url)
    if url:
        base = url.rstrip("/")
        cands += [base + p for p in CAREER_PATHS]
    seen = set()
    for u in cands:
        if u in seen:
            continue
        seen.add(u)
        r = get(u, allow_redirects=True)
        if r is None or r.status_code != 200 or len(r.text) < 300:
            continue
        txt = r.text
        low = txt.lower()
        for ats, pat in PAGE_PATTERNS.items():
            # cheap literal check first: the unanchored patterns backtrack badly on big pages
            if PAGE_LITERAL[ats] not in low:
                continue
            for m in re.finditer(pat, txt):
                g = m.groups() if m.groups() else (m.group(0),)
                if ats in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee", "personio",
                           "breezy", "bamboohr", "teamtailor", "jobvite", "jazzhr"):
                    if g[0].lower() in SKIP_SLUGS:
                        continue
                found.setdefault(ats, set()).add(tuple(g))
        w = ("company-uid" in low) and re.search(r"company-uid['\"]?\s*[:=]\s*['\"]([0-9A-F.]+)['\"].{0,200}?token['\"]?\s*[:=]\s*['\"]([0-9A-F]+)['\"]", txt, re.S | re.I)
        if w:
            found.setdefault("comeet_widget", set()).add((w.group(1), w.group(2)))
        if len(found) >= 2 and ("greenhouse" in found or "lever" in found or "comeet_url" in found or "workday" in found):
            break
        # follow an on-page link that looks like a careers page
        if u == (url or "").rstrip("/"):
            for href in re.findall(r'href=["\']([^"\']*(?:career|jobs|join)[^"\']*)["\']', txt, re.I)[:4]:
                if href.startswith("/"):
                    cands.append(url.rstrip("/") + href)
                elif href.startswith("http"):
                    cands.append(href)
    return {k: sorted(v) for k, v in found.items()}


def process(co):
    name, url = co["name"], co.get("url", "")
    res = {"name": name, "sector": co["_sector"], "api": {}, "page": {}}
    for s in slugs(name, url):
        for ats in API_ATS:
            if ats in res["api"]:
                continue
            p = probe_api(ats, s)
            if p and p[0] > 0:
                res["api"][ats] = {"slug": s, "jobs": p[0], "israel_jobs": p[1]}
    res["page"] = crawl(name, url, co.get("career_url"))
    return res


def main():
    out = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "discover_out.json"
    skip = set()
    if "--sectors-skip" in sys.argv:
        skip = set(sys.argv[sys.argv.index("--sectors-skip") + 1].split(","))
    todo = []
    for sector, cos in ISRAELI_COMPANIES.items():
        if any(k in sector for k in skip):
            continue
        for co in cos:
            if not any(co.get(k) for k in TAG_KEYS):
                todo.append({**co, "_sector": sector})
    if "--extra" in sys.argv:
        for co in json.load(open(sys.argv[sys.argv.index("--extra") + 1], encoding="utf-8")):
            todo.append({**co, "_sector": co.get("_sector", "extra")})
    print(f"probing {len(todo)} untagged companies...", flush=True)
    results = []
    with cf.ThreadPoolExecutor(max_workers=64) as ex:
        for i, r in enumerate(ex.map(process, todo), 1):
            results.append(r)
            if i % 40 == 0:
                print(f"  {i}/{len(todo)}", flush=True)
    json.dump(results, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", out)


if __name__ == "__main__":
    main()
