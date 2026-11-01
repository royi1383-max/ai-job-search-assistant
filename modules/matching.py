"""Job-to-candidate fit scoring.

score(job, profile) -> dict with a 0..1 `score`, per-dimension values, human
readable reasons and red flags. Replaces the old "share of profile skills that
appear in the text" ratio, which scored 0% for any job without a description
and ignored seniority, role family and hard requirements.

Dimensions:
  role       title vs the candidate's target role families
  seniority  years required (description) or title level vs candidate experience
  skills     tools the posting names vs tools the candidate has (with family credit)
  flags      hard requirements the candidate can't meet (degree, licence, language)
"""
import re

# ── Role families ─────────────────────────────────────────────────────────────

_CORE = [
    r"business (data )?analyst", r"data analyst", r"product analyst", r"bi analyst",
    r"business intelligence (analyst|developer)", r"analytics? (analyst|specialist|lead)",
    r"insights? analyst", r"growth analyst", r"marketing analyst", r"reporting analyst",
    r"אנליסט(ית)? (נתונים|עסקי|מוצר|bi|שיווק|דאטה)", r"דאטה אנליסט", r"אנליסט(ית)? bi",
]
_ADJACENT = [
    r"operations (manager|coordinator|associate|lead|specialist|analyst)", r"operation(s|al) excellence", r"continuous improvement", r"organi[sz]ation(al)? (and|&) methods", r"org(anization)? ?(&|and) ?methods", r"o&m analyst", r"organi[sz]ational (consultant|development)", r"(operations|process|business|management|strategy) consult", r"consulting (analyst|associate)", r"(^|\s)consultant", r"ארגון ושיטות", r"תפעול", r"אופרציה", r"מצוינות תפעולית", r"מצויינות תפעולית", r"שיפור (מתמיד|תהליכים)", r"ייעול תהליכים", r"פיתוח ארגוני", r"יועץ|יועצת|ייעוץ", 
    r"(executive )?business partner", r"business manager", r"(strategic|special) projects", r"founders?.?s? office", r"office of the ceo", r"operations associate", r"שותפ(ה|ים)? עסק", r"אופרציה עסקית",
    r"business operations", r"bizops", r"operations analyst", r"strategy (&|and) operations",
    r"strategic (finance|analyst)", r"product operations", r"pricing analyst", r"analytics engineer",
    r"data scientist", r"bi developer", r"data engineer", r"product manager", r"program manager",
    r"מפתח(ת)? bi", r"commercial analyst", r"revenue operations", r"sales operations", r"supply chain analyst",
    r"process (analyst|improvement)", r"industrial engineer", r"מהנדס(ת)? תעשייה", r"ניתוח (נתונים|עסקי)",
    r"אנליסט(ית)? (תפעול|תמחור|אסטרטגי)", r"אנליסט", r"מנהל(ת)? מוצר", r"בקרת? תפעול",
]
# data quality / annotation / AI-data operations: a fit only when the candidate's own background has it
_DATAQ = [
    r"data (quality|annotation|labell?ing|curation|operations)", r"(annotation|labell?ing) (specialist|analyst|lead|qa)",
    r"ai (data|operations|trainer|quality)", r"(llm|model) evaluat", r"trust (&|and) safety", r"content quality",
    r"ml data", r"dataops", r"תיוג", r"מתייג", r"איכות נתונים", r"אנליסט(ית)? איכות",
]
_DATAQ_BG = re.compile(r"annotat|labell?ing|data quality|ml data|תיוג|מתייג|trust (&|and) safety", re.I)


_PROFILE_RE: dict = {}


def _ui(profile, key, default=None):
    return ((profile or {}).get("ui_defaults") or {}).get(key, default)


def _profile_re(profile, key):
    """Compiled union of the profile's own title patterns (ui_defaults[key]), or None."""
    pats = tuple(_ui(profile, key) or ())
    if not pats:
        return None
    if pats not in _PROFILE_RE:
        _PROFILE_RE[pats] = re.compile("|".join(f"(?:{p})" for p in pats), re.I)
    return _PROFILE_RE[pats]


_PROFILE_HIT = "matches the roles you target"


