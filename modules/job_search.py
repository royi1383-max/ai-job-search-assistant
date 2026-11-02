import re
import json
import os
import hashlib
import time
import html as _html
import concurrent.futures
import requests
import streamlit as st
from datetime import datetime, timedelta
from modules import matching, auto_refresh
from config import (
    JOB_SEARCH_CACHE_TTL, DATA_DIR, APPLICATIONS_PATH,
    ROLE_CATEGORIES, PRIMARY_QUERIES, MATCH_KEYWORDS,
    PRIMARY_QUERIES_HE, MATCH_KEYWORDS_HE, CATEGORY_EXCLUDE_KEYWORDS,
    EXPERIENCE_LEVELS, EXPERIENCE_EXCLUDE,
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

def _stable_hash(s: str) -> str:
    """Deterministic id fragment. Python's builtin hash() is randomized per
    process (PYTHONHASHSEED) — using it for job ids meant every server
    restart produced a different id for the exact same listing, which broke
    first-seen tracking (every restart looked like a brand-new job)."""
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:12]


SOURCE_COLORS = {
    "Greenhouse": "#22c55e",
    "Lever":      "#a855f7",
    "AllJobs":    "#f59e0b",
    "Drushim":    "#3b82f6",
    "LinkedIn":   "#0a66c2",
    "Career Page":"#e11d48",
    "SmartRecruiters": "#00b074",
    "JobMaster":  "#d946ef",
    "GotFriends": "#0ea5e9",
    "Nisha":      "#14b8a6",
    "Manpower":   "#e11d48",
    "Experis":    "#9f1239",
    "IAI":        "#1d4ed8",
    "VC Portfolio": "#be185d",
    "Comeet":     "#f97316",
    "Ashby":      "#7c3aed",
    "Workday":    "#0073e6",
    "Amazon":     "#ff9900",
    "HireMe":     "#14b8a6",
    "Workable":   "#0056f2",
    "Adam Total": "#0891b2",
    "BambooHR":   "#84bd00",
}

CENTER_CITIES = [
    "tel aviv", "תל אביב", "tlv",
    "givatayim", "גבעתיים",
    "ramat gan", "רמת גן",
    "petah tikva", "פתח תקווה", "petach tikva", "petah tiqwa",
    "herzliya", "הרצליה", "herzlia", "herzliyya",
    "holon", "חולון",
    "bat yam", "בת ים",
    "bnei brak", "בני ברק", "bnai brak",
    "givat shmuel", "גבעת שמואל",
    "azrieli", "azriel",          # landmarks that appear as locations
    "tel-aviv",                   # hyphenated variant
    "jaffa", "יפו", "yafo",        # Tel Aviv-Yafo alias
    "גוש דן",                       # region name used by Manpower in place of a city
]

_LOCATION_ALIASES = {
    "center": CENTER_CITIES,
    "tel aviv": ["tel aviv", "tlv", "תל אביב"],
    "remote": ["remote", "anywhere", "worldwide", "global", "fully remote",
               "work from home", "wfh"],
    "herzliya": ["herzliya", "herzlia", "herzliyya", "הרצליה"],
    "ra'anana": ["ra'anana", "raanana", "רעננה"],
    "haifa": ["haifa", "חיפה", "kirya", "tirat carmel", "krayot"],
    "jerusalem": ["jerusalem", "ירושלים", "har hotzvim"],
    "beer sheva": ["beer sheva", "be'er sheva", "beersheba", "באר שבע"],
}


# ── Location filter ───────────────────────────────────────────────────────────

# Boards (Drushim especially) list a dozen cities in the location field to look broad, while the
# title names the real one ("... באור יהודה"). A city named in the title that is outside the
# center region decides the job's location, unless the title also names a center city.
_OFF_CENTER_CITIES = [
    "אור יהודה", "or yehuda", "יהוד", "yehud", "ראשון לציון", "rishon", "רחובות", "rehovot", "אשדוד", "ashdod",
    "אשקלון", "ashkelon", "נתניה", "netanya", "כפר סבא", "kfar saba", "רעננה", "raanana", "ra'anana",
    "הוד השרון", "hod hasharon", "ראש העין", "rosh haayin", "rosh ha'ayin", "לוד", "רמלה", "ramla", "מודיעין", "modiin",
    "חיפה", "haifa", "ירושלים", "jerusalem", "באר שבע", "beer sheva", "beersheba", "נס ציונה", "nes ziona",
    "יבנה", "yavne", "קריית אונו", "kiryat ono", "חדרה", "hadera", "קיסריה", "caesarea", "אילת", "eilat",
    "עפולה", "afula", "נצרת", "nazareth", "טבריה", "tiberias", "קריית גת", "kiryat gat", "קריית שמונה",
    "נתב\"ג", "airport city", "שוהם", "shoham", "גדרה", "gedera", "זכרון יעקב", "zichron", "פרדס חנה", "בנימינה",
    "כרמיאל", "karmiel", "עכו", "acre", "נהריה", "nahariya", "דימונה", "dimona", "אופקים", "ofakim", "שדרות", "sderot",
]
_OFF_CENTER_RE = re.compile(
    "|".join(f"(?<![א-תa-z])[בלמהו]?{re.escape(c)}(?![א-תa-z])" for c in _OFF_CENTER_CITIES), re.I)


def title_city_off_center(title: str) -> bool:
    t = (title or "").lower()
    if any(c in t for c in CENTER_CITIES):
        return False
    return bool(_OFF_CENTER_RE.search(t))


def job_city_off_center(job: dict) -> bool:
    """Title names an off-center city, or (when the location field is a spammy list of 3+ cities
    or empty) the company intro in the description names one: the company's base is where such
    roles (headquarters functions) usually sit. A single clear location field is trusted."""
    if title_city_off_center(job.get("title", "")):
        return True
    loc = job.get("location") or ""
    if len([x for x in re.split(r"[,|/]", loc) if x.strip()]) >= 3 or not loc.strip():
        intro = (job.get("description") or "")[:400].lower()
        if intro and not any(c in intro for c in CENTER_CITIES) and _OFF_CENTER_RE.search(intro):
            return True
    return False


def _filter_by_location(jobs: list[dict], location: str) -> list[dict]:
    if not location or location.lower() in ("", "all israel", "all"):
        return jobs
    loc_lower = location.lower().strip()
    allowed = _LOCATION_ALIASES.get(loc_lower, [loc_lower])
    result = []
    for j in jobs:
        job_loc = (j.get("location") or "").lower()
        if loc_lower == "center" and job_city_off_center(j):
            continue
        if not job_loc or any(a in job_loc for a in allowed):
            result.append(j)
    return result


# ── Experience filter (for Greenhouse/Lever which don't have URL params) ─────

def _filter_by_experience(jobs: list[dict], exp_level: str) -> list[dict]:
    exclude = EXPERIENCE_EXCLUDE.get(exp_level, [])
    if not exclude:
        return jobs
    out = []
    for j in jobs:
        title = j.get("title", "").lower()
        if not any(w in title for w in exclude):
            out.append(j)
    return out


# ── Date filter ──────────────────────────────────────────────────────────────

import re as _re

def _parse_date_str(s: str) -> str:
    """Convert various date formats to YYYY-MM-DD, or '' if unparseable."""
    s = s.strip()
    if not s:
        return ""
    today = datetime.now()
    # ISO / already clean
    try:
        datetime.strptime(s[:10], "%Y-%m-%d")
        return s[:10]
    except ValueError:
        pass
    # DD/MM/YYYY
    try:
        return datetime.strptime(s, "%d/%m/%Y").strftime("%Y-%m-%d")
    except ValueError:
        pass
    sl = s.lower()
    # Numeric relative, Hebrew or English — MUST be checked before the plain
    # "ago"/"שעה" catch-alls below, which would otherwise swallow "3 days ago"
    # / "לפני 3 ימים" and collapse every relative date to today regardless of N.
    m = _re.search(r'לפני\s+(\d+)\s+שבוע', s) or _re.search(r'(\d+)\s*weeks?\s*ago', sl)
    if m:
        return (today - timedelta(weeks=int(m.group(1)))).strftime("%Y-%m-%d")
    # AllJobs shows bare "3 ימים" (no "לפני").
    m = _re.search(r'לפני\s+(\d+)\s+ימי?', s) or _re.search(r'(\d+)\s*days?\s*ago', sl) \
        or _re.fullmatch(r'(\d+)\s*ימים?', s)
    if m:
        return (today - timedelta(days=int(m.group(1)))).strftime("%Y-%m-%d")
    if "היום" in s or "שעה" in s or "שעות" in s or "דקה" in s or "דקות" in s or "hour" in sl or "minute" in sl or "today" in sl:
        return today.strftime("%Y-%m-%d")
    if "אתמול" in s or "yesterday" in sl:
        return (today - timedelta(days=1)).strftime("%Y-%m-%d")
    if "שבוע" in s or "week" in sl:
        return (today - timedelta(days=7)).strftime("%Y-%m-%d")
    return ""


# ── First-seen tracking ─────────────────────────────────────────────────────
# Some boards (mainly the scraped Israeli sites) bump their own displayed
# "posted" date on a rolling basis regardless of when the listing actually
# went up, so job["date"] there isn't trustworthy as a freshness signal. This
# tracks, per job id, the date WE first observed the listing — independent of
# whatever the source claims — and survives across searches via a small
# local JSON file.
_FIRST_SEEN_PATH = os.path.join(DATA_DIR, "job_first_seen.json")


