"""One-time interactive login to a job site for the scraper.

Run:  python -m tools.site_login hiremetech
A Chrome window opens on a dedicated profile (data/browser_profile/<site>).
Log in yourself in that window, then close it. The scraper later opens the
same profile headless, so it stays logged in without ever seeing your password.
The profile folder holds your session cookie - it is git-ignored; don't share it.
"""
import asyncio
import os
import sys

sys.path.insert(0, ".")
from config import DATA_DIR  # noqa: E402

LOGIN_CHECK = {"hiremetech": "/api/auth/me"}   # returns 200 once logged in
SITES = {"hiremetech": "https://hiremetech.com/he-il/", "hireme": "https://www.hire-me.co.il/he"}


def profile_dir(site: str) -> str:
    return os.path.join(DATA_DIR, "browser_profile", site)


async def main(site: str):
    from playwright.async_api import async_playwright
    PROFILE_DIR, URL = profile_dir(site), SITES[site]
    os.makedirs(PROFILE_DIR, exist_ok=True)
    async with async_playwright() as pw:
        # look like a normal Chrome: Google blocks sign-in in windows flagged as automated
        ctx = await pw.chromium.launch_persistent_context(
            PROFILE_DIR, channel="chrome", headless=False, viewport={"width": 1200, "height": 850},
            ignore_default_args=["--enable-automation"], args=["--disable-blink-features=AutomationControlled"])
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(URL)
        print(f"Log in to {site} in the opened window (it closes by itself once you are in).", flush=True)
        closed = asyncio.Event()
        ctx.on("close", lambda *_: closed.set())
        check = LOGIN_CHECK.get(site)
        deadline = asyncio.get_event_loop().time() + 20 * 60
        ok = False
        while not closed.is_set() and asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(3)
            if check:
                try:
                    status = await page.evaluate("async u => (await fetch(u, {credentials:'include'})).status", check)
                except Exception:
                    continue
                if status == 200:
                    ok = True
                    await asyncio.sleep(3)
                    break
        if not closed.is_set():
            await ctx.close()
    print("LOGGED_IN" if ok else "closed without detected login", "| profile:", PROFILE_DIR)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "hiremetech"))
