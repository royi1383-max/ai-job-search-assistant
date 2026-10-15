"""Build a standalone, double-click-to-open HTML job board for one profile.

    python -m tools.make_html --profile data/profiles/nofar.json --out dist/jobs-nofar.html
    python -m tools.make_html --profile ... --from-results data/last_results.json   # re-score stored jobs, no search

The search runs here (all sources, wide categories, no relevance/years gating);
the HTML ranks and filters client-side. The profile owner's marks and
"new since last visit" live in the viewer's browser localStorage.
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from modules import matching  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE = os.path.join(ROOT, "tools", "job_board_template.html")
DESC_CHARS = 420


def _site(source: str, site_types: dict) -> str:
    for key, (_, _, sources) in site_types.items():
        if source in sources:
            return key
    return "other"


def _record(j: dict, profile: dict, site_types: dict) -> dict:
    title, desc = j.get("title", "") or "", j.get("description", "") or ""
    # feedback model deliberately None: another person's marks must not shape this score
    r = matching.score(j, profile, None)
    years = j.get("years_required")
    if years is None:
        years = matching.years_required(desc)
    skills = r["skills"]
    why = [r["role"][1], r["seniority"][1]]
    if skills[1]:
        why.append("כלים שמופיעים במשרה ובפרופיל: " + ", ".join(skills[1][:8]))
    company = j.get("company", "") or ""
    return {
        "id": j["id"], "title": title, "company": company or "חברה חסויה", "location": j.get("location", "") or "",
        "source": j.get("source", "") or "", "site": _site(j.get("source", ""), site_types), "url": j.get("url", ""),
        "date": j.get("date", "") or "", "first_seen": j.get("first_seen", "") or "",
        "desc": re.sub(r"\s+", " ", desc).strip()[:DESC_CHARS],
        "score": round(float(r["score"]), 2), "tier": matching.relevance_tier(title),
        "junior": matching.has_junior_marker(title) or (years is not None and years <= 1),
        "years": years, "anon": not company or "חסוי" in company or "confidential" in company.lower(),
        "why": why, "flags": r["flags"], "pos": r["positives"],
    }


def build(profile_path: str, out_path: str, from_results: str | None, board_title: str) -> int:
    profile = json.load(open(profile_path, encoding="utf-8"))
    from modules import job_search as js

    if from_results:
        jobs = json.load(open(from_results, encoding="utf-8"))["jobs"]
    else:
        cats = list(config.ROLE_CATEGORIES)               # wide on purpose: nothing is dropped
        queries = js.get_search_queries(cats, "")
        print(f"searching: {len(queries)} queries x {len(js.ALL_SOURCES)} sources", flush=True)
        jobs = js.search_jobs(queries, js.ALL_SOURCES, "center", "All Levels", cats)

    recs = [_record(j, profile, js._SITE_TYPES) for j in jobs if j.get("id") and j.get("url")]
    recs.sort(key=lambda r: (r["score"], r["first_seen"]), reverse=True)
    meta = {"id": re.sub(r"\W+", "-", os.path.basename(profile_path).split(".")[0]).strip("-") or "board",
            "title": board_title, "generated": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "note": "החיפוש רחב בכוונה, והמיון לפי ההתאמה אליך"}
    blob = json.dumps({"meta": meta, "jobs": recs}, ensure_ascii=False).replace("</", "<" + chr(92) + "/")
    html = open(TEMPLATE, encoding="utf-8").read().replace("__DATA__", blob)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"wrote {out_path}: {len(recs)} jobs, {os.path.getsize(out_path) // 1024} KB")
    return len(recs)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--from-results")
    ap.add_argument("--title", default="לוח משרות")
    a = ap.parse_args()
    build(a.profile, a.out, a.from_results, a.title)
