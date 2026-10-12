"""Find each company's hiring system by loading its career page in a real browser.

Static HTML (tools/discover_ats.py) misses most modern career pages because the
job list and the ATS widget are injected by JavaScript. Here Chrome renders the
page and we record every network request, link and iframe it produces, then
match them against known hiring-system signatures.

Usage: python -m tools.render_discover out.json [--sectors-skip A,B] [--only "Name1,Name2"]
Needs: pip install playwright, and Chrome installed (no browser download).
"""
import asyncio
import json
import re
import sys
from urllib.parse import urlparse

sys.path.insert(0, ".")
from config import ISRAELI_COMPANIES  # noqa: E402
from tools.discover_ats import PAGE_PATTERNS, PAGE_LITERAL, SKIP_SLUGS, TAG_KEYS, CAREER_PATHS  # noqa: E402

EXTRA_PATTERNS = {
    "comeet_api": (r"comeet\.co/careers-api/2\.0/company/([0-9A-F.]+)/positions[^\s\"']*?token=([0-9A-Fa-f]+)", "comeet.co/careers-api"),
    "comeet_embed": (r"comeet\.com/jobs/([A-Za-z0-9_-]+)/([0-9A-F.]+)", "comeet.com/jobs/"),
    "greenhouse_api": (r"boards-api\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)", "boards-api.greenhouse.io"),
    "lever_api": (r"api\.(?:eu\.)?lever\.co/v0/postings/([A-Za-z0-9_.-]+)", "lever.co/v0/postings"),
    "ashby_api": (r"api\.ashbyhq\.com/posting-api/job-board/([A-Za-z0-9_.%-]+)", "ashbyhq.com/posting-api"),
    "workday_api": (r"([A-Za-z0-9-]+)\.wd(\d+)\.myworkdayjobs\.com/wday/cxs/[^/]+/([A-Za-z0-9_-]+)", "/wday/cxs/"),
    "sf_odata": (r"([A-Za-z0-9.-]+)\.successfactors\.(?:com|eu)", "successfactors."),
    "radancy": (r"([A-Za-z0-9.-]+)\.tmpwebeng\.com|jobs\.([A-Za-z0-9.-]+)/search-jobs", "tmpwebeng.com"),
    "phenom": (r"phenompeople\.com|phenom\.com", "phenom"),
    "avature": (r"([A-Za-z0-9.-]+)\.avature\.net", "avature.net"),
    "hirist_jobs": (r"([A-Za-z0-9.-]+)\.jobs\.hr", "jobs.hr"),
    "greenhouse_embed": (r"boards\.greenhouse\.io/embed/job_board(?:/js)?\?for=([A-Za-z0-9_-]+)", "greenhouse.io/embed"),
}
SKIP_SECTORS = ("VC", "PropTech", "Climate", "FoodTech", "Space", "Legal")
CONCURRENCY = 6
PER_PAGE_TIMEOUT_MS = 18000


def detect(blob: str, low: str) -> dict:
    found = {}
    for ats, pat in PAGE_PATTERNS.items():
        if PAGE_LITERAL[ats] not in low:
            continue
        for m in re.finditer(pat, blob):
            g = m.groups() or (m.group(0),)
            if ats in ("greenhouse", "lever", "ashby", "smartrecruiters", "workable", "recruitee", "personio",
                       "breezy", "bamboohr", "teamtailor", "jobvite", "jazzhr") and g[0].lower() in SKIP_SLUGS:
                continue
            found.setdefault(ats, set()).add(tuple(x for x in g if x))
    for ats, (pat, lit) in EXTRA_PATTERNS.items():
        if lit not in low:
            continue
        for m in re.finditer(pat, blob):
            found.setdefault(ats, set()).add(tuple(x for x in m.groups() if x) or (lit,))
    return {k: sorted(v)[:4] for k, v in found.items()}


async def probe_company(browser, sem, co):
    name, url = co["name"], co.get("url", "")
    res = {"name": name, "sector": co["_sector"], "tried": [], "ats": {}, "hosts": [], "error": None}
    cands = ([co["career_url"]] if co.get("career_url") else []) + (
        [url.rstrip("/") + p for p in CAREER_PATHS[1:7]] if url else [])
    async with sem:
        ctx = await browser.new_context(user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"), locale="en-US")
        try:
            for cand in cands[:5]:
                page = await ctx.new_page()
                urls = []
                page.on("request", lambda r: urls.append(r.url))
                await page.route("**/*", lambda route: route.abort()
                                 if route.request.resource_type in ("image", "font", "media") else route.continue_())
                try:
                    resp = await page.goto(cand, wait_until="domcontentloaded", timeout=PER_PAGE_TIMEOUT_MS)
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8000)
                    except Exception:
                        pass
                    if not resp or resp.status >= 400:
                        await page.close()
                        continue
                    html = await page.content()
                    links = await page.eval_on_selector_all(
                        "a[href],iframe[src],script[src]",
                        "els => els.map(e => e.href || e.src || '')")
                except Exception:
                    await page.close()
                    continue
                await page.close()
                res["tried"].append(cand)
                blob = "\n".join(urls + links) + "\n" + html
                found = detect(blob, blob.lower())
                host = urlparse(url).netloc.replace("www.", "")
                res["hosts"] = sorted({urlparse(u).netloc for u in urls
                                       if urlparse(u).netloc and host not in urlparse(u).netloc})[:0]
                if found:
                    res["ats"] = found
                    break
        except Exception as e:
            res["error"] = str(e)[:100]
        finally:
            await ctx.close()
    return res


async def main():
    from playwright.async_api import async_playwright
    out = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "render_out.json"
    skip = set(SKIP_SECTORS)
    if "--sectors-skip" in sys.argv:
        skip |= set(sys.argv[sys.argv.index("--sectors-skip") + 1].split(","))
    only = set(sys.argv[sys.argv.index("--only") + 1].split(",")) if "--only" in sys.argv else None
    todo = []
    for sector, cos in ISRAELI_COMPANIES.items():
        if any(k in sector for k in skip):
            continue
        for co in cos:
            if only and co["name"] not in only:
                continue
            if not only and any(co.get(k) for k in TAG_KEYS):
                continue
            todo.append({**co, "_sector": sector})
    if "--extra" in sys.argv:
        for co in json.load(open(sys.argv[sys.argv.index("--extra") + 1], encoding="utf-8")):
            todo.append({**co, "_sector": co.get("_sector", "extra")})
    print(f"rendering {len(todo)} companies...", flush=True)
    sem = asyncio.Semaphore(CONCURRENCY)
    results = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True)
        tasks = [asyncio.create_task(probe_company(browser, sem, co)) for co in todo]
        for i, t in enumerate(asyncio.as_completed(tasks), 1):
            results.append(await t)
            if i % 20 == 0:
                print(f"  {i}/{len(todo)}", flush=True)
                json.dump(results, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        await browser.close()
    json.dump(results, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", out)


if __name__ == "__main__":
    asyncio.run(main())
