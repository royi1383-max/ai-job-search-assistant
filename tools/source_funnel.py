"""Per-source funnel: how many jobs each source returns and how many survive each filter.

    python tools/source_funnel.py [Source ...]      (default: every source in the saved settings)

Columns: fetched -> location+experience -> categories -> still "new" (first seen within a week).
A source stuck at 0 in some column shows exactly where it is being cut.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")

import logging
logging.disable(logging.WARNING)

from modules import job_search as js
from modules.auto_refresh import load_settings

stage: dict = {}


def tap(name, fn, key, size):
    def wrapper(jobs, *a, **kw):
        out = fn(jobs, *a, **kw)
        stage[key] = stage.get(key, 0) + size(jobs, out)
        return out
    return wrapper


js._filter_by_location = tap("loc", js._filter_by_location, "fetched", lambda i, o: len(i))
js._cross_source_dedup = tap("dedup", js._cross_source_dedup, "located", lambda i, o: len(i))
js._filter_by_first_seen = tap("seen", js._filter_by_first_seen, "categorised", lambda i, o: len(i))

s = load_settings()
queries = js.get_search_queries(s["categories"], s["custom_role"])
names = sys.argv[1:] or s["sources"]
print(f"{'source':<18}{'fetched':>8}{'located':>9}{'in category':>13}{'new':>6}")
for name in names:
    stage.clear()
    final = js.search_jobs(queries, [name], "center", s["exp_level"], s["categories"])
    print(f"{name:<18}{stage.get('fetched', 0):>8}{stage.get('located', 0):>9}{stage.get('categorised', 0):>13}{len(final):>6}", flush=True)
