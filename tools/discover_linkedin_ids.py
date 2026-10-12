"""Resolve LinkedIn numeric company IDs for config.ISRAELI_COMPANIES.

Usage: python tools/discover_linkedin_ids.py
Writes data/linkedin_company_ids.json  {company name: {"id": "6886", "slug": "bank-leumi"}}

LinkedIn's guest job search only filters by company through the numeric `f_C`
id, which is exposed on the public company page. A candidate slug is accepted
only when the page <title> matches the company name, so a different company
that owns the same slug is never tagged.
"""
import json
import re
import sys
import time

import requests

sys.path.insert(0, ".")
from config import ISRAELI_COMPANIES  # noqa: E402
from modules.job_search import HEADERS, _company_key  # noqa: E402
from tools.discover_ats import slugs  # noqa: E402


OUT = "data/linkedin_company_ids.json"
DELAY = 2.0          # seconds between requests; LinkedIn blocks company pages on bursts
MAX_CANDIDATES = 3


class Blocked(Exception):
    pass


def resolve(co):
    name = co["name"]
    want = _company_key(name)
    if not want:
        return None
    cands = []
    for s in slugs(name, co.get("url", "")):
        cands += [s, s.replace("-", "")] if "-" in s else [s]
    cands.append(re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"))
    seen = []
    for c in cands:
        if c not in seen and len(c) >= 3:
            seen.append(c)
    for slug in seen[:MAX_CANDIDATES]:
        time.sleep(DELAY)
        try:
            r = requests.get(f"https://www.linkedin.com/company/{slug}", headers=HEADERS, timeout=10)
        except Exception:
            continue
        if r.status_code in (403, 429, 999):
            raise Blocked()
        if r.status_code != 200:
            continue
        t = re.search(r"<title>(.*?)</title>", r.text, re.S)
        title = _company_key((t.group(1) if t else "").split("|")[0])
        if not title or not (want in title or title in want):
            continue
        ids = re.findall(r"(?:fsd_company|organization|company):(\d{3,9})", r.text)
        if ids:
            return {"id": max(set(ids), key=ids.count), "slug": slug}
    return None


def main():
    try:
        out = json.load(open(OUT, encoding="utf-8"))
    except Exception:
        out = {}
    tried_path = OUT.replace(".json", "_tried.json")
    try:
        tried = set(json.load(open(tried_path, encoding="utf-8")))
    except Exception:
        tried = set()
    todo = [co for cos in ISRAELI_COMPANIES.values() for co in cos
            if co["name"] not in out and co["name"] not in tried]
    print(f"{len(todo)} companies to resolve ({len(out)} already done)", flush=True)
    blocks = 0
    for i, co in enumerate(todo, 1):
        try:
            res = resolve(co)
        except Blocked:
            blocks += 1
            print(f"blocked at {i}; cooling down 10 min (block #{blocks})", flush=True)
            if blocks >= 4:
                break
            time.sleep(600)
            continue
        if res:
            out[co["name"]] = res
        else:
            tried.add(co["name"])
        if i % 20 == 0:
            json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            json.dump(sorted(tried), open(tried_path, "w", encoding="utf-8"), ensure_ascii=False)
            print(f"  {i}/{len(todo)} resolved={len(out)}", flush=True)
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(sorted(tried), open(tried_path, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"saved {len(out)}")


if __name__ == "__main__":
    main()
