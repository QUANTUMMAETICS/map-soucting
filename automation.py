"""MapScout Automation Hub (v30) — email campaigns, drip sequences & auto-pilot rules.

Features:
  * Email campaigns  : audience presets -> personalized drafts in an outbox queue,
                       optional auto-send via the configured SMTP account.
  * Drip sequences   : multi-step follow-up chains with day-based delays, enrollment,
                       and automatic outbox generation as steps come due.
  * Auto-pilot rules : auto-stage / auto-tag / stale reminders / HOT alerts /
                       auto-enroll / scheduled CSV-XLSX exports.
  * Engine           : a lightweight asyncio loop that ticks every ~15s, honours the
                       global send-rate limit and per-send delay, and never blocks
                       the web server (all SMTP work runs in worker threads).

Security posture matches the v29 baseline: header-injection guards on every outbound
field, SSRF checks on SMTP hosts/webhooks, secret masking for stored credentials,
CSV/XLSX formula neutralisation via scheduler helpers, and no secrets in errors.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import smtplib
import sqlite3
import ssl
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx

import database as db
import scheduler as sched_mod
import security

# ---------------------------------------------------------------------------
# Constants

MAX_SUBJECT_LEN = 300
MAX_BODY_LEN = 20000
MAX_AUDIENCE = 500
MAX_OUTBOX_PER_GENERATE = 500
TOKEN_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}", re.IGNORECASE)
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

STAGES = ("new", "qualified", "contacted", "replied", "won", "ignored")

RULE_KINDS = {
    "auto_stage": "Move leads between pipeline stages on score thresholds",
    "auto_tag": "Auto-tag leads matching an audience preset",
    "stale_reminder": "Create follow-up tasks for leads gone quiet",
    "hot_alert": "Notify channels when a HOT/high-score lead appears",
    "auto_enroll": "Enroll matching leads into an email sequence",
    "auto_export": "Export an audience to CSV/XLSX on a schedule",
}

AUDIENCE_PRESETS: dict[str, dict[str, Any]] = {
    "all": {"label": "All leads", "where": "1=1", "params": []},
    "no_website": {"label": "No website", "where": "website_status = 'none'", "params": []},
    "weak_website": {
        "label": "Weak / broken / no site",
        "where": "website_status IN ('none','social_only','broken','outdated')",
        "params": [],
    },
    "saas": {"label": "Needs SaaS", "where": "needs_saas = 1", "params": []},
    "automation": {"label": "Needs automation", "where": "needs_automation = 1", "params": []},
    "hot": {"label": "HOT tier", "where": "tier = 'HOT'", "params": []},
    "pitch_ready": {
        "label": "Pitch-ready (score ≥ 60 or HOT)",
        "where": "(overall_score >= 60 OR tier = 'HOT') AND stage NOT IN ('won','ignored')",
        "params": [],
    },
    "qualified": {"label": "Qualified stage", "where": "stage = 'qualified'", "params": []},
    "uncontacted": {"label": "Uncontacted (new + qualified)", "where": "stage IN ('new','qualified')", "params": []},
    "contacted": {"label": "Contacted stage", "where": "stage = 'contacted'", "params": []},
    "high_score": {"label": "Score ≥ 75", "where": "overall_score >= 75", "params": []},
}

DEFAULT_AUTO_TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "Intro — no website yet",
        "channel": "email",
        "category": "intro",
        "subject": "Quick idea for {{company}} ({{reviews}} Google reviews, no website)",
        "body": (
            "Hi {{company}} team,\n\n"
            "I came across your {{category}} in {{area}} while researching businesses "
            "with strong demand but a light online footprint — {{reviews}} reviews and "
            "a {{rating}}-star rating stood out.\n\n"
            "We help {{category}}s like yours turn that demand into booked work with "
            "{{offer}}. Would you be open to a free 3-minute preview mockup for {{company}}?\n\n"
            "Best regards,\n{{sender_name}}\n{{sender_company}}"
        ),
    },
    {
        "name": "Follow-up — value recap",
        "channel": "email",
        "category": "followup",
        "subject": "Re: quick idea for {{company}} — happy to share the mockup",
        "body": (
            "Hi {{company}} team,\n\n"
            "Just bumping my note from earlier — based on {{fit_summary}}, a focused "
            "setup could realistically bring in more enquiries within a few weeks.\n\n"
            "If timing is the issue, no problem at all. I'm happy to send the free "
            "preview for {{company}} whenever it suits.\n\n"
            "Best,\n{{sender_name}}\n{{sender_company}}"
        ),
    },
    {
        "name": "Break-up — last touch",
        "channel": "email",
        "category": "followup",
        "subject": "Closing the loop for {{company}}",
        "body": (
            "Hi {{company}} team,\n\n"
            "I don't want to crowd your inbox — this is my last note for now.\n\n"
            "If improving the online side of {{company}} isn't a priority right now, "
            "totally understood. Reply \"later\" and I'll check back next quarter.\n\n"
            "All the best,\n{{sender_name}}\n{{sender_company}}"
        ),
    },
]

DEFAULT_AUTO_SEQUENCE = {
    "name": "3-Step Email Drip",
    "description": "Intro on day 0, recap on day 3, gentle break-up on day 7.",
    "steps": [
        {"delay_days": 0, "template_name": "Intro — no website yet"},
        {"delay_days": 3, "template_name": "Follow-up — value recap"},
        {"delay_days": 7, "template_name": "Break-up — last touch"},
    ],
}

DEFAULT_AUTO_RULES: list[dict[str, Any]] = [
    {
        "name": "Tag leads with no website",
        "kind": "auto_tag",
        "config": {"preset": "no_website", "tag": "needs-website"},
        "interval_minutes": 360,
    },
    {
        "name": "Qualify HOT leads (score ≥ 75)",
        "kind": "auto_stage",
        "config": {"min_score": 75, "from_stages": ["new"], "to_stage": "qualified"},
        "interval_minutes": 60,
    },
    {
        "name": "Remind about quiet contacted leads (7 days)",
        "kind": "stale_reminder",
        "config": {"stage": "contacted", "idle_days": 7},
        "interval_minutes": 720,
    },
]

_lock = threading.RLock()
PENDING_ALERTS: list[dict[str, Any]] = []


# ---------------------------------------------------------------------------
# Helpers

def _now_iso() -> str:
    return db.utc_now_iso()


def _parse_iso(s: str) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d
    except Exception:
        return None


def _iso_plus(days: float = 0, hours: float = 0, minutes: float = 0) -> str:
    dt = datetime.now(timezone.utc) + timedelta(days=days, hours=hours, minutes=minutes)
    return dt.replace(microsecond=0).isoformat()


def _json_dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)


def _safe_json(s: Any, fallback: Any) -> Any:
    if isinstance(s, (dict, list)):
        return s
    try:
        return json.loads(s) if s else fallback
    except Exception:
        return fallback


def _clean_text(v: Any, max_len: int) -> str:
    s = str(v if v is not None else "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    if security.has_header_injection(s):
        s = s.replace("\n", " ").replace("\t", " ")
    return s[:max_len]


def _valid_email(addr: str) -> bool:
    a = (addr or "").strip()
    return bool(EMAIL_RE.match(a)) and not security.has_header_injection(a) and len(a) <= 254


# ---------------------------------------------------------------------------
# Schema

def init_automation_tables(conn: sqlite3.Connection | None = None) -> None:
    """Create Automation Hub tables idempotently (called inside database.init_db)."""
    own = conn is None
    if own:
        conn = db.get_conn()
    try:
        with _lock:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS auto_templates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    channel TEXT NOT NULL DEFAULT 'email',
                    category TEXT DEFAULT 'general',
                    subject TEXT DEFAULT '',
                    body TEXT NOT NULL,
                    is_default INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auto_campaigns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    template_id INTEGER,
                    subject_override TEXT DEFAULT '',
                    body_override TEXT DEFAULT '',
                    audience_json TEXT DEFAULT '{}',
                    send_mode TEXT NOT NULL DEFAULT 'draft',
                    status TEXT NOT NULL DEFAULT 'draft',
                    scheduled_at TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    started_at TEXT DEFAULT '',
                    finished_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS auto_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    campaign_id INTEGER,
                    sequence_id INTEGER,
                    enrollment_id INTEGER,
                    lead_id INTEGER,
                    to_email TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'draft',
                    manual_release INTEGER NOT NULL DEFAULT 0,
                    scheduled_at TEXT NOT NULL,
                    sent_at TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    step_index INTEGER DEFAULT -1,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_auto_outbox_status ON auto_outbox(status, scheduled_at ASC);
                CREATE INDEX IF NOT EXISTS idx_auto_outbox_lead ON auto_outbox(lead_id);

                CREATE TABLE IF NOT EXISTS auto_sequences (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auto_enrollments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sequence_id INTEGER NOT NULL,
                    lead_id INTEGER NOT NULL,
                    current_step INTEGER NOT NULL DEFAULT 0,
                    next_due_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    enrolled_at TEXT NOT NULL,
                    completed_at TEXT DEFAULT '',
                    UNIQUE(sequence_id, lead_id)
                );
                CREATE INDEX IF NOT EXISTS idx_auto_enroll_due ON auto_enrollments(status, next_due_at ASC);

                CREATE TABLE IF NOT EXISTS auto_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    config_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL DEFAULT 0,
                    interval_minutes INTEGER NOT NULL DEFAULT 60,
                    last_run_at TEXT DEFAULT '',
                    runs INTEGER NOT NULL DEFAULT 0,
                    last_summary TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auto_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    message TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_auto_log_id ON auto_log(id DESC);
                """
            )
            cnt = conn.execute("SELECT COUNT(*) FROM auto_templates").fetchone()[0]
            if cnt == 0:
                now = _now_iso()
                name_to_id: dict[str, int] = {}
                for t in DEFAULT_AUTO_TEMPLATES:
                    cur = conn.execute(
                        """
                        INSERT INTO auto_templates (name, channel, category, subject, body, is_default, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (t["name"], t["channel"], t["category"], t["subject"], t["body"], now, now),
                    )
                    name_to_id[t["name"]] = int(cur.lastrowid or 0)
                seq = DEFAULT_AUTO_SEQUENCE
                steps = [
                    {
                        "delay_days": int(s["delay_days"]),
                        "template_id": name_to_id.get(s["template_name"], 0),
                        "subject_override": "",
                        "body_override": "",
                    }
                    for s in seq["steps"]
                ]
                conn.execute(
                    """
                    INSERT INTO auto_sequences (name, description, steps_json, active, created_at, updated_at)
                    VALUES (?, ?, ?, 1, ?, ?)
                    """,
                    (seq["name"], seq["description"], _json_dumps(steps), now, now),
                )
                for r in DEFAULT_AUTO_RULES:
                    conn.execute(
                        """
                        INSERT INTO auto_rules (name, kind, config_json, enabled, interval_minutes, created_at)
                        VALUES (?, ?, ?, 0, ?, ?)
                        """,
                        (r["name"], r["kind"], _json_dumps(r["config"]), int(r["interval_minutes"]), now),
                    )
            conn.commit()
    finally:
        if own:
            conn.close()


def log_auto(kind: str, message: str) -> None:
    now = _now_iso()
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(
                "INSERT INTO auto_log (created_at, kind, message) VALUES (?, ?, ?)",
                (now, kind, _clean_text(message, 500)),
            )
            conn.execute("DELETE FROM auto_log WHERE id NOT IN (SELECT id FROM auto_log ORDER BY id DESC LIMIT 300)")
            conn.commit()
        finally:
            conn.close()


def list_auto_log(limit: int = 40) -> list[dict[str, Any]]:
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                "SELECT id, created_at, kind, message FROM auto_log ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit or 40), 200)),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Template rendering

def token_map(lead: dict[str, Any], settings: dict[str, str]) -> dict[str, str]:
    return {
        "company": lead.get("name") or "your business",
        "category": lead.get("category") or "business",
        "area": lead.get("neighborhood") or lead.get("city") or "your area",
        "city": lead.get("city") or "",
        "rating": str(lead.get("rating") if lead.get("rating") is not None else "4.5+"),
        "reviews": str(int(lead.get("review_count") or 0)),
        "offer": lead.get("recommended_offer") or lead.get("primary_angle") or "a modern website & automation setup",
        "phone": lead.get("phone") or "",
        "email": lead.get("email") or "",
        "website_status": (lead.get("website_status") or "none").replace("_", " "),
        "fit_summary": lead.get("fit_summary") or "there's a strong growth opportunity online",
        "decision_maker": lead.get("decision_maker") or f"{lead.get('name', 'your business')} team",
        "sender_name": settings.get("sender_name") or "Alex",
        "sender_company": settings.get("sender_company") or "GrowthLab",
        "score": str(int(lead.get("overall_score") or 0)),
        "stage": str(lead.get("stage") or "new"),
    }


def render_template(text: str, lead: dict[str, Any], settings: dict[str, str]) -> str:
    tm = token_map(lead, settings)
    return TOKEN_RE.sub(lambda m: tm.get(m.group(1).lower(), ""), str(text or ""))


# ---------------------------------------------------------------------------
# Audience resolution

def resolve_audience(audience: dict[str, Any], tz_name: str = "Asia/Kolkata") -> list[dict[str, Any]]:
    """Resolve an audience spec into enriched lead dicts."""
    aud = audience or {}
    preset = str(aud.get("preset") or "all")
    limit = max(1, min(int(aud.get("limit") or MAX_AUDIENCE), MAX_AUDIENCE))
    lead_ids = aud.get("lead_ids") or []

    where: list[str] = []
    params: list[Any] = []

    spec = AUDIENCE_PRESETS.get(preset)
    if spec:
        where.append(f"({spec['where']})")
        params.extend(spec["params"])
    elif preset not in ("all", ""):
        where.append("1=1")

    min_score = aud.get("min_score")
    if min_score is not None and str(min_score) != "":
        where.append("overall_score >= ?")
        params.append(int(min_score))
    city = str(aud.get("city") or "").strip()
    if city:
        where.append("LOWER(city) = LOWER(?)")
        params.append(city)
    stage = str(aud.get("stage") or "").strip()
    if stage in STAGES:
        where.append("stage = ?")
        params.append(stage)

    if lead_ids:
        ids = [int(x) for x in lead_ids if str(x).strip().isdigit()][:MAX_AUDIENCE]
        if not ids:
            return []
        where.append("id IN ({})".format(",".join("?" * len(ids))))
        params.extend(ids)

    wsql = (" AND ".join(where)) if where else "1=1"
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                f"SELECT * FROM leads WHERE {wsql} ORDER BY overall_score DESC, id DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
            return [db.row_to_lead(r) for r in rows]
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# SMTP sending

def smtp_configured(settings: dict[str, str]) -> bool:
    return bool(settings.get("smtp_host", "").strip() and settings.get("smtp_from", "").strip())


def _smtp_blockers(settings: dict[str, str], to_addr: str, subject: str) -> str | None:
    host = settings.get("smtp_host", "").strip()
    from_addr = settings.get("smtp_from", "").strip() or settings.get("smtp_user", "").strip()
    if not host or not from_addr:
        return "SMTP is not configured (set host + From in Settings)."
    try:
        port = int(settings.get("smtp_port") or 587)
    except Exception:
        port = 587
    if port not in security.SMTP_ALLOWED_PORTS:
        return "SMTP port must be 25, 465, 587, or 2525."
    if security.has_header_injection(subject) or security.has_header_injection(to_addr) or security.has_header_injection(from_addr):
        return "Email fields contain invalid newline/control characters."
    return None


def _send_mail_sync(settings: dict[str, str], to_addr: str, subject: str, text_body: str, html_body: str) -> None:
    host = settings.get("smtp_host", "").strip()
    try:
        port = int(settings.get("smtp_port") or 587)
    except Exception:
        port = 587
    user = settings.get("smtp_user", "").strip()
    pw = settings.get("smtp_password", "").strip()
    from_addr = settings.get("smtp_from", "").strip() or user

    tls_ctx = ssl.create_default_context()
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Message-ID"] = f"<{uuid.uuid4().hex}@mapscout.local>"
    msg["Date"] = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15, context=tls_ctx) as srv:
            if user and pw:
                srv.login(user, pw)
            srv.sendmail(from_addr, [to_addr], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=15) as srv:
            srv.ehlo()
            srv.starttls(context=tls_ctx)
            srv.ehlo()
            if user and pw:
                srv.login(user, pw)
            srv.sendmail(from_addr, [to_addr], msg.as_string())


async def send_email(settings: dict[str, str], to_addr: str, subject: str, text_body: str) -> dict[str, Any]:
    """Send one personalized email. Returns {"ok": True} or {"ok": False, "error": ...}."""
    subject = _clean_text(subject, MAX_SUBJECT_LEN).strip()
    text_body = _clean_text(text_body, MAX_BODY_LEN)
    to_addr = (to_addr or "").strip()

    if not _valid_email(to_addr):
        return {"ok": False, "error": "Lead has no valid email address."}
    blocker = _smtp_blockers(settings, to_addr, subject)
    if blocker:
        return {"ok": False, "error": blocker}
    host = settings.get("smtp_host", "").strip()
    try:
        port = int(settings.get("smtp_port") or 587)
    except Exception:
        port = 587
    if not await asyncio.to_thread(security.is_safe_public_host, host, port):
        db.log_security_event("ssrf_blocked", "warn", detail="Blocked non-public SMTP host (automation)")
        return {"ok": False, "error": "SMTP host must resolve to a public address."}

    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.55;white-space:pre-wrap;">'
        + html.escape(text_body)
        + "</div>"
    )
    try:
        await asyncio.to_thread(_send_mail_sync, settings, to_addr, subject, text_body, html_body)
        return {"ok": True}
    except smtplib.SMTPAuthenticationError:
        return {"ok": False, "error": "SMTP authentication failed."}
    except (smtplib.SMTPException, OSError):
        return {"ok": False, "error": "SMTP delivery failed (check host, port, and TLS settings)."}


# ---------------------------------------------------------------------------
# Templates CRUD

def _row_template(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["is_default"] = bool(d.get("is_default"))
    return d


def list_auto_templates() -> list[dict[str, Any]]:
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT * FROM auto_templates ORDER BY id ASC").fetchall()
            return [_row_template(r) for r in rows]
        finally:
            conn.close()


def get_auto_template(tid: int) -> dict[str, Any] | None:
    with _lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM auto_templates WHERE id = ?", (int(tid),)).fetchone()
            return _row_template(r) if r else None
        finally:
            conn.close()


def create_auto_template(data: dict[str, Any]) -> dict[str, Any]:
    now = _now_iso()
    name = _clean_text(data.get("name"), 120).strip() or "Untitled template"
    subject = _clean_text(data.get("subject"), MAX_SUBJECT_LEN)
    body = _clean_text(data.get("body"), MAX_BODY_LEN)
    category = _clean_text(data.get("category"), 40) or "general"
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO auto_templates (name, channel, category, subject, body, is_default, created_at, updated_at)
                VALUES (?, 'email', ?, ?, ?, 0, ?, ?)
                """,
                (name, category, subject, body, now, now),
            )
            conn.commit()
            tid = int(cur.lastrowid or 0)
        finally:
            conn.close()
    return get_auto_template(tid) or {}