def _extra_titles_re(profile):
    """Titles the candidate added by hand ("a job you missed"): substring match on the job title."""
    titles = tuple(t.strip().lower() for t in ((profile or {}).get("extra_titles") or []) if t and t.strip())
    if not titles:
        return None
    if titles not in _PROFILE_RE:
        _PROFILE_RE[titles] = re.compile("|".join(re.escape(t) for t in titles), re.I)
    return _PROFILE_RE[titles]


def _dataq_background(profile) -> bool:
    if not profile:
        return False
    blob = " ".join(str(profile.get(k, "")) for k in ("summary", "experience_text", "target_roles", "skills"))
    return bool(_DATAQ_BG.search(blob))


_FINANCE = [
    r"finance (analyst|associate)", r"corporate finance", r"investment", r"equity", r"venture capital", r"research analyst",
    r"fund (analyst|associate)", r"financial analyst", r"fp&a", r"equity (research|analyst)", r"credit (analyst|risk)", r"investment (analyst|associate)",
    r"risk analyst", r"treasury", r"actuar", r"portfolio (analyst|manager)", r"audit", r"accountant",
    r"אנליסט(ית)? (פיננסי|השקעות|אשראי|סיכונים|מאקרו|מחקר|כלכלי|תיק)", r"אקטואר", r"פיננסי", r"השקעות", r"רו\"ח",
    r"מימון", r"בנקאי",
]
_NOT_ANALYTICS = [
    r"software engineer", r"developer", r"devops", r"qa\b", r"sales (rep|executive|manager)", r"account (executive|manager)",
    r"recruiter", r"designer", r"customer (success|support)", r"hr\b", r"legal", r"counsel", r"security (engineer|analyst)",
    r"threat", r"soc analyst", r"marketing manager", r"office manager", r"מפתח", r"מהנדס תוכנה", r"נציג", r"מגייס",
]


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


# operations/consulting titles that are technical, not business: kept out of "related"
_TECH_OPS = re.compile(
    r"\b(it|devops|secops|network|security|technical|field|infrastructure|data ?center|warehouse|logistics center|store)\b"
    r"|\b(sap|erp|oracle|salesforce|servicenow|dynamics)\b|מחשוב|סייבר|מחסן|אבטחת מידע|תשתיות"
    r"|\b(flight|aviation|airline|airport|pilot|drone|people|hr|human resources|recruit(er|ing|ment)?|receptionist|office|facilit(y|ies)|bookkeep(er|ing)|payroll|customer (support|success|service)|call center|support|production|manufactur(e|ing)|restaurant|hotel|driver|courier|kitchen|clinic(al)?|nurse|teacher)|פיילוט|טיסות|תעופה|משאבי אנוש|קבלה|פקידה|חשבות שכר|הנהלת חשבונות|שירות לקוחות|תמיכה|ייצור|מסעדה|מלון|נהג|שליח", re.I)


def role_fit(title: str, profile: dict | None = None) -> tuple[float, str, bool]:
    """-> (0..1, reason, finance_family)"""
    t = title.lower()
    extra = _extra_titles_re(profile)
    if extra and extra.search(t):
        return 0.95, "matches a title you added by hand", False
    if _any(_FINANCE, t):
        return 0.25, "role is in finance/investments, which usually asks for a finance degree", True
    core = _profile_re(profile, "core_patterns")
    if core and core.search(t):
        ex = _profile_re(profile, "core_exclude")
        if not (ex and ex.search(t)):
            return 0.95, _PROFILE_HIT, False
    if (_ui(profile, "student") and re.search(r"student|intern|סטודנט|התמחות", t)
            and not re.search(r"engineer|developer|devops|software|מפתח|מהנדס תוכנה", t) and not _TECH_OPS.search(t)):
        ex = _profile_re(profile, "core_exclude")
        if not (ex and ex.search(t)):
            return 0.6, "student position: a way in, even outside your main roles", False
    if _any(_DATAQ, t) and not _any(_NOT_ANALYTICS[:1] + [r"engineer", r"developer", r"devops"], t):
        if _dataq_background(profile):
            return 0.9, "data quality / annotation / AI-data role, matches your background", False
        return 0.3, "data-quality / annotation work, outside your background", False
    if _any(_CORE, t):
        return 1.0, "core analyst role (business / data / product / BI)", False
    if _any(_ADJACENT, t):
        if _TECH_OPS.search(t):
            return 0.1, "technical operations/consulting, not a business role", False
        return 0.6, "adjacent to your target roles", False
    if _any(_NOT_ANALYTICS, t):
        return 0.1, "role is outside the analyst family", False
    return 0.2, "title doesn't clearly match your target roles", False