def _load_first_seen() -> dict:
    if os.path.exists(_FIRST_SEEN_PATH):
        try:
            with open(_FIRST_SEEN_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_first_seen(data: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(_FIRST_SEEN_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)


_SOURCE_PRIORITY = {name: i for i, name in enumerate([
    "Greenhouse", "Lever", "SmartRecruiters", "Comeet", "Ashby", "Workday", "Amazon", "Workable",
    "BambooHR", "AllJobs", "JobMaster", "Drushim", "Adam Total", "LinkedIn", "HireMe", "GotFriends", "Nisha", "Manpower", "Experis", "IAI", "VC Portfolio",
])}


_COMPANY_NOISE = {
    "בעמ", "ltd", "limited", "inc", "llc", "corp", "corporation", "co", "group",
    "קבוצת", "קבוצה", "חברת", "technologies", "technology", "tech", "טכנולוגיות", "ביטוח", "בנק", "גרופ", "insurance", "finance", "and",
    "israel", "ישראל", "ופיננסים", "the",
}


def _norm_text(s: str) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"[^\w\s]", "", s)
    return re.sub(r"\s+", " ", s)


def _base_key(name: str) -> str:
    return "".join(t for t in _norm_text(name).split() if t not in _COMPANY_NOISE)


_COMPANY_ALIASES: dict[str, str] | None = None


def _company_aliases() -> dict[str, str]:
    """Hebrew spelling -> English key, from the company DB's `he` field, so
    "בנק לאומי" on AllJobs and "Bank Leumi" on LinkedIn dedupe as one employer."""
    global _COMPANY_ALIASES
    if _COMPANY_ALIASES is None:
        from config import ISRAELI_COMPANIES
        aliases: dict[str, str] = {}
        for cos in ISRAELI_COMPANIES.values():
            for co in cos:
                en, he = _base_key(co["name"]), _base_key(co.get("he") or "")
                if en and he and he != en and len(he) >= 3:
                    aliases[he] = en
        _COMPANY_ALIASES = aliases
    return _COMPANY_ALIASES


def _company_key(name: str) -> str:
    """Boards spell the same employer differently ("Hello Heart"/"Helloheart",
    "X בע"מ"/"X", Hebrew vs English): drop legal/filler words and spaces, then
    map known Hebrew names to their English key."""
    aliases = _company_aliases()
    # mixed-language names ("Clal Insurance & Finance - כלל ביטוח ופיננסים"): try each part
    parts = [p for p in re.split(r"\s[-|/–]\s|\s[-|/–]|[-|/–]\s", name or "") if p.strip()] or [name or ""]
    keys = [_base_key(p) for p in parts]
    for k in keys:
        if k in aliases:
            return aliases[k]
    return keys[0] if keys else ""


# Recruitment agencies hide the client: "Data Analyst בחברת סטארט-אפ" on their own site is
# "Data Analyst" when the same agency re-posts it on LinkedIn or AllJobs.
_AGENCY_KEYS = {"gotfriends", "nisha", "נישה", "גוטפרנדס", "manpower", "מנפאואר", "experis", "אקספריס"}
_CLIENT_DESCRIPTOR = re.compile(r"\s+ב(?:חברת|חברה|חברות|ארגון|בנק|קבוצת|סטארט|סטרטאפ|מוסד|עסק)\S*.*$")


def _job_dedup_key(job: dict) -> tuple:
    title = _norm_text(job.get("title"))
    company = _company_key(job.get("company"))
    if company in _AGENCY_KEYS:
        title = _norm_text(_CLIENT_DESCRIPTOR.sub("", job.get("title") or ""))
    if company:
        return (company, title)
    # Anonymous listing (agency / confidential): same generic title in a
    # different city is a different job, so keep the first city in the key.
    city = re.split(r"[,|]", job.get("location") or "")[0].strip().lower()
    return ("", title, city)


def _cross_source_dedup(jobs: list[dict]) -> list[dict]:
    """Same job often gets posted on the company's own board (Greenhouse/Lever/...)
    AND scraped again via LinkedIn/AllJobs/etc. Collapse those into one listing,
    keeping whichever copy we actually saw first (per the first-seen store), and
    falling back to source reliability when both copies are brand new."""
    first_seen_store = _load_first_seen()
    groups: dict[tuple, list[dict]] = {}
    for j in jobs:
        groups.setdefault(_job_dedup_key(j), []).append(j)

    # An anonymous copy of a *specific* title (long enough not to be a generic
    # "Data Analyst") folds into the named company's copy of the same title.
    named_by_title: dict[str, tuple] = {}
    for key in groups:
        if key[0]:
            named_by_title.setdefault(key[1], key)
    for key in [k for k in groups if not k[0] and len(k[1]) >= 25]:
        target = named_by_title.get(key[1])
        if target:
            groups[target].extend(groups.pop(key))

    def rank(j: dict):
        prior = first_seen_store.get(str(j.get("id", ""))) or first_seen_store.get(_content_key(j))
        if prior:
            return (0, prior)
        return (1, _SOURCE_PRIORITY.get(j.get("source", ""), 99))

    keep = set()
    for key, group in groups.items():
        winner = group[0] if len(group) == 1 else min(group, key=rank)
        keep.add(id(winner))
        if key[0] in _AGENCY_KEYS:
            keep.update(id(j) for j in group if j.get("source") == winner.get("source"))

    return [j for j in jobs if id(j) in keep]


def _content_key(job: dict) -> str:
    """Identity of a listing by what it is (company + title, or title + city when anonymous),
    not by the source's id. Boards that re-post the same role under a new id every few days
    (HireMe recruiters especially) would otherwise look brand new each time."""
    return "ck_" + _stable_hash("|".join(_job_dedup_key(job)))


def _tag_first_seen(jobs: list[dict]) -> list[dict]:
    """first_seen = the earliest date we saw this id OR this same company+title under any id."""
    seen = _load_first_seen()
    today = datetime.now().strftime("%Y-%m-%d")
    changed = False
    for j in jobs:
        jid = str(j.get("id", ""))
        ck = _content_key(j)
        day = seen.get(jid) or seen.get(ck) or today
        if jid not in seen:
            seen[jid] = day
            changed = True
        if ck not in seen:
            seen[ck] = day
            changed = True
        j["first_seen"] = day
        j["ckey"] = ck
    if changed:
        _save_first_seen(seen)
    return jobs


# How long a listing stays eligible after WE first saw it. Once a job crosses
# this age it is dropped for good: the first-seen store keeps its original
# date forever, so the job stays filtered out on every later search even
# though it may still be live on the source board.
FIRST_SEEN_MAX_AGE_DAYS = 7


def _iso_or_empty(d) -> str:
    """Normalize a value to a sortable YYYY-MM-DD, or "" if it isn't one.
    Guards the sort against corrupt store entries, which would otherwise
    string-compare above every real date."""
    d = (d or "").strip()
    try:
        datetime.strptime(d, "%Y-%m-%d")
        return d
    except ValueError:
        return ""


def _freshness_key(j: dict) -> tuple:
    """Newest first_seen first; source posted-date breaks ties within a day."""
    return (_iso_or_empty(j.get("first_seen")), _iso_or_empty(j.get("date")))


def _filter_by_first_seen(jobs: list[dict], days: int = FIRST_SEEN_MAX_AGE_DAYS) -> list[dict]:
    """Drop listings we first observed more than `days` days ago.

    Applied after _tag_first_seen(), so every job carries a first_seen date.
    This is deliberately independent of the source's own "posted" date, which
    several Israeli boards bump on a rolling basis (see _tag_first_seen)."""
    cutoff = datetime.now() - timedelta(days=days)
    result = []
    for j in jobs:
        fs = j.get("first_seen") or ""
        if not fs:
            result.append(j)  # never tagged → keep, _tag_first_seen will date it
            continue
        try:
            if datetime.strptime(fs, "%Y-%m-%d") >= cutoff:
                result.append(j)
        except ValueError:
            result.append(j)
    return result


def _filter_by_date(jobs: list[dict], days: int = 7) -> list[dict]:
    """Keep only jobs posted in the last `days` days. Jobs with no date pass through."""
    cutoff = datetime.now() - timedelta(days=days)
    result = []
    for j in jobs:
        date_str = _parse_date_str(j.get("date") or "")
        if not date_str:
            result.append(j)  # unknown date → keep
            continue
        try:
            if datetime.strptime(date_str, "%Y-%m-%d") >= cutoff:
                result.append(j)
        except ValueError:
            result.append(j)
    return result


# ── Category post-filter ──────────────────────────────────────────────────────

# Hebrew job titles use inconsistent gender-suffix notation ("אנליסט/ית",
# "אנליסט.ית", "אנליסטית") and final-letter (sofit) forms shift when a suffix
# is attached (e.g. "כלכלן" -> "כלכלנ.ית"). Plain substring matching (used for
# the English keywords) misses these, so Hebrew keywords are matched via a
# normalized, suffix-tolerant regex instead: each word-stem may appear
# anywhere in the title (order-independent, to also catch compound titles
# like "אנליסט/ית מומחה/ית אשראי"), with an optional trailing suffix.
_HE_SOFIT_MAP = str.maketrans("ךםןףץ", "כמנפצ")
_he_pattern_cache: dict[str, re.Pattern] = {}


def _normalize_he(s: str) -> str:
    return s.translate(_HE_SOFIT_MAP)


def _he_keyword_pattern(phrase: str) -> re.Pattern:
    if phrase not in _he_pattern_cache:
        words = _normalize_he(phrase).split(" ")
        lookaheads = "".join(f"(?=.*{re.escape(w)}\\S{{0,3}})" for w in words)
        _he_pattern_cache[phrase] = re.compile(lookaheads)
    return _he_pattern_cache[phrase]


JUNIOR_FINANCE = "🌱 Junior Finance & Investment"
# extra per-category test beyond the title keywords (needs the job's description)
CATEGORY_PREDICATES = {JUNIOR_FINANCE: matching.passes_relevance}


_extra_cache: dict = {"stamp": None, "titles": []}


def _extra_titles() -> list[str]:
    """Titles the candidate added by hand (profile.json "extra_titles"): searched for and always kept."""
    try:
        from config import PROFILE_PATH
        stamp = os.path.getmtime(PROFILE_PATH)
        if _extra_cache["stamp"] != stamp:
            with open(PROFILE_PATH, encoding="utf-8") as f:
                titles = json.load(f).get("extra_titles") or []
            _extra_cache.update(stamp=stamp, titles=[t.strip() for t in titles if t and t.strip()])
        return _extra_cache["titles"]
    except Exception:
        return []


def add_extra_title(title: str) -> None:
    from config import PROFILE_PATH
    with open(PROFILE_PATH, encoding="utf-8") as f:
        prof = json.load(f)
    titles = prof.get("extra_titles") or []
    if title.strip() and title.strip().lower() not in [t.lower() for t in titles]:
        titles.append(title.strip())
    prof["extra_titles"] = titles
    with open(PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(prof, f, ensure_ascii=False, indent=2)
    st.session_state.profile = prof


def set_extra_titles(titles: list[str]) -> None:
    from config import PROFILE_PATH
    with open(PROFILE_PATH, encoding="utf-8") as f:
        prof = json.load(f)
    prof["extra_titles"] = titles
    with open(PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(prof, f, ensure_ascii=False, indent=2)
    st.session_state.profile = prof


def _add_extra_cb() -> None:
    t = _title_from_input(st.session_state.get("extra_title_input", ""))
    st.session_state.extra_title_input = ""
    st.session_state.extra_title_msg = ("ok", t) if t else ("err", "")
    if t:
        add_extra_title(t)


def _title_from_input(text: str) -> str:
    """A LinkedIn job link becomes that posting's title; anything else is taken as the title itself."""
    text = (text or "").strip()
    m = re.search(r"linkedin\.com/jobs/(?:view|collections)[^\s]*?(\d{8,})", text) or re.search(r"currentJobId=(\d{8,})", text)
    if not m:
        return text
    try:
        from bs4 import BeautifulSoup
        r = requests.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}", headers=HEADERS, timeout=10)
        el = BeautifulSoup(r.text, "html.parser").select_one("h2.top-card-layout__title, .topcard__title")
        return el.get_text(strip=True) if el else ""
    except Exception:
        return ""


def _matches_categories(job: dict, selected_categories: list[str]) -> bool:
    """Return True if job title contains at least one keyword from any selected category."""
    if not selected_categories:
        return True
    title = job.get("title", "").lower()
    if any(x.lower() in title for x in _extra_titles()):
        return True
    title_he = _normalize_he(job.get("title", ""))
    for cat in selected_categories:
        if any(ex in title for ex in CATEGORY_EXCLUDE_KEYWORDS.get(cat, [])):
            continue
        keyword_hit = (any(kw in title for kw in MATCH_KEYWORDS.get(cat, []))
                       or any(_he_keyword_pattern(kw).search(title_he) for kw in MATCH_KEYWORDS_HE.get(cat, [])))
        if keyword_hit and CATEGORY_PREDICATES.get(cat, lambda j: True)(job):
            return True
    return False


# ── Build broad query list ────────────────────────────────────────────────────

def get_search_queries(selected_categories: list[str], custom: str = "") -> list[str]:
    """Return a deduplicated list of broad search queries for the selected categories."""
    queries = []
    for cat in selected_categories:
        queries.extend(PRIMARY_QUERIES.get(cat, []))
        queries.extend(PRIMARY_QUERIES_HE.get(cat, []))
    if custom.strip():
        queries.append(custom.strip())
    queries.extend(_extra_titles())
    return list(dict.fromkeys(queries))


# ── Greenhouse public API ─────────────────────────────────────────────────────

# Only boards confirmed live (tested 2026-07). Others return 404, or resolve
# to an unrelated company squatting the same slug (verified by checking actual
# job content/locations, not just HTTP 200 — e.g. "orca", "bcg", "iai", "corp"
# all 200'd but were unrelated companies and were excluded).
GREENHOUSE_BOARDS = [
    # Israeli tech / SaaS
    "nice", "taboola", "appsflyer", "similarweb", "axonius", "pendo",
    "lightricks", "myheritage", "cybereason",  # "sisense"/"sealights" removed: 404 as of 2026-10 (Sisense moved to Ashby)
    "riskified", "transmitsecurity", "catonetworks", "innovid",
    "jfrog", "liveperson", "optimove", "bigid", "yotpo", "forter",
    "orioninnovation", "bringg", "torq", "doubleverify",
    "connecteam", "orcasecurity", "openweb", "descope",
    "via", "tomorrow", "helloheart", "datarails", "fireblocks",
    "electreon", "perionnetworkltd", "playtikaltd",
    "armissecurity", "gongio", "wizinc", "zestyai",
    "nanit", "augury",
    # Israeli-founded, global
    "wolt", "payoneer", "melio", "pagaya",
    # Global companies with large Israel R&D
    "samsara", "commvault",  # "unity3d" removed: 404 as of 2026-10
    # Added 2026-08 company-DB expansion (verified live, tested 2026-08)
    "oasissecurity", "apiiro", "sweetsecurity", "lightrun", "saltsecurity",
    "khealthcareers", "vim",
    # Added 2026-09 source expansion (verified live + Israel-located jobs, tested 2026-09)
    "aidocmedical", "guardz", "capitolis", "safebreach",
]


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_greenhouse(board: str) -> list[dict]:
    """Fetch ALL jobs from one Greenhouse board (cached by board only — no query duplication)."""
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    try:
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return []
        data = r.json().get("jobs", [])
        results = []
        for job in data:
            title    = job.get("title", "")
            location = (job.get("location") or {}).get("name", "")
            content  = job.get("content", "")
            results.append({
                "id": f"gh_{board}_{job.get('id')}",
                "title": title,
                "company": board.replace("-", " ").title(),
                "location": location,
                "source": "Greenhouse",
                "url": job.get("absolute_url", ""),
                "description": _strip_html(content)[:1500],
                "date": job.get("updated_at", "")[:10],
            })
        return results
    except Exception:
        return []


# ── Lever public API ──────────────────────────────────────────────────────────

# Only boards confirmed live (tested 2026-07).
LEVER_BOARDS = [
    "walkme", "cloudinary", "houzz", "logz", "tonkean",
]


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_lever(board: str) -> list[dict]:
    """Fetch ALL jobs from one Lever board (cached by board only — no query duplication)."""
    url = f"https://api.lever.co/v0/postings/{board}?mode=json"
    try:
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return []
        data = r.json()
        if not isinstance(data, list):
            return []
        results = []
        for job in data:
            title    = job.get("text", "")
            location = job.get("categories", {}).get("location", "")
            desc_blocks = job.get("descriptionBody") or ""
            results.append({
                "id": f"lv_{board}_{job.get('id')}",
                "title": title,
                "company": board.replace("-", " ").title(),
                "location": location,
                "source": "Lever",
                "url": job.get("hostedUrl", ""),
                "description": _strip_html(str(desc_blocks))[:1500],
                "date": datetime.fromtimestamp(
                    job.get("createdAt", 0) / 1000
                ).strftime("%Y-%m-%d") if job.get("createdAt") else "",
            })
        return results
    except Exception:
        return []


# ── SmartRecruiters public API ────────────────────────────────────────────────

# Only slugs confirmed live (tested 2026-07). Others 404 or resolve to an
# unrelated company squatting the same slug.
SMARTRECRUITERS_BOARDS = ["atera", "kalturainc"]  # "armis" removed: dead board, last post 2017 — Armis moved to Greenhouse (armissecurity)


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_smartrecruiters(company: str) -> list[dict]:
    """Fetch ALL jobs from one SmartRecruiters company board (cached by company only)."""
    url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
    try:
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return []
        data = r.json().get("content", [])
        results = []
        for job in data:
            loc = job.get("location", {}) or {}
            city = loc.get("city", "") or ("Remote" if loc.get("remote") else "")
            company_name = (job.get("company", {}) or {}).get("name", "") or company.replace("-", " ").title()
            results.append({
                "id": f"sr_{company}_{job.get('id')}",
                "title": job.get("name", ""),
                "company": company_name,
                "location": city,
                "source": "SmartRecruiters",
                "url": f"https://jobs.smartrecruiters.com/{company_name.replace(' ', '')}/{job.get('id')}",
                "description": "",
                "date": (job.get("releasedDate") or "")[:10],
            })
        return results
    except Exception:
        return []


# ── Ashby public API ──────────────────────────────────────────────────────────

# Only slugs confirmed live (tested 2026-07) by inspecting actual job content —
# a same-name slug can belong to an unrelated global company (e.g. "aleph"
# resolves to a US FP&A startup, not the Israeli Aleph VC — excluded).
ASHBY_BOARDS = ["lemonade", "honeybook", "redis", "nexxen", "aquant", "glow", "beach-bum", "chamelio", "moonactive", "snappy",
                "finout", "singular",  # added 2026-08 company-DB expansion (verified live)
                "unit"]  # added 2026-09 source expansion (verified live, Israel-located jobs)


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_ashby(board: str) -> list[dict]:
    """Fetch ALL jobs from one Ashby job board (cached by board only)."""
    url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
    try:
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return []
        data = r.json().get("jobs", [])
        results = []
        for job in data:
            results.append({
                "id": f"ab_{board}_{job.get('id')}",
                "title": job.get("title", ""),
                "company": board.replace("-", " ").title(),
                "location": job.get("location", ""),
                "source": "Ashby",
                "url": job.get("jobUrl", ""),
                "description": _strip_html(job.get("descriptionHtml", ""))[:1500],
                "date": (job.get("publishedAt") or "")[:10],
            })
        return results
    except Exception:
        return []


# ── Comeet public API ─────────────────────────────────────────────────────────

# Each entry is ("url", slug, uid) for the hosted-page pattern (jobs embedded as
# inline JS on comeet.com/jobs/{slug}/{uid}) or ("widget", uid, token) for the
# self-hosted-widget pattern (calls the careers-api directly). Only entries
# confirmed live (tested 2026-07) by inspecting actual job content — Comeet
# returns 400 for a bad token/uid, but a stale placeholder token from their own
# docs (seen copy-pasted on some company sites) also 400s, so absence here can
# mean "found the embed but the token was fake," not just "no Comeet usage."
COMEET_BOARDS = [
    ("url", "cyera", "17.008"),
    ("url", "riverside-fm", "66.009"),
    ("url", "bizzabo", "A5.000"),
    ("url", "explorium", "B4.00E"),
    ("url", "immunai", "37.009"),
    ("url", "cognyte", "F2.009"),
    ("url", "infinidat", "D6.003"),
    ("url", "team8", "61.003"),
    ("url", "joinattil", "38.00A"),          # AT&T Israel
    ("widget", "A2.00C", "2ACD5C02AC10081008AB01560180C804"),  # Moon Active
    ("widget", "41.009", "14952452466D3DB7B61495240B91"),      # eToro
    ("widget", "B1.001", "1B16C4BD7005131B1A26F391B1"),        # Overwolf
    ("url", "fiverr", "60.002"),
    ("url", "buyme", "B2.008"),
    ("url", "pango", "59.002"),
    ("widget", "62.002", "262988131015727264C41572E4C10AE10AE"),  # Global-e
    ("widget", "28.003", "82330D228AF208C208C493B30D2208C38F538F5"),  # SuperPlay
    # These 6 were extracted directly from each company's own rendered career
    # page (via a headless browser, since the widget loads jobs client-side
    # with no static HTML footprint) rather than guessed — so identity is
    # certain even where 0 jobs are currently open (Gloat, Elementor).
    ("widget", "D3.00A", "3DA1342F683DA22AAF683DAF68F68F68"),      # OurCrowd
    ("widget", "67.00A", "76A2C7C163E33E625122C7C1DA8ED476A33E6"), # Medison Pharma
    ("widget", "A1.00C", "1AC6B0A08F0C6B085C85CD60F0C1AC"),        # Lumenis
    ("widget", "94.009", "49916FD16FD24C89320DCB296116FD2961"),   # Tailor Brands
    ("widget", "E5.000", "5E02340002F0017800234011A01780"),       # Gloat
    ("widget", "A3.00F", "3AF126BB0D161A3AF161A00B0D126B"),       # Elementor
    ("widget", "10.000", "1030901050040401080"),                 # Guesty
    ("widget", "32.00E", "23E8F811F0B360FB20142E8F8142E"),        # Crazy Labs
    ("url", "earnix", "93.00B"),
    ("widget", "63.00B", "36B11176D614826D66D611171482DAC17ED"),  # Atera
    ("url", "blinkops", "C7.004"),
    ("url", "evinced", "28.000"),
    ("url", "ironscales", "1A.007"),
    ("url", "reco", "3A.00D"),
    ("widget", "71.000", "1705C07307305C04508A02E07302E0"),       # SundaySky
    ("widget", "56.007", "657260A657195C1FB332B8390F195C6571305"), # Swimm
    ("url", "bigabid", "A4.003"),
    ("widget", "22.00A", "22A8A81150454CFC115022AAD2F26137A"),    # Skai
    ("url", "trigo", "A6.005"),
    ("url", "papayaglobal", "16.005"),
    # Added 2026-08 company-DB expansion (verified live, tested 2026-08)
    ("url", "legitsecurity.com", "37.004"),  # Legit Security
    ("url", "mitiga", "26.00B"),
    ("url", "grip", "A8.001"),               # Grip Security
    ("url", "akeyless", "27.006"),
    ("url", "panorays", "97.00D"),
    ("url", "upwind", "49.004"),             # Upwind Security
    ("url", "frontegg", "77.009"),
    ("url", "xmcyber", "15.005"),            # XM Cyber
    ("url", "coro", "08.00A"),
    ("url", "silverfort", "54.007"),
    ("url", "zeronetworks", "39.00F"),       # Zero Networks
    ("url", "nayax", "13.009"),
    ("url", "cheq", "65.005"),
    ("url", "voyantis", "86.00B"),
    ("url", "windward", "31.002"),
    ("url", "leverate", "02.004"),
    # Added 2026-09 source expansion (verified live, tested 2026-09)
    ("url", "port", "59.004"),
    ("url", "groundcover", "88.008"),
]


def _parse_comeet_positions(data: list, uid: str) -> list[dict]:
    results = []
    for job in data:
        loc = job.get("location", {}) or {}
        city = loc.get("name") or loc.get("city") or ("Remote" if loc.get("is_remote") else "")
        desc = ""
        details = (job.get("custom_fields") or {}).get("details") or []
        for d in details:
            if d.get("name") == "Description" and d.get("value"):
                desc = _strip_html(d["value"])[:1500]
                break
        results.append({
            "id": f"cm_{uid}_{job.get('uid')}",
            "title": job.get("name", ""),
            "company": job.get("company_name", ""),
            "location": city,
            "source": "Comeet",
            "url": job.get("url_active_page") or job.get("url_comeet_hosted_page", ""),
            "description": desc,
            "date": (job.get("time_updated") or "")[:10],
        })
    return results


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_comeet(kind: str, a: str, b: str) -> list[dict]:
    """Fetch ALL jobs from one Comeet board (cached by board only)."""
    try:
        if kind == "url":
            slug, uid = a, b
            r = requests.get(f"https://www.comeet.com/jobs/{slug}/{uid}", headers=HEADERS, timeout=10)
            if r.status_code != 200:
                return []
            m = _re.search(r'COMPANY_POSITIONS_DATA\s*=\s*(\[.*?\]);', r.text, re.S)
            if not m:
                return []
            data = json.loads(m.group(1))
        else:
            uid, token = a, b
            r = requests.get(
                f"https://www.comeet.co/careers-api/2.0/company/{uid}/positions",
                params={"token": token}, headers=HEADERS, timeout=10,
            )
            if r.status_code != 200:
                return []
            data = r.json()
            if not isinstance(data, list):
                return []
        return _parse_comeet_positions(data, uid)
    except Exception:
        return []


# ── AllJobs scraper ───────────────────────────────────────────────────────────

# AllJobs filters by numeric city id (comma-separated for several). `position`
# is a category id, NOT free text — free text goes in `freetxt`. Sending the
# query as Position (the old behavior) is silently dropped by a redirect and
# every query returned the same generic newest-jobs list.
_ALLJOBS_CITY_IDS = {
    "תל אביב": "779", "תל אביב יפו": "779", "רמת גן": "789", "בני ברק": "780",
    "גבעתיים": "782", "הרצליה": "712", "פתח תקווה": "786", "חולון": "783",
    "רעננה": "721", "כפר סבא": "714", "הוד השרון": "722", "ראשון לציון": "787",
}
# "Center" search maps to alljobs_loc="תל אביב"; widen it to the open cities
# (Tel Aviv, Ramat Gan, Bnei Brak, Givatayim, Herzliya, Petah Tikva, Holon).
# _filter_by_location still runs downstream, so over-fetching is harmless.
_ALLJOBS_CENTER_IDS = "779,789,780,782,712,786,783"


# Broad queries are read deep (their result lists run to hundreds); the many specific ones, whose
# results the broad ones already contain, only read their first postings.
BOARD_DEEP_QUERIES = {
    "אנליסט", "אנליסט נתונים", "דאטה אנליסט", "אנליסט עסקי", "אנליסט תפעולי", "אנליסט BI", "מנהל תפעול", "רכז תפעול",
    "תפעול עסקי", "ארגון ושיטות", "אופרציה", "יועץ ארגוני", "יועץ ניהולי", "analyst", "data analyst", "business analyst",
    "operations", "operations manager", "business operations", "bi analyst", "product analyst", "business partner",
}
ALLJOBS_SHALLOW_PAGES = 1                   # 30 postings
DRUSHIM_SHALLOW_PAGES = 3                   # 30 postings (the old HTML read gave 25)
ALLJOBS_DEEP_PAGES = 8                      # AllJobs: 30 postings per page
DRUSHIM_DEEP_PAGES = 12                     # Drushim: 10 postings per page


def _deep_pages(fetch_page, max_pages: int, min_pages: int = 1) -> list[dict]:
    """Read a board page after page (fetch_page(n) -> list of job dicts, [] at the end).

    Depth only pays while pages still hold titles we would keep, so it stops when a page has
    fewer than 2 such titles, when it adds nothing new, or when the search time budget
    (shared with LinkedIn) is spent. The first page is always read."""
    results, seen = [], set()
    for n in range(1, max_pages + 1):
        page = fetch_page(n)
        new = [j for j in (page or []) if j["id"] not in seen]
        if not new:
            break
        seen.update(j["id"] for j in new)
        results.extend(new)
        if n >= min_pages and (sum(_matches_categories(j, _ALL_CATEGORIES) for j in new) < 2
                               or time.time() > _LI_DEADLINE[0]):
            break
    return results


def _alljobs_page(query: str, location: str, exp_code: str, page_no: int) -> list[dict]:
    try:
        from bs4 import BeautifulSoup
        q = requests.utils.quote(query)
        loc_key = (location or "").strip()
        if loc_key == "תל אביב":
            city_ids = _ALLJOBS_CENTER_IDS
        else:
            city_ids = _ALLJOBS_CITY_IDS.get(loc_key, "")
        url = (
            "https://www.alljobs.co.il/SearchResultsGuest.aspx"
            f"?page={page_no}&position=&type=&source=&duration=&region=&freetxt={q}&city={city_ids}"
        )
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        results = []
        # Site redesign (2026-08): old .cjob-content markup replaced by .job-box.
        # Highlighted/VIP listings use "-title-highlight", regular ones "-title".
        for card in soup.select(".job-box"):
            title_el = card.select_one(
                ".job-content-top-title-highlight h2, .job-content-top-title h2"
            )
            if not title_el:
                continue
            link_el = card.select_one(
                ".job-content-top-title-highlight a, .job-content-top-title a"
            )
            company_el = card.select_one(
                ".job-content-top-title-highlight .T14 a, .job-content-top-title .T14 a"
            )
            loc_el = card.select_one(".job-content-top-location")
            # City names sit inside <a> tags, so a non-recursive read returned ""
            # and every job was labeled with the searched city.
            region_links = loc_el.select(".job-regions-content a") if loc_el else []
            if region_links:
                # multi-city job: the visible text is the "מספר מקומות" label;
                # the real cities live in the hidden regions box
                loc_text = ", ".join(a.get_text(" ", strip=True) for a in region_links)
            else:
                loc_text = (
                    loc_el.get_text(" ", strip=True).replace("מיקום המשרה:", "").strip()
                    if loc_el else ""
                )
            desc_el = card.select_one(".job-content-top-desc")
            date_el = card.select_one(".job-content-top-date")
            href = link_el.get("href", "") if link_el else ""
            full_url = ("https://www.alljobs.co.il" + href) if href.startswith("/") else href
            results.append({
                "id": f"aj_{_stable_hash(title_el.get_text(strip=True) + (company_el.get_text(strip=True) if company_el else ''))}",
                "title": title_el.get_text(strip=True),
                "company": company_el.get_text(strip=True) if company_el else "",
                "location": loc_text or location,
                "source": "AllJobs",
                "url": full_url,
                "description": desc_el.get_text(" ", strip=True) if desc_el else "",
                "date": _parse_date_str(date_el.get_text(strip=True) if date_el else ""),
            })
        return results
    except Exception:
        return []


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_alljobs(query: str, location: str = "תל אביב", exp_code: str = "", max_pages: int = ALLJOBS_DEEP_PAGES) -> list[dict]:
    return _deep_pages(lambda n: _alljobs_page(query, location, exp_code, n), max_pages)


# ── Workday public CXS API ────────────────────────────────────────────────────
# Every {tenant}.wd{N}.myworkdayjobs.com careers site exposes an unauthenticated
# JSON search endpoint. Entries are (tenant, wd_number, site, company_name);
# config.ISRAELI_COMPANIES entries tagged `"workday": (tenant, wd, site)` are
# merged in by _merge_config_boards. Postings carry no description in the list
# response, so matching relies on the title alone.
# (tenant, wd, site, company); the rest come from the company directory in config.py.
# Found by probing multinationals with Israeli sites (2026-11): each returned Israel-located postings.
WORKDAY_BOARDS: list[tuple] = [
    ("amat", "1", "External", "Applied Materials"),
    ("hp", "5", "ExternalCareerSite", "HP"),
    ("micron", "1", "External", "Micron"),
]
_WORKDAY_PAGE = 20          # server-side max page size
_WORKDAY_MAX_PAGES = 5


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_workday(tenant: str, wd: str, site: str, company: str) -> list[dict]:
    """Fetch Israel-related jobs from one Workday site (cached by board)."""
    base = f"https://{tenant}.wd{wd}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    headers = {**HEADERS, "Content-Type": "application/json", "Accept": "application/json"}
    results: list[dict] = []
    try:
        for page in range(_WORKDAY_MAX_PAGES):
            r = requests.post(
                api, headers=headers, timeout=12,
                json={"appliedFacets": {}, "limit": _WORKDAY_PAGE,
                      "offset": page * _WORKDAY_PAGE, "searchText": "Israel"},
            )
            if r.status_code != 200:
                break
            data = r.json()
            postings = data.get("jobPostings") or []
            for p in postings:
                path = p.get("externalPath", "")
                # "Posted 30+ Days Ago" -> "30 Days Ago" so the day count parses.
                posted = (p.get("postedOn") or "").replace("+", "")
                results.append({
                    "id": f"wd_{_stable_hash(tenant + path)}",
                    "title": p.get("title", ""),
                    "company": company,
                    "location": p.get("locationsText", ""),
                    "source": "Workday",
                    "url": f"{base}/{site}{path}",
                    "description": "",
                    "date": _parse_date_str(posted),
                })
            if len(postings) < _WORKDAY_PAGE or (page + 1) * _WORKDAY_PAGE >= data.get("total", 0):
                break
    except Exception:
        return results
    return results


# ── Adam Total scraper ────────────────────────────────────────────────────────
# Israeli multi-tenant ATS used by large non-tech employers (Harel Insurance,
# CBC Israel/Coca-Cola, etc). No public JSON API — server-rendered HTML per
# tenant token. Company name isn't reliably in the page (varies by tenant), so
# it's passed in alongside the token.
ADAMTOTAL_BOARDS = [
    ("6675d401-0dee-428a-a776-5d41885d16b0-harel", "Harel Insurance and Finance Group"),
    ("4fiBEcF763Em2UKTVQ4OPb1hiX9SxJtoMHssWX", "CBC Israel (Coca-Cola)"),
    ("6C91E014-E0F6-4DE7-8270-E235245BD569", "Migdal Insurance"),
]


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_adamtotal(token: str, company_name: str) -> list[dict]:
    """Fetch ALL jobs from one Adam Total tenant (cached by token)."""
    try:
        from bs4 import BeautifulSoup
        url = f"https://career.adamtotal.co.il/?token={token}"
        r = requests.get(url, headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        results = []
        for card in soup.select("article.job-card"):
            title = card.get("data-job-title", "").strip()
            if not title:
                title_el = card.select_one(".job-title-button")
                title = title_el.get_text(strip=True) if title_el else ""
            if not title:
                continue
            job_id = card.get("data-job-id", "")
            location = ""
            for span in card.select(".job-meta span"):
                icon = span.select_one("i")
                if icon and "fa-map-marker-alt" in (icon.get("class") or []):
                    location = span.get_text(strip=True).strip(" |")
                    break
            link_el = card.select_one("a.job-detail-link")
            href = link_el.get("href", "") if link_el else ""
            full_url = ("https://career.adamtotal.co.il" + href) if href.startswith("/") else href
            desc_el = card.select_one(".description-text")
            results.append({
                "id": f"at_{_stable_hash(token + job_id + title)}",
                "title": title,
                "company": company_name,
                "location": location,
                "source": "Adam Total",
                "url": full_url,
                "description": desc_el.get_text(" ", strip=True) if desc_el else "",
                "date": "",  # platform doesn't expose a posted-date field
            })
        return results
    except Exception:
        return []


# ── Israel Aerospace Industries (jobs.iai.co.il) ──────────────────────────────
# A WordPress/Vue page that loads its whole board from one static JSON file
# (~500 postings, mostly engineering; the category filter keeps the rest out).
IAI_JOBS_URL = "https://jobs.iai.co.il/wp-content/themes/tyco-wp/assets/json/jobs.json"


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_iai() -> list[dict]:
    try:
        r = requests.get(IAI_JOBS_URL, headers=HEADERS, timeout=20)
        if r.status_code != 200:
            return []
        results = []
        for j in r.json():
            title = (j.get("tl") or "").strip()
            if not title or not j.get("id"):
                continue
            results.append({
                "id": f"iai_{j['id']}",
                "title": title,
                "company": "Israel Aerospace Industries",
                "location": (j.get("ct") or "").strip(),
                "source": "IAI",
                "url": f"https://jobs.iai.co.il/job/{j['id']}",
                "description": (j.get("dc") or "").strip(),
                "date": "",  # board exposes no posted date
            })
        return results
    except Exception:
        return []


# ── VC portfolio job boards (Getro) ───────────────────────────────────────────
# Many Israeli VCs publish one job board for their whole portfolio on Getro. Its search API is
# public (20 jobs per page); the Israel filter keeps the read short. The apply link goes to
# the portfolio company's own ATS, and the list has no description, so skills stand in for it.
GETRO_BOARDS = [
    (10949, "Israel VC Forum"),     # israelvcforum.getro.com: all member VCs together
    (238, "Vertex Ventures Israel"),
    (190, "TLV Partners"),
]
_GETRO_MAX_PAGES = 80


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_getro(network_id: int, board_name: str) -> list[dict]:
    api = f"https://api.getro.com/api/v2/collections/{network_id}/search/jobs"
    headers = {**HEADERS, "Accept": "application/json", "Content-Type": "application/json"}

    def page(p: int) -> list[dict]:
        body = {"hitsPerPage": 20, "page": p, "query": "", "filters": {"searchable_locations": ["Israel"]}}
        try:
            r = requests.post(api, json=body, headers=headers, timeout=20)
            return r.json().get("results", {}).get("jobs", []) if r.status_code == 200 else []
        except Exception:
            return []

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(6) as ex:
        pages = list(ex.map(page, range(_GETRO_MAX_PAGES)))
    results, seen = [], set()
    for j in (x for p in pages for x in p):
        title = (j.get("title") or "").strip()
        org = (j.get("organization") or {}).get("name", "")
        if not title or not org or j.get("id") in seen:
            continue
        seen.add(j.get("id"))
        # Team8 lists its portfolio's jobs under its own name; the real company is in the URL slug
        m = re.match(r"https?://team8\.vc/career/([^/]+)/", j.get("url") or "")
        if m:
            org = " ".join(w.upper() if w in ("ai", "ox") else w.capitalize() for w in m.group(1).split("-"))
        ts = j.get("created_at")
        results.append({
            "id": f"getro_{j['id']}",
            "title": title,
            "company": org,
            "location": ", ".join(j.get("locations") or []),
            "source": "VC Portfolio",
            "url": j.get("url") or "",
            "description": ", ".join(j.get("skills") or []),
            "date": datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if isinstance(ts, (int, float)) else "",
        })
    return results


# ── BambooHR public API ───────────────────────────────────────────────────────
# BambooHR's hosted careers page exposes a public JSON board at
# {slug}.bamboohr.com/careers/list. Most Israeli tech companies don't use it
# (they run BambooHR for HR/payroll only and post jobs through a separate ATS),
# so a company having a BambooHR *account* doesn't mean this board exists —
# swept ~150 Israeli company-name slugs (tested 2026-09); most either 404,
# redirect to bamboohr.com's own marketing site (no such tenant), or resolve to
# an unrelated/demo tenant with foreign or placeholder job data (e.g. "monday"
# and "trax" 200 but return BambooHR's own demo postings, not the real
# companies). Only entries below were confirmed live with real Israel-located
# postings.
BAMBOOHR_BOARDS = ["cyabra", "vayyar"]


# ── Boards tagged in config.ISRAELI_COMPANIES ────────────────────────────────
# The board lists above are hand-maintained, so a company tagged in config.py
# (greenhouse=/lever=/ashby=/comeet=/...) was invisible to this page until
# someone remembered to copy its slug here — the company DB and the search page
# silently drifted apart. Merge the config tags in so config.py is the single
# source of truth; the hand lists above remain for boards of companies that are
# not in the company DB.
def _merge_config_boards() -> None:
    from config import ISRAELI_COMPANIES
    by_key = [
        ("greenhouse", GREENHOUSE_BOARDS), ("lever", LEVER_BOARDS),
        ("ashby", ASHBY_BOARDS), ("smartrecruiters", SMARTRECRUITERS_BOARDS),
    ]
    if "BAMBOOHR_BOARDS" in globals():  # optional source; not defined in every checkout
        by_key.append(("bamboohr", globals()["BAMBOOHR_BOARDS"]))
    for companies in ISRAELI_COMPANIES.values():
        for c in companies:
            for key, board_list in by_key:
                slug = c.get(key)
                if slug and slug not in board_list:
                    board_list.append(slug)
            comeet = c.get("comeet")
            if comeet and tuple(comeet) not in COMEET_BOARDS:
                COMEET_BOARDS.append(tuple(comeet))
            wd = c.get("workday")
            if wd and not any(tuple(wd) == b[:3] for b in WORKDAY_BOARDS):
                WORKDAY_BOARDS.append((*wd, c["name"]))


_merge_config_boards()


# ── Self-growing board list ───────────────────────────────────────────────────
# Every search sees employers that are not in the company DB (LinkedIn / Israeli
# boards list them). After the search, those names are probed against the public
# hiring-system APIs in the background; a board is kept only if it really has
# Israel-based jobs. Kept boards persist in data/discovered_boards.json and are
# merged into the lists above on import and immediately in memory.
_DISCOVERED_PATH = os.path.join(DATA_DIR, "discovered_boards.json")
_BOARD_LISTS = {"greenhouse": GREENHOUSE_BOARDS, "lever": LEVER_BOARDS,
                "ashby": ASHBY_BOARDS, "smartrecruiters": SMARTRECRUITERS_BOARDS}
_RECHECK_DAYS = 30
_AGENCY_WORDS = re.compile(r"talent|recruit|staffing|hunt|placement|headhunt|\bhr\b|manpower|agency|consult(ing)? group", re.I)
_learn_lock = __import__("threading").Lock()


def _load_discovered() -> dict:
    try:
        with open(_DISCOVERED_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"boards": [], "checked": {}}


def _merge_discovered_boards() -> None:
    for b in _load_discovered().get("boards", []):
        lst = _BOARD_LISTS.get(b["ats"])
        if lst is not None and b["id"] not in lst:
            lst.append(b["id"])


_merge_discovered_boards()


def _learn_companies(jobs: list[dict]) -> None:
    """Probe unknown employers from this search; runs in a background thread."""
    try:
        from config import ISRAELI_COMPANIES
        from tools.discover_ats import probe_api, slugs
    except Exception:
        return
    if not _learn_lock.acquire(blocking=False):
        return
    try:
        known = {_company_key(c["name"]) for cos in ISRAELI_COMPANIES.values() for c in cos}
        data = _load_discovered()
        known |= {_company_key(b["company"]) for b in data["boards"]}
        today = datetime.now()
        recent = {k for k, d in data["checked"].items()
                  if (today - datetime.strptime(d, "%Y-%m-%d")).days < _RECHECK_DAYS}
        todo: dict[str, str] = {}
        for j in jobs:
            if j.get("source") not in ("LinkedIn", "AllJobs", "Drushim", "JobMaster"):
                continue  # ATS-board jobs already come from a known board
            name = (j.get("company") or "").strip()
            key = _company_key(name)
            if (key and key not in known and key not in recent and re.search(r"[A-Za-z]", name)
                    and not re.search(r"[֐-׿]", name) and not _AGENCY_WORDS.search(name)):
                todo.setdefault(key, name)
        if not todo:
            return

        def check(item):
            key, name = item
            for s in slugs(name, ""):
                for ats in _BOARD_LISTS:
                    hit = probe_api(ats, s)
                    if hit and hit[0] > 0 and hit[1] > 0:
                        return key, {"company": name, "ats": ats, "id": s, "jobs": hit[0], "israel_jobs": hit[1]}
            return key, None

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for key, found in ex.map(check, list(todo.items())[:40]):
                data["checked"][key] = today.strftime("%Y-%m-%d")
                if found:
                    lst = _BOARD_LISTS[found["ats"]]
                    if found["id"] in lst:
                        continue  # already scanned under another name
                    data["boards"].append(found)
                    lst.append(found["id"])
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(_DISCOVERED_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass
    finally:
        _learn_lock.release()


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_bamboohr(slug: str) -> list[dict]:
    """Fetch ALL jobs from one BambooHR hosted careers board (cached by slug only).
    The list endpoint doesn't include a description or posted-date field (only
    id/title/department/location) — same limitation as SmartRecruiters above.
    """
    try:
        url = f"https://{slug}.bamboohr.com/careers/list"
        r = requests.get(url, headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return []
        data = r.json().get("result", [])
        results = []
        for job in data:
            job_id = job.get("id", "")
            # BambooHR job titles come with non-breaking spaces (\xa0) baked in
            # instead of regular ones — normalize or keyword matching misses them.
            title = (job.get("jobOpeningName") or "").replace("\xa0", " ").strip()
            if not title:
                continue
            loc = job.get("location") or {}
            city, state = loc.get("city"), loc.get("state")
            location = ", ".join(p for p in (city, state) if p)
            results.append({
                "id": f"bh_{slug}_{job_id}",
                "title": title,
                "company": slug.replace("-", " ").title(),
                "location": location,
                "source": "BambooHR",
                "url": f"https://{slug}.bamboohr.com/careers/{job_id}",
                "description": "",
                "date": "",  # list endpoint doesn't expose a posted-date field
            })
        return results
    except Exception:
        return []


# ── Drushim scraper ───────────────────────────────────────────────────────────

def _drushim_page(query: str, page_no: int) -> list[dict]:
    """One page (10 postings) of Drushim's own JSON search API. Unlike the server-rendered HTML,
    which ignores the page number and trims descriptions, the API pages properly and returns the
    full description and requirements (so required years can be read), the real posting date and
    the exact cities. Nationwide: city narrowing is the client-side _filter_by_location()."""
    try:
        r = requests.get(
            "https://webapi.drushim.co.il/api/jobs/search",
            params={"searchTerm": query, "page": page_no},
            headers={**HEADERS, "Accept": "application/json", "Origin": "https://www.drushim.co.il",
                     "Referer": "https://www.drushim.co.il/"},
            timeout=12)
        if r.status_code != 200:
            return []
        out = []
        data = r.json()
        # multi-word searches ("ארגון ושיטות") come back in ExtentionResultList instead
        for it in data.get("ResultList") or data.get("ExtentionResultList") or []:
            jc, info = it.get("JobContent") or {}, it.get("JobInfo") or {}
            title = (jc.get("Name") or jc.get("FullName") or "").strip()
            href = info.get("Link") or ""
            if not title or not href:
                continue
            cities = [a.get("City", "").strip() for a in jc.get("Addresses") or [] if a.get("City")]
            where = cities or [x.get("NameInHebrew", "") for x in jc.get("Regions") or []]
            company = ((it.get("Company") or {}).get("CompanyDisplayName") or "").strip()
            text = _strip_html(" ".join(filter(None, [jc.get("Description"), jc.get("Requirements")])))
            out.append({
                "id": f"dr_{_stable_hash(title + href)}",
                "title": title,
                "company": company,
                "location": ", ".join(dict.fromkeys(w for w in where if w)),
                "source": "Drushim",
                "url": "https://www.drushim.co.il" + href,
                "description": text[:3000],
                "date": (info.get("Date") or "")[:10],
            })
        return out
    except Exception:
        return []


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_drushim(query: str, location: str = "", exp_code: str = "0", max_pages: int = DRUSHIM_DEEP_PAGES) -> list[dict]:
    return _deep_pages(lambda n: _drushim_page(query, n), max_pages, min_pages=min(max_pages, 3))


# ── JobMaster scraper ─────────────────────────────────────────────────────────

@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_jobmaster(query: str, location: str = "") -> list[dict]:
    try:
        from bs4 import BeautifulSoup
        base = "https://www.jobmaster.co.il"
        q = requests.utils.quote(query)
        loc_param = f"&l={requests.utils.quote(location)}" if location and location.lower() not in ("all israel", "") else ""
        url = f"{base}/jobs/?q={q}{loc_param}"
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        results = []
        for card in soup.select("article.JobItem")[:25]:
            title_el   = card.select_one(".CardHeader")
            company_el = card.select_one(".CompanyNameLink span") or card.select_one(".ByTitle")
            loc_el     = card.select_one(".jobLocation")
            desc_el    = card.select_one(".jobShortDescription")
            date_el    = card.select_one(".paddingTop10px .Gray")
            if not title_el:
                continue

            href = title_el.get("href", "") if title_el.name == "a" else ""
            link_el = card.select_one("a.CardHeader")
            if link_el:
                href = link_el.get("href", "")
            if not href:
                m = _re.search(r'(\d+)$', card.get("id", ""))
                if m:
                    href = f"/jobs/checknum.asp?key={m.group(1)}"
            full_url = (base + href) if href.startswith("/") else href

            title = title_el.text.strip()
            results.append({
                "id": f"jm_{_stable_hash(title + href)}",
                "title": title,
                "company": _clean_location(company_el.text) if company_el else "",
                "location": _clean_location(loc_el.text) if loc_el else location,
                "source": "JobMaster",
                "url": full_url or url,
                "description": desc_el.text.strip()[:300] if desc_el else "",
                "date": _parse_date_str(date_el.text.strip() if date_el else ""),
            })
        return results
    except Exception:
        return []


# ── LinkedIn public jobs API ──────────────────────────────────────────────────

def _parse_linkedin_cards(soup, loc: str) -> list[dict]:
    """Extract job dicts from a parsed LinkedIn search results page."""
    results = []
    for card in soup.select("li"):
        title_el   = card.select_one(".base-search-card__title, h3")
        company_el = card.select_one(".base-search-card__subtitle, h4")
        loc_el     = card.select_one(".job-search-card__location, .base-search-card__metadata span")
        link_el    = card.select_one("a.base-card__full-link, a[href*='linkedin.com/jobs']")
        time_el    = card.select_one("time[datetime]")
        if not title_el or not link_el:
            continue
        href = link_el.get("href", "").split("?")[0]
        results.append({
            "id": f"li_{_stable_hash(href)}",
            "title": title_el.text.strip(),
            "company": company_el.text.strip() if company_el else "",
            "location": loc_el.text.strip() if loc_el else loc,
            "source": "LinkedIn",
            "url": href,
            "description": "",
            "date": (time_el.get("datetime", "") if time_el else "")[:10],
        })
    return results


_ALL_CATEGORIES = list(ROLE_CATEGORIES)

LINKEDIN_PAGE = 10                          # LinkedIn's guest endpoint returns 10 postings per page
LINKEDIN_DEEP = 100                         # per query for the roles we really want
LINKEDIN_BUDGET_S = 120                     # after this much search time, queries only read their first page
_LI_DEADLINE = [0.0]
LINKEDIN_SHALLOW = 30                       # per query for side categories
# Queries of these categories are searched deep; anything else (finance, product management...) shallow.
LINKEDIN_DEEP_CATEGORIES = ("💼 Business & Operations", "🧭 Consulting", "📊 Data & Analytics", "🚀 Product & Strategy")
_LI_SEM = __import__("threading").Semaphore(3)   # LinkedIn throttles bursts; keep few requests in flight


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_linkedin(query: str, location: str = "Israel", max_results: int = LINKEDIN_DEEP) -> list[dict]:
    """Postings of the last 7 days for one query, newest first, up to `max_results`.

    LinkedIn's guest search returns 10 postings per page (the old code assumed 25 and stopped after
    the first page, so every query contributed only its 10 newest). The time window (f_TPR) makes
    the list end by itself: a specific query costs a page or two, a broad one goes deeper.
    A 429 is retried with a pause; when LinkedIn keeps refusing we keep what we have."""
    try:
        from bs4 import BeautifulSoup
        loc = location if location and location.lower() not in ("all israel", "") else "Israel"
        base_url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        results, seen_ids, stale = [], set(), 0
        for start in range(0, max_results, LINKEDIN_PAGE):
            params = {"keywords": query, "location": loc, "start": start,
                      "sortBy": "DD",         # date descending: freshest first
                      "f_TPR": "r604800"}     # posted in the last 7 days
            r = None
            for attempt in range(3):
                with _LI_SEM:
                    r = requests.get(base_url, params=params, headers=HEADERS, timeout=12)
                if r.status_code != 429:
                    break
                time.sleep(3 * (attempt + 1))
            if r is None or r.status_code != 200:
                break
            cards = _parse_linkedin_cards(BeautifulSoup(r.text, "html.parser"), loc)
            if not cards:
                break
            page = [j for j in cards if j["id"] not in seen_ids]
            stale = 0 if page else stale + 1
            if stale >= 3:                  # LinkedIn sometimes repeats a page; three in a row = the end
                break
            seen_ids.update(j["id"] for j in page)
            results.extend(page)
            # Depth only pays while the pages still hold titles we would keep: the fuzzy tail of a
            # broad query is mostly unrelated roles. Stop when a page has fewer than 2 such titles
            # or the search time budget is spent.
            useful = sum(_matches_categories(j, _ALL_CATEGORIES) for j in page)
            if useful < 2 or time.time() > _LI_DEADLINE[0]:
                break
        return results
    except Exception:
        return []


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_amazon() -> list[dict]:
    """Every Amazon/AWS job in Israel from amazon.jobs' public search JSON."""
    try:
        raw = []
        for offset in (0, 100, 200):
            r = requests.get(
                "https://www.amazon.jobs/en/search.json",
                params={"normalized_country_code[]": "ISR", "result_limit": 100, "offset": offset, "sort": "recent"},
                headers={**HEADERS, "Accept": "application/json"}, timeout=15,
            )
            if r.status_code != 200:
                break
            page = r.json().get("jobs", [])
            raw += page
            if len(page) < 100:
                break
        out = []
        for j in raw:
            try:
                posted = datetime.strptime(j.get("posted_date", ""), "%B %d, %Y").strftime("%Y-%m-%d")
            except ValueError:
                posted = ""
            out.append({
                "id": f"amz_{j.get('id_icims') or j.get('id')}",
                "title": j.get("title", ""),
                "company": j.get("company_name") or "Amazon",
                "location": j.get("normalized_location") or j.get("location", ""),
                "source": "Amazon",
                "url": "https://www.amazon.jobs" + j.get("job_path", ""),
                "description": _strip_html(" ".join([j.get("description", ""), j.get("basic_qualifications", ""),
                                                      j.get("preferred_qualifications", "")]))[:6000],
                "date": posted,
            })
        return out
    except Exception:
        return []


# HireMe (hiremetech.com): an Israeli tech-jobs aggregator with a JSON API. The
# employer name is hidden unless logged in, so this source reads the session
# saved by `python -m tools.site_login hiremetech` (a dedicated Chrome profile;
# no password is stored). Without that login the source is skipped.
_HIREME_BASE = "https://hiremetech.com"
# HireMe's title filter is a substring match on the whole phrase, so finance roles
# need short terms ("associate" finds 78 jobs, "investment analyst" finds 3).
_HIREME_FINANCE_TERMS = ["associate", "investment", "financial", "finance analyst", "equity", "research analyst",
                         "private equity", "venture", "fund", "אנליסט השקעות", "אסוסייט", "אנליסט פיננסי"]
_HIREME_LOCK = __import__("threading").Lock()    # one Chrome per profile at a time
HIREME_STATUS = {"state": "unknown"}              # unknown | ok | not_logged_in | expired


def _plain_text(v) -> str:
    """HireMe sends description/requirements as a string for most jobs but as a dict or list for some."""
    if isinstance(v, dict):
        return " ".join(_plain_text(x) for x in v.values() if x)
    if isinstance(v, (list, tuple)):
        return " ".join(_plain_text(x) for x in v if x)
    return str(v or "")


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_hiremetech(queries: tuple) -> list[dict]:
    profile = os.path.join(DATA_DIR, "browser_profile", "hiremetech")
    if not os.path.isdir(profile):
        HIREME_STATUS["state"] = "not_logged_in"
        return []
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return []
    out, seen = [], set()
    with _HIREME_LOCK:
        try:
            with sync_playwright() as pw:
                ctx = pw.chromium.launch_persistent_context(
                    profile, channel="chrome", headless=True,
                    ignore_default_args=["--enable-automation"],
                    args=["--disable-blink-features=AutomationControlled"])
                try:
                    if ctx.request.get(f"{_HIREME_BASE}/api/auth/me", timeout=30000).status != 200:
                        HIREME_STATUS["state"] = "expired"
                        return []
                    HIREME_STATUS["state"] = "ok"
                    for q in queries:
                        for page_no in (1, 2):
                            r = ctx.request.get(f"{_HIREME_BASE}/api/jobs/search", params={
                                "page": page_no, "size": 100, "sort_by": "posted_date", "sort_order": "desc",
                                "country": "Israel", "israeli": "true", "title": q}, timeout=40000)
                            if r.status != 200:
                                break
                            data = r.json()
                            jobs = data.get("jobs", [])
                            for j in jobs:
                                if j["id"] in seen:
                                    continue
                                seen.add(j["id"])
                                loc = j.get("location") or {}
                                city = loc.get("city") or (loc.get("basic") or {}).get("display_name") or ""
                                country = loc.get("country") or ""
                                company = (j.get("company_name") or "").strip()
                                out.append({
                                    "id": f"hm_{j['id']}",
                                    "title": j.get("title", ""),
                                    "company": "" if company.lower() == "confidential" else company,
                                    "location": f"{city}, {country}" if country and country != "Israel" else city,
                                    "source": "HireMe",
                                    "url": j.get("site_url") or j.get("job_url") or "",
                                    "description": _strip_html(" ".join(filter(None, [
                                        _plain_text(j.get("description")), _plain_text(j.get("requirements"))])))[:6000],
                                    "date": (j.get("posted_date") or "")[:10],
                                    "years_required": (j.get("experience") or {}).get("min_years"),
                                })
                            if not data.get("pagination", {}).get("has_more") or len(jobs) < 100:
                                break
                finally:
                    ctx.close()
        except Exception:
            return out
    return out


# Per-company LinkedIn reads only pay off for employers we cannot read directly and whose
# sector fits the candidate (finance, consulting, corporate/business roles). Employers with
# their own ATS board are fetched there, and tech-startup / security / adtech / gaming
# sectors are mostly engineering roles, so they are left out to keep the search short.
LINKEDIN_COMPANY_SECTORS = (
    "Investment Houses", "Capital Markets", "Banks & Insurance", "FinTech", "Consulting",
    "Established Tech", "Global Tech Hubs", "Telecom", "Retail & FMCG", "Pharma & MedTech",
    "Industrial", "InsurTech", "Logistics", "Mobility", "Climate", "Space", "VC & Private Equity",
)
_DIRECT_BOARD_KEYS = ("greenhouse", "lever", "comeet", "ashby", "workday", "smartrecruiters", "bamboohr")


def _load_linkedin_company_ids() -> dict[str, str]:
    """{company name: LinkedIn numeric id}, produced by tools/discover_linkedin_ids.py,
    narrowed to employers in LINKEDIN_COMPANY_SECTORS that have no direct board."""
    try:
        with open(os.path.join(DATA_DIR, "linkedin_company_ids.json"), encoding="utf-8") as f:
            ids = {name: v["id"] for name, v in json.load(f).items()}
        from config import ISRAELI_COMPANIES
        keep = {c["name"] for sector, cos in ISRAELI_COMPANIES.items()
                if any(s in sector for s in LINKEDIN_COMPANY_SECTORS)
                for c in cos if not any(c.get(k) for k in _DIRECT_BOARD_KEYS)}
        return {n: i for n, i in ids.items() if n in keep}
    except Exception:
        return {}


LINKEDIN_COMPANY_IDS = _load_linkedin_company_ids()


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_linkedin_company(company_id: str, company_name: str) -> list[dict]:
    """Every recent Israel listing of one company, via LinkedIn's company filter.

    Covers employers with no public ATS board (banks, insurers, consultancies):
    unlike a keyword search this returns that company's own postings only.
    """
    try:
        from bs4 import BeautifulSoup
        results = []
        for start in (0, 25):
            r = requests.get(
                "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
                params={"f_C": company_id, "location": "Israel", "start": start,
                        "count": 25, "sortBy": "DD", "f_TPR": "r604800"},
                headers=HEADERS, timeout=12,
            )
            if r.status_code != 200:
                break
            page = _parse_linkedin_cards(BeautifulSoup(r.text, "html.parser"), "Israel")
            results.extend(page)
            if len(page) < 25:
                break
        for j in results:
            j["company"] = j["company"] or company_name
        return results
    except Exception:
        return []


# ── Workable public job-board aggregator ──────────────────────────────────────

@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_workable(query: str, location: str = "Israel") -> list[dict]:
    """Fetch jobs from Workable's public cross-company aggregator
    (jobs.workable.com/api/v1/jobs), filtered server-side by location + query —
    no per-company board list to curate/verify, unlike Greenhouse/Lever/Ashby/
    SmartRecruiters above (verified 2026-07: single query for a blank keyword
    already returns 117 live Israel postings across many companies at once).
    Single page only (20 results) — the API's pagination param is undocumented
    and neither `token` nor `nextPageToken` actually advanced the page in
    testing (both silently re-returned page 1), so don't fake multi-page
    coverage; `query` narrowing already does most of the filtering work.
    """
    try:
        url = "https://jobs.workable.com/api/v1/jobs"
        r = requests.get(url, params={"location": location, "query": query}, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        data = r.json()
        results = []
        for job in data.get("jobs", []):
            company = job.get("company", {}) or {}
            results.append({
                "id": f"wk_{job.get('id')}",
                "title": job.get("title", ""),
                "company": company.get("title", ""),
                "location": ", ".join(job.get("locations", [])) or location,
                "source": "Workable",
                "url": job.get("url", ""),
                "description": _strip_html(job.get("description", ""))[:1500],
                "date": (job.get("created") or "")[:10],
            })
        return results
    except Exception:
        return []


ALL_SOURCES = ["Greenhouse", "Lever", "SmartRecruiters", "Comeet", "Ashby", "Workday", "Amazon", "Workable", "Adam Total", "BambooHR", "LinkedIn", "AllJobs", "Drushim", "JobMaster", "HireMe", "GotFriends", "Nisha", "Manpower", "Experis", "IAI", "VC Portfolio"]
# Nisha is selectable but off by default: its listings are mostly controller / engineering roles.
DEFAULT_SOURCES = [x for x in ALL_SOURCES if x != "Nisha"]


# ── Recruitment-agency portals: GotFriends and Nisha ──────────────────────────
# Both publish schema.org JobPosting data (title, description, date). The employer is hidden
# behind the agency, so the agency is the company: a role they also posted on LinkedIn /
# AllJobs / Drushim collapses into one listing (same company + same title).

def _jsonld_postings(html: str) -> list[dict]:
    """Every schema.org JobPosting in a page, including several objects concatenated in one script."""
    out = []
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        blob, pos, dec = m.group(1).strip(), 0, json.JSONDecoder(strict=False)
        while pos < len(blob):
            while pos < len(blob) and blob[pos] in " \r\n\t,":
                pos += 1
            if pos >= len(blob):
                break
            try:
                obj, pos = dec.raw_decode(blob, pos)
            except ValueError:
                break
            for x in (obj if isinstance(obj, list) else [obj]):
                if isinstance(x, dict) and x.get("@type") == "JobPosting":
                    out.append(x)
    return out


def _posting_location(p: dict) -> str:
    loc = p.get("jobLocation")
    loc = loc[0] if isinstance(loc, list) and loc else loc
    addr = loc.get("address") if isinstance(loc, dict) else None
    if isinstance(addr, dict):
        parts = [x.strip() for x in (addr.get("addressLocality"), addr.get("addressRegion")) if x and x.strip()]
        return ", ".join(x for x in parts if x.upper() not in ("ISR", "IL", "ISRAEL", "ישראל"))   # country alone says nothing
    return ""


_GOTFRIENDS_CATEGORIES = ("bibig_data", "projects", "executive-position", "graduates", "system")


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_gotfriends() -> list[dict]:
    """GotFriends (high-tech recruitment): the BI/data, projects, executive, graduates and
    systems lobbies plus the sub-pages they link to. Each page holds its 10 newest postings."""
    base = "https://www.gotfriends.co.il"
    get = lambda u: requests.get(u, headers=HEADERS, timeout=15)
    try:
        pages = [f"{base}/jobslobby/{c}/" for c in _GOTFRIENDS_CATEGORIES]
        htmls = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for url, r in zip(pages, ex.map(get, pages)):
                if r.status_code == 200:
                    htmls[url] = r.text
        subs = set()
        for url, html in htmls.items():
            cat = url.rstrip("/").rsplit("/", 1)[-1]
            subs |= {base + h for h in re.findall(r'href="(/jobslobby/' + re.escape(cat) + r'/[a-z0-9-]+/)"', html)}
        subs = sorted(subs - set(htmls))[:30]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for url, r in zip(subs, ex.map(get, subs)):
                if r.status_code == 200:
                    htmls[url] = r.text
        out, seen = [], set()
        for html in htmls.values():
            for p in _jsonld_postings(html):
                ident = (p.get("identifier") or {}).get("value") or p.get("url")
                if not ident or ident in seen:
                    continue
                seen.add(ident)
                out.append({
                    "id": f"gf_{ident}",
                    "title": (p.get("title") or "").strip(),
                    "company": "Gotfriends",
                    "location": _posting_location(p),
                    "source": "GotFriends",
                    "url": p.get("url") or "",
                    "description": _strip_html(p.get("description") or "")[:3000],
                    "date": (p.get("datePosted") or "")[:10],
                })
        return out
    except Exception:
        return []


# ── Manpower Israel and Experis (ManpowerGroup) ──────────────────────────────
# Both careers sites are Next.js front ends on a public WPGraphQL endpoint; the whole board
# (~1,000 jobs at Manpower, many never advertised on the job boards) comes back 100 per page
# with full descriptions. The client is hidden, so the agency is the company, as with the others.
_MANPOWERGROUP_SITES = {
    "Manpower": ("https://manpowercontent.manpower.co.il/graphql", "https://www.manpower.co.il/job/", "mp"),
    "Experis": ("https://experiscontent.experis.co.il/graphql", "https://experis.co.il/job/", "ex"),
}
_MANPOWER_QUERY = (
    "query S($where: RootQueryToJobConnectionWhereArgs){allJob(where:$where){"
    "nodes{title jobFields{jobcode jobdescription} jobAreas{nodes{name}}} "
    "pageInfo{offsetPagination{hasMore total}}}}"
)


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_manpowergroup(name: str) -> list[dict]:
    endpoint, job_url, prefix = _MANPOWERGROUP_SITES[name]

    def page(offset: int) -> dict:
        try:
            r = requests.post(
                endpoint, headers=HEADERS, timeout=40,
                json={"query": _MANPOWER_QUERY, "variables": {"where": {"offsetPagination": {"offset": offset, "size": 100}}}},
            )
            return (r.json().get("data") or {}).get("allJob") or {} if r.status_code == 200 else {}
        except Exception:
            return {}

    first = page(0)
    total = ((first.get("pageInfo") or {}).get("offsetPagination") or {}).get("total") or 0
    pages = [first]
    if total > 100:
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            pages += list(ex.map(page, range(100, min(total, 3000), 100)))
    out, seen = [], set()
    for n in (x for p in pages for x in (p.get("nodes") or [])):
        f = n.get("jobFields") or {}
        code, title = f.get("jobcode"), (n.get("title") or "").strip()
        if not code or not title or code in seen:
            continue
        seen.add(code)
        out.append({
            "id": f"{prefix}_{code}",
            "title": title,
            "company": name,
            "location": ", ".join(a["name"] for a in (n.get("jobAreas") or {}).get("nodes") or []),
            "source": name,
            "url": f"{job_url}{code}",
            "description": _strip_html(f.get("jobdescription") or "")[:3000],
            "date": "",  # the board exposes no posted date
        })
    return out


_NISHA_CATEGORIES = ("finance", "high-tech", "marketing-sales")     # finance / high-tech / operations


@st.cache_data(ttl=JOB_SEARCH_CACHE_TTL, show_spinner=False)
def _fetch_nisha() -> list[dict]:
    """Nisha (high-tech / finance / operations recruitment): the newest listings of three
    categories, then each posting page for its structured data."""
    base = "https://www.nisha.co.il"
    try:
        ids: dict[str, str] = {}
        for cat in _NISHA_CATEGORIES:
            for page in (1, 2, 3):
                url = f"{base}/job_cat/{cat}/" + (f"page/{page}/" if page > 1 else "")
                r = requests.get(url, headers=HEADERS, timeout=15)
                if r.status_code != 200:
                    break
                found = re.findall(r'href="https://www\.nisha\.co\.il/job/(\d+)/"', r.text)
                if not found:
                    break
                for i in found:
                    ids.setdefault(i, cat)
        ids = dict(list(ids.items())[:150])

        def one(job_id):
            try:
                r = requests.get(f"{base}/job/{job_id}/", headers=HEADERS, timeout=15)
                ps = _jsonld_postings(r.text) if r.status_code == 200 else []
                return job_id, (ps[0] if ps else None)
            except Exception:
                return job_id, None

        out = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
            for job_id, p in ex.map(one, list(ids)):
                if not p:
                    continue
                try:
                    posted = datetime.strptime((p.get("datePosted") or "")[:10], "%d/%m/%Y").strftime("%Y-%m-%d")
                except ValueError:
                    posted = (p.get("datePosted") or "")[:10]
                out.append({
                    "id": f"ns_{job_id}",
                    "title": (p.get("title") or "").strip(),
                    "company": "Nisha",
                    "location": _posting_location(p),
                    "source": "Nisha",
                    "url": f"{base}/job/{job_id}/",
                    "description": _strip_html(p.get("description") or "")[:3000],
                    "date": posted,
                })
        return out
    except Exception:
        return []


# ── Aggregator ────────────────────────────────────────────────────────────────

def search_jobs(
    queries: list[str],
    sources: list[str],
    location: str = "",
    exp_level: str = "All Levels",
    selected_categories: list[str] | None = None,
) -> list[dict]:
    loc_clean = location.strip() if location else ""
    exp_cfg = EXPERIENCE_LEVELS.get(exp_level, EXPERIENCE_LEVELS["All Levels"])
    alljobs_exp = exp_cfg["alljobs_code"]
    drushim_exp = exp_cfg["drushim_code"]

    # Determine AllJobs / Drushim city string
    if loc_clean.lower() == "center":
        alljobs_loc = "תל אביב"
        drushim_loc = "tel aviv"
        li_loc = "Tel Aviv, Israel"
    elif loc_clean.lower() in ("all israel", ""):
        alljobs_loc = ""
        drushim_loc = ""
        li_loc = "Israel"
    else:
        alljobs_loc = loc_clean
        drushim_loc = loc_clean
        li_loc = loc_clean

    # Build one zero-arg fetch task per board/query across every selected
    # source, then run them all concurrently. Sequentially, ~30 Greenhouse +
    # 23 Comeet + 5 Ashby boards alone meant 50+ round trips before a single
    # AllJobs/Drushim/JobMaster/LinkedIn query even started — that's what was
    # making searches take minutes. Filtering is source-agnostic (it only
    # looks at each job's own fields), so it's applied once on the merged
    # results instead of per-source.
    fetch_tasks: list = []

    if "Greenhouse" in sources:
        fetch_tasks += [lambda b=board: _fetch_greenhouse(b) for board in GREENHOUSE_BOARDS]
    if "Lever" in sources:
        fetch_tasks += [lambda b=board: _fetch_lever(b) for board in LEVER_BOARDS]
    if "SmartRecruiters" in sources:
        fetch_tasks += [lambda b=board: _fetch_smartrecruiters(b) for board in SMARTRECRUITERS_BOARDS]
    if "Comeet" in sources:
        fetch_tasks += [lambda k=kind, a=a, b=b: _fetch_comeet(k, a, b) for kind, a, b in COMEET_BOARDS]
    if "Ashby" in sources:
        fetch_tasks += [lambda b=board: _fetch_ashby(b) for board in ASHBY_BOARDS]
    if "Amazon" in sources:
        fetch_tasks.append(_fetch_amazon)
    if "HireMe" in sources:
        hm_queries = list(queries)
        if selected_categories and JUNIOR_FINANCE in selected_categories:
            hm_queries += [t for t in _HIREME_FINANCE_TERMS if t not in hm_queries]
        fetch_tasks.append(lambda: _fetch_hiremetech(tuple(hm_queries)))
    if "GotFriends" in sources:
        fetch_tasks.append(_fetch_gotfriends)
    if "Nisha" in sources:
        fetch_tasks.append(_fetch_nisha)
    fetch_tasks += [lambda n=n: _fetch_manpowergroup(n) for n in _MANPOWERGROUP_SITES if n in sources]
    if "Workday" in sources:
        fetch_tasks += [lambda t=t, w=w, s=s, c=c: _fetch_workday(t, w, s, c) for t, w, s, c in WORKDAY_BOARDS]
    li_tasks: list = []
    _LI_DEADLINE[0] = time.time() + LINKEDIN_BUDGET_S
    # A query that only side categories use stays shallow; custom roles and added titles are deep.
    side = {q for c in PRIMARY_QUERIES if c not in LINKEDIN_DEEP_CATEGORIES
            for q in PRIMARY_QUERIES.get(c, []) + PRIMARY_QUERIES_HE.get(c, [])}
    deep = {q for c in LINKEDIN_DEEP_CATEGORIES for q in PRIMARY_QUERIES.get(c, []) + PRIMARY_QUERIES_HE.get(c, [])}
    is_side = lambda q: q in side and q not in deep
    known_queries = {q for c in PRIMARY_QUERIES for q in PRIMARY_QUERIES.get(c, []) + PRIMARY_QUERIES_HE.get(c, [])}
    # custom roles and hand-added titles are not in the config lists: those are read deep too
    board_deep = lambda q: q in BOARD_DEEP_QUERIES or q not in known_queries
    if "LinkedIn" in sources:
        li_tasks += [lambda q=query: _fetch_linkedin(q, li_loc, LINKEDIN_SHALLOW if is_side(q) else LINKEDIN_DEEP)
                     for query in queries]
        li_tasks += [lambda i=cid, n=name: _fetch_linkedin_company(i, n)
                     for name, cid in LINKEDIN_COMPANY_IDS.items()]
    if "Workable" in sources:
        fetch_tasks += [lambda q=query: _fetch_workable(q, li_loc) for query in queries]
    if "AllJobs" in sources:
        fetch_tasks += [lambda q=query: _fetch_alljobs(q, alljobs_loc, alljobs_exp, ALLJOBS_DEEP_PAGES if board_deep(q) else ALLJOBS_SHALLOW_PAGES)
                        for query in queries]
    if "Adam Total" in sources:
        fetch_tasks += [lambda tok=token, co=company: _fetch_adamtotal(tok, co) for token, company in ADAMTOTAL_BOARDS]
    if "IAI" in sources:
        fetch_tasks.append(_fetch_iai)
    if "VC Portfolio" in sources:
        fetch_tasks += [lambda i=i, n=n: _fetch_getro(i, n) for i, n in GETRO_BOARDS]
    if "BambooHR" in sources:
        fetch_tasks += [lambda b=board: _fetch_bamboohr(b) for board in BAMBOOHR_BOARDS]
    if "Drushim" in sources:
        fetch_tasks += [lambda q=query: _fetch_drushim(q, drushim_loc, drushim_exp, DRUSHIM_DEEP_PAGES if board_deep(q) else DRUSHIM_SHALLOW_PAGES)
                        for query in queries]
    if "JobMaster" in sources:
        fetch_tasks += [lambda q=query: _fetch_jobmaster(q, alljobs_loc) for query in queries]

    results = []
    # LinkedIn runs in its own small pool, in parallel with everything else: its deep paging is
    # throttled to a few requests at a time and must not hold the 15 workers of the other sources.
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as li_pool,             concurrent.futures.ThreadPoolExecutor(max_workers=15) as executor:
        li_futures = [li_pool.submit(fn) for fn in li_tasks]
        if fetch_tasks:
            for jobs in executor.map(lambda fn: fn(), fetch_tasks):
                results.extend(jobs)
        for fut in li_futures:
            try:
                results.extend(fut.result())
            except Exception:
                pass

    # LinkedIn never got the experience filter (no reliable client-side
    # signal for it) — preserve that distinction from before parallelization.
    li_jobs = _filter_by_location([j for j in results if j.get("source") == "LinkedIn"], loc_clean)
    other_jobs = _filter_by_location([j for j in results if j.get("source") != "LinkedIn"], loc_clean)
    other_jobs = _filter_by_experience(other_jobs, exp_level)
    results = other_jobs + li_jobs

    # Deduplicate by id
    seen: set[str] = set()
    unique = []
    for job in results:
        if job["id"] not in seen:
            seen.add(job["id"])
            unique.append(job)

    # Same job posted on its own ATS board AND scraped again via LinkedIn/AllJobs/etc
    # — collapse to one, keeping whichever we actually saw first.
    unique = _cross_source_dedup(unique)

    # Post-filter by selected categories (title matching)
    if selected_categories:
        unique = [j for j in unique if _matches_categories(j, selected_categories)]

    # Date filter: LinkedIn results are stale after 7 days (search ranking drops them).
    # GH/Lever jobs stay active on company boards until filled — no date cutoff needed.
    li_results = [j for j in unique if j.get("source") == "LinkedIn"]
    other_results = [j for j in unique if j.get("source") != "LinkedIn"]
    li_results = _filter_by_date(li_results, days=7)
    unique = other_results + li_results

    # Freshness is judged by when WE first saw the listing, not by the source's
    # claimed post date: anything older than FIRST_SEEN_MAX_AGE_DAYS is dropped
    # permanently, even if still live on the board.
    final = _filter_by_first_seen(_tag_first_seen(unique))
    _enrich_descriptions(final)
    # unknown employers seen in this search -> background probe for their boards
    __import__("threading").Thread(target=_learn_companies, args=(list(results),), daemon=True).start()
    return final


# ── Match scoring ─────────────────────────────────────────────────────────────

# ── Candidate feedback ("relevant" / "not relevant") ─────────────────────────
# Persisted per company+title so the mark follows the job across sources, and
# fed back into the score (matching.build_feedback_model).
_FEEDBACK_PATH = os.path.join(DATA_DIR, "job_feedback.json")
_fb_cache: dict = {"stamp": None, "model": None}


def _feedback_key(job: dict) -> str:
    return "|".join(_job_dedup_key(job))


def _load_feedback() -> dict:
    try:
        with open(_FEEDBACK_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def mark_job(job: dict, label: str | None, reason: str | None = None) -> None:
    """label: "irrelevant", "relevant", or None to clear. reason: one of matching.REASONS
    (only for "irrelevant"); it decides what the score learns from the report."""
    data = _load_feedback()
    key = _feedback_key(job)
    if label is None:
        data.pop(key, None)
    else:
        yrs = job.get("years_required")
        if not isinstance(yrs, (int, float)):
            yrs = matching.years_required(job.get("description", "") or "")
        data[key] = {"label": label, "title": job.get("title", ""), "company": job.get("company", ""),
                     "ts": datetime.now().strftime("%Y-%m-%d")}
        if label == "irrelevant" and reason:
            data[key].update(reason=reason, location=_clean_location(job.get("location", "")), years=yrs)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(_FEEDBACK_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def job_label(job: dict):
    return (_load_feedback().get(_feedback_key(job)) or {}).get("label")


def _mtime(path: str):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _feedback_model() -> dict:
    """Rebuilt only when the feedback or tracker file changes."""
    stamp = (_mtime(_FEEDBACK_PATH), _mtime(APPLICATIONS_PATH))
    if _fb_cache["stamp"] != stamp:
        marks = _load_feedback().values()
        bad = [m for m in marks if m.get("label") == "irrelevant"]
        good = [m for m in marks if m.get("label") == "relevant"]
        try:
            with open(APPLICATIONS_PATH, encoding="utf-8") as f:
                good += [a for a in json.load(f) if a.get("stage") in ("Saved", "Applied", "Phone Screen", "Interview", "Offer")]
        except Exception:
            pass
        _fb_cache.update(stamp=stamp, model=matching.build_feedback_model(bad, good))
    return _fb_cache["model"]


def score_job(job: dict, profile: dict) -> float:
    if not profile.get("skills") and not profile.get("target_roles"):
        return 0.5
    return matching.score(job, profile, _feedback_model())["score"]


# LinkedIn search cards carry no description, so the scorer was blind to
# seniority, tools and degree requirements for every LinkedIn job. The public
# guest posting endpoint returns the full text.
@st.cache_data(ttl=24 * 3600, show_spinner=False)
def _linkedin_description(job_id: str) -> str:
    try:
        r = requests.get(
            f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}",
            headers=HEADERS, timeout=8,
        )
        if r.status_code != 200:
            return ""
        from bs4 import BeautifulSoup
        el = BeautifulSoup(r.text, "html.parser").select_one(".show-more-less-html__markup")
        return el.get_text(" ", strip=True)[:6000] if el else ""
    except Exception:
        return ""


def _enrich_descriptions(jobs: list[dict]) -> None:
    todo = []
    for j in jobs:
        if j.get("source") == "LinkedIn" and not j.get("description"):
            m = re.search(r"(\d{6,})$", (j.get("url") or "").split("?")[0])
            if m:
                todo.append((j, m.group(1)))
    if not todo:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        for (job, _), desc in zip(todo, ex.map(lambda t: _linkedin_description(t[1]), todo)):
            if desc:
                job["description"] = desc


# ── Helper ────────────────────────────────────────────────────────────────────

def _clean_location(raw: str) -> str:
    """Collapse a scraped location field to one clean line.

    Some boards (e.g. JobMaster) return multi-branch locations as
    "City1 \r\n\r\n , \r\n\r\n City2" — the embedded blank lines break
    Streamlit's markdown parser mid-tag when the field is dropped straight
    into a raw HTML card, leaking the rest of the card's markup as visible
    text. Collapse all whitespace to single spaces and tidy comma spacing.
    """
    clean = re.sub(r'\s+', ' ', raw or '').strip()
    clean = re.sub(r'\s*,\s*', ', ', clean)
    clean = re.sub(r'(, )+', ', ', clean).strip(', ')
    return clean


def _strip_html(html: str) -> str:
    # Some ATS boards (e.g. Greenhouse) return content that's already HTML-entity
    # encoded (literal "&lt;p&gt;" text, not real "<p>" tags) — unescape first so
    # the tag-stripping regex actually has real tags to match.
    clean = _html.unescape(html)
    clean = re.sub(r'<[^>]+>', ' ', clean)
    clean = _html.unescape(clean)
    clean = re.sub(r'\s+', ' ', clean)
    return clean.strip()


# ── UI ─────────────────────────────────────────────────────────────────────────

_CONFIDENCE_LABEL = {
    "high": ("גבוהה", "High"),
    "medium": ("בינונית — תיאור משרה קצר", "Medium — short description"),
    "low": ("נמוכה — אין תיאור משרה", "Low — no job description"),
}


def _render_match_breakdown(job: dict, profile: dict, lang: str) -> None:
    he = lang == "he"
    L = (lambda h, e: h if he else e)
    info = matching.score(job, profile, _feedback_model())
    chip = lambda s, cls: f'<span class="skill-tag {cls}">{_html.escape(s)}</span>'
    with st.expander("🎯 " + L("למה הציון הזה", "Why this score")):
        role_v, role_why = info["role"]
        sen_v, sen_why = info["seniority"]
        sk_v, matched, missing = info["skills"]
        st.markdown(
            f"**{L('תפקיד', 'Role')}** {int(role_v * 100)}% — {role_why}  \n"
            f"**{L('ותק', 'Seniority')}** {int(sen_v * 100)}% — {sen_why}"
        )
        if sk_v is None:
            st.markdown(f"**{L('כלים', 'Tools')}** — " + L("המשרה לא מציינת כלים ספציפיים", "the posting names no specific tools"))
        else:
            tags = " ".join([chip(s, "tag-green") for s in matched] + [chip(s, "tag-red") for s in missing])
            st.markdown(f"**{L('כלים', 'Tools')}** {int(sk_v * 100)}% &nbsp; {tags}", unsafe_allow_html=True)
        for f in info["flags"]:
            st.markdown("⚠️ " + f)
        for p in info["positives"]:
            st.markdown("✅ " + p)
        for n in info["learned"]:
            st.markdown("🧠 " + L("למדתי ממך: ", "Learned from you: ") + n)
        st.caption(L("ביטחון בציון: ", "Score confidence: ") + _CONFIDENCE_LABEL[info["confidence"]][0 if he else 1])


def _set_mark(job: dict, label, profile: dict, reason: str | None = None) -> None:
    mark_job(job, label, reason)
    for j in st.session_state.get("job_results", []):
        j["match"] = score_job(j, profile)
    st.rerun()


def render_job_card(job: dict, lang: str, key_prefix: str = "") -> None:
    """Reusable job card with CV / Save / Apply buttons. Importable by other modules."""
    match_pct = int(job.get("match", 0) * 100)
    match_class = (
        "match-high" if match_pct >= 70
        else ("match-medium" if match_pct >= 40 else "match-low")
    )
    src_color = SOURCE_COLORS.get(job.get("source", ""), "#6b7280")
    desc_raw = (job.get("description") or "").strip()

    # Escape all dynamic values to prevent broken HTML rendering
    title    = _html.escape(job.get("title", ""))
    company  = _html.escape(job.get("company") or ("חברה חסויה" if lang == "he" else "Confidential company"))
    location = _html.escape(_clean_location(job.get("location", "")))
    date     = _html.escape(job.get("date", ""))
    source   = _html.escape(job.get("source", ""))
    desc     = _html.escape(desc_raw[:220])

    # First-seen: independent of the source's own (sometimes self-bumped)
    # displayed date — see _tag_first_seen(). Shown as a relative label with
    # a tooltip explaining why it can differ from the source date.
    fs_label = ""
    first_seen_raw = job.get("first_seen", "")
    if first_seen_raw:
        try:
            days_ago = (datetime.now() - datetime.strptime(first_seen_raw, "%Y-%m-%d")).days
        except ValueError:
            days_ago = None
        if days_ago is not None:
            if days_ago <= 0:
                fs_label = "היום" if lang == "he" else "today"
            elif days_ago == 1:
                fs_label = "אתמול" if lang == "he" else "yesterday"
            else:
                fs_label = f"לפני {days_ago} ימים" if lang == "he" else f"{days_ago}d ago"

    loc_part  = f'&nbsp;·&nbsp;<span style="color:#6b7280;font-size:0.9rem">{location}</span>' if location else ""
    date_part = f'&nbsp;·&nbsp;<span style="color:#6b7280;font-size:0.78rem">{date}</span>' if date else ""
    fs_tip = (
        "התאריך שהאתר מציג עלול להתעדכן כל יום ולא לשקף מתי המשרה עלתה באמת — "
        "זה התאריך שבו המערכת שלנו ראתה את המשרה בפעם הראשונה"
        if lang == "he" else
        "The source site's own date can get bumped daily and not reflect the real "
        "posting date — this is when our system first saw this listing"
    )
    fs_part = (
        f'&nbsp;·&nbsp;<span style="color:#6b7280;font-size:0.78rem" title="{_html.escape(fs_tip)}">'
        f'👁 {"נראה לראשונה" if lang == "he" else "First seen"}: {_html.escape(fs_label)}</span>'
    ) if fs_label else ""
    desc_part = (
        f'<div style="color:#8b949e;font-size:0.82rem;margin-top:0.5rem">'
        f'{desc}{"..." if len(desc_raw) > 220 else ""}</div>'
    ) if desc else ""

    new_badge = (' <span style="background:#14532d;color:#4ade80;border-radius:6px;padding:1px 8px;'
                 'font-size:0.72rem;margin-inline-start:6px">NEW</span>') if job.get("_new") else ""

    with st.container():
        st.markdown(
            f'<div class="job-card">'
            f'<div style="display:flex;justify-content:space-between;align-items:flex-start">'
            f'<div>'
            f'<span style="font-size:1.05rem;font-weight:600;color:#e6edf3">{title}</span>{new_badge}<br>'
            f'<span style="color:#6b7280;font-size:0.9rem">{company}</span>'
            f'{loc_part}{date_part}{fs_part}'
            f'</div>'
            f'<div style="text-align:right;flex-shrink:0;margin-left:1rem">'
            f'<span class="{match_class}" style="font-size:1.1rem">{match_pct}%</span><br>'
            f'<span style="color:{src_color};font-size:0.75rem">● {source}</span>'
            f'</div>'
            f'</div>'
            f'{desc_part}'
            f'</div>',
            unsafe_allow_html=True,
        )

        profile = st.session_state.get("profile", {})
        if profile.get("skills") or profile.get("target_roles"):
            _render_match_breakdown(job, profile, lang)

        uid = job.get("id", _stable_hash(job.get("url", "") + job.get("title", "")))

        c1, c2, c5, c6, c3 = st.columns([1, 1, 1, 1, 2])
        with c1:
            if st.button("📄 " + ("קו\"ח" if lang == "he" else "Build CV"),
                         key=f"{key_prefix}cv_{uid}"):
                st.session_state.selected_job = job
                st.session_state.page = "cv"
                st.rerun()
        with c2:
            if st.button("🔖 " + ("שמור" if lang == "he" else "Save"),
                         key=f"{key_prefix}save_{uid}"):
                # Persisted in applications.json (stage="Saved") — the single
                # source of truth; no separate session-only list.
                _add_to_tracker(job)
                st.toast("✅ " + ("נשמר!" if lang == "he" else "Saved!"))
        label = job_label(job)
        with c5:
            if st.button("👍" if label != "relevant" else "↩ 👍", key=f"{key_prefix}good_{uid}",
                         help="מתאים לי — ילמד את הציון" if lang == "he" else "Relevant — teaches the score"):
                _set_mark(job, None if label == "relevant" else "relevant", profile)
        with c6:
            if label == "irrelevant":
                if st.button("↩ 🚫", key=f"{key_prefix}bad_{uid}",
                             help="בטל סימון" if lang == "he" else "Undo"):
                    _set_mark(job, None, profile)
                rc = (_load_feedback().get(_feedback_key(job)) or {}).get("reason")
                if rc in matching.REASONS:
                    st.caption(matching.REASONS[rc][0 if lang == "he" else 1])
            else:
                with st.popover("🚫", help="לא רלוונטי — בחר סיבה, המשרה תוסתר והציון ילמד" if lang == "he"
                                else "Not relevant — pick a reason; hides it and teaches the score"):
                    st.caption("למה זה לא רלוונטי?" if lang == "he" else "Why isn't it relevant?")
                    for code, (he_l, en_l) in matching.REASONS.items():
                        if st.button(he_l if lang == "he" else en_l, key=f"{key_prefix}rs_{code}_{uid}",
                                     use_container_width=True):
                            _set_mark(job, "irrelevant", profile, code)
        with c3:
            if job.get("url"):
                st.link_button(
                    "🚀 " + ("הגש מועמדות" if lang == "he" else "Apply Now"),
                    url=job["url"],
                )


def render(lang: str):
    title = "🔍 חיפוש משרות" if lang == "he" else "🔍 Job Search"
    st.markdown(f'<div class="section-title">{title}</div>', unsafe_allow_html=True)

    tab_jobs, tab_companies = st.tabs(
        ["📋 משרות", "🏢 חברות"] if lang == "he" else ["📋 Jobs", "🏢 Companies"]
    )

    with tab_jobs:
        _render_jobs(lang)

    with tab_companies:
        from modules.company_db import render as render_companies
        render_companies(lang)


# ── Post-search result filters ────────────────────────────────────────────────

_SITE_TYPES = {
    "company": ("אתר קריירה של החברה", "Company career site",
                {"Greenhouse", "Lever", "SmartRecruiters", "Comeet", "Ashby", "Workday",
                 "Workable", "BambooHR", "Adam Total", "Amazon", "Career Page", "IAI"}),
    "il_board": ("לוח משרות ישראלי", "Israeli job board", {"AllJobs", "Drushim", "JobMaster", "HireMe", "GotFriends", "Nisha", "Manpower", "Experis"}),
    "network": ("רשת מקצועית", "Professional network", {"LinkedIn", "VC Portfolio"}),
}

_FS_OPTIONS = [(None, "הכל", "Any"), (0, "היום", "Today"),
               (2, "עד יומיים אחורה", "Up to 2 days back"), (6, "עד 7 ימים", "Last 7 days")]
_POSTED_OPTIONS = [(None, "הכל", "Any"), (1, "24 שעות", "24 hours"), (2, "עד יומיים אחורה", "Up to 2 days back"), (3, "3 ימים", "3 days"),
                   (7, "שבוע", "1 week"), (30, "חודש", "1 month")]
_SORT_OPTIONS = [("fresh", "נראתה לראשונה (חדש ראשון)", "First seen (newest)"),
                 ("posted", "תאריך המשרה (חדש ראשון)", "Posted date (newest)"),
                 ("match", "אחוז התאמה", "Match %"),
                 ("company", "שם חברה (א-ת)", "Company (A-Z)")]


def _option_idx(options: list, value) -> int:
    return next((i for i, o in enumerate(options) if o[0] == value), 0)


# Default window: today plus the two days before it, so a weekend (or a lazy Sunday)
# does not hide Friday's listings. Per profile: ui_defaults {"fs_days": n, "posted_days": n}.
_DEFAULT_FS_DAYS = 2
_DEFAULT_POSTED_DAYS = 2


def _days_since(date_str: str):
    d = _iso_or_empty(_parse_date_str(date_str or ""))
    if not d:
        return None
    return (datetime.now() - datetime.strptime(d, "%Y-%m-%d")).days


_MAX_YEARS_OPTIONS = [(None, "הכל", "Any"), (2, "עד 2 שנים", "Up to 2 yrs"), (3, "עד 3 שנים", "Up to 3 yrs"),
                      (4, "עד 4 שנים", "Up to 4 yrs"), (5, "עד 5 שנים", "Up to 5 yrs")]
_DEFAULT_MAX_YEARS_IDX = 3   # up to 4 years


def _profile_ui(key: str, default):
    """Per-profile UI defaults: profile.json may carry {"ui_defaults": {...}}."""
    try:
        from config import PROFILE_PATH
        with open(PROFILE_PATH, encoding="utf-8") as f:
            return (json.load(f).get("ui_defaults") or {}).get(key, default)
    except Exception:
        return default


_NICHE_CATS = ("🎓 Student & Entry-Level", "🏷️ Data Quality & AI Ops")
# student / internship / data-entry / labeling roles: out of the way unless the profile asks for them
_ENTRY_NOISE = re.compile(
    r"student|intern(?:ship)?(?![a-z])|סטודנט|התמחות|data entry|הזנת נתונים|annotat|labell?ing|תיוג|validation|וולידציה|ואלידציה", re.I)


# Executive-level titles: not a realistic target at a few years of experience.
_TOO_SENIOR = re.compile(
    r"(?<![a-z])(vp|svp|evp|vice president|head of|director|chief|principal|c[eofit]o)(?![a-z])"
    r"|סמנכ|מנהל(?:ת)? (?:אגף|מחלקה)|ראש (?:אגף|תחום)", re.I)


def _visible_categories() -> list[str]:
    wanted = set(_profile_ui("categories", []) or [])
    return [c for c in ROLE_CATEGORIES if c not in _NICHE_CATS or c in wanted]


def _hide_entry_default(profile: dict) -> bool:
    explicit = ((profile or {}).get("ui_defaults") or {}).get("hide_entry_level")
    if explicit is not None:
        return bool(explicit)
    ui = (profile or {}).get("ui_defaults") or {}
    return not (ui.get("student") or matching._dataq_background(profile))


def _job_years(job: dict):
    """Years of experience the posting asks for: the source's structured value if
    it has one, else parsed from the description; None when it does not say."""
    if "_yrs" not in job:
        y = job.get("years_required")
        job["_yrs"] = y if isinstance(y, (int, float)) else matching.years_required(job.get("description", ""))
    return job["_yrs"]


def _job_categories(job: dict) -> list[str]:
    if "_cats" not in job:
        job["_cats"] = [c for c in ROLE_CATEGORIES if _matches_categories(job, [c])]
    return job["_cats"]


def _reset_result_filters():
    for k in [k for k in st.session_state if k.startswith("rf_")]:
        del st.session_state[k]


def _result_filters(jobs: list[dict], lang: str) -> list[dict]:
    he = lang == "he"
    L = (lambda h, e: h if he else e)

    present_sources = sorted({j["source"] for j in jobs})
    present_cats = [c for c in _visible_categories() if any(c in _job_categories(j) for j in jobs)]
    site_opts = {k: (v[0] if he else v[1]) for k, v in _SITE_TYPES.items()
                 if any(j["source"] in v[2] for j in jobs)}

    with st.expander(L("🎛️ סינון ומיון תוצאות", "🎛️ Filter & sort results"), expanded=True):
        r1 = st.columns(4)
        fs_i = r1[0].selectbox(L("נראתה לראשונה", "First seen"), range(len(_FS_OPTIONS)),
                               format_func=lambda i: _FS_OPTIONS[i][1 if he else 2], key="rf_fs",
                               index=_option_idx(_FS_OPTIONS, _profile_ui("fs_days", _DEFAULT_FS_DAYS)))
        po_i = r1[1].selectbox(L("תאריך המשרה באתר", "Posted date"), range(len(_POSTED_OPTIONS)),
                               format_func=lambda i: _POSTED_OPTIONS[i][1 if he else 2], key="rf_posted",
                               index=_option_idx(_POSTED_OPTIONS, _profile_ui("posted_days", _DEFAULT_POSTED_DAYS)))
        sort_i = r1[2].selectbox(L("מיון", "Sort by"), range(len(_SORT_OPTIONS)),
                                 format_func=lambda i: _SORT_OPTIONS[i][1 if he else 2], key="rf_sort")
        text = r1[3].text_input(L("חיפוש חופשי", "Text search"), key="rf_text",
                                placeholder=L("תפקיד / חברה / עיר", "title / company / city"))

        r2 = st.columns(3)
        cats = r2[0].multiselect(L("סוג משרה (תחום)", "Job type (category)"), present_cats, key="rf_cats")
        sites = r2[1].multiselect(L("סוג אתר", "Site type"), list(site_opts),
                                  format_func=lambda k: site_opts[k], key="rf_sites")
        srcs = r2[2].multiselect(L("מקור", "Source"), present_sources, key="rf_srcs")

        r3 = st.columns([2, 2, 2, 2])
        keep_undated = r3[0].checkbox(L("כלול משרות בלי תאריך באתר", "Include jobs with no posted date"),
                                      value=True, key="rf_undated")
        hide_anon = r3[1].checkbox(L("הסתר משרות חסויות (בלי שם חברה)", "Hide confidential (no company name)"),
                                   value=False, key="rf_anon")
        yrs_i = r3[3].selectbox(L("ניסיון נדרש", "Required experience"), range(len(_MAX_YEARS_OPTIONS)),
                                index=_profile_ui("max_years_idx", _DEFAULT_MAX_YEARS_IDX), key="rf_maxyrs",
                                format_func=lambda i: _MAX_YEARS_OPTIONS[i][1 if he else 2])
        strict_rel = st.columns(1)[0].checkbox(L("הסתר משרות שלא קשורות לרקע שלי (אלא אם ג'וניור)", "Hide roles unrelated to my background (unless entry-level)"),
                                    value=_profile_ui("strict_relevance", True), key="rf_relevance")
        hide_senior = st.columns(1)[0].checkbox(
            L("הסתר משרות בכירות מדי (דירקטור, סגן נשיא, Head of, Chief)", "Hide executive-level roles (Director, VP, Head of, Chief)"),
            value=_profile_ui("hide_too_senior", True), key="rf_toosenior")
        hide_title_city = st.columns(1)[0].checkbox(
            L("הסתר משרות שהכותרת או החברה (במטה) מציינות עיר מחוץ למרכז", "Hide jobs whose title or company base names a city outside the center"),
            value=True, key="rf_titlecity")
        hide_entry = st.columns(1)[0].checkbox(
            L("הסתר משרות סטודנט, התמחות, הזנת נתונים ותיוג", "Hide student, internship, data-entry and labeling roles"),
            value=_hide_entry_default(st.session_state.get("profile", {})), key="rf_hide_entry")
        only_new = r3[0].checkbox(L("רק חדשות מאז הביקור האחרון", "Only new since last visit"), value=False, key="rf_onlynew")
        show_hidden = r3[2].checkbox(L("הצג שסימנתי כלא רלוונטי", "Show ones I rejected"), value=False, key="rf_showhidden")
        hide_learned = r3[1].checkbox(L("הסתר משרות דומות למה שדיווחתי", "Hide jobs like ones I reported"),
                                      value=True, key="rf_learned")
        r3[2].button(L("איפוס", "Reset"), on_click=_reset_result_filters, key="rf_reset_btn")

    fs_max, po_max = _FS_OPTIONS[fs_i][0], _POSTED_OPTIONS[po_i][0]
    marks = _load_feedback()
    max_years = _MAX_YEARS_OPTIONS[yrs_i][0]
    allowed_by_site = set().union(*(_SITE_TYPES[k][2] for k in sites)) if sites else None
    needle = text.strip().lower()
    fb_model = _feedback_model() if hide_learned else None
    n_learned = 0

    out = []
    for j in jobs:
        if fs_max is not None:
            age = _days_since(j.get("first_seen"))
            if age is None or age > fs_max:
                continue
        if po_max is not None:
            age = _days_since(j.get("date"))
            if age is None:
                if not keep_undated:
                    continue
            elif age > po_max:
                continue
        if cats and not any(c in _job_categories(j) for c in cats):
            continue
        if allowed_by_site is not None and j["source"] not in allowed_by_site:
            continue
        if srcs and j["source"] not in srcs:
            continue
        if hide_anon and not (j.get("company") or "").strip():
            continue
        if max_years is not None:
            yrs = _job_years(j)
            if yrs is not None and yrs > max_years:
                continue
        if strict_rel and not matching.passes_relevance(j, st.session_state.get("profile", {})):
            continue
        if hide_entry and _ENTRY_NOISE.search(j.get("title", "") or ""):
            continue
        if hide_senior and _TOO_SENIOR.search(j.get("title", "") or ""):
            continue
        if hide_title_city and job_city_off_center(j):
            continue
        if only_new and not j.get("_new"):
            continue
        if not show_hidden and (marks.get(_feedback_key(j)) or {}).get("label") == "irrelevant":
            continue
        if fb_model and fb_model.get("n") and matching.learned_exclusion(j, fb_model):
            n_learned += 1
            continue
        if needle and needle not in " ".join(
                (j.get("title", ""), j.get("company", ""), j.get("location", ""))).lower():
            continue
        out.append(j)

    if n_learned:
        st.caption(f"🧠 {n_learned} " + L("משרות הוסתרו כי הן דומות למה שדיווחת כלא רלוונטי (ביטול: בטל את הסימון בסינון)",
                                          "jobs hidden because they resemble ones you reported (untick the filter to see them)"))

    key = _SORT_OPTIONS[sort_i][0]
    if key == "posted":
        out.sort(key=lambda j: (_iso_or_empty(j.get("date")), _iso_or_empty(j.get("first_seen"))), reverse=True)
    elif key == "match":
        out.sort(key=lambda j: j.get("match", 0), reverse=True)
    elif key == "company":
        out.sort(key=lambda j: (j.get("company") or "~").lower())
    else:
        out.sort(key=_freshness_key, reverse=True)
    return out


def _render_jobs(lang: str):
    profile = st.session_state.profile

    # ── Row 1: Category + Experience ─────────────────────────────────────────
    col_cat, col_exp = st.columns([5, 2])
    location = "center"  # always filter to TLV area

    with col_cat:
        cat_label = "תחומים" if lang == "he" else "Role Categories"
        selected_categories = st.multiselect(
            cat_label,
            _visible_categories(),
            default=[c for c in _profile_ui("categories", ["📊 Data & Analytics", "💼 Business & Operations", "🧭 Consulting", JUNIOR_FINANCE]) if c in ROLE_CATEGORIES],
            label_visibility="collapsed",
            placeholder="בחר תחומים..." if lang == "he" else "Select categories...",
        )

    with col_exp:
        exp_levels = list(EXPERIENCE_LEVELS.keys())
        exp_level = st.selectbox(
            "ניסיון" if lang == "he" else "Experience",
            exp_levels,
            index=exp_levels.index(_profile_ui("exp_level", "Mid (2-5 שנים)")),
            label_visibility="collapsed",
        )

    # ── Missed a job? Teach the title ────────────────────────────────────────
    with st.expander("➕ משרה שפספסנו? הוסף כותרת או לינק" if lang == "he" else "➕ Missed a job? Add its title or link",
                     expanded=False):
        st.caption("הדבק כותרת (למשל Executive Business Partner) או לינק של משרה בלינקדאין. הכותרת נכנסת לחיפוש, לא מסוננת לעולם ומקבלת התאמה גבוהה."
                   if lang == "he" else
                   "Paste a title (e.g. Executive Business Partner) or a LinkedIn job link. It joins the search, is never filtered out and scores high.")
        ci, cb = st.columns([4, 1])
        ci.text_input("title", key="extra_title_input", label_visibility="collapsed",
                      placeholder="Executive Business Partner / https://www.linkedin.com/jobs/view/...")
        cb.button("הוסף" if lang == "he" else "Add", key="extra_title_add", on_click=_add_extra_cb)
        msg = st.session_state.pop("extra_title_msg", None)
        if msg:
            (st.success if msg[0] == "ok" else st.warning)(
                (f"נוסף: {msg[1]}. יכנס בחיפוש הבא (אפשר ללחוץ חפש)." if lang == "he" else f"Added: {msg[1]}. Used from the next search.")
                if msg[0] == "ok" else ("לא הצלחתי לזהות כותרת מהלינק, הקלד אותה ידנית." if lang == "he" else "Couldn't read a title from that link; type it instead."))
        cur = _extra_titles()
        if cur:
            keep = st.multiselect("הכותרות שהוספתי (הסרה = מחיקה)" if lang == "he" else "My added titles (remove to delete)",
                                  cur, default=cur, key="extra_keep_" + _stable_hash("|".join(cur)))
            if set(keep) != set(cur):
                set_extra_titles(keep)
                st.rerun()

    # ── Row 2: Custom role + Sources + Search ────────────────────────────────
    col_custom, col_src, col_btn = st.columns([3, 2, 1])

    with col_custom:
        custom_role = st.text_input(
            "תפקיד ספציפי (אופציונלי)" if lang == "he" else "Specific role (optional)",
            placeholder="e.g. Pricing Analyst",
            label_visibility="collapsed",
        )

    with col_src:
        sources = st.multiselect(
            "מקורות" if lang == "he" else "Sources",
            ALL_SOURCES,
            default=DEFAULT_SOURCES,
            label_visibility="collapsed",
        )

    with col_btn:
        search_label = "🔍 " + ("חפש" if lang == "he" else "Search")
        do_search = st.button(search_label, type="primary", use_container_width=True)

    # ── Run search ────────────────────────────────────────────────────────────
    if do_search:
        if not selected_categories and not custom_role.strip():
            st.warning("בחר לפחות תחום אחד או הכנס תפקיד ספציפי." if lang == "he"
                       else "Select at least one category or enter a specific role.")
            return

        queries = get_search_queries(selected_categories, custom_role)

        # Build a human-readable summary of what we're searching
        all_titles = []
        for cat in selected_categories:
            all_titles.extend(ROLE_CATEGORIES.get(cat, []))
        if custom_role.strip():
            all_titles.append(custom_role.strip())

        with st.spinner("מחפש משרות..." if lang == "he" else "Searching jobs..."):
            jobs = search_jobs(queries, sources, location, exp_level, selected_categories)
            for job in jobs:
                job["match"] = score_job(job, profile)
            # Ordered across all sources by when we first saw the listing —
            # most recently discovered first — with the source's posted date
            # only breaking ties inside the same first-seen day.
            jobs.sort(key=_freshness_key, reverse=True)
            st.session_state.job_results = jobs
            st.session_state.job_query = ", ".join(queries[:3])
            st.session_state.selected_categories = selected_categories
            auto_refresh.save_settings(selected_categories, exp_level, sources, custom_role)
            auto_refresh.save_results(jobs, auto=False)
            st.session_state.new_job_ids = (
                st.session_state.get("new_job_ids", set()) | auto_refresh.mark_new([j["id"] for j in jobs], {j["id"]: j.get("ckey") for j in jobs}))
            st.session_state.results_ts = datetime.now().isoformat(timespec="seconds")
            st.session_state.results_auto = False

    # Opening the page: show the latest stored results (written by the
    # background refresh or the last manual search) instead of an empty page.
    if "job_results" not in st.session_state:
        saved = auto_refresh.load_results()
        if saved and saved["jobs"]:
            st.session_state.job_results = saved["jobs"]
            st.session_state.results_ts = saved["ts"]
            st.session_state.results_auto = saved.get("auto", False)
            st.session_state.new_job_ids = auto_refresh.mark_new([j["id"] for j in saved["jobs"]], {j["id"]: j.get("ckey") for j in saved["jobs"]})

    jobs = st.session_state.get("job_results", [])
    new_ids = st.session_state.get("new_job_ids", set())
    for j in jobs:
        j["_new"] = j["id"] in new_ids

    if not jobs:
        if auto_refresh.is_running():
            st.info("🔄 החיפוש הראשון רץ ברקע (כ-5 דקות). הדף יתרענן לבד ויציג את המשרות." if lang == "he"
                    else "🔄 The first search is running in the background (about 5 minutes). This page reloads itself.")
            import streamlit.components.v1 as components
            components.html("<script>setTimeout(function(){window.parent.location.reload();},20000);</script>", height=0)
        else:
            st.info("לא נמצאו משרות — לחץ חפש." if lang == "he" else "No results yet — click Search.")
        return

    ts = st.session_state.get("results_ts")
    if ts:
        hrs = auto_refresh.age_hours(ts)
        ago = (f"לפני {int(hrs * 60)} דקות" if hrs < 1 else f"לפני {int(hrs)} שעות") if lang == "he" else (
            f"{int(hrs * 60)} min ago" if hrs < 1 else f"{int(hrs)} h ago")
        how = ("רענון אוטומטי" if lang == "he" else "auto-refresh") if st.session_state.get("results_auto") else (
            "חיפוש ידני" if lang == "he" else "manual search")
        n_new = sum(1 for j in jobs if j.get("_new"))
        st.caption(f"🕒 {'עודכן' if lang == 'he' else 'Updated'} {ago} ({how})"
                   + (f" · 🆕 {n_new} " + ("חדשות מאז הביקור האחרון" if lang == "he" else "new since your last visit")
                      if n_new else ""))

    if HIREME_STATUS["state"] in ("expired", "not_logged_in"):
        st.warning("HireMe: ההתחברות פגה — הרץ python -m tools.site_login hiremetech" if lang == "he"
                   else "HireMe: login expired — run python -m tools.site_login hiremetech")

    filtered = _result_filters(jobs, lang)

    # Source breakdown chips
    src_counts: dict[str, int] = {}
    for j in filtered:
        src_counts[j["source"]] = src_counts.get(j["source"], 0) + 1

    count_label = (
        f"מוצגות <b>{len(filtered)}</b> משרות מתוך {len(jobs)}" if lang == "he"
        else f"Showing <b>{len(filtered)}</b> of {len(jobs)} jobs"
    )
    if not filtered:
        st.info("אין משרות שעונות על הסינון — נסה לאפס." if lang == "he"
                else "No jobs match the filters — try resetting.")
        return
    chips = "  ".join(
        f'<span style="color:{SOURCE_COLORS.get(s,"#6b7280")};font-size:0.78rem">● {s} ({n})</span>'
        for s, n in src_counts.items()
    )
    st.markdown(
        f'<div style="margin-bottom:0.75rem">{count_label} &nbsp;&nbsp; {chips}</div>',
        unsafe_allow_html=True,
    )

    # ── Job cards ─────────────────────────────────────────────────────────────
    for job in filtered:
        render_job_card(job, lang, key_prefix="js_")


def _add_to_tracker(job: dict):
    apps = st.session_state.get("applications", [])
    if any(a.get("id") == job.get("id") for a in apps):
        return
    apps.append({
        "id": job.get("id"),
        "title": job.get("title"),
        "company": job.get("company"),
        "location": job.get("location"),
        "url": job.get("url"),
        "source": job.get("source"),
        "description": (job.get("description") or "")[:2000],  # for interview prep
        "stage": "Saved",
        "date_saved": datetime.now().strftime("%Y-%m-%d"),
        "date_applied": "",
        "notes": "",
        "cv_version": "",
    })
    st.session_state.applications = apps
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(APPLICATIONS_PATH, "w", encoding="utf-8") as f:
        json.dump(apps, f, ensure_ascii=False, indent=2)
