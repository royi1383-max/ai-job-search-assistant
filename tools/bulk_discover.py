"""Grow the company board list in bulk.

    python -m tools.bulk_discover [--queries N] [--pages N] [--no-linkedin] [--names-file names.txt] [--dry]

1. Collects employer names: LinkedIn guest search over the role families we want (business
   operations, consulting, project/program, strategy, data/BI...), the employers already in
   the latest results, and an optional names file (one company per line).
2. Skips employers we already know (config boards, discovered boards, probed in the last 30 days).
3. Probes the rest against the public Greenhouse / Lever / Ashby / SmartRecruiters APIs and
   keeps a board only if it has Israel-based jobs.
4. Writes keepers to data/discovered_boards.json (merged on import by modules.job_search),
   then prints the new boards and the relevant-looking roles they carry.
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import time
from datetime import datetime

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from modules import job_search as js  # noqa: E402
from tools.discover_ats import probe_api, slugs  # noqa: E402

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
     "Accept-Language": "en-US,en;q=0.9"}
LI = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
FAMILIES = ["💼 Business & Operations", "🧭 Consulting", "📅 Project Management", "🚀 Product & Strategy",
            "📊 Data & Analytics", "🧩 Product Management"]
EXTRA_QUERIES = ["executive business partner", "strategic projects", "business operations associate", "strategy and operations analyst",
                 "business operations manager", "operations excellence", "business planning", "program manager",
                 "strategy and operations", "business manager", "commercial operations", "bizops"]
TODAY = datetime.now().strftime("%Y-%m-%d")


def linkedin_employers(queries: list[str], pages: int) -> dict[str, str]:
    """{company key: company name} from LinkedIn guest search, Israel, last 30 days."""
    found: dict[str, str] = {}
    blocked = 0

    def one(q_start):
        nonlocal blocked
        q, start = q_start
        time.sleep(0.3)
        try:
            r = requests.get(LI, params={"keywords": q, "location": "Israel", "f_TPR": "r2592000", "start": start},
                             headers=H, timeout=15)
        except Exception:
            return []
        if r.status_code != 200:
            blocked += r.status_code in (429, 999, 403)
            return []
        out = []
        for li in BeautifulSoup(r.text, "html.parser").select("li"):
            c = li.select_one(".base-search-card__subtitle")
            if c:
                out.append(c.get_text(strip=True))
        return out

    work = [(q, s) for q in queries for s in range(0, 25 * pages, 25)]
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        for names in ex.map(one, work):
            for n in names:
                found.setdefault(js._company_key(n), n)
            if blocked > 6:
                break
    print(f"linkedin: {len(work)} requests, {len(found)} employers, blocked={blocked}", flush=True)
    return found


def known_keys(data: dict) -> set[str]:
    known = {js._company_key(c["name"]) for cos in config.ISRAELI_COMPANIES.values() for c in cos}
    known |= {js._company_key(b["company"]) for b in data["boards"]}
    for key, d in data["checked"].items():
        if (datetime.now() - datetime.strptime(d, "%Y-%m-%d")).days < js._RECHECK_DAYS:
            known.add(key)
    return known


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--queries", type=int, default=60)
    ap.add_argument("--pages", type=int, default=3)
    ap.add_argument("--no-linkedin", action="store_true")
    ap.add_argument("--names-file")
    ap.add_argument("--dry", action="store_true", help="collect and report, do not probe or write")
    a = ap.parse_args()

    names: dict[str, str] = {}
    if not a.no_linkedin:
        qs = list(dict.fromkeys(EXTRA_QUERIES + [q for f in FAMILIES for q in config.PRIMARY_QUERIES.get(f, [])]))[:a.queries]
        names.update(linkedin_employers(qs, a.pages))
    try:
        for j in json.load(open(os.path.join(config.DATA_DIR, "last_results.json"), encoding="utf-8"))["jobs"]:
            if j.get("company"):
                names.setdefault(js._company_key(j["company"]), j["company"])
    except Exception:
        pass
    if a.names_file:
        for line in open(a.names_file, encoding="utf-8"):
            if line.strip():
                names.setdefault(js._company_key(line.strip()), line.strip())

    data = js._load_discovered()
    known = known_keys(data)
    todo = {k: n for k, n in names.items()
            if k and k not in known and re.search(r"[A-Za-z]", n) and not re.search(r"[֐-׿]", n)
            and not js._AGENCY_WORDS.search(n) and n.lower() not in ("confidential", "stealth startup")}
    print(f"employers seen {len(names)}, unknown {len(todo)}", flush=True)
    if a.dry:
        print(sorted(todo.values())[:80])
        return

    def check(item):
        key, name = item
        for s in slugs(name, ""):
            for ats in js._BOARD_LISTS:
                hit = probe_api(ats, s)
                if hit and hit[0] > 0 and hit[1] > 0:
                    return key, {"company": name, "ats": ats, "id": s, "jobs": hit[0], "israel_jobs": hit[1]}
        return key, None

    new = []
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for i, (key, found) in enumerate(ex.map(check, list(todo.items())), 1):
            data["checked"][key] = TODAY
            if found and found["id"] not in js._BOARD_LISTS[found["ats"]]:
                data["boards"].append(found)
                js._BOARD_LISTS[found["ats"]].append(found["id"])
                new.append(found)
            if i % 50 == 0:
                print(f"  probed {i}/{len(todo)}, new boards {len(new)}", flush=True)
    fresh = js._load_discovered()           # merge, in case the server wrote meanwhile
    have = {(b["ats"], b["id"]) for b in fresh["boards"]}
    fresh["boards"] += [b for b in new if (b["ats"], b["id"]) not in have]
    fresh["checked"].update(data["checked"])
    with open(js._DISCOVERED_PATH, "w", encoding="utf-8") as f:
        json.dump(fresh, f, ensure_ascii=False, indent=1)
    print(f"\nNEW BOARDS: {len(new)}", flush=True)
    for b in sorted(new, key=lambda b: -b["israel_jobs"]):
        print(f"  {b['company']:32s} {b['ats']:16s} {b['id']:26s} jobs={b['jobs']:4d} israel={b['israel_jobs']}")


if __name__ == "__main__":
    main()
