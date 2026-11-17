"""Background job refresh, so opening the app shows fresh results without searching.

While the server runs, a daemon thread re-runs the user's last search every
REFRESH_EVERY_H hours and stores the result in data/last_results.json. The Job
Search page loads that file on open and marks what is new since the last visit.
Settings used are the ones from the last manual search (or sensible defaults).
"""
import json
import os
import threading
import time
from datetime import datetime

import streamlit as st

from config import DATA_DIR, PROFILE_PATH

SETTINGS_PATH = os.path.join(DATA_DIR, "search_settings.json")
RESULTS_PATH = os.path.join(DATA_DIR, "last_results.json")
SEEN_PATH = os.path.join(DATA_DIR, "seen_job_ids.json")
RUNNING_FLAG = os.path.join(DATA_DIR, "refresh_running.flag")

REFRESH_EVERY_H = 3
STARTUP_DELAY_S = 90
CHECK_EVERY_S = 600
MAX_SEEN = 20000

DEFAULT_SETTINGS = {
    "categories": ["📊 Data & Analytics", "💼 Business & Operations", "🧭 Consulting", "🌱 Junior Finance & Investment"],
    "exp_level": "Mid (2-5 שנים)",
    "sources": None,          # None = every source
    "custom_role": "",
}

_run_lock = threading.Lock()


def _read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write(path, data):
    """Atomic write that survives Windows file locks (OneDrive sync, a concurrent refresh):
    unique temp name per writer, retry the replace, and fall back to a direct write."""
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    for attempt in range(8):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.25 * (attempt + 1))
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def load_settings() -> dict:
    return {**DEFAULT_SETTINGS, **_read(SETTINGS_PATH, {})}


def save_settings(categories, exp_level, sources, custom_role) -> None:
    _write(SETTINGS_PATH, {"categories": list(categories), "exp_level": exp_level,
                           "sources": list(sources), "custom_role": custom_role or ""})


def save_results(jobs: list[dict], auto: bool) -> None:
    clean = [{k: v for k, v in j.items() if not k.startswith("_")} for j in jobs]
    _write(RESULTS_PATH, {"ts": datetime.now().isoformat(timespec="seconds"), "auto": auto, "jobs": clean})


def load_results():
    """-> {"ts", "auto", "jobs"} or None"""
    data = _read(RESULTS_PATH, None)
    return data if data and data.get("jobs") is not None else None


def age_hours(ts: str) -> float:
    return (datetime.now() - datetime.fromisoformat(ts)).total_seconds() / 3600


VISIT_WINDOW_MIN = 30


def mark_new(job_ids: list[str], ckeys: dict | None = None) -> set[str]:
    """Ids not seen on an earlier visit; remembers all ids shown.

    A "visit" lasts VISIT_WINDOW_MIN minutes from the last page load, so a
    browser refresh keeps the NEW tags instead of clearing them. The very
    first run has nothing to compare with, so nothing is flagged new."""
    state = _read(SEEN_PATH, None)
    if isinstance(state, list) or state is None:       # legacy / first run
        state = {"ids": state or [], "visit_ts": None, "new": [], "first": state is None}
    prev = set(state["ids"])
    now = datetime.now()
    same_visit = (state.get("visit_ts") and
                  (now - datetime.fromisoformat(state["visit_ts"])).total_seconds() < VISIT_WINDOW_MIN * 60)
    ckeys = ckeys or {}
    # seen by id, or seen as the same company+title under another id (re-posted listings)
    fresh = set() if state.get("first") else {i for i in job_ids if i not in prev and ckeys.get(i) not in prev}
    new = (set(state.get("new", [])) | fresh) if same_visit else fresh
    _write(SEEN_PATH, {"ids": list(prev | set(job_ids) | {k for k in ckeys.values() if k})[-MAX_SEEN:], "visit_ts": now.isoformat(timespec="seconds"),
                       "new": list(new), "first": False})
    return new


def is_running() -> bool:
    """A refresh is in progress (flag younger than 40 minutes, so a crash cannot leave it stuck)."""
    try:
        return time.time() - os.path.getmtime(RUNNING_FLAG) < 40 * 60
    except OSError:
        return False


def refresh_now() -> int:
    """Run the saved search and store the result. Returns the number of jobs."""
    if not _run_lock.acquire(blocking=False):
        return 0
    if is_running():        # another process (the scheduled task or the server) is mid-refresh
        _run_lock.release()
        return 0
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        open(RUNNING_FLAG, "w").close()
        from modules import job_search as js
        s = load_settings()
        profile = _read(PROFILE_PATH, {})
        queries = js.get_search_queries(s["categories"], s["custom_role"])
        sources = s["sources"] or js.DEFAULT_SOURCES
        jobs = js.search_jobs(queries, sources, "center", s["exp_level"], s["categories"])
        for j in jobs:
            j["match"] = js.score_job(j, profile)
        jobs.sort(key=js._freshness_key, reverse=True)
        save_results(jobs, auto=True)
        try:
            from modules import notify
            notify.send_digest(jobs, profile)
        except Exception:
            pass          # a mail problem must never cost the refresh
        return len(jobs)
    finally:
        try:
            os.remove(RUNNING_FLAG)
        except OSError:
            pass
        _run_lock.release()


def _loop():
    time.sleep(STARTUP_DELAY_S)
    while True:
        try:
            cur = load_results()
            if cur is None or age_hours(cur["ts"]) >= REFRESH_EVERY_H:
                refresh_now()
        except Exception:
            pass
        time.sleep(CHECK_EVERY_S)


@st.cache_resource
def start() -> bool:
    """Start the refresh thread once per server process."""
    if os.environ.get("JOBAI_EXTERNAL_REFRESH"):       # the launcher process refreshes instead
        return False
    threading.Thread(target=_loop, name="job-auto-refresh", daemon=True).start()
    return True