# ── Seniority ─────────────────────────────────────────────────────────────────

_YEARS = re.compile(
    r"(\d{1,2})\s*(?:[-–]|to|עד)?\s*(\d{1,2})?\s*\+?\s*(?:years?|yrs?|שנות|שנים|שנה)\b[^.\n]{0,40}?(?:experience|ניסיון)"
    r"|(?:experience|ניסיון)[^.\n]{0,30}?(\d{1,2})\s*(?:[-–]|to|עד)?\s*(\d{1,2})?\s*\+?\s*(?:years?|yrs?|שנות|שנים|שנה)",
    re.I,
)


def years_required(text: str):
    """Lowest 'N years of experience' figure in the text, or None."""
    vals = []
    for m in _YEARS.finditer(text or ""):
        nums = [int(x) for x in m.groups() if x]
        if nums and nums[0] <= 20:
            vals.append(nums[0])
    return min(vals) if vals else None


_LEVELS = [
    (r"\b(vp|vice president|head of|director|chief|principal|staff)\b|סמנכ|מנהל(ת)? (אגף|מחלקה)|ראש (צוות|תחום)", 0.1, "director/head-level title"),
    (r"\b(lead|team lead)\b|\bleader\b|ראש צוות", 0.2, "lead-level title"),
    (r"\b(senior|sr\.?|iii)\b|בכיר", 0.55, "senior title"),
    (r"\b(intern|internship|student|working student)\b|סטודנט|התמחות", 0.35, "student/intern role (below your level)"),
    (r"\b(junior|jr\.?|entry|graduate|associate)\b|ג'ונ|בוגר", 0.8, "junior-level title"),
]


_ENTRY_TITLE = re.compile(r"intern|student|junior|\bjr\b|entry|graduate|associate|coordinator|סטודנט|התמחות|ג'ונ|בוגר|רכז", re.I)


_STUDENT_SENIOR = re.compile(r"\b(senior|sr\.?|lead|principal|head|director|vp)\b|בכיר|בכירה|ראש צוות|סמנכ", re.I)


def seniority_fit(title: str, desc: str, candidate_years: float, student: bool = False) -> tuple[float, str]:
    t = title.lower()
    stage = []
    if student:
        stage = [(_STUDENT_SENIOR.pattern, 0.15, "senior role, above your stage")]
        if _ENTRY_TITLE.search(t) and not _STUDENT_SENIOR.search(t):
            stage = [(_ENTRY_TITLE.pattern, 1.0, "student / entry-level role, fits your stage")]
    for pat, val, label in stage + _LEVELS:
        if re.search(pat, t, re.I):
            title_val, title_reason = val, label
            break
    else:
        title_val, title_reason = 0.95, "no seniority marker in title"
    yrs = years_required(desc)
    if yrs is None:
        return title_val, title_reason
    gap = yrs - candidate_years
    if gap <= 0:
        yrs_val = 1.0 if yrs >= 1 else 0.8
    elif gap <= 1:
        yrs_val = 0.7
    elif gap <= 2:
        yrs_val = 0.45
    else:
        yrs_val = 0.2
    return min(yrs_val, title_val if title_val <= 0.55 else 1.0), f"asks for {yrs}+ years (you have ~{candidate_years:g})"


# ── Skills ────────────────────────────────────────────────────────────────────