def update_auto_template(tid: int, data: dict[str, Any]) -> dict[str, Any] | None:
    t = get_auto_template(tid)
    if not t:
        return None
    fields: dict[str, Any] = {}
    if "name" in data:
        fields["name"] = _clean_text(data.get("name"), 120).strip() or t["name"]
    if "subject" in data:
        fields["subject"] = _clean_text(data.get("subject"), MAX_SUBJECT_LEN)
    if "body" in data:
        fields["body"] = _clean_text(data.get("body"), MAX_BODY_LEN)
    if "category" in data:
        fields["category"] = _clean_text(data.get("category"), 40) or "general"
    if not fields:
        return t
    fields["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(f"UPDATE auto_templates SET {sets} WHERE id = ?", (*fields.values(), int(tid)))
            conn.commit()
        finally:
            conn.close()
    return get_auto_template(tid)


def delete_auto_template(tid: int) -> bool:
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute("DELETE FROM auto_templates WHERE id = ?", (int(tid),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Outbox

def _row_outbox(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["manual_release"] = bool(d.get("manual_release"))
    return d


def list_outbox(
    status: str = "",
    campaign_id: int | None = None,
    sequence_id: int | None = None,
    lead_id: int | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("status = ?")
        params.append(status)
    if campaign_id is not None:
        where.append("campaign_id = ?")
        params.append(int(campaign_id))
    if sequence_id is not None:
        where.append("sequence_id = ?")
        params.append(int(sequence_id))
    if lead_id is not None:
        where.append("lead_id = ?")
        params.append(int(lead_id))
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    with _lock:
        conn = db.get_conn()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM auto_outbox{wsql}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM auto_outbox{wsql} ORDER BY id DESC LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            return [_row_outbox(r) for r in rows], int(total)
        finally:
            conn.close()


def outbox_counts() -> dict[str, int]:
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT status, COUNT(*) AS c FROM auto_outbox GROUP BY status").fetchall()
            out = {"draft": 0, "queued": 0, "sent": 0, "failed": 0, "cancelled": 0}
            for r in rows:
                out[str(r["status"])] = int(r["c"])
            out["total"] = sum(v for k, v in out.items() if k != "total")
            out["sent_last_hour"] = conn.execute(
                "SELECT COUNT(*) FROM auto_outbox WHERE status = 'sent' AND sent_at >= ?",
                (_iso_plus(hours=-1),),
            ).fetchone()[0]
            out["due_now"] = conn.execute(
                "SELECT COUNT(*) FROM auto_outbox WHERE status = 'queued' AND scheduled_at <= ?",
                (_now_iso(),),
            ).fetchone()[0]
            return out
        finally:
            conn.close()


def get_outbox_item(oid: int) -> dict[str, Any] | None:
    with _lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM auto_outbox WHERE id = ?", (int(oid),)).fetchone()
            return _row_outbox(r) if r else None
        finally:
            conn.close()


def insert_outbox_item(item: dict[str, Any]) -> int:
    now = _now_iso()
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO auto_outbox
                    (campaign_id, sequence_id, enrollment_id, lead_id, to_email, subject, body,
                     status, manual_release, scheduled_at, step_index, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.get("campaign_id"),
                    item.get("sequence_id"),
                    item.get("enrollment_id"),
                    item.get("lead_id"),
                    item["to_email"],
                    item.get("subject", "")[:MAX_SUBJECT_LEN],
                    item.get("body", "")[:MAX_BODY_LEN],
                    item.get("status", "draft"),
                    1 if item.get("manual_release") else 0,
                    item.get("scheduled_at") or now,
                    int(item.get("step_index", -1)),
                    now,
                ),
            )
            conn.commit()
            return int(cur.lastrowid or 0)
        finally:
            conn.close()


def set_outbox_status(oid: int, status: str, error: str = "", manual_release: bool | None = None, scheduled_at: str | None = None) -> dict[str, Any] | None:
    item = get_outbox_item(oid)
    if not item:
        return None
    sets: list[str] = ["status = ?"]
    params: list[Any] = [status]
    if error or status == "sent":
        sets.append("error = ?")
        params.append("" if status == "sent" else _clean_text(error, 400))
    if status == "sent":
        sets.append("sent_at = ?")
        params.append(_now_iso())
    if manual_release is not None:
        sets.append("manual_release = ?")
        params.append(1 if manual_release else 0)
    if scheduled_at is not None:
        sets.append("scheduled_at = ?")
        params.append(scheduled_at)
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(f"UPDATE auto_outbox SET {', '.join(sets)} WHERE id = ?", (*params, int(oid)))
            conn.commit()
        finally:
            conn.close()
    return get_outbox_item(oid)


def release_outbox(ids: Iterable[int] | None = None, status: str = "draft") -> int:
    """Move drafts (or failed) to queued with manual_release=1 (user explicitly asked to send)."""
    if ids is None:
        return release_all_matching(status=status)
    now = _now_iso()
    with _lock:
        conn = db.get_conn()
        try:
            id_list = [int(i) for i in ids]
            if not id_list:
                return 0
            ph = ",".join("?" * len(id_list))
            cur = conn.execute(
                f"UPDATE auto_outbox SET status = 'queued', manual_release = 1, scheduled_at = ?, error = '' "
                f"WHERE id IN ({ph}) AND status IN ('draft', 'failed')",
                (now, *id_list),
            )
            conn.commit()
            n = int(cur.rowcount or 0)
        finally:
            conn.close()
    return n


def release_all_matching(status: str = "draft", campaign_id: int | None = None, sequence_id: int | None = None) -> int:
    now = _now_iso()
    where = ["status = ?"]
    params: list[Any] = [status, now]
    if campaign_id is not None:
        where.append("campaign_id = ?")
        params.append(int(campaign_id))
    if sequence_id is not None:
        where.append("sequence_id = ?")
        params.append(int(sequence_id))
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                f"UPDATE auto_outbox SET status = 'queued', manual_release = 1, scheduled_at = ?, error = '' "
                f"WHERE {' AND '.join(where)}",
                tuple([params[1], params[0]] + params[2:]),
            )
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Campaigns

def _row_campaign(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["audience"] = _safe_json(d.pop("audience_json", None), {})
    with _lock:
        conn = db.get_conn()
        try:
            counts = {
                st: conn.execute(
                    "SELECT COUNT(*) FROM auto_outbox WHERE campaign_id = ? AND status = ?",
                    (d["id"], st),
                ).fetchone()[0]
                for st in ("draft", "queued", "sent", "failed")
            }
        finally:
            conn.close()
    d["outbox_counts"] = counts
    return d


def list_campaigns() -> list[dict[str, Any]]:
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT * FROM auto_campaigns ORDER BY id DESC LIMIT 100").fetchall()
        finally:
            conn.close()
    return [_row_campaign(r) for r in rows]


def get_campaign(cid: int) -> dict[str, Any] | None:
    with _lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM auto_campaigns WHERE id = ?", (int(cid),)).fetchone()
        finally:
            conn.close()
    return _row_campaign(r) if r else None


def create_campaign(data: dict[str, Any]) -> dict[str, Any]:
    now = _now_iso()
    name = _clean_text(data.get("name"), 140).strip() or "Untitled campaign"
    template_id = int(data.get("template_id") or 0) or None
    audience = data.get("audience") if isinstance(data.get("audience"), dict) else {}
    send_mode = "auto" if str(data.get("send_mode") or "draft") == "auto" else "draft"
    subject_override = _clean_text(data.get("subject_override"), MAX_SUBJECT_LEN)
    body_override = _clean_text(data.get("body_override"), MAX_BODY_LEN)
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO auto_campaigns (name, template_id, subject_override, body_override,
                    audience_json, send_mode, status, scheduled_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'draft', '', ?)
                """,
                (name, template_id, subject_override, body_override, _json_dumps(audience), send_mode, now),
            )
            conn.commit()
            cid = int(cur.lastrowid or 0)
        finally:
            conn.close()
    log_auto("campaign", f"Campaign created: {name}")
    return get_campaign(cid) or {}


def update_campaign(cid: int, data: dict[str, Any]) -> dict[str, Any] | None:
    c = get_campaign(cid)
    if not c:
        return None
    fields: dict[str, Any] = {}
    if "name" in data:
        fields["name"] = _clean_text(data.get("name"), 140).strip() or c["name"]
    if "template_id" in data:
        fields["template_id"] = int(data.get("template_id") or 0) or None
    if "audience" in data and isinstance(data.get("audience"), dict):
        fields["audience_json"] = _json_dumps(data["audience"])
    if "send_mode" in data:
        fields["send_mode"] = "auto" if str(data.get("send_mode")) == "auto" else "draft"
    if "subject_override" in data:
        fields["subject_override"] = _clean_text(data.get("subject_override"), MAX_SUBJECT_LEN)
    if "body_override" in data:
        fields["body_override"] = _clean_text(data.get("body_override"), MAX_BODY_LEN)
    if not fields:
        return c
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(f"UPDATE auto_campaigns SET {sets} WHERE id = ?", (*fields.values(), int(cid)))
            conn.commit()
        finally:
            conn.close()
    return get_campaign(cid)


def delete_campaign(cid: int) -> bool:
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute("UPDATE auto_outbox SET status = 'cancelled' WHERE campaign_id = ? AND status IN ('draft','queued')", (int(cid),))
            cur = conn.execute("DELETE FROM auto_campaigns WHERE id = ?", (int(cid),))
            conn.commit()
            ok = cur.rowcount > 0
        finally:
            conn.close()
    if ok:
        log_auto("campaign", f"Campaign #{cid} deleted; pending mail cancelled.")
    return ok


def generate_campaign_outbox(cid: int, tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    """Render personalized drafts for the campaign audience into the outbox."""
    c = get_campaign(cid)
    if not c:
        return {"created": 0, "skipped": 0, "error": "Campaign not found"}
    tpl = get_auto_template(int(c.get("template_id") or 0)) if c.get("template_id") else None
    subject_tpl = c.get("subject_override") or (tpl or {}).get("subject") or "Quick idea for {{company}}"
    body_tpl = c.get("body_override") or (tpl or {}).get("body") or ""
    if not body_tpl.strip():
        return {"created": 0, "skipped": 0, "error": "Campaign has no message body (set a template or override)."}

    settings = db.get_settings(mask_secrets=False)
    leads = resolve_audience(c.get("audience") or {}, tz_name=tz_name)
    created = 0
    skipped = 0
    seen_emails: set[str] = set()

    for lead in leads:
        addr = (lead.get("email") or "").strip()
        if not _valid_email(addr) or addr.lower() in seen_emails:
            skipped += 1
            continue
        seen_emails.add(addr.lower())
        subject = render_template(subject_tpl, lead, settings)
        body = render_template(body_tpl, lead, settings)
        auto_queue = c.get("send_mode") == "auto" and settings.get("email_auto_send") == "true"
        insert_outbox_item({
            "campaign_id": int(cid),
            "lead_id": lead.get("id"),
            "to_email": addr,
            "subject": subject,
            "body": body,
            "status": "queued" if auto_queue else "draft",
            "manual_release": 0,
            "scheduled_at": _now_iso(),
            "step_index": -1,
        })
        created += 1

    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(
                "UPDATE auto_campaigns SET status = ?, started_at = COALESCE(NULLIF(started_at,''), ?) WHERE id = ?",
                ("running" if created else "draft", _now_iso(), int(cid)),
            )
            conn.commit()
        finally:
            conn.close()
    log_auto("campaign", f"Campaign #{cid}: generated {created} personalized emails ({skipped} skipped without valid email).")
    return {"created": created, "skipped": skipped}


# ---------------------------------------------------------------------------
# Drip sequences

def _row_sequence(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["steps"] = _safe_json(d.pop("steps_json", None), [])
    d["active"] = bool(d.get("active"))
    with _lock:
        conn = db.get_conn()
        try:
            d["enrolled"] = conn.execute(
                "SELECT COUNT(*) FROM auto_enrollments WHERE sequence_id = ? AND status = 'active'", (d["id"],)
            ).fetchone()[0]
            d["completed"] = conn.execute(
                "SELECT COUNT(*) FROM auto_enrollments WHERE sequence_id = ? AND status = 'done'", (d["id"],)
            ).fetchone()[0]
        finally:
            conn.close()
    return d


def list_sequences() -> list[dict[str, Any]]:
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT * FROM auto_sequences ORDER BY id ASC").fetchall()
        finally:
            conn.close()
    return [_row_sequence(r) for r in rows]


def get_sequence(sid: int) -> dict[str, Any] | None:
    with _lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM auto_sequences WHERE id = ?", (int(sid),)).fetchone()
        finally:
            conn.close()
    return _row_sequence(r) if r else None


def _clean_steps(raw: Any) -> list[dict[str, Any]]:
    steps_in = raw if isinstance(raw, list) else []
    steps: list[dict[str, Any]] = []
    for i, s in enumerate(steps_in[:10]):
        if not isinstance(s, dict):
            continue
        try:
            delay = max(0, min(int(s.get("delay_days") or 0), 365))
        except Exception:
            delay = 0
        tid = int(s.get("template_id") or 0) or None
        steps.append({
            "delay_days": 0 if i == 0 and delay == 0 else delay,
            "template_id": tid,
            "subject_override": _clean_text(s.get("subject_override"), MAX_SUBJECT_LEN),
            "body_override": _clean_text(s.get("body_override"), MAX_BODY_LEN),
        })
    return steps


def create_sequence(data: dict[str, Any]) -> dict[str, Any]:
    now = _now_iso()
    name = _clean_text(data.get("name"), 140).strip() or "Untitled sequence"
    desc = _clean_text(data.get("description"), 400)
    steps = _clean_steps(data.get("steps"))
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO auto_sequences (name, description, steps_json, active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, desc, _json_dumps(steps), 1 if data.get("active", True) else 0, now, now),
            )
            conn.commit()
            sid = int(cur.lastrowid or 0)
        finally:
            conn.close()
    log_auto("sequence", f"Sequence created: {name} ({len(steps)} steps)")
    return get_sequence(sid) or {}


def update_sequence(sid: int, data: dict[str, Any]) -> dict[str, Any] | None:
    s = get_sequence(sid)
    if not s:
        return None
    fields: dict[str, Any] = {}
    if "name" in data:
        fields["name"] = _clean_text(data.get("name"), 140).strip() or s["name"]
    if "description" in data:
        fields["description"] = _clean_text(data.get("description"), 400)
    if "steps" in data:
        fields["steps_json"] = _json_dumps(_clean_steps(data.get("steps")))
    if "active" in data:
        fields["active"] = 1 if data.get("active") else 0
    if not fields:
        return s
    fields["updated_at"] = _now_iso()
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(f"UPDATE auto_sequences SET {sets} WHERE id = ?", (*fields.values(), int(sid)))
            conn.commit()
        finally:
            conn.close()
    return get_sequence(sid)


def delete_sequence(sid: int) -> bool:
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute("UPDATE auto_outbox SET status = 'cancelled' WHERE sequence_id = ? AND status IN ('draft','queued')", (int(sid),))
            conn.execute("DELETE FROM auto_enrollments WHERE sequence_id = ?", (int(sid),))
            cur = conn.execute("DELETE FROM auto_sequences WHERE id = ?", (int(sid),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def enroll_leads(sid: int, lead_ids: list[int], start_now: bool = True) -> int:
    seq = get_sequence(sid)
    if not seq or not seq.get("steps"):
        return 0
    now = _now_iso()
    first_delay = float(seq["steps"][0].get("delay_days") or 0)
    next_due = _iso_plus(days=first_delay) if start_now else _iso_plus(days=first_delay)
    count = 0
    with _lock:
        conn = db.get_conn()
        try:
            for lid in lead_ids[:MAX_AUDIENCE]:
                try:
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO auto_enrollments (sequence_id, lead_id, current_step, next_due_at, status, enrolled_at)
                        VALUES (?, ?, 0, ?, 'active', ?)
                        """,
                        (int(sid), int(lid), next_due, now),
                    )
                    count += int(cur.rowcount or 0)
                except Exception:
                    continue
            conn.commit()
        finally:
            conn.close()
    if count:
        log_auto("sequence", f"Enrolled {count} lead(s) into sequence #{sid} ({seq['name']}).")
    return count


def list_enrollments(sid: int | None = None, status: str = "", limit: int = 100) -> list[dict[str, Any]]:
    where: list[str] = []
    params: list[Any] = []
    if sid is not None:
        where.append("e.sequence_id = ?")
        params.append(int(sid))
    if status:
        where.append("e.status = ?")
        params.append(status)
    wsql = (" WHERE " + " AND ".join(where)) if where else ""
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                f"""
                SELECT e.*, l.name AS lead_name, l.email AS lead_email, s.name AS sequence_name
                FROM auto_enrollments e
                LEFT JOIN leads l ON l.id = e.lead_id
                LEFT JOIN auto_sequences s ON s.id = e.sequence_id
                {wsql}
                ORDER BY e.id DESC LIMIT ?
                """,
                (*params, max(1, min(int(limit or 100), 300))),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def process_due_enrollments(now_ts: float | None = None) -> int:
    """Generate outbox items for due sequence steps and advance enrollments."""
    now = _now_iso()
    settings = db.get_settings(mask_secrets=False)
    processed = 0
    with _lock:
        conn = db.get_conn()
        try:
            due = conn.execute(
                "SELECT * FROM auto_enrollments WHERE status = 'active' AND next_due_at <= ? LIMIT 100",
                (now,),
            ).fetchall()
        finally:
            conn.close()

    for enr in due:
        seq = get_sequence(int(enr["sequence_id"]))
        if not seq or not seq.get("active"):
            continue
        steps = seq.get("steps") or []
        step_idx = int(enr["current_step"] or 0)
        if step_idx >= len(steps):
            with _lock:
                conn = db.get_conn()
                try:
                    conn.execute(
                        "UPDATE auto_enrollments SET status = 'done', completed_at = ? WHERE id = ?",
                        (now, int(enr["id"])),
                    )
                    conn.commit()
                finally:
                    conn.close()
            continue

        step = steps[step_idx]
        tpl = get_auto_template(int(step.get("template_id") or 0)) if step.get("template_id") else None
        subject_tpl = step.get("subject_override") or (tpl or {}).get("subject") or "Following up on {{company}}"
        body_tpl = step.get("body_override") or (tpl or {}).get("body") or ""
        with _lock:
            conn = db.get_conn()
            try:
                lr = conn.execute("SELECT * FROM leads WHERE id = ?", (int(enr["lead_id"]),)).fetchone()
            finally:
                conn.close()
        if not lr:
            continue
        lead = db.row_to_lead(lr)
        addr = (lead.get("email") or "").strip()
        if not _valid_email(addr):
            # Skip this step but keep the chain moving
            pass
        else:
            auto_queue = settings.get("email_auto_send") == "true"
            insert_outbox_item({
                "campaign_id": None,
                "sequence_id": seq["id"],
                "enrollment_id": int(enr["id"]),
                "lead_id": lead.get("id"),
                "to_email": addr,
                "subject": render_template(subject_tpl, lead, settings),
                "body": render_template(body_tpl, lead, settings),
                "status": "queued" if auto_queue else "draft",
                "manual_release": 0,
                "scheduled_at": now,
                "step_index": step_idx,
            })

        next_step = step_idx + 1
        if next_step >= len(steps):
            with _lock:
                conn = db.get_conn()
                try:
                    conn.execute(
                        "UPDATE auto_enrollments SET current_step = ?, status = 'done', completed_at = ? WHERE id = ?",
                        (next_step, now, int(enr["id"])),
                    )
                    conn.commit()
                finally:
                    conn.close()
        else:
            delay = float(steps[next_step].get("delay_days") or 0)
            with _lock:
                conn = db.get_conn()
                try:
                    conn.execute(
                        "UPDATE auto_enrollments SET current_step = ?, next_due_at = ? WHERE id = ?",
                        (next_step, _iso_plus(days=delay), int(enr["id"])),
                    )
                    conn.commit()
                finally:
                    conn.close()
        processed += 1

    if processed:
        log_auto("sequence", f"Processed {processed} due sequence step(s).")
    return processed


# ---------------------------------------------------------------------------
# Auto-pilot rules

def _row_rule(r: Any) -> dict[str, Any]:
    d = dict(r)
    d["config"] = _safe_json(d.pop("config_json", None), {})
    d["enabled"] = bool(d.get("enabled"))
    d["kind_label"] = RULE_KINDS.get(d.get("kind", ""), d.get("kind", ""))
    return d


def list_rules() -> list[dict[str, Any]]:
    with _lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT * FROM auto_rules ORDER BY id ASC").fetchall()
        finally:
            conn.close()
    return [_row_rule(r) for r in rows]


def get_rule(rid: int) -> dict[str, Any] | None:
    with _lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM auto_rules WHERE id = ?", (int(rid),)).fetchone()
        finally:
            conn.close()
    return _row_rule(r) if r else None


def create_rule(data: dict[str, Any]) -> dict[str, Any] | None:
    kind = str(data.get("kind") or "").strip()
    if kind not in RULE_KINDS:
        return None
    name = _clean_text(data.get("name"), 140).strip() or RULE_KINDS[kind]
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    try:
        interval = max(5, min(int(data.get("interval_minutes") or 60), 10080))
    except Exception:
        interval = 60
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO auto_rules (name, kind, config_json, enabled, interval_minutes, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (name, kind, _json_dumps(config), 1 if data.get("enabled") else 0, interval, _now_iso()),
            )
            conn.commit()
            rid = int(cur.lastrowid or 0)
        finally:
            conn.close()
    log_auto("rule", f"Rule created: {name} [{kind}]")
    return get_rule(rid)


def update_rule(rid: int, data: dict[str, Any]) -> dict[str, Any] | None:
    r = get_rule(rid)
    if not r:
        return None
    fields: dict[str, Any] = {}
    if "name" in data:
        fields["name"] = _clean_text(data.get("name"), 140).strip() or r["name"]
    if "config" in data and isinstance(data.get("config"), dict):
        fields["config_json"] = _json_dumps(data["config"])
    if "enabled" in data:
        fields["enabled"] = 1 if data.get("enabled") else 0
    if "interval_minutes" in data:
        try:
            fields["interval_minutes"] = max(5, min(int(data.get("interval_minutes") or 60), 10080))
        except Exception:
            pass
    if not fields:
        return r
    sets = ", ".join(f"{k} = ?" for k in fields)
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(f"UPDATE auto_rules SET {sets} WHERE id = ?", (*fields.values(), int(rid)))
            conn.commit()
        finally:
            conn.close()
    return get_rule(rid)


def delete_rule(rid: int) -> bool:
    with _lock:
        conn = db.get_conn()
        try:
            cur = conn.execute("DELETE FROM auto_rules WHERE id = ?", (int(rid),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def _mark_rule_ran(rid: int, summary: str) -> None:
    with _lock:
        conn = db.get_conn()
        try:
            conn.execute(
                "UPDATE auto_rules SET last_run_at = ?, runs = runs + 1, last_summary = ? WHERE id = ?",
                (_now_iso(), _clean_text(summary, 300), int(rid)),
            )
            conn.commit()
        finally:
            conn.close()


def run_rule(rid: int, tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    """Execute a single rule now. Returns {ran, summary}."""
    rule = get_rule(rid)
    if not rule:
        return {"ran": False, "summary": "Rule not found"}
    kind = rule["kind"]
    cfg = rule.get("config") or {}
    summary = ""
    alert: dict[str, Any] | None = None

    if kind == "auto_stage":
        try:
            min_score = int(cfg.get("min_score") or 75)
        except Exception:
            min_score = 75
        to_stage = str(cfg.get("to_stage") or "qualified")
        if to_stage not in STAGES:
            to_stage = "qualified"
        from_stages = [s for s in (cfg.get("from_stages") or ["new"]) if s in STAGES]
        if not from_stages:
            from_stages = ["new"]
        with _lock:
            conn = db.get_conn()
            try:
                ph = ",".join("?" * len(from_stages))
                cur = conn.execute(
                    f"UPDATE leads SET stage = ? WHERE overall_score >= ? AND stage IN ({ph})",
                    (to_stage, min_score, *from_stages),
                )
                conn.commit()
                moved = int(cur.rowcount or 0)
            finally:
                conn.close()
        summary = f"Moved {moved} lead(s) to '{to_stage}' (score ≥ {min_score})."

    elif kind == "auto_tag":
        tag = _clean_text(cfg.get("tag"), 40).strip() or "auto"
        preset = str(cfg.get("preset") or "all")
        leads = resolve_audience({"preset": preset, "limit": MAX_AUDIENCE}, tz_name=tz_name)
        tagged = 0
        with _lock:
            conn = db.get_conn()
            try:
                for l in leads:
                    tags = list(l.get("tags") or [])
                    if tag not in tags:
                        tags.append(tag)
                        conn.execute(
                            "UPDATE leads SET tags_json = ? WHERE id = ?",
                            (_json_dumps(tags), int(l["id"])),
                        )
                        tagged += 1
                conn.commit()
            finally:
                conn.close()
        summary = f"Tagged {tagged} lead(s) with '{tag}' ({AUDIENCE_PRESETS.get(preset, {}).get('label', preset)})."

    elif kind == "stale_reminder":
        try:
            idle_days = max(1, int(cfg.get("idle_days") or 7))
        except Exception:
            idle_days = 7
        stage = str(cfg.get("stage") or "contacted")
        cutoff = _iso_plus(days=-idle_days)
        with _lock:
            conn = db.get_conn()
            try:
                stale = conn.execute(
                    """
                    SELECT id, name FROM leads
                    WHERE stage = ? AND (last_contacted_at = '' OR last_contacted_at IS NULL OR last_contacted_at < ?)
                      AND id NOT IN (SELECT lead_id FROM lead_tasks WHERE status = 'open' AND kind = 'followup')
                    LIMIT 50
                    """,
                    (stage, cutoff),
                ).fetchall()
                now = _now_iso()
                made = 0
                for row in stale:
                    conn.execute(
                        """
                        INSERT INTO lead_tasks (lead_id, title, kind, priority, due_at, notes, status, created_at)
                        VALUES (?, ?, 'followup', 'high', ?, ?, 'open', ?)
                        """,
                        (
                            int(row["id"]),
                            f"Follow up: {row['name']} (quiet {idle_days}d)",
                            now,
                            "Created by Automation Hub — stale lead reminder.",
                            now,
                        ),
                    )
                    made += 1
                conn.commit()
            finally:
                conn.close()
        summary = f"Created {made} follow-up task(s) for {stage} leads quiet {idle_days}+ days."

    elif kind == "hot_alert":
        try:
            min_score = int(cfg.get("min_score") or 75)
        except Exception:
            min_score = 75
        channels = [c for c in (cfg.get("channels") or ["smtp"]) if c in ("telegram", "slack", "discord", "smtp", "custom_webhook")]
        with _lock:
            conn = db.get_conn()
            try:
                since = rule.get("last_run_at") or _iso_plus(hours=-24)
                hot = conn.execute(
                    "SELECT id, name, category, city, overall_score FROM leads WHERE overall_score >= ? AND first_seen_date >= ? LIMIT 10",
                    (min_score, since[:10]),
                ).fetchall()
            finally:
                conn.close()
        if hot:
            lines = "\n".join(f"🔥 {h['name']} ({h['category']}) — score {h['overall_score']} · {h['city']}" for h in hot)
            text = f"MapScout Automation — {len(hot)} high-score lead(s) detected:\n{lines}"
            alert = {"channels": channels, "text": text, "subject": "MapScout HOT lead alert"}
            summary = f"Flagged {len(hot)} high-score lead(s) for alerts via {', '.join(channels) or 'no channel'}."
        else:
            alert = None
            summary = "No new high-score leads since last run."

    elif kind == "auto_enroll":
        seq_id = int(cfg.get("sequence_id") or 0)
        preset = str(cfg.get("preset") or "uncontacted")
        if not seq_id or not get_sequence(seq_id):
            summary = "Skipped: no valid sequence configured."
        else:
            leads = resolve_audience({"preset": preset, "min_score": cfg.get("min_score"), "limit": 200}, tz_name=tz_name)
            n = enroll_leads(seq_id, [int(l["id"]) for l in leads])
            summary = f"Auto-enrolled {n} lead(s) into sequence #{seq_id}."

    elif kind == "auto_export":
        preset = str(cfg.get("preset") or "all")
        fmt = str(cfg.get("format") or "csv").lower()
        leads = resolve_audience({"preset": preset, "limit": MAX_AUDIENCE}, tz_name=tz_name)
        out_dir = Path(db.REPORTS_DIR) / "exports"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        if fmt == "xlsx":
            data_bytes = sched_mod.build_excel_bytes(leads, f"auto-export {stamp}")
            out_path = out_dir / f"auto-export-{preset}-{stamp}.xlsx"
        else:
            data_bytes = sched_mod.leads_to_csv_bytes(leads)
            out_path = out_dir / f"auto-export-{preset}-{stamp}.csv"
        out_path.write_bytes(data_bytes)
        try:
            out_path.chmod(0o600)
        except Exception:
            pass
        summary = f"Exported {len(leads)} lead(s) to {out_path.name}."

    else:
        summary = f"Unknown rule kind '{kind}'."

    _mark_rule_ran(rid, summary)
    log_auto("rule", f"{rule['name']}: {summary}")
    return {"ran": True, "summary": summary, "alert": alert}


def process_due_rules() -> int:
    ran = 0
    for rule in list_rules():
        if not rule.get("enabled"):
            continue
        last = _parse_iso(rule.get("last_run_at") or "")
        interval = float(rule.get("interval_minutes") or 60)
        if last and (datetime.now(timezone.utc) - last).total_seconds() < interval * 60:
            continue
        try:
            res = run_rule(int(rule["id"]))
            ran += 1
            if isinstance(res, dict) and res.get("alert"):
                with _lock:
                    PENDING_ALERTS.append(res["alert"])
        except Exception as exc:  # keep the loop alive
            log_auto("rule", f"Rule '{rule.get('name')}' failed: {type(exc).__name__}")
    return ran


def drain_pending_alerts() -> list[dict[str, Any]]:
    with _lock:
        alerts = list(PENDING_ALERTS)
        PENDING_ALERTS.clear()
    return alerts


# ---------------------------------------------------------------------------
# Channel notifications (HOT alerts etc.)

async def _notify_channels_async(settings: dict[str, str] | None, channels: list[str], text: str, subject: str) -> dict[str, Any]:
    settings = settings or db.get_settings(mask_secrets=False)
    sent: list[str] = []
    errors: dict[str, str] = {}

    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False, verify=True) as client:
        if "telegram" in channels:
            tok = settings.get("telegram_bot_token", "").strip()
            cid = settings.get("telegram_chat_id", "").strip()
            if tok and cid and security.is_valid_telegram_token(tok) and security.is_valid_telegram_chat_id(cid):
                try:
                    r = await client.post(
                        f"https://api.telegram.org/bot{tok}/sendMessage",
                        json={"chat_id": cid, "text": text[:4000]},
                    )
                    r.raise_for_status()
                    sent.append("telegram")
                except Exception as exc:
                    errors["telegram"] = security.safe_outbound_error(exc, "Telegram")
            else:
                errors["telegram"] = "Telegram not configured."
        for ch, key in (("slack", "slack_webhook_url"), ("discord", "discord_webhook_url"), ("custom_webhook", "custom_webhook_url")):
            if ch not in channels:
                continue
            url = settings.get(key, "").strip()
            if not url:
                errors[ch] = f"{ch} webhook not configured."
                continue
            if not await asyncio.to_thread(analyzer_is_safe_url, url):
                db.log_security_event("ssrf_blocked", "warn", detail=f"Blocked non-public {ch} webhook URL (automation)")
                errors[ch] = "Webhook URL must be a public HTTP(S) URL."
                continue
            try:
                payload = {"text": text} if ch == "slack" else {"content": text[:1900]}
                if ch == "custom_webhook":
                    payload = {"event": "automation_alert", "text": text}
                r = await client.post(url, json=payload)
                r.raise_for_status()
                sent.append(ch)
            except Exception as exc:
                errors[ch] = security.safe_outbound_error(exc, ch)
        if "smtp" in channels:
            settings2 = dict(settings)
            settings2["smtp_to"] = settings.get("smtp_to", "") or settings.get("smtp_user", "")
            res = await send_email(settings2, settings2.get("smtp_to", ""), subject, text)
            if res.get("ok"):
                sent.append("smtp")
            else:
                errors["smtp"] = res.get("error", "SMTP send failed.")
    return {"sent": sent, "errors": errors}


def analyzer_is_safe_url(url: str) -> bool:
    """Thin sync wrapper (import deferred to avoid import-order surprises)."""
    import analyzer

    return bool(analyzer.is_safe_public_url(url))


# ---------------------------------------------------------------------------
# Engine

class AutomationEngine:
    """Async ticker: sends due outbox mail, advances drip sequences, runs due rules."""

    def __init__(self, emit: Callable[..., Any] | None = None) -> None:
        self._emit = emit
        self._task: asyncio.Task[Any] | None = None
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._tick_lock = asyncio.Lock()
        self._last_send_ts = 0.0
        self.last_tick_at = ""
        self.ticks = 0

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop = asyncio.Event()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.get_event_loop()
        self._task = loop.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            self._task = None

    def wake(self) -> None:
        self._wake.set()

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception:
                pass
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=15)
            except asyncio.TimeoutError:
                pass

    async def tick(self) -> dict[str, Any]:
        async with self._tick_lock:
            return await self._do_tick()

    async def _do_tick(self) -> dict[str, Any]:
        self.last_tick_at = _now_iso()
        self.ticks += 1
        settings = db.get_settings(mask_secrets=False)
        auto_send = settings.get("email_auto_send") == "true"
        result = {"sent": 0, "failed": 0, "steps": 0, "rules": 0}

        # --- sequence steps first (populates outbox)
        try:
            result["steps"] = await asyncio.to_thread(process_due_enrollments)
        except Exception:
            pass

        # --- due rules
        try:
            result["rules"] = await asyncio.to_thread(process_due_rules)
        except Exception:
            pass

        # --- pending HOT-lead alerts (queued by rules run in worker threads)
        try:
            for alert in await asyncio.to_thread(drain_pending_alerts):
                await _notify_channels_async(
                    settings,
                    list(alert.get("channels") or []),
                    str(alert.get("text") or ""),
                    str(alert.get("subject") or "MapScout Automation Alert"),
                )
        except Exception:
            pass

        # --- outbox sending
        try:
            rate = max(1, int(float(settings.get("outreach_rate_per_hour") or 20)))
        except Exception:
            rate = 20
        try:
            delay = max(0, int(float(settings.get("outreach_send_delay_sec") or 30)))
        except Exception:
            delay = 30

        counts = outbox_counts()
        if counts.get("sent_last_hour", 0) >= rate:
            return result
        if self._last_send_ts and (time.time() - self._last_send_ts) < delay:
            return result

        now = _now_iso()
        with _lock:
            conn = db.get_conn()
            try:
                due = conn.execute(
                    """
                    SELECT * FROM auto_outbox
                    WHERE status = 'queued' AND scheduled_at <= ?
                      AND (manual_release = 1 OR ? = 1)
                    ORDER BY scheduled_at ASC LIMIT 5
                    """,
                    (now, 1 if auto_send else 0),
                ).fetchall()
            finally:
                conn.close()

        for item in due:
            if not smtp_configured(settings):
                break
            if counts.get("sent_last_hour", 0) + result["sent"] >= rate:
                break
            if self._last_send_ts and (time.time() - self._last_send_ts) < delay:
                break
            res = await send_email(settings, item["to_email"], item["subject"], item["body"])
            if res.get("ok"):
                set_outbox_status(int(item["id"]), "sent")
                result["sent"] += 1
                self._last_send_ts = time.time()
            else:
                set_outbox_status(int(item["id"]), "failed", error=str(res.get("error") or "send failed"))
                result["failed"] += 1
                self._last_send_ts = time.time()

        if result["sent"] or result["failed"] or result["steps"] or result["rules"]:
            if self._emit:
                try:
                    await self._emit("automation", {"sent": result["sent"], "steps": result["steps"], "rules": result["rules"]})
                except Exception:
                    pass
        return result

    def status(self) -> dict[str, Any]:
        return {"running": bool(self._task and not self._task.done()), "last_tick_at": self.last_tick_at, "ticks": self.ticks}


# ---------------------------------------------------------------------------
# Overview payload

def overview(tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    settings = db.get_settings(mask_secrets=False)
    counts = outbox_counts()
    campaigns = list_campaigns()
    sequences = list_sequences()
    rules = list_rules()
    with _lock:
        conn = db.get_conn()
        try:
            enrolled_active = conn.execute(
                "SELECT COUNT(*) FROM auto_enrollments WHERE status = 'active'"
            ).fetchone()[0]
        finally:
            conn.close()
    return {
        "outbox": counts,
        "campaigns": {"total": len(campaigns), "running": sum(1 for c in campaigns if c.get("status") == "running")},
        "sequences": {
            "total": len(sequences),
            "active": sum(1 for s in sequences if s.get("active")),
            "enrolled_active": int(enrolled_active),
        },
        "rules": {
            "total": len(rules),
            "enabled": sum(1 for r in rules if r.get("enabled")),
            "kinds": RULE_KINDS,
        },
        "audience_presets": {k: v["label"] for k, v in AUDIENCE_PRESETS.items()},
        "send": {
            "auto_send": settings.get("email_auto_send") == "true",
            "smtp_configured": smtp_configured(settings),
            "rate_per_hour": settings.get("outreach_rate_per_hour") or "20",
            "delay_sec": settings.get("outreach_send_delay_sec") or "30",
        },
        "log": list_auto_log(25),
    }
