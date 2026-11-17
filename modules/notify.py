"""E-mail digest of new relevant jobs, sent after each automatic refresh.

Only jobs that were never mailed before (by content key, so a re-posted listing does not repeat),
that pass the same relevance rules the Job Search page applies by default, and whose match score
is at least MIN_MATCH. Nothing is sent when there is nothing new.

Configuration is read from .env (see .env.example): JOBAI_SMTP_USER, JOBAI_SMTP_PASSWORD (a Gmail
app password) and optionally JOBAI_MAIL_TO. Without them the digest is skipped.
"""
import html
import json
import os
import smtplib
from datetime import datetime
from email.message import EmailMessage

from config import DATA_DIR

NOTIFIED_PATH = os.path.join(DATA_DIR, "notified_keys.json")
LOG_PATH = os.path.join(DATA_DIR, "notify_log.txt")
MIN_MATCH = 0.5
MAX_PER_MAIL = 15
MAX_REMEMBERED = 20000


def _log(msg: str) -> None:
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')} {msg}\n")
    except OSError:
        pass


def _load_notified() -> list[str]:
    try:
        with open(NOTIFIED_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _key(job: dict) -> str:
    return job.get("ckey") or str(job.get("id", ""))


def pick_jobs(jobs: list[dict], profile: dict) -> list[dict]:
    """Unmailed jobs worth a message, best match first."""
    from modules import job_search as js
    from modules import matching

    sent = set(_load_notified())
    marks = js._load_feedback()
    model = js._feedback_model()
    out = []
    for j in jobs:
        if _key(j) in sent or float(j.get("match") or 0) < MIN_MATCH or not j.get("url"):
            continue
        if (marks.get(js._feedback_key(j)) or {}).get("label") == "irrelevant":
            continue
        if model and model.get("n") and matching.learned_exclusion(j, model):
            continue
        if not matching.passes_relevance(j, profile):
            continue
        if js._TOO_SENIOR.search(j.get("title", "") or ""):
            continue
        out.append(j)
    out.sort(key=lambda j: float(j.get("match") or 0), reverse=True)
    return out


def _render(jobs: list[dict], extra: int) -> tuple[str, str]:
    rows, text = [], []
    for j in jobs:
        title, company = j.get("title", ""), j.get("company") or "—"
        meta = " · ".join(x for x in (company, j.get("location", ""), j.get("source", "")) if x)
        pct = round(float(j.get("match") or 0) * 100)
        rows.append(
            f'<tr><td style="padding:10px 0;border-bottom:1px solid #e5e7eb">'
            f'<a href="{html.escape(j["url"])}" style="font-size:16px;font-weight:600;color:#1d4ed8;text-decoration:none">{html.escape(title)}</a><br>'
            f'<span style="color:#4b5563;font-size:13px">{html.escape(meta)} · התאמה {pct}%</span></td></tr>'
        )
        text.append(f"{title}\n{meta} · התאמה {pct}%\n{j['url']}\n")
    more = f"<p style='color:#6b7280'>ועוד {extra} משרות חדשות באפליקציה.</p>" if extra else ""
    body = (f'<div dir="rtl" style="font-family:Segoe UI,Arial,sans-serif;max-width:640px">'
            f'<h2 style="margin:0 0 8px">{len(jobs)} משרות חדשות שמתאימות לך</h2>'
            f'<table style="width:100%;border-collapse:collapse">{"".join(rows)}</table>{more}</div>')
    plain = "\n".join(text) + (f"\nועוד {extra} באפליקציה.\n" if extra else "")
    return body, plain


def send_digest(jobs: list[dict], profile: dict) -> int:
    """Mail the new relevant jobs. Returns how many were sent (0 when skipped or failed)."""
    user = os.environ.get("JOBAI_SMTP_USER", "").strip()
    password = os.environ.get("JOBAI_SMTP_PASSWORD", "").strip()
    if not user or not password:
        return 0
    if not os.path.exists(NOTIFIED_PATH):
        # first run: everything on the board today is "already seen"; mail only what appears from now on
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(NOTIFIED_PATH, "w", encoding="utf-8") as f:
            json.dump([_key(j) for j in jobs][-MAX_REMEMBERED:], f)
        _log(f"first run: {len(jobs)} current jobs marked as seen, nothing sent")
        return 0
    picked = pick_jobs(jobs, profile)
    if not picked:
        return 0
    batch, extra = picked[:MAX_PER_MAIL], max(0, len(picked) - MAX_PER_MAIL)
    body, plain = _render(batch, extra)
    msg = EmailMessage()
    msg["Subject"] = f"🔔 {len(batch)} משרות חדשות: {batch[0].get('title', '')[:60]}"
    msg["From"] = user
    msg["To"] = os.environ.get("JOBAI_MAIL_TO", "").strip() or user
    msg.set_content(plain)
    msg.add_alternative(body, subtype="html")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
            s.login(user, password)
            s.send_message(msg)
    except Exception as e:
        _log(f"send failed: {type(e).__name__}")
        return 0
    sent = _load_notified() + [_key(j) for j in batch]
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(NOTIFIED_PATH, "w", encoding="utf-8") as f:
        json.dump(sent[-MAX_REMEMBERED:], f)
    _log(f"sent {len(batch)} (+{extra} left)")
    return len(batch)