_TOOLS = {
    "sql": r"\bsql\b", "python": r"\bpython\b", "r": r"(?<![\w.])r(?: language|\b programming)",
    "excel": r"\bexcel\b", "tableau": r"\btableau\b", "power bi": r"\bpower ?bi\b", "looker": r"\blooker\b",
    "qlik": r"\bqlik", "metabase": r"\bmetabase\b", "bigquery": r"\bbig ?query\b", "snowflake": r"\bsnowflake\b",
    "redshift": r"\bredshift\b", "databricks": r"\bdatabricks\b", "dbt": r"\bdbt\b", "amplitude": r"\bamplitude\b",
    "mixpanel": r"\bmixpanel\b", "google analytics": r"\bgoogle analytics\b|\bga4\b", "a/b testing": r"a/?b test|experiment",
    "statistics": r"\bstatistic|סטטיסטיק", "etl": r"\betl\b", "airflow": r"\bairflow\b", "spark": r"\bspark\b",
    "salesforce": r"\bsalesforce\b", "sap": r"\bsap\b",
}
_FAMILIES = [
    ({"tableau", "power bi", "looker", "qlik", "metabase"}, 0.7),
    ({"bigquery", "snowflake", "redshift", "databricks", "sql"}, 0.8),
    ({"amplitude", "mixpanel", "google analytics"}, 0.5),
]
_PROFILE_ALIASES = {
    "sql": "sql", "python": "python", "bigquery": "bigquery", "looker": "looker", "power bi": "power bi",
    "excel": "excel", "a/b testing": "a/b testing", "hypothesis testing": "statistics", "statistics": "statistics",
    "product analytics": "amplitude",
}


def candidate_tools(profile: dict) -> set[str]:
    have = set()
    for s in profile.get("skills", []):
        core = re.sub(r"\s*\(.*?\)\s*", " ", s).strip().lower()
        for key, tool in _PROFILE_ALIASES.items():
            if key in core:
                have.add(tool)
    return have


def skills_fit(text: str, profile: dict) -> tuple[float | None, list[str], list[str]]:
    """-> (0..1 or None when the posting names no tools, matched, missing)"""
    wanted = [k for k, pat in _TOOLS.items() if re.search(pat, text, re.I)]
    if not wanted:
        return None, [], []
    have = candidate_tools(profile)
    credit, matched, missing = 0.0, [], []
    for tool in wanted:
        if tool in have:
            credit += 1.0
            matched.append(tool)
            continue
        best = 0.0
        for fam, val in _FAMILIES:
            if tool in fam and (have & fam or (fam == {"amplitude", "mixpanel", "google analytics"} and "amplitude" in have)):
                best = max(best, val)
        credit += best
        (matched if best >= 0.7 else missing).append(tool)
    return credit / len(wanted), matched, missing


# ── Hard requirements ─────────────────────────────────────────────────────────

_FIN_DEGREE = re.compile(
    r"(degree|b\.?a\.?|b\.?sc\.?|bachelor)[^.\n]{0,40}(finance|economics|accounting)|"
    r"תואר[^.\n]{0,30}(כלכלה|מימון|חשבונאות|ראיית חשבון|מנהל עסקים)", re.I)
_ALT_DEGREE = re.compile(
    r"engineering|computer science|statistics|mathematics|information systems|industrial|data science|הנדסה|מדעי המחשב|סטטיסטיקה|מתמטיקה|מערכות מידע|הנדסת תעשייה",
    re.I)
_LICENCE = re.compile(r"\bcpa\b|\bcfa\b|\bactuar|רו\"ח|רואה חשבון|רישיון יועץ|רישיון מנהל תיקים|אקטואר", re.I)
_LANG = re.compile(r"(fluent|native|proficien)[^.\n]{0,25}(arabic|french|german|russian|spanish|japanese|mandarin)|"
                   r"(arabic|french|german|russian|spanish|japanese|mandarin)[^.\n]{0,25}(fluent|native|required)|ערבית ברמת שפת אם", re.I)
_CLEARANCE = re.compile(r"security clearance|סיווג בטחוני|סיווג ביטחוני", re.I)


def red_flags(text: str, profile: dict, finance_role: bool) -> tuple[float, list[str], list[str]]:
    """-> (multiplier, flags, positives)"""
    mult, flags, pos = 1.0, [], []
    edu = (profile.get("education") or "").lower()
    if _FIN_DEGREE.search(text) and not _ALT_DEGREE.search(text) and "financ" not in edu and "econom" not in edu:
        mult *= 0.7
        flags.append("asks for a finance/economics degree")
    elif re.search(r"industrial engineering|הנדסת תעשייה", text, re.I) and "industrial" in edu:
        pos.append("mentions industrial engineering (your degree)")
    if _LICENCE.search(text):
        mult *= 0.6
        flags.append("requires a professional licence (CPA/CFA/actuary)")
    if _LANG.search(text):
        mult *= 0.85
        flags.append("requires another language")
    if _CLEARANCE.search(text):
        flags.append("mentions security clearance")
    return mult, flags, pos


# ── Learning from the candidate's own marks ───────────────────────────────────

_GENERIC_TOKENS = {
    "analyst", "data", "business", "product", "senior", "junior", "manager", "lead", "specialist", "engineer",
    "israel", "team", "and", "the", "for", "with", "אנליסט", "אנליסטית", "נתונים", "עסקי", "מוצר", "בכיר", "בכירה",
    "מנהל", "מנהלת", "ית", "מומחה", "מומחית", "לחברת", "חברת", "בתחום", "אגף",
}
MIN_MARKS = 2   # a signal needs this many net marks before it moves the score


def _tokens(title: str) -> set[str]:
    return {t for t in re.findall(r"[a-z֐-׿&]{3,}", (title or "").lower()) if t not in _GENERIC_TOKENS}


def _company_norm(name: str) -> str:
    return re.sub(r"[^\w]", "", (name or "").lower())


# Closed list of reasons offered when the candidate reports a job as not relevant.
# code -> (Hebrew label, English label). Each one teaches the score differently.
REASONS = {
    "location": ("המיקום לא באמת באזור שלי", "Location isn't really in my area"),
    "construction": ("בנייה / הנדסת בניין / נדל\"ן, לא ניהול פרויקטים קלאסי", "Construction / civil engineering / real estate, not classic project work"),
    "activity": ("סוג התפקיד או הפעילות לא מה שחיפשתי", "The kind of work isn't what I'm after"),
    "too_senior": ("בכיר מדי / דורש יותר מדי ניסיון", "Too senior / asks for too much experience"),
    "too_junior": ("זוטר מדי", "Too junior"),
    "field": ("התחום או הענף לא מעניין אותי", "The industry doesn't interest me"),
    "keyword_only": ("מתאים למילת מפתח (ייעוץ, ניתוח...) אבל לא לתחום שרלוונטי לי", "Matches a keyword (consulting, analysis...) but not a field I want"),
    "company": ("לא רוצה את החברה הזו", "I don't want this company"),
    "other": ("אחר", "Other"),
}
_REASON_MIN = {"construction": 2, "activity": 2, "field": 2, "keyword_only": 2}   # same-word reports before a title word is penalised
_REASON_PENALTY = 0.45
# Reasons that are about the title's topic; the others (location, company, seniority) say
# nothing about its words and must not teach them.
_TITLE_REASONS = {None, "", "other", "activity", "construction", "field", "keyword_only"}
# Role words are what the candidate DOES want ("project", "operations"...), so they never
# become part of what a report teaches; only the domain words around them do.
_ROLE_WORDS = {
    "project", "projects", "program", "coordinator", "operations", "operation", "operational", "consultant",
    "consulting", "specialist", "assistant", "associate", "officer", "executive", "director", "head", "student",
    "intern", "internship", "pmo", "office", "services", "פרויקטים", "פרויקט", "רכז", "רכזת", "תפעול", "יועץ",
    "יועצת", "ייעוץ", "ניהול", "אופרציה", "סטודנט", "סטודנטית", "ארגון", "שיטות",
}


def _stem(t: str) -> str:
    """Crude stem so 'בניין' and 'בנייה', 'construction' and 'constructions' count as one word."""
    return t[:4] if re.search(r"[֐-׿]", t) else t[:6]


def _topic_words(title: str) -> set[str]:
    return {_stem(t) for t in _tokens(title) - _ROLE_WORDS}


def loc_key(location: str) -> str:
    return re.sub(r"[^\w]+", " ", (location or "").lower()).strip()


def build_feedback_model(irrelevant: list[dict], relevant: list[dict]) -> dict:
    """Turn marked jobs into per-title-word and per-company counts, plus what each
    reported reason teaches (see REASONS).

    irrelevant: jobs the candidate rejected (optionally with "reason", "location",
    "years"); relevant: jobs marked relevant, saved or applied to. Counts are net
    (rejections minus 2x endorsements), so one endorsement cancels a couple of
    rejections of the same word/company.
    """
    tok: dict[str, int] = {}
    comp: dict[str, int] = {}
    for jobs, w in ((irrelevant, 1), (relevant, -2)):
        for j in jobs:
            if w > 0 and j.get("reason") not in _TITLE_REASONS:
                continue
            for t in _tokens(j.get("title", "")):
                tok[t] = tok.get(t, 0) + w
            c = _company_norm(j.get("company", ""))
            if c:
                comp[c] = comp.get(c, 0) + w
    r_tok: dict[str, dict[str, int]] = {}
    locations: dict[str, int] = {}
    blocked: set[str] = set()
    senior_years, junior_n, construction = [], 0, False
    for j in irrelevant:
        r = j.get("reason")
        if r in _REASON_MIN:
            d = r_tok.setdefault(r, {})
            for t in _topic_words(j.get("title", "")):
                d[t] = d.get(t, 0) + 1
            construction = construction or r == "construction"
        elif r == "location" and loc_key(j.get("location", "")):
            k = loc_key(j["location"])
            locations[k] = locations.get(k, 0) + 1
        elif r == "company" and _company_norm(j.get("company", "")):
            blocked.add(_company_norm(j["company"]))
        elif r == "too_senior" and isinstance(j.get("years"), (int, float)):
            senior_years.append(j["years"])
        elif r == "too_junior":
            junior_n += 1
    return {"tokens": tok, "companies": comp, "n": len(irrelevant) + len(relevant),
            "r_tokens": r_tok, "locations": locations, "blocked": blocked, "construction": construction,
            "min_senior_years": min(senior_years) if senior_years else None, "junior_reports": junior_n}


def _feedback(job: dict, model: dict | None) -> tuple[float, list[str], list[str]]:
    """-> (multiplier, notes, strong): `strong` lists the reported reasons that matched
    this job closely enough to hide it from results by default."""
    if not model or not model.get("n"):
        return 1.0, [], []
    mult, notes, strong = 1.0, [], []
    title = job.get("title", "") or ""
    c = _company_norm(job.get("company", ""))
    if c and c in model.get("blocked", ()):
        mult *= 0.3
        notes.append("you said you don't want this company")
        strong.append("company")
    net_c = model["companies"].get(c, 0) if c else 0
    if net_c >= MIN_MARKS:
        mult *= 0.7
        notes.append("you marked other jobs at this company as not relevant")
    elif net_c <= -1:
        mult *= 1.1
        notes.append("you saved/liked jobs at this company")
    bad = sorted(t for t in _tokens(title) if model["tokens"].get(t, 0) >= MIN_MARKS)
    if bad:
        mult *= 0.8
        notes.append("similar title to jobs you rejected: " + ", ".join(bad[:3]))
    for reason, need in _REASON_MIN.items():
        hit = sorted(t for t in _topic_words(title) if model.get("r_tokens", {}).get(reason, {}).get(t, 0) >= need)
        if hit:
            mult *= _REASON_PENALTY
            notes.append(f"you reported similar jobs ({REASONS[reason][1]}): " + ", ".join(hit[:3]))
            strong.append(reason)
    if model.get("construction") and construction_domain(title, job.get("description", "") or ""):
        notes.append("you reported construction/real-estate work as not what you want")
        if "construction" not in strong:
            strong.append("construction")
    lk = loc_key(job.get("location", ""))
    if lk and model.get("locations", {}).get(lk, 0) >= 2:
        mult *= 0.5
        notes.append("you reported this location as not really in your area")
        strong.append("location")
    msy = model.get("min_senior_years")
    if msy is not None:
        yrs = job.get("years_required")
        if not isinstance(yrs, (int, float)):
            yrs = years_required(job.get("description", "") or "")
        if yrs is not None and yrs >= msy:
            mult *= 0.6
            notes.append(f"you reported jobs asking {msy}+ years as too senior")
            strong.append("too_senior")
    if model.get("junior_reports", 0) >= 2 and has_junior_marker(title):
        mult *= 0.7
        notes.append("you reported junior-level jobs as too junior")
    return mult, notes, strong


def feedback_adjust(job: dict, model: dict | None) -> tuple[float, list[str]]:
    """-> (multiplier, notes) from what the candidate marked before."""
    mult, notes, _ = _feedback(job, model)
    return mult, notes


def learned_exclusion(job: dict, model: dict | None) -> list[str]:
    """Reasons (REASONS codes) under which this job resembles ones the candidate reported."""
    return _feedback(job, model)[2]


# ── Junior finance / investment track ────────────────────────────────────────
# The candidate has no finance background but is open to entry-level
# investment-analyst / associate roles, so those get their own category and are
# kept only when the posting is genuinely junior-eligible.

_SENIOR_TITLE = re.compile(
    r"\b(senior|sr\.?|lead|principal|director|head|vp|manager|partner)\b|בכיר|בכירה|מנהל|מנהלת|ראש צוות|סמנכ", re.I)
_JUNIOR_TITLE = re.compile(
    r"\b(junior|jr\.?|entry|graduate|intern|student|trainee|associate)\b|ג'ונ|זוטר|בוגר|סטודנט|ללא ניסיון|אסוסייט", re.I)


def has_junior_marker(title: str) -> bool:
    return bool(_JUNIOR_TITLE.search(title or ""))


def junior_eligible(job: dict) -> bool:
    """No senior marker in the title and no ask for more than 2 years of experience."""
    if _SENIOR_TITLE.search(job.get("title", "") or ""):
        return False
    yrs = years_required(job.get("description", "") or "")
    return yrs is None or yrs <= 2


# ── Relevance tier: how clearly a title connects to the candidate's background ──
# core     business / data / product / BI analyst (what the candidate did)
# related  close neighbours: bizops, strategy & ops, pricing, industrial engineer...
# finance  investment / finance / economist roles (no finance degree)
# stretch  everything else (product manager, program manager, data engineer, ...)
# Anything that is not core/related is kept only when it is genuinely junior.

_RELATED = [
    r"operations (manager|coordinator|associate|lead|specialist|analyst)", r"operation(s|al) excellence", r"continuous improvement", r"organi[sz]ation(al)? (and|&) methods", r"org(anization)? ?(&|and) ?methods", r"o&m analyst", r"organi[sz]ational (consultant|development)", r"(operations|process|business|management|strategy) consult", r"consulting (analyst|associate)", r"(^|\s)consultant", r"ארגון ושיטות", r"תפעול", r"אופרציה", r"מצוינות תפעולית", r"מצויינות תפעולית", r"שיפור (מתמיד|תהליכים)", r"ייעול תהליכים", r"פיתוח ארגוני", r"יועץ|יועצת|ייעוץ", 
    r"(executive )?business partner", r"business manager", r"(strategic|special) projects", r"founders?.?s? office", r"office of the ceo", r"operations associate", r"שותפ(ה|ים)? עסק", r"אופרציה עסקית",
    r"business operations", r"bizops", r"strategy (&|and) operations", r"strategic analyst", r"product operations",
    r"pricing analyst", r"analytics engineer", r"bi developer", r"מפתח(ת)? bi", r"data scientist", r"commercial analyst",
    r"revenue operations", r"sales operations", r"process (analyst|improvement)", r"industrial engineer",
    r"מהנדס(ת)? תעשייה", r"ניתוח (נתונים|עסקי)", r"אנליסט(ית)? (תפעול|תמחור|אסטרטגי)", r"אנליסט",
    r"operations analyst", r"supply chain analyst",
]
_ECONOMIST = re.compile(r"כלכלן|כלכלנית|economist", re.I)


def relevance_tier(title: str) -> str:
    t = (title or "").lower()
    if _any(_CORE, t):
        return "core"
    if _any(_FINANCE, t) or _ECONOMIST.search(t):
        return "finance"
    if _any(_DATAQ, t) and not _TECH_OPS.search(t) and not re.search(r"engineer|developer|devops", t):
        return "related"
    if _any(_RELATED, t) and not _TECH_OPS.search(t):
        return "related"
    return "stretch"


_STRONG_SENIOR = re.compile(
    r"\b(senior|sr\.?|lead|principal|director|head|vp|partner)\b|בכיר|בכירה|ראש צוות|סמנכ", re.I)
_MANAGER = re.compile(r"\bmanager\b|מנהל|מנהלת", re.I)


def junior_evidence(job: dict) -> bool:
    """Positive sign the posting suits a beginner: a junior marker in the title or a
    stated requirement of at most 2 years. Senior/lead/director always block; the
    bare word "manager" blocks only without such evidence ("Associate Product
    Manager" is fine, "Product Manager" is not)."""
    title = job.get("title", "") or ""
    if _STRONG_SENIOR.search(title):
        return False
    yrs = job.get("years_required")
    if not isinstance(yrs, (int, float)):
        yrs = years_required(job.get("description", "") or "")
    evidence = bool(_JUNIOR_TITLE.search(title)) or (yrs is not None and yrs <= 2)
    return evidence


def passes_relevance(job: dict, profile: dict | None = None) -> bool:
    """core/related always pass; finance passes when junior-eligible (economists need
    a junior marker or <=1 year); anything else needs positive junior evidence."""
    extra = _extra_titles_re(profile)
    if extra and extra.search((job.get("title", "") or "").lower()):
        return True
    tier = relevance_tier(job.get("title", ""))
    if tier in ("core", "related"):
        return True
    if tier == "finance":
        if not junior_eligible(job):
            return False
        if _ECONOMIST.search(job.get("title", "") or ""):
            yrs = years_required(job.get("description", "") or "")
            return bool(_JUNIOR_TITLE.search(job.get("title", ""))) or (yrs is not None and yrs <= 1)
        return True
    return junior_evidence(job)


# ── Domain the candidate does not want ───────────────────────────────────────

_CONSTRUCTION = re.compile(
    r"construction|urban renewal|real[- ]estate|contractor|civil engineering|site manager|building (permit|project)|residential project|"
    r"בניה|בנייה|בניין|בניינים|הנדסאי|בנוי|התחדשות עירונית|פינוי[ -]?בינוי|תמ\"א|תמ״א|קבלן|קבלנים|נדל\"ן|נדלן|אתר בנייה|שיפוצים|אדריכל|מהנדס בניין|הנדסה אזרחית",
    re.I)


def construction_domain(title: str, desc: str) -> bool:
    """Construction / urban-renewal / real-estate project work: a title hit is
    decisive; in the description it takes two distinct hits (one stray mention
    in a company blurb is not enough)."""
    if _CONSTRUCTION.search(title or ""):
        return True
    return len({m.group(0).lower() for m in _CONSTRUCTION.finditer(desc or "")}) >= 2


# ── Combined ──────────────────────────────────────────────────────────────────

W_ROLE, W_SENIORITY, W_SKILLS = 0.40, 0.30, 0.30
_UNKNOWN_SKILLS = 0.5


def _candidate_years(profile: dict) -> float:
    override = _ui(profile, "years")
    if override is not None:
        return float(override)
    m = re.search(r"(\d+)\+?\s*years", profile.get("summary", "") or "", re.I)
    return float(m.group(1)) if m else 3.0


def score(job: dict, profile: dict, feedback: dict | None = None) -> dict:
    title = job.get("title", "") or ""
    desc = job.get("description", "") or ""
    text = f"{title}\n{desc}"

    r_val, r_reason, finance = role_fit(title, profile)
    if finance and _ui(profile, "junior_finance", True) and junior_eligible(job):
        r_val = 0.6 if has_junior_marker(title) else 0.45
        r_reason = "entry-level-friendly investment/finance role (you are open to junior finance)"
    s_val, s_reason = seniority_fit(title, desc, _candidate_years(profile), bool(_ui(profile, "student")))
    k_val, matched, missing = skills_fit(text, profile)
    mult, flags, positives = red_flags(text, profile, finance)
    if construction_domain(title, desc) and (not _ui(profile, "allow_construction") or (feedback or {}).get("construction")):
        mult *= 0.45
        flags.append("construction / urban-renewal / real-estate domain (outside your target)")

    base = W_ROLE * r_val + W_SENIORITY * s_val + W_SKILLS * (k_val if k_val is not None else _UNKNOWN_SKILLS)
    fb_mult, learned = feedback_adjust(job, feedback)
    total = base * mult * fb_mult
    if r_val <= 0.25:
        total = min(total, 0.35)
    if any(f.startswith("construction") for f in flags):
        total = min(total, 0.3)
    if r_reason != _PROFILE_HIT and not passes_relevance(job, profile):
        total = min(total, 0.3)
        flags.append("no clear link to your degree/experience and not entry-level")
    if s_val <= 0.2:
        total = min(total, 0.4)

    confidence = "high" if len(desc) > 300 else ("medium" if desc else "low")
    return {
        "score": round(max(0.0, min(total, 1.0)), 2),
        "role": (round(r_val, 2), r_reason),
        "seniority": (round(s_val, 2), s_reason),
        "skills": (None if k_val is None else round(k_val, 2), matched, missing),
        "flags": flags,
        "positives": positives,
        "learned": learned,
        "confidence": confidence,
    }
