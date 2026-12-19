"""CRM, Tasks, Outreach Templates, Saved Lists, Analytics, Deduplication & Auth for MapScout AI."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import analyzer
import database as db
import qualifier
import security

CURRENCY_SYMBOLS: dict[str, str] = {
    "INR": "₹",
    "USD": "$",
    "AED": "AED ",
    "EUR": "€",
    "GBP": "£",
}

DEFAULT_TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "No Website — Quick Launch (WhatsApp)",
        "channel": "whatsapp",
        "category": "no_website",
        "subject": "",
        "body": (
            "Hi {{company}} team! I found your {{category}} on Google Maps in {{area}} — "
            "great reputation ({{rating}}★, {{reviews}} reviews). I noticed you don't have a website linked yet.\n\n"
            "I'm {{sender_name}} at {{sender_company}}. We can launch a fast, mobile-first site + "
            "WhatsApp booking page in 7 days so nearby customers can book directly. Want to see a quick 1-page mockup?"
        ),
        "is_default": 1,
    },
    {
        "name": "No Website — Direct Pitch (Email)",
        "channel": "email",
        "category": "no_website",
        "subject": "Quick idea for {{company}} ({{reviews}} Google reviews, no website yet)",
        "body": (
            "Hi {{company}} team,\n\n"
            "I came across your {{category}} in {{area}}, {{city}} — impressive {{rating}}★ rating across {{reviews}} reviews.\n\n"
            "Right now, people searching Google Maps can't click through to a website to browse services or book online, "
            "so some of that high-intent traffic drops off.\n\n"
            "At {{sender_company}}, we build {{offer}} tailored for {{category}} businesses — typically live in under 10 days.\n\n"
            "Would you be open to a free 3-minute preview mockup for {{company}}?\n\n"
            "Best,\n{{sender_name}}\n{{sender_company}}"
        ),
        "is_default": 1,
    },
    {
        "name": "Broken / Outdated Website — Fix (WhatsApp)",
        "channel": "whatsapp",
        "category": "weak_website",
        "subject": "",
        "body": (
            "Hi {{company}}! Quick heads-up — when I tried checking your site from Google Maps in {{city}}, "
            "it had an issue ({{website_status}}). Visitors searching for {{category}} often leave when that happens.\n\n"
            "I'm {{sender_name}} from {{sender_company}}. Happy to send you a 60-second audit & fixed preview if helpful?"
        ),
        "is_default": 0,
    },
    {
        "name": "SaaS & Online Booking Pitch (Email)",
        "channel": "email",
        "category": "saas",
        "subject": "Save 5+ hrs/week on bookings & follow-ups at {{company}}",
        "body": (
            "Hi {{company}} team,\n\n"
            "With {{reviews}} reviews in {{area}}, {{company}} clearly handles strong inbound demand. "
            "While reviewing your listing, I noticed there's no instant online booking or automated inquiry CRM.\n\n"
            "We help {{category}} teams set up {{offer}} so inquiries get answered in under 30 seconds, "
            "appointments book automatically, and reminders cut no-shows.\n\n"
            "Open to a quick 10-minute walkthrough this week?\n\n"
            "Best,\n{{sender_name}}\n{{sender_company}}"
        ),
        "is_default": 0,
    },
    {
        "name": "Cold Call — 30-Second Opener",
        "channel": "call",
        "category": "general",
        "subject": "",
        "body": (
            "\"Hi, is the manager or owner of {{company}} available?\n\n"
            "Hi! This is {{sender_name}} calling from {{sender_company}}. I'll take just 20 seconds — "
            "I saw your {{category}} in {{area}} has {{rating}}★ and {{reviews}} reviews, and I noticed {{fit_summary}}.\n\n"
            "We build {{offer}} for local {{category}} businesses to turn more Google searches into booked clients. "
            "Can I send a quick sample to your WhatsApp ({{phone}}) and follow up tomorrow?\""
        ),
        "is_default": 0,
    },
    {
        "name": "Follow-up #1 (3 Days Later)",
        "channel": "whatsapp",
        "category": "followup",
        "subject": "Quick follow-up — {{company}}",
        "body": (
            "Hi {{company}} team, just bumping my quick note from a few days ago! "
            "Still happy to share a free preview for {{offer}} tailored to {{company}} in {{area}} — no obligation. "
            "Should I send it over here?"
        ),
        "is_default": 0,
    },
]


def init_crm_tables(conn: sqlite3.Connection) -> None:
    """Create CRM tables & columns idempotently (called inside database.init_db)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(leads)").fetchall()}
    migrations = [
        ("deal_value", "REAL DEFAULT 0"),
        ("tags_json", "TEXT DEFAULT '[]'"),
        ("next_followup_at", "TEXT DEFAULT ''"),
        ("last_contacted_at", "TEXT DEFAULT ''"),
        ("contact_count", "INTEGER DEFAULT 0"),
        ("owner_name", "TEXT DEFAULT ''"),
        ("decision_maker", "TEXT DEFAULT ''"),
    ]
    for col, spec in migrations:
        if col not in cols:
            conn.execute(f"ALTER TABLE leads ADD COLUMN {col} {spec}")

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS lead_activities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT 'note',
            title TEXT NOT NULL,
            detail TEXT DEFAULT '',
            meta_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            FOREIGN KEY(lead_id) REFERENCES leads(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lead_act_lead ON lead_activities(lead_id, id DESC);
        CREATE INDEX IF NOT EXISTS idx_lead_act_kind ON lead_activities(kind, id DESC);

        CREATE TABLE IF NOT EXISTS lead_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lead_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'followup',
            priority TEXT NOT NULL DEFAULT 'normal',
            due_at TEXT NOT NULL,
            notes TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            completed_at TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(lead_id) REFERENCES leads(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_lead_tasks_status ON lead_tasks(status, due_at ASC);
        CREATE INDEX IF NOT EXISTS idx_lead_tasks_lead ON lead_tasks(lead_id);

        CREATE TABLE IF NOT EXISTS outreach_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'whatsapp',
            category TEXT DEFAULT 'general',
            subject TEXT DEFAULT '',
            body TEXT NOT NULL,
            is_default INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS lead_lists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            color TEXT DEFAULT '#06b6d4',
            description TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS lead_list_items (
            list_id INTEGER NOT NULL,
            lead_id INTEGER NOT NULL,
            added_at TEXT NOT NULL,
            PRIMARY KEY (list_id, lead_id),
            FOREIGN KEY(list_id) REFERENCES lead_lists(id) ON DELETE CASCADE,
            FOREIGN KEY(lead_id) REFERENCES leads(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_list_items_lead ON lead_list_items(lead_id);

        CREATE TABLE IF NOT EXISTS saved_filters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            filters_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS quick_packs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            niches_json TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0,
            is_default INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )

    # Idempotent schedules pack-link columns
    scols = {r[1] for r in conn.execute("PRAGMA table_info(schedules)").fetchall()}
    if "pack_mode" not in scols:
        conn.execute("ALTER TABLE schedules ADD COLUMN pack_mode TEXT DEFAULT 'custom'")
    if "pack_ids_json" not in scols:
        conn.execute("ALTER TABLE schedules ADD COLUMN pack_ids_json TEXT DEFAULT '[]'")

    qp_cnt = conn.execute("SELECT COUNT(*) FROM quick_packs").fetchone()[0]
    if qp_cnt == 0:
        now_qp = db.utc_now_iso()
        for idx, pk in enumerate(DEFAULT_QUICK_PACKS):
            conn.execute(
                """
                INSERT INTO quick_packs (name, niches_json, enabled, sort_order, is_default, created_at, updated_at)
                VALUES (?, ?, 1, ?, 1, ?, ?)
                """,
                (pk["name"], json.dumps(pk["niches"], ensure_ascii=False), idx, now_qp, now_qp),
            )

    tpl_cnt = conn.execute("SELECT COUNT(*) FROM outreach_templates").fetchone()[0]
    if tpl_cnt == 0:
        now = db.utc_now_iso()
        for t in DEFAULT_TEMPLATES:
            conn.execute(
                """
                INSERT INTO outreach_templates (name, channel, category, subject, body, is_default, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (t["name"], t["channel"], t["category"], t["subject"], t["body"], t["is_default"], now, now),
            )


def _num_setting(settings: dict[str, str], key: str, default: float) -> float:
    try:
        v = float(settings.get(key, default) or default)
        return max(0.0, v)
    except Exception:
        return default


def estimate_deal_value(lead: dict[str, Any], settings: dict[str, str]) -> float:
    """Return custom deal_value if set (>0), else estimate from needed services."""
    try:
        custom = float(lead.get("deal_value") or 0)
    except Exception:
        custom = 0.0
    if custom > 0:
        return round(custom, 2)
    if lead.get("client_fit") != "potential":
        return 0.0
    p_new = _num_setting(settings, "price_website_new", 35000)
    p_fix = _num_setting(settings, "price_website_fix", 22000)
    p_saas = _num_setting(settings, "price_saas", 30000)
    p_auto = _num_setting(settings, "price_automation", 18000)
    ws = lead.get("website_status") or "none"
    total = 0.0
    if ws in ("none", "social_only"):
        total += p_new
    elif ws in ("broken", "outdated"):
        total += p_fix
    if lead.get("needs_saas"):
        total += p_saas
    if lead.get("needs_automation"):
        total += p_auto
    if total == 0:
        total = p_auto
    return round(total, 2)


# ---- Activities & Outreach Log ----

def add_activity(
    lead_id: int,
    kind: str,
    title: str,
    detail: str = "",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO lead_activities (lead_id, kind, title, detail, meta_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (lead_id, kind[:32], title[:240], (detail or "")[:2000], json.dumps(meta or {}, ensure_ascii=False), now),
            )
            conn.commit()
            aid = cur.lastrowid
        finally:
            conn.close()
    return {"id": aid, "lead_id": lead_id, "kind": kind, "title": title, "detail": detail, "meta": meta or {}, "created_at": now}


def list_activities(lead_id: int | None = None, limit: int = 80, kinds: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
    where, params = [], []
    if lead_id is not None:
        where.append("a.lead_id = ?")
        params.append(lead_id)
    if kinds:
        placeholders = ",".join("?" for _ in kinds)
        where.append(f"a.kind IN ({placeholders})")
        params.extend(kinds)
    wsql = f"WHERE {' AND '.join(where)}" if where else ""
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                f"""
                SELECT a.*, l.name AS lead_name, l.city AS lead_city, l.neighborhood AS lead_neighborhood, l.stage AS lead_stage
                FROM lead_activities a
                LEFT JOIN leads l ON l.id = a.lead_id
                {wsql}
                ORDER BY a.id DESC
                LIMIT ?
                """,
                params + [max(1, min(500, limit))],
            ).fetchall()
        finally:
            conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["meta"] = db._safe_json(d.pop("meta_json", "{}"), {})
        out.append(d)
    return out


def log_outreach(
    lead_id: int,
    channel: str = "whatsapp",
    template_name: str = "",
    message: str = "",
    outcome: str = "sent",
    advance_stage: bool = True,
    followup_days: int = 0,
    tz_name: str = "Asia/Kolkata",
) -> dict[str, Any]:
    ch = channel.lower() if channel.lower() in ("whatsapp", "email", "call", "meeting", "sms") else "whatsapp"
    out_val = outcome.lower() if outcome.lower() in ("sent", "called", "replied", "no_answer", "booked", "bounced") else "sent"
    lead = db.get_lead(lead_id)
    if not lead:
        raise ValueError("Lead not found")

    now = db.utc_now_iso()
    new_stage = lead["stage"]
    if advance_stage:
        if out_val in ("replied", "booked") and new_stage in ("new", "qualified", "contacted"):
            new_stage = "replied"
        elif new_stage in ("new", "qualified"):
            new_stage = "contacted"

    followup_at = lead.get("next_followup_at") or ""
    created_task = None
    if followup_days and followup_days > 0:
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = timezone.utc
        due_date = (datetime.now(tz) + timedelta(days=int(followup_days))).strftime("%Y-%m-%d")
        followup_at = due_date

    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute(
                """
                UPDATE leads
                SET stage = ?, last_contacted_at = ?, contact_count = COALESCE(contact_count, 0) + 1,
                    next_followup_at = CASE WHEN ? != '' THEN ? ELSE next_followup_at END
                WHERE id = ?
                """,
                (new_stage, now, followup_at, followup_at, lead_id),
            )
            conn.commit()
        finally:
            conn.close()

    title = f"{ch.title()} {out_val.replace('_', ' ')}" + (f" · {template_name}" if template_name else "")
    act = add_activity(
        lead_id,
        ch if ch in ("call", "whatsapp", "email", "meeting") else "outreach",
        title,
        (message or "")[:1200],
        {"channel": ch, "outcome": out_val, "template": template_name, "is_outreach": True},
    )
    if followup_days and followup_days > 0:
        created_task = create_task({
            "lead_id": lead_id,
            "title": f"Follow up after {ch} ({lead['name'][:36]})",
            "kind": ch if ch in ("call", "whatsapp", "email") else "followup",
            "priority": "high" if lead.get("tier") == "HOT" else "normal",
            "due_at": followup_at,
            "notes": f"Auto-scheduled {followup_days}d after {ch} outreach.",
        })
    return {"lead": db.get_lead(lead_id), "activity": act, "task": created_task}


# ---- Tasks / Follow-ups ----

def list_tasks(status: str = "", lead_id: int | None = None, limit: int = 500) -> list[dict[str, Any]]:
    where, params = [], []
    if status in ("open", "done"):
        where.append("t.status = ?")
        params.append(status)
    if lead_id is not None:
        where.append("t.lead_id = ?")
        params.append(lead_id)
    wsql = f"WHERE {' AND '.join(where)}" if where else ""
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                f"""
                SELECT t.*, l.name AS lead_name, l.phone AS lead_phone, l.email AS lead_email,
                       l.city AS lead_city, l.neighborhood AS lead_neighborhood,
                       l.stage AS lead_stage, l.tier AS lead_tier
                FROM lead_tasks t
                LEFT JOIN leads l ON l.id = t.lead_id
                {wsql}
                ORDER BY CASE t.status WHEN 'open' THEN 0 ELSE 1 END,
                         t.due_at ASC,
                         CASE t.priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
                         t.id DESC
                LIMIT ?
                """,
                params + [max(1, min(1000, limit))],
            ).fetchall()
        finally:
            conn.close()
    return [dict(r) for r in rows]


def _sync_lead_next_followup(lead_id: int) -> None:
    with db._lock:
        conn = db.get_conn()
        try:
            r = conn.execute(
                "SELECT MIN(due_at) FROM lead_tasks WHERE lead_id = ? AND status = 'open'",
                (lead_id,),
            ).fetchone()
            nxt = (r[0] or "") if r else ""
            conn.execute("UPDATE leads SET next_followup_at = ? WHERE id = ?", (nxt, lead_id))
            conn.commit()
        finally:
            conn.close()


def create_task(data: dict[str, Any]) -> dict[str, Any]:
    lead_id = int(data.get("lead_id") or 0)
    if not lead_id or not db.get_lead(lead_id):
        raise ValueError("Valid lead_id is required")
    title = str(data.get("title") or "").strip()
    if not title:
        raise ValueError("Task title is required")
    kind = str(data.get("kind") or "followup").lower()
    if kind not in ("call", "whatsapp", "email", "demo", "proposal", "audit", "followup"):
        kind = "followup"
    priority = str(data.get("priority") or "normal").lower()
    if priority not in ("high", "normal", "low"):
        priority = "normal"
    tz_name = db.get_setting("timezone", "Asia/Kolkata")
    due_at = str(data.get("due_at") or "").strip() or db.local_today_str(tz_name)
    notes = str(data.get("notes") or "").strip()[:1000]
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO lead_tasks (lead_id, title, kind, priority, due_at, notes, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (lead_id, title[:220], kind, priority, due_at[:32], notes, now),
            )
            conn.commit()
            tid = cur.lastrowid
        finally:
            conn.close()
    _sync_lead_next_followup(lead_id)
    rows = [t for t in list_tasks(lead_id=lead_id, limit=200) if t["id"] == tid]
    return rows[0] if rows else {"id": tid, "lead_id": lead_id, "title": title, "due_at": due_at, "status": "open"}


def update_task(task_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    with db._lock:
        conn = db.get_conn()
        try:
            cur_row = conn.execute("SELECT * FROM lead_tasks WHERE id = ?", (task_id,)).fetchone()
            if not cur_row:
                return None
            lead_id = cur_row["lead_id"]
            sets, vals = [], []
            if "title" in data and str(data["title"]).strip():
                sets.append("title = ?")
                vals.append(str(data["title"]).strip()[:220])
            if "kind" in data and data["kind"] in ("call", "whatsapp", "email", "demo", "proposal", "audit", "followup"):
                sets.append("kind = ?")
                vals.append(data["kind"])
            if "priority" in data and data["priority"] in ("high", "normal", "low"):
                sets.append("priority = ?")
                vals.append(data["priority"])
            if "due_at" in data and str(data["due_at"]).strip():
                sets.append("due_at = ?")
                vals.append(str(data["due_at"]).strip()[:32])
            if "notes" in data:
                sets.append("notes = ?")
                vals.append(str(data["notes"] or "").strip()[:1000])
            if sets:
                vals.append(task_id)
                conn.execute(f"UPDATE lead_tasks SET {', '.join(sets)} WHERE id = ?", vals)
                conn.commit()
        finally:
            conn.close()
    _sync_lead_next_followup(lead_id)
    rows = [t for t in list_tasks(lead_id=lead_id, limit=200) if t["id"] == task_id]
    return rows[0] if rows else None


def complete_task(task_id: int, done: bool = True) -> dict[str, Any] | None:
    with db._lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM lead_tasks WHERE id = ?", (task_id,)).fetchone()
            if not r:
                return None
            lead_id = r["lead_id"]
            title = r["title"]
            new_st = "done" if done else "open"
            comp_at = db.utc_now_iso() if done else ""
            conn.execute(
                "UPDATE lead_tasks SET status = ?, completed_at = ? WHERE id = ?",
                (new_st, comp_at, task_id),
            )
            conn.commit()
        finally:
            conn.close()
    _sync_lead_next_followup(lead_id)
    if done:
        add_activity(lead_id, "task_done", f"Completed: {title}")
    rows = [t for t in list_tasks(lead_id=lead_id, limit=200) if t["id"] == task_id]
    return rows[0] if rows else None


def snooze_task(task_id: int, days: int = 1, tz_name: str = "Asia/Kolkata") -> dict[str, Any] | None:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    with db._lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM lead_tasks WHERE id = ?", (task_id,)).fetchone()
            if not r:
                return None
            lead_id = r["lead_id"]
            base_str = (r["due_at"] or "")[:10]
            try:
                base_dt = datetime.strptime(base_str, "%Y-%m-%d")
            except Exception:
                base_dt = datetime.now(tz).replace(tzinfo=None)
            today_dt = datetime.now(tz).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
            start_dt = max(base_dt, today_dt)
            new_due = (start_dt + timedelta(days=max(1, min(90, int(days))))).strftime("%Y-%m-%d")
            conn.execute("UPDATE lead_tasks SET due_at = ?, status = 'open' WHERE id = ?", (new_due, task_id))
            conn.commit()
        finally:
            conn.close()
    _sync_lead_next_followup(lead_id)
    rows = [t for t in list_tasks(lead_id=lead_id, limit=200) if t["id"] == task_id]
    return rows[0] if rows else None


def delete_task(task_id: int) -> bool:
    lead_id = None
    with db._lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT lead_id FROM lead_tasks WHERE id = ?", (task_id,)).fetchone()
            if r:
                lead_id = r["lead_id"]
            cur = conn.execute("DELETE FROM lead_tasks WHERE id = ?", (task_id,))
            conn.commit()
            ok = cur.rowcount > 0
        finally:
            conn.close()
    if lead_id is not None:
        _sync_lead_next_followup(lead_id)
    return ok


def task_counts(tz_name: str = "Asia/Kolkata") -> dict[str, int]:
    today = db.local_today_str(tz_name)
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT status, substr(due_at, 1, 10) AS d FROM lead_tasks").fetchall()
        finally:
            conn.close()
    overdue = today_cnt = upcoming = done = 0
    for r in rows:
        if r["status"] == "done":
            done += 1
        elif r["d"] < today:
            overdue += 1
        elif r["d"] == today:
            today_cnt += 1
        else:
            upcoming += 1
    return {
        "overdue": overdue,
        "today": today_cnt,
        "due": overdue + today_cnt,
        "upcoming": upcoming,
        "open": overdue + today_cnt + upcoming,
        "done": done,
    }


# ---- Outreach Templates ----

def list_templates() -> list[dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT * FROM outreach_templates ORDER BY is_default DESC, channel ASC, id ASC").fetchall()
        finally:
            conn.close()
    return [dict(r) for r in rows]


def create_template(data: dict[str, Any]) -> dict[str, Any]:
    name = str(data.get("name") or "").strip()
    body = str(data.get("body") or "").strip()
    if not name or not body:
        raise ValueError("Template name and message body are required")
    ch = str(data.get("channel") or "whatsapp").lower()
    if ch not in ("whatsapp", "email", "call"):
        ch = "whatsapp"
    cat = str(data.get("category") or "general").strip()[:60]
    subj = str(data.get("subject") or "").strip()[:240]
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO outreach_templates (name, channel, category, subject, body, is_default, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (name[:140], ch, cat, subj, body[:6000], now, now),
            )
            conn.commit()
            tid = cur.lastrowid
            row = conn.execute("SELECT * FROM outreach_templates WHERE id = ?", (tid,)).fetchone()
        finally:
            conn.close()
    return dict(row)


def update_template(tpl_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            cur_row = conn.execute("SELECT * FROM outreach_templates WHERE id = ?", (tpl_id,)).fetchone()
            if not cur_row:
                return None
            name = str(data.get("name") if "name" in data else cur_row["name"]).strip()[:140]
            body = str(data.get("body") if "body" in data else cur_row["body"]).strip()[:6000]
            ch = str(data.get("channel") if "channel" in data else cur_row["channel"]).lower()
            if ch not in ("whatsapp", "email", "call"):
                ch = cur_row["channel"]
            cat = str(data.get("category") if "category" in data else cur_row["category"]).strip()[:60]
            subj = str(data.get("subject") if "subject" in data else cur_row["subject"]).strip()[:240]
            conn.execute(
                """
                UPDATE outreach_templates SET name=?, channel=?, category=?, subject=?, body=?, updated_at=?
                WHERE id=?
                """,
                (name, ch, cat, subj, body, now, tpl_id),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM outreach_templates WHERE id = ?", (tpl_id,)).fetchone()
        finally:
            conn.close()
    return dict(row)


def delete_template(tpl_id: int) -> bool:
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute("DELETE FROM outreach_templates WHERE id = ?", (tpl_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---- Saved Lists ----

def list_lists() -> list[dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute(
                """
                SELECT ll.*, COUNT(li.lead_id) AS lead_count
                FROM lead_lists ll
                LEFT JOIN lead_list_items li ON li.list_id = ll.id
                GROUP BY ll.id
                ORDER BY ll.id DESC
                """
            ).fetchall()
            members = conn.execute("SELECT list_id, lead_id FROM lead_list_items").fetchall()
        finally:
            conn.close()
    by_list: dict[int, list[int]] = {}
    for m in members:
        by_list.setdefault(m["list_id"], []).append(m["lead_id"])
    out = []
    for r in rows:
        d = dict(r)
        d["lead_ids"] = by_list.get(d["id"], [])
        out.append(d)
    return out


def create_list(data: dict[str, Any]) -> dict[str, Any]:
    name = str(data.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("List name is required")
    color = str(data.get("color") or "#06b6d4").strip()[:20]
    if not re.match(r"^#[0-9a-fA-F]{3,8}$", color):
        color = "#06b6d4"
    desc = str(data.get("description") or "").strip()[:240]
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            try:
                cur = conn.execute(
                    "INSERT INTO lead_lists (name, color, description, created_at) VALUES (?, ?, ?, ?)",
                    (name, color, desc, now),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"A list named '{name}' already exists")
            conn.commit()
            lid = cur.lastrowid
        finally:
            conn.close()
    return {"id": lid, "name": name, "color": color, "description": desc, "lead_count": 0, "lead_ids": [], "created_at": now}


def delete_list(list_id: int) -> bool:
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute("DELETE FROM lead_lists WHERE id = ?", (list_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def add_leads_to_list(list_id: int, lead_ids: list[int]) -> int:
    now = db.utc_now_iso()
    added = 0
    with db._lock:
        conn = db.get_conn()
        try:
            if not conn.execute("SELECT 1 FROM lead_lists WHERE id = ?", (list_id,)).fetchone():
                raise ValueError("List not found")
            for lid in lead_ids:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO lead_list_items (list_id, lead_id, added_at) VALUES (?, ?, ?)",
                    (list_id, int(lid), now),
                )
                added += cur.rowcount
            conn.commit()
        finally:
            conn.close()
    return added


def remove_lead_from_list(list_id: int, lead_id: int) -> bool:
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute(
                "DELETE FROM lead_list_items WHERE list_id = ? AND lead_id = ?",
                (list_id, lead_id),
            )
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---- Bulk Actions, Manual Add & CSV Import ----

def bulk_update_leads(lead_ids: list[int], action: str, value: Any = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    ids = [int(x) for x in lead_ids if str(x).isdigit()]
    if not ids:
        raise ValueError("No valid lead IDs provided")
    ids = ids[:1000]
    affected = 0

    if action == "delete":
        with db._lock:
            conn = db.get_conn()
            try:
                ph = ",".join("?" for _ in ids)
                cur = conn.execute(f"DELETE FROM leads WHERE id IN ({ph})", ids)
                conn.commit()
                affected = cur.rowcount
            finally:
                conn.close()
        return {"action": action, "affected": affected}

    if action == "stage":
        st = str(value or "").strip().lower()
        if st not in {"new", "qualified", "contacted", "replied", "won", "ignored"}:
            raise ValueError("Invalid stage")
        for lid in ids:
            u = db.update_lead_crm(lid, stage=st)
            if u:
                add_activity(lid, "stage", f"Stage moved to {st.title()} (bulk)")
                affected += 1
        return {"action": action, "affected": affected}

    if action == "fit":
        ov = str(value or "").strip().lower()
        if ov in ("auto", "reset"):
            ov = ""
        if ov not in ("", "potential", "not_potential"):
            raise ValueError("Invalid fit value")
        lbl = "Potential Client" if ov == "potential" else ("Not Potential" if ov == "not_potential" else "Auto")
        for lid in ids:
            u = db.update_lead_crm(lid, client_fit_override=ov, client_fit_note="" if ov == "" else None)
            if u:
                add_activity(lid, "fit", f"Marked {lbl} (bulk)")
                affected += 1
        return {"action": action, "affected": affected}

    if action in ("add_tag", "remove_tag"):
        tag = re.sub(r"[^a-zA-Z0-9 _-]", "", str(value or "")).strip()[:32]
        if not tag:
            raise ValueError("Tag is required")
        for lid in ids:
            l = db.get_lead(lid)
            if not l:
                continue
            tags = list(l.get("tags") or [])
            if action == "add_tag" and tag.lower() not in [t.lower() for t in tags]:
                tags.append(tag)
            elif action == "remove_tag":
                tags = [t for t in tags if t.lower() != tag.lower()]
            db.update_lead_crm(lid, tags=tags)
            affected += 1
        return {"action": action, "affected": affected}

    if action == "add_list":
        added = add_leads_to_list(int(value), ids)
        return {"action": action, "affected": added}

    if action == "create_task":
        ex = extra or {}
        title = str(value or ex.get("title") or "Follow up").strip()
        due_at = str(ex.get("due_at") or db.local_today_str(db.get_setting("timezone", "Asia/Kolkata")))
        kind = str(ex.get("kind") or "followup")
        priority = str(ex.get("priority") or "normal")
        for lid in ids:
            try:
                create_task({"lead_id": lid, "title": title, "due_at": due_at, "kind": kind, "priority": priority})
                affected += 1
            except Exception:
                pass
        return {"action": action, "affected": affected}

    raise ValueError(f"Unsupported bulk action: {action}")


def promote_top_potential(count: int = 10, city: str = "") -> list[dict[str, Any]]:
    tz = db.get_setting("timezone", "Asia/Kolkata")
    leads, _ = db.query_leads(fit="potential", stage="new", city=city, sort="fit", limit=max(1, min(100, count)), tz_name=tz)
    promoted = []
    for l in leads:
        u = db.update_lead_crm(l["id"], stage="qualified")
        if u:
            add_activity(l["id"], "stage", "Promoted to Qualified (top potential)")
            promoted.append(u)
    return promoted


def _make_dedupe_key(name: str, city: str, phone: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "", (name or "").lower())[:48]
    digits = re.sub(r"\D+", "", phone or "")[-10:]
    if digits and len(digits) >= 7:
        return f"manual:{slug}:{digits}"
    cslug = re.sub(r"[^a-z0-9]+", "", (city or "").lower())[:24]
    return f"manual:{slug}:{cslug or 'na'}"


def create_manual_lead(data: dict[str, Any], settings: dict[str, str] | None = None, tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    name = security.CONTROL_CHARS_RE.sub("", str(data.get("name") or "")).strip()[:200]
    if not name:
        raise ValueError("Company name is required")
    settings = settings or db.get_settings(mask_secrets=False)
    category = str(data.get("category") or "Business").strip()[:100]
    country = str(data.get("country") or "").strip()[:80]
    city = str(data.get("city") or "").strip()[:120]
    hood = str(data.get("neighborhood") or "").strip()[:120]
    address = str(data.get("address") or "").strip()[:300]
    phone = str(data.get("phone") or "").strip()[:48]
    email = str(data.get("email") or "").strip()[:160]
    raw_web = security.CONTROL_CHARS_RE.sub("", str(data.get("website_url") or data.get("website") or "")).strip()[:512]
    website = ""
    if raw_web:
        low_web = raw_web.lower()
        # Reject dangerous non-HTTP schemes explicitly (prevent stored XSS / javascript: URLs)
        if re.match(r"^[a-z][a-z0-9+.-]*:", low_web) and not low_web.startswith(("http://", "https://")):
            raise ValueError("Website URL must use http:// or https://")
        if raw_web.startswith("//"):
            raise ValueError("Website URL must include http:// or https://")
        if any(ch in raw_web for ch in ('"', "'", "<", ">", " ")):
            raise ValueError("Website URL contains invalid characters")
        website = raw_web if low_web.startswith(("http://", "https://")) else ("https://" + raw_web)
    domain = re.sub(r"^https?://", "", website).split("/")[0].lower().lstrip("www.") if website else ""
    ws = str(data.get("website_status") or ("active" if website else "none")).strip().lower()
    if ws not in ("none", "social_only", "broken", "outdated", "active"):
        ws = "active" if website else "none"
    try:
        rating = security.safe_float(data.get("rating"), 0.0, min_val=0.0, max_val=5.0) if str(data.get("rating", "")).strip() != "" else None
    except Exception:
        rating = None
    try:
        reviews = security.safe_int(int(float(data.get("review_count") or 0)), 0, min_val=0, max_val=10_000_000)
    except Exception:
        reviews = 0
    try:
        deal_value = security.safe_float(data.get("deal_value"), 0.0, min_val=0.0, max_val=1e10)
    except Exception:
        deal_value = 0.0

    raw = {
        "dedupe_key": _make_dedupe_key(name, city, phone),
        "name": name,
        "category": category,
        "search_niche": str(data.get("search_niche") or category),
        "country": country,
        "city": city,
        "neighborhood": hood,
        "address": address,
        "phone": phone,
        "email": email,
        "emails": [email] if email else [],
        "rating": rating,
        "review_count": reviews,
        "is_claimed": True,
        "source": str(data.get("source") or "manual"),
        "website_raw": website,
        "website_url": website,
        "website_domain": domain,
        "website_status": ws,
        "has_ssl": website.startswith("https://"),
        "is_mobile_friendly": ws == "active",
        "has_meta_desc": ws == "active",
        "has_contact_form": False,
        "has_chat_widget": False,
        "has_whatsapp_link": False,
        "has_online_booking": False,
        "has_analytics": ws == "active",
        "has_crm_marketing": False,
        "website_issues": [] if ws == "active" else [f"Website marked {ws.replace('_', ' ')}"],
        "social_links": {},
    }
    enriched = analyzer.score_and_enrich_lead(
        raw,
        sender={"sender_name": settings.get("sender_name", "Alex"), "sender_company": settings.get("sender_company", "GrowthLab")},
    )
    saved, is_new = db.upsert_lead(enriched, run_id=None, tz_name=tz_name)
    stage = str(data.get("stage") or "new").lower()
    if stage not in {"new", "qualified", "contacted", "replied", "won", "ignored"}:
        stage = "new"
    notes = str(data.get("notes") or "").strip()
    dm = str(data.get("decision_maker") or "").strip()
    tags_raw = data.get("tags")
    if isinstance(tags_raw, str):
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()][:12]
    elif isinstance(tags_raw, list):
        tags = [str(t).strip() for t in tags_raw if str(t).strip()][:12]
    else:
        tags = []
    updated = db.update_lead_crm(
        saved["id"],
        stage=stage,
        notes=notes if notes else None,
        deal_value=deal_value if deal_value > 0 else None,
        decision_maker=dm if dm else None,
        tags=tags if tags else None,
    ) or saved
    if is_new:
        add_activity(updated["id"], "created", f"Added via {raw['source']}")
    return updated


def import_csv_leads(csv_text: str, tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    if not (csv_text or "").strip():
        raise ValueError("CSV content is empty")
    if len(csv_text.encode("utf-8", errors="ignore")) > security.MAX_CSV_IMPORT_BYTES:
        raise ValueError("CSV file exceeds the 2 MB import limit")
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValueError("CSV must include a header row")
    settings = db.get_settings(mask_secrets=False)
    created, skipped = 0, 0
    errors: list[str] = []

    def pick(row: dict[str, Any], *keys: str) -> str:
        lower_map = {str(k).strip().lower().replace("_", " "): (v or "") for k, v in row.items() if k is not None}
        for k in keys:
            v = lower_map.get(k)
            if v and str(v).strip():
                return str(v).strip()
        return ""

    for idx, row in enumerate(reader, start=2):
        if idx > 502:
            break
        name = pick(row, "company name", "company", "name", "business", "business name", "title")
        if not name:
            skipped += 1
            continue
        try:
            create_manual_lead(
                {
                    "name": name,
                    "category": pick(row, "category", "niche", "industry", "type") or "Business",
                    "city": pick(row, "city", "location", "town"),
                    "neighborhood": pick(row, "neighborhood", "area", "locality", "suburb"),
                    "address": pick(row, "address", "full address", "street"),
                    "phone": pick(row, "phone", "phone number", "mobile", "tel", "whatsapp"),
                    "email": pick(row, "email", "email address"),
                    "website": pick(row, "website url", "website", "url", "domain"),
                    "website_status": pick(row, "website status", "web status"),
                    "rating": pick(row, "rating", "stars"),
                    "review_count": pick(row, "reviews", "review count", "reviews count"),
                    "deal_value": pick(row, "deal value", "value", "budget", "amount"),
                    "stage": pick(row, "stage", "status") or "new",
                    "decision_maker": pick(row, "decision maker", "contact name", "owner", "person"),
                    "tags": pick(row, "tags", "tag", "labels"),
                    "notes": pick(row, "notes", "note", "comments"),
                    "source": "csv_import",
                },
                settings=settings,
                tz_name=tz_name,
            )
            created += 1
        except Exception as exc:
            skipped += 1
            if len(errors) < 8:
                errors.append(f"Row {idx}: {str(exc)[:100]}")
    return {"imported": created, "skipped": skipped, "errors": errors}


# ---- Duplicate Detector & Merge ----

def find_duplicates() -> list[dict[str, Any]]:
    leads, _ = db.query_leads(limit=5000, sort="score")
    groups: dict[str, list[dict[str, Any]]] = {}
    for l in leads:
        digits = re.sub(r"\D+", "", l.get("phone") or "")[-10:]
        if len(digits) == 10:
            groups.setdefault(f"phone:{digits}", []).append(l)
        nm = re.sub(r"[^a-z0-9]+", "", (l.get("name") or "").lower())
        ct = re.sub(r"[^a-z0-9]+", "", (l.get("city") or "").lower())
        if len(nm) >= 5:
            groups.setdefault(f"name:{nm}|{ct}", []).append(l)

    seen_sets: set[tuple[int, ...]] = set()
    out = []
    for key, items in groups.items():
        if len(items) < 2:
            continue
        items_sorted = sorted(items, key=lambda x: (-int(x.get("overall_score") or 0), -int(x.get("review_count") or 0), x["id"]))
        sig = tuple(x["id"] for x in items_sorted)
        if sig in seen_sets:
            continue
        seen_sets.add(sig)
        reason = "Same phone number" if key.startswith("phone:") else "Same company name & city"
        out.append({
            "key": key,
            "reason": reason,
            "keep_id": items_sorted[0]["id"],
            "leads": [
                {
                    "id": x["id"], "name": x["name"], "city": x.get("city", ""),
                    "neighborhood": x.get("neighborhood", ""), "phone": x.get("phone", ""),
                    "email": x.get("email", ""), "overall_score": x.get("overall_score", 0),
                    "review_count": x.get("review_count", 0), "stage": x.get("stage", "new"),
                }
                for x in items_sorted
            ],
        })
    return out[:60]


def merge_duplicates(keep_id: int, remove_ids: list[int]) -> dict[str, Any]:
    rids = [int(x) for x in remove_ids if int(x) != int(keep_id)]
    if not rids:
        raise ValueError("Nothing to merge")
    keep = db.get_lead(keep_id)
    if not keep:
        raise ValueError("Target lead not found")
    tags = list(keep.get("tags") or [])
    notes_parts = [keep.get("notes") or ""]
    best_phone = keep.get("phone") or ""
    best_email = keep.get("email") or ""
    best_val = float(keep.get("deal_value") or 0)
    with db._lock:
        conn = db.get_conn()
        try:
            for rid in rids:
                other = db.get_lead(rid)
                if not other:
                    continue
                if not best_phone and other.get("phone"):
                    best_phone = other["phone"]
                if not best_email and other.get("email"):
                    best_email = other["email"]
                best_val = max(best_val, float(other.get("deal_value") or 0))
                if other.get("notes"):
                    notes_parts.append(f"[Merged #{rid}] {other['notes']}")
                for t in other.get("tags") or []:
                    if t.lower() not in [x.lower() for x in tags]:
                        tags.append(t)
                conn.execute("UPDATE lead_activities SET lead_id = ? WHERE lead_id = ?", (keep_id, rid))
                conn.execute("UPDATE lead_tasks SET lead_id = ? WHERE lead_id = ?", (keep_id, rid))
                conn.execute(
                    "INSERT OR IGNORE INTO lead_list_items (list_id, lead_id, added_at) "
                    "SELECT list_id, ?, added_at FROM lead_list_items WHERE lead_id = ?",
                    (keep_id, rid),
                )
                conn.execute("DELETE FROM leads WHERE id = ?", (rid,))
            merged_notes = "\n".join(p.strip() for p in notes_parts if p and p.strip())[:5000]
            conn.execute(
                "UPDATE leads SET phone = ?, email = ?, deal_value = ?, notes = ?, tags_json = ? WHERE id = ?",
                (best_phone, best_email, best_val, merged_notes, json.dumps(tags, ensure_ascii=False), keep_id),
            )
            conn.commit()
        finally:
            conn.close()
    add_activity(keep_id, "note", f"Merged {len(rids)} duplicate record(s): {', '.join('#'+str(i) for i in rids)}")
    return {"kept": db.get_lead(keep_id), "removed": len(rids)}


# ---- Executive Analytics ----

def compute_analytics(tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    settings = db.get_settings(mask_secrets=False)
    leads, _ = db.query_leads(limit=5000, sort="score", tz_name=tz_name)
    runs = db.list_scan_runs(40)
    t_counts = task_counts(tz_name)
    outreach_acts = list_activities(limit=500, kinds=("call", "whatsapp", "email", "meeting", "outreach"))
    fit = qualifier.summarize_fit(leads)
    stats = db.get_stats(tz_name=tz_name)

    currency = settings.get("currency", "INR")
    symbol = CURRENCY_SYMBOLS.get(currency, currency + " ")

    stage_order = ["new", "qualified", "contacted", "replied", "won", "ignored"]
    stage_weights = {"new": 0.08, "qualified": 0.25, "contacted": 0.40, "replied": 0.65, "won": 1.0, "ignored": 0.0}
    by_stage: dict[str, dict[str, Any]] = {s: {"stage": s, "count": 0, "potential": 0, "value": 0.0} for s in stage_order}
    total_pipeline_value = 0.0
    weighted_value = 0.0
    won_value = 0.0
    tag_counter: Counter[str] = Counter()

    cat_map: dict[str, dict[str, Any]] = {}
    for l in leads:
        val = estimate_deal_value(l, settings)
        st = l.get("stage") or "new"
        if st not in by_stage:
            st = "new"
        by_stage[st]["count"] += 1
        if l.get("client_fit") == "potential":
            by_stage[st]["potential"] += 1
        by_stage[st]["value"] += val
        if st != "ignored":
            total_pipeline_value += val
            weighted_value += val * stage_weights.get(st, 0.0)
        if st == "won":
            won_value += val
        for t in l.get("tags") or []:
            tag_counter[t] += 1

        cat = (l.get("category") or "Uncategorized").strip() or "Uncategorized"
        cm = cat_map.setdefault(cat, {"category": cat, "total": 0, "potential": 0, "no_web": 0, "fit_sum": 0, "value": 0.0})
        cm["total"] += 1
        if l.get("client_fit") == "potential":
            cm["potential"] += 1
        if l.get("website_status") == "none":
            cm["no_web"] += 1
        cm["fit_sum"] += int(l.get("client_fit_score") or 0)
        cm["value"] += val

    cat_matrix = []
    for cm in sorted(cat_map.values(), key=lambda x: (-x["potential"], -x["total"]))[:12]:
        cat_matrix.append({
            "category": cm["category"],
            "total": cm["total"],
            "potential": cm["potential"],
            "potential_pct": round((cm["potential"] * 100.0) / cm["total"], 1) if cm["total"] else 0.0,
            "no_web": cm["no_web"],
            "avg_fit": round(cm["fit_sum"] / cm["total"], 1) if cm["total"] else 0.0,
            "value": round(cm["value"], 0),
        })

    qual_plus = sum(by_stage[s]["count"] for s in ("qualified", "contacted", "replied", "won"))
    cont_plus = sum(by_stage[s]["count"] for s in ("contacted", "replied", "won"))
    rep_plus = sum(by_stage[s]["count"] for s in ("replied", "won"))
    won_cnt = by_stage["won"]["count"]

    funnel = [
        {"label": "Tracked", "count": len(leads), "value": round(total_pipeline_value, 0), "color": "#64748b"},
        {"label": "Potential", "count": fit["potential"], "value": round(total_pipeline_value, 0), "color": "#22c55e"},
        {"label": "Qualified", "count": qual_plus, "value": round(sum(by_stage[s]["value"] for s in ("qualified", "contacted", "replied", "won")), 0), "color": "#06b6d4"},
        {"label": "Contacted", "count": cont_plus, "value": round(sum(by_stage[s]["value"] for s in ("contacted", "replied", "won")), 0), "color": "#60a5fa"},
        {"label": "Replied", "count": rep_plus, "value": round(sum(by_stage[s]["value"] for s in ("replied", "won")), 0), "color": "#facc15"},
        {"label": "Won", "count": won_cnt, "value": round(won_value, 0), "color": "#a855f7"},
    ]

    ch_counts = Counter((a.get("meta") or {}).get("channel") or a.get("kind") for a in outreach_acts)

    return {
        "currency": currency,
        "currency_symbol": symbol,
        "total_leads": len(leads),
        "total_pipeline_value": round(total_pipeline_value, 0),
        "weighted_value": round(weighted_value, 0),
        "won_value": round(won_value, 0),
        "won_count": won_cnt,
        "avg_deal_value": round(total_pipeline_value / max(1, fit["potential"]), 0),
        "qualification_rate": fit["potential_pct"],
        "reachable_rate": round((stats["with_phone"] * 100.0) / max(1, len(leads)), 1),
        "outreach_total": len(outreach_acts),
        "outreach_by_channel": dict(ch_counts),
        "tasks": t_counts,
        "fit": fit,
        "funnel": funnel,
        "by_stage": [
            {**by_stage[s], "value": round(by_stage[s]["value"], 0)}
            for s in stage_order
        ],
        "website_health": [
            {"label": "No Website", "count": stats["no_website"], "color": "#ff3b6b"},
            {"label": "Broken", "count": stats["broken_website"], "color": "#f97316"},
            {"label": "Social Only", "count": stats["social_only"], "color": "#facc15"},
            {"label": "Outdated", "count": stats["outdated_website"], "color": "#a855f7"},
            {"label": "Active", "count": stats["active_website"], "color": "#22c55e"},
        ],
        "by_city": fit["by_city"][:10],
        "category_matrix": cat_matrix,
        "daily_trend": stats.get("daily_trend", []),
        "top_tags": [{"tag": k, "count": v} for k, v in tag_counter.most_common(16)],
        "lists": list_lists(),
        "runs_count": len(runs),
        "runs_completed": sum(1 for r in runs if r.get("status") == "completed"),
    }


# ---- WAL-safe SQLite Backup ----

def export_sqlite_backup_bytes(*, strip_secrets: bool = True) -> bytes:
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    security.tighten_path_permissions(tmp_path, 0o600)
    try:
        with db._lock:
            src = sqlite3.connect(str(db.DB_PATH))
            dst = sqlite3.connect(str(tmp_path))
            try:
                src.backup(dst)
                if strip_secrets:
                    keys = sorted(db.SECRET_KEYS)
                    placeholders = ",".join("?" for _ in keys)
                    dst.execute(f"DELETE FROM settings WHERE key IN ({placeholders})", keys)
                    dst.execute("DELETE FROM settings WHERE key = 'auth_enabled'")
                    dst.execute("DELETE FROM revoked_sessions")
                    dst.commit()
                    # Overwrite & compact freelist pages so scrubbed secret bytes cannot be recovered
                    dst.execute("PRAGMA secure_delete = ON")
                    dst.execute("VACUUM")
            finally:
                dst.close()
                src.close()
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


# ---- Optional Dashboard Password Auth ----

_SCRYPT_N = 32768
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_MAXMEM = 64 * 1024 * 1024


def hash_password(password: str) -> str:
    if len(password or "") > security.MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at most {security.MAX_PASSWORD_LENGTH} characters.")
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=32,
        maxmem=_SCRYPT_MAXMEM,
    )
    return f"scrypt2${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        if not stored or not isinstance(password, str) or not password:
            return False
        if len(password) > security.MAX_PASSWORD_LENGTH or len(password.encode("utf-8", errors="ignore")) > security.MAX_PASSWORD_LENGTH * 2:
            return False
        pw_bytes = password.encode("utf-8")
        if stored.startswith("scrypt2$"):
            parts = stored.split("$")
            if len(parts) != 6:
                return False
            _, n_s, r_s, p_s, salt_hex, dk_hex = parts
            n, r, p = int(n_s), int(r_s), int(p_s)
            if not (1024 <= n <= 131072 and 1 <= r <= 16 and 1 <= p <= 4):
                return False
            dk = hashlib.scrypt(pw_bytes, salt=bytes.fromhex(salt_hex), n=n, r=r, p=p, dklen=32, maxmem=max(_SCRYPT_MAXMEM, 128 * n * r * 2))
            return hmac.compare_digest(dk, bytes.fromhex(dk_hex))
        if stored.startswith("scrypt$"):
            _, salt_hex, dk_hex = stored.split("$", 2)
            dk = hashlib.scrypt(pw_bytes, salt=bytes.fromhex(salt_hex), n=16384, r=8, p=1, dklen=32)
            return hmac.compare_digest(dk, bytes.fromhex(dk_hex))
        return False
    except Exception:
        return False


def get_auth_state() -> dict[str, Any]:
    env_pw = (os.environ.get("MAPSCOUT_PASSWORD") or "").strip()
    if env_pw:
        return {"enabled": True, "via_env": True, "has_password": True}
    settings = db.get_settings(mask_secrets=False)
    has_pw = bool((settings.get("auth_password_hash") or "").strip())
    enabled = settings.get("auth_enabled") == "true" and has_pw
    return {"enabled": enabled, "via_env": False, "has_password": has_pw}


def _session_secret() -> bytes:
    env_pw = (os.environ.get("MAPSCOUT_PASSWORD") or "").strip()
    sec = db.get_setting("auth_session_secret", "")
    if not sec:
        sec = secrets.token_hex(32)
        db.update_settings({"auth_session_secret": sec})
    return (sec + ":" + env_pw).encode("utf-8")


def sign_session(ttl_seconds: int = 86400 * 7) -> str:
    exp = str(int(time.time()) + ttl_seconds)
    nonce = secrets.token_hex(16)
    payload = f"{exp}.{nonce}".encode("utf-8")
    sig = hmac.new(_session_secret(), payload, hashlib.sha256).hexdigest()
    return f"{exp}.{nonce}.{sig}"


def verify_session(token: str) -> bool:
    try:
        raw = (token or "").strip()
        if not raw or len(raw) > 256:
            return False
        parts = raw.split(".")
        if len(parts) != 3:
            return False
        exp_s, nonce, sig = parts
        exp = int(exp_s)
        if exp < int(time.time()):
            return False
        expected = hmac.new(_session_secret(), f"{exp_s}.{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        if db.is_session_hash_revoked(security.sha256_hex(raw)):
            return False
        return True
    except Exception:
        return False


def revoke_session(token: str) -> None:
    raw = (token or "").strip()
    if not raw or len(raw) > 256:
        return
    try:
        exp = int(raw.split(".", 1)[0])
    except Exception:
        exp = int(time.time()) + 86400
    db.revoke_session_hash(security.sha256_hex(raw), exp)


def revoke_all_sessions() -> None:
    db.update_settings({"auth_session_secret": secrets.token_hex(32)})


def check_login_password(password: str) -> bool:
    if not isinstance(password, str) or len(password) > security.MAX_PASSWORD_LENGTH:
        return False
    env_pw = (os.environ.get("MAPSCOUT_PASSWORD") or "").strip()
    if env_pw:
        return hmac.compare_digest(password.encode("utf-8"), env_pw.encode("utf-8"))
    stored = db.get_setting("auth_password_hash", "")
    ok = verify_password(password, stored)
    # Transparently upgrade legacy n=16384 hashes to stronger scrypt2 n=32768 on successful login
    if ok and stored.startswith("scrypt$"):
        try:
            db.update_settings({"auth_password_hash": hash_password(password)})
        except Exception:
            pass
    return ok


# ---- Saved Filter Views ----

def list_saved_filters() -> list[dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            rows = conn.execute("SELECT * FROM saved_filters ORDER BY id DESC").fetchall()
        finally:
            conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["filters"] = db._safe_json(d.pop("filters_json", "{}"), {})
        out.append(d)
    return out


def create_saved_filter(name: str, filters: dict[str, Any]) -> dict[str, Any]:
    clean = str(name or "").strip()[:80]
    if not clean:
        raise ValueError("Filter name is required")
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            try:
                cur = conn.execute(
                    "INSERT INTO saved_filters (name, filters_json, created_at) VALUES (?, ?, ?)",
                    (clean, json.dumps(filters or {}, ensure_ascii=False), now),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"A saved filter named '{clean}' already exists")
            conn.commit()
            fid = cur.lastrowid
        finally:
            conn.close()
    return {"id": fid, "name": clean, "filters": filters or {}, "created_at": now}


def delete_saved_filter(fid: int) -> bool:
    with db._lock:
        conn = db.get_conn()
        try:
            cur = conn.execute("DELETE FROM saved_filters WHERE id = ?", (fid,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---- Full Workspace Reset ----

def reset_workspace(
    *,
    clear_reports: bool = True,
    clear_lists: bool = False,
    clear_templates: bool = False,
    clear_schedules: bool = False,
    clear_saved_filters: bool = False,
) -> dict[str, int]:
    """Delete leads, scan runs, sectors, tasks, activities, logs, and optional artifacts.
    Preserves settings (API keys, sender persona, currency, pricing, auth lock).
    """
    deleted: dict[str, int] = {}
    with db._lock:
        conn = db.get_conn()
        try:
            for tbl in (
                "lead_activities",
                "lead_tasks",
                "lead_list_items",
                "leads",
                "scan_sectors",
                "scan_runs",
                "activity_logs",
            ):
                deleted[tbl] = conn.execute(f"DELETE FROM {tbl}").rowcount
                conn.execute("DELETE FROM sqlite_sequence WHERE name = ?", (tbl,))

            if clear_reports:
                deleted["daily_reports"] = conn.execute("DELETE FROM daily_reports").rowcount
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'daily_reports'")

            if clear_lists:
                deleted["lead_lists"] = conn.execute("DELETE FROM lead_lists").rowcount
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'lead_lists'")

            if clear_saved_filters:
                deleted["saved_filters"] = conn.execute("DELETE FROM saved_filters").rowcount
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'saved_filters'")

            if clear_templates:
                deleted["outreach_templates"] = conn.execute("DELETE FROM outreach_templates").rowcount
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'outreach_templates'")
                now = db.utc_now_iso()
                for t in DEFAULT_TEMPLATES:
                    conn.execute(
                        "INSERT INTO outreach_templates (name, channel, category, subject, body, is_default, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (t["name"], t["channel"], t["category"], t["subject"], t["body"], t["is_default"], now, now),
                    )

            if clear_schedules:
                deleted["schedules"] = conn.execute("DELETE FROM schedules").rowcount
                conn.execute("DELETE FROM sqlite_sequence WHERE name = 'schedules'")

            conn.commit()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
        finally:
            conn.close()

    if clear_reports and db.REPORTS_DIR.exists():
        removed_files = 0
        for p in db.REPORTS_DIR.iterdir():
            if p.is_file() and p.suffix.lower() in (".html", ".csv", ".xlsx", ".json"):
                try:
                    p.unlink()
                    removed_files += 1
                except Exception:
                    pass
        deleted["report_files"] = removed_files

    return deleted


# ---- Quick Packs & Strict Pack Focus ----

DEFAULT_QUICK_PACKS: list[dict[str, Any]] = [
    {"name": "Healthcare", "niches": ["Dental clinic", "Physiotherapy clinic", "Diagnostic center"]},
    {"name": "Salons & Gyms", "niches": ["Beauty salon", "Gym", "Spa"]},
    {"name": "Restaurants", "niches": ["Restaurant", "Cafe", "Bakery"]},
    {"name": "Property & Living", "niches": ["Property dealer", "Real estate builder", "Flats for rent", "PG accommodation", "Co-living space", "House construction"]},
    {"name": "B2B & Property", "niches": ["Real estate agency", "Chartered accountant", "Law firm"]},
    {"name": "Industrial", "niches": ["Logistics company", "Packaging manufacturer", "Printing press"]},
    {"name": "Home & Auto", "niches": ["Car repair garage", "AC repair", "Interior designer"]},
]

_PACK_STOPWORDS = {
    "and", "or", "the", "for", "of", "in", "at", "on", "to", "a", "an", "near",
    "center", "centre", "service", "services", "shop", "store", "company",
    "agency", "firm", "studio", "house", "space", "point", "hub", "zone",
    "pvt", "ltd", "llp", "inc", "co", "india", "best", "top", "new", "city",
    "solutions", "solution", "enterprises", "enterprise", "group", "place", "clinic", "clinics", "dealer", "dealers", "supplier", "suppliers", "manufacturer", "manufacturers", "installer", "installers", "station", "repair", "repairs", "maintenance", "accommodation", "provider", "consultant", "consulting", "specialist", "works", "work", "world", "mart", "bazaar", "emporium", "gallery",
}

_NICHE_SYNONYM_GROUPS: list[tuple[str, ...]] = [
    ("dental", "dentist", "orthodont", "endodont", "periodont", "prosthodont", "tooth", "teeth", "oral", "implant", "smile", "braces"),
    ("physio", "physiotherap", "chiropract", "rehab", "osteopath", "rehabilitation", "physical therap"),
    ("dermatolog", "skin", "cosmetolog", "tricholog", "aesthet", "laser", "derma"),
    ("diagnostic", "patholog", "lab ", "laborator", "diagnostic lab", "pathology lab", "radiolog", "xray", "x-ray", "mri", "sonograph", "ultrasound", "imaging", "blood test", "blood bank", "scan center"),
    ("salon", "saloon", "parlour", "parlor", "hair", "barber", "beauty", "makeup", "make-up", "nail", "groom", "stylist", "unisex", "facial", "cosmetic", "bridal", "brow", "lash"),
    ("gym", "fitness", "workout", "crossfit", "yoga", "pilates", "zumba", "health club", "aerobics", "weight", "bodybuild", "athletic", "calisthen", "martial art"),
    ("spa", "massage", "wellness", "ayurved", "sauna", "steam", "therap", "reflexolog"),
    ("restaurant", "bistro", "diner", "dhaba", "eatery", "food court", "food truck", "street food", "fast food", "pizza", "pizzeria", "burger", "biryani", "kitchen", "tiffin", "grill", "tandoor", "buffet", "cater", "noodle", "sushi", "seafood", "steakhouse", "dining", "thali", "paratha", "dosa", "chaat", "snack bar", "farsan", "takeout", "meal delivery"),
    ("cafe", "coffee", "tea", "chai", "espresso", "roaster", "boba", "beverage", "juice", "smoothie"),
    ("bakery", "baker", "cake", "pastr", "patisser", "confection", "dessert", "sweet", "mithai", "bread", "cookie", "donut", "ice cream", "gelato", "chocolat"),
    ("property", "real estate", "realtor", "broker", "estate", "housing", "residential", "commercial property", "plot", "villa", "bungalow", "township", "leasing", "property rental", "apartment rental", "house rental", "flat rental", "room rental", "for rent", "property rent"),
    ("builder", "real estate developer", "construction", "contractor", "civil engineer", "architect", "infrastructure", "remodel", "renovat", "masonry", "excavat", "scaffolding"),
    ("flat", "apartment", "condo", "penthouse", "studio apartment", "housing society", "residency", "residential", "townhouse", "duplex", "bhk"),
    ("pg ", "paying guest", "hostel", "coliving", "co-living", "dormitor", "boarding", "homestay", "lodging", "accommodation", "student housing", "guest house"),
    ("accountant", "chartered", "ca ", "cpa", "tax", "audit", "bookkeep", "gst", "accounting", "finance", "financial", "payroll", "company secretar"),
    ("law ", "lawyer", "legal", "advocate", "attorney", "solicitor", "notary", "litigation", "jurist", "counsel", "barrister"),
    ("logistics", "courier", "freight", "cargo", "shipping", "transport", "trucking", "mover", "packer", "warehouse", "warehousing", "supply chain", "forward", "delivery", "dispatch", "haulage"),
    ("packaging", "package", "box ", "boxes", "carton", "corrugat", "polybag", "pouch", "wrap", "container", "shrink", "bottl", "plastic", "label"),
    ("printing", "printer", "print", "offset", "screen print", "flex", "signage", "banner", "xerox", "stationer", "graphic", "binding", "publishing", "press", "photocopy", "copy shop", "digital print"),
    ("car ", "auto ", "auto repair", "auto body", "auto parts", "auto electrical", "automobile", "vehicle", "mechanic", "garage", "motor", "tyre", "tire", "denting", "wheel", "workshop", "car wash", "detailing", "lubricant", "battery", "exhaust", "brake", "transmission", "two wheeler", "bike", "scooter", "motorcycle"),
    ("ac ", "air condition", "a/c", "hvac", "cooling", "refrigerat", "fridge", "duct", "chiller", "ventilation", "heating", "appliance repair"),
    ("interior", "furniture", "decor", "modular", "wardrobe", "carpenter", "joinery", "cabinet", "turnkey", "upholster", "curtain", "flooring", "tile", "marble", "granite", "lighting", "wallpaper", "false ceiling", "plywood", "furnishing"),
    ("solar", "renewable", "inverter", "photovoltaic", "panel", "power system"),
    ("jewel", "gold", "diamond", "silver", "ornament", "gem", "bullion", "watch"),
    ("cloth", "garment", "apparel", "boutique", "fashion", "textile", "fabric", "tailor", "saree", "sari", "menswear", "womenswear", "kidswear", "ethnic", "dress", "bridal wear", "footwear", "shoe"),
    ("hotel", "resort", "lodge", "inn", "motel", "hospitality", "banquet"),
    ("school", "academy", "institute", "coaching", "tuition", "college", "training", "education", "preschool", "play school", "montessori", "kindergarten", "tutor", "university", "classes"),
    ("hospital", "medical", "doctor", "physician", "multispecialit", "nursing home", "pediatric", "gynecolog", "cardiolog", "ent ", "otolaryngol", "urolog", "neurolog", "ophthalmolog", "eye care", "eye clinic", "eye hospital", "optical", "optician", "pharmacy", "chemist", "polyclinic", "general practitioner", "health clinic"),
    ("veterinar", "vet ", "pet shop", "pet clinic", "pet groom", "animal hospital", "kennel"),
    ("plumb", "plumber", "pipe", "sanitary", "waterproof"),
    ("electric", "electrician", "wiring", "switchgear", "generator"),
    ("pest", "termite", "fumigat", "sanitiz", "disinfect"),
    ("clean", "cleaning", "laundry", "dry clean", "housekeep", "janitor"),
    ("photo", "photograph", "videograph", "wedding", "event", "florist", "decorator", "dj", "tent"),
    ("software", "it ", "web design", "web develop", "digital market", "seo", "marketing", "advertis", "tech", "app develop", "computer", "laptop", "mobile repair", "electronics", "cctv", "security"),
    ("travel", "tour", "visa", "immigration", "ticketing", "cab", "taxi", "car rental", "holiday"),
]


def _clean_niches_list(raw: Any) -> list[str]:
    if isinstance(raw, str):
        items = raw.split(",")
    elif isinstance(raw, list):
        items = [str(x) for x in raw]
    else:
        items = []
    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        s = re.sub(r"\s+", " ", str(it or "").strip())[:80]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def _row_to_quick_pack(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    try:
        niches = json.loads(d.pop("niches_json", "[]") or "[]")
    except Exception:
        niches = []
    d["niches"] = [str(x).strip() for x in niches if str(x).strip()] if isinstance(niches, list) else []
    d["enabled"] = bool(d.get("enabled", 1))
    d["is_default"] = bool(d.get("is_default", 0))
    return d


def list_quick_packs(only_enabled: bool = False) -> list[dict[str, Any]]:
    with db._lock:
        conn = db.get_conn()
        try:
            sql = "SELECT * FROM quick_packs"
            if only_enabled:
                sql += " WHERE enabled = 1"
            sql += " ORDER BY sort_order ASC, id ASC"
            return [_row_to_quick_pack(r) for r in conn.execute(sql).fetchall()]
        finally:
            conn.close()


def get_quick_pack(pid: int) -> dict[str, Any] | None:
    with db._lock:
        conn = db.get_conn()
        try:
            r = conn.execute("SELECT * FROM quick_packs WHERE id = ?", (pid,)).fetchone()
            return _row_to_quick_pack(r) if r else None
        finally:
            conn.close()


def create_quick_pack(data: dict[str, Any]) -> dict[str, Any]:
    name = re.sub(r"\s+", " ", str(data.get("name") or "").strip())[:60]
    if not name:
        raise ValueError("Quick Pack name is required.")
    niches = _clean_niches_list(data.get("niches"))
    if not niches:
        raise ValueError("Add at least one business type / niche to this pack.")
    enabled = int(bool(data.get("enabled", True)))
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM quick_packs").fetchone()[0]
            try:
                cur = conn.execute(
                    """
                    INSERT INTO quick_packs (name, niches_json, enabled, sort_order, is_default, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 0, ?, ?)
                    """,
                    (name, json.dumps(niches, ensure_ascii=False), enabled, int(max_ord) + 1, now, now),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"A Quick Pack named '{name}' already exists.")
            conn.commit()
            return get_quick_pack(cur.lastrowid)  # type: ignore
        finally:
            conn.close()


def update_quick_pack(pid: int, data: dict[str, Any]) -> dict[str, Any] | None:
    cur_pk = get_quick_pack(pid)
    if not cur_pk:
        return None
    name = re.sub(r"\s+", " ", str(data.get("name", cur_pk["name"]) or "").strip())[:60]
    if not name:
        raise ValueError("Quick Pack name is required.")
    niches = _clean_niches_list(data["niches"]) if "niches" in data else cur_pk["niches"]
    if not niches:
        raise ValueError("Add at least one business type / niche to this pack.")
    enabled = bool(data.get("enabled", cur_pk["enabled"]))
    sort_order = int(data.get("sort_order", cur_pk.get("sort_order", 0)))

    if not enabled and cur_pk["enabled"] and db.get_setting("pack_only_mode", "true") == "true":
        enabled_others = [p for p in list_quick_packs(only_enabled=True) if p["id"] != pid]
        if not enabled_others:
            raise ValueError("Keep at least 1 enabled Quick Pack while Packs-Only Mode is ON.")

    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            try:
                conn.execute(
                    """
                    UPDATE quick_packs SET name = ?, niches_json = ?, enabled = ?, sort_order = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (name, json.dumps(niches, ensure_ascii=False), int(enabled), sort_order, now, pid),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"A Quick Pack named '{name}' already exists.")
            conn.commit()
        finally:
            conn.close()
    _refresh_linked_schedule_niches()
    return get_quick_pack(pid)


def delete_quick_pack(pid: int) -> bool:
    cur_pk = get_quick_pack(pid)
    if not cur_pk:
        return False
    all_packs = list_quick_packs()
    if len(all_packs) <= 1:
        raise ValueError("Keep at least 1 Quick Pack (add a new pack first before deleting this one).")
    if cur_pk["enabled"] and db.get_setting("pack_only_mode", "true") == "true":
        enabled_others = [p for p in all_packs if p["enabled"] and p["id"] != pid]
        if not enabled_others:
            raise ValueError("Keep at least 1 enabled Quick Pack while Packs-Only Mode is ON.")
    with db._lock:
        conn = db.get_conn()
        try:
            rc = conn.execute("DELETE FROM quick_packs WHERE id = ?", (pid,)).rowcount
            conn.commit()
            if rc:
                # Strip deleted id from any linked schedules & active_pack_ids
                for s in db.list_schedules():
                    if pid in (s.get("pack_ids") or []):
                        new_ids = [x for x in s["pack_ids"] if x != pid]
                        new_mode = "all_enabled" if (s.get("pack_mode") == "selected" and not new_ids) else s.get("pack_mode", "custom")
                        db.update_schedule(s["id"], {"pack_ids": new_ids, "pack_mode": new_mode})
                active_raw = db.get_setting("active_pack_ids", "")
                if active_raw and active_raw != "all":
                    rem = [x for x in active_raw.split(",") if x.strip() and x.strip() != str(pid)]
                    db.update_settings({"active_pack_ids": ",".join(rem)})
            return rc > 0
        finally:
            conn.close()


def reset_quick_packs() -> list[dict[str, Any]]:
    now = db.utc_now_iso()
    with db._lock:
        conn = db.get_conn()
        try:
            conn.execute("DELETE FROM quick_packs")
            conn.execute("DELETE FROM sqlite_sequence WHERE name = 'quick_packs'")
            for idx, pk in enumerate(DEFAULT_QUICK_PACKS):
                conn.execute(
                    """
                    INSERT INTO quick_packs (name, niches_json, enabled, sort_order, is_default, created_at, updated_at)
                    VALUES (?, ?, 1, ?, 1, ?, ?)
                    """,
                    (pk["name"], json.dumps(pk["niches"], ensure_ascii=False), idx, now, now),
                )
            conn.commit()
        finally:
            conn.close()
    db.update_settings({"active_pack_ids": ""})
    _refresh_linked_schedule_niches()
    return list_quick_packs()


def _dedupe_niches_from_packs(packs: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for p in packs:
        for n in p.get("niches") or []:
            k = n.strip().lower()
            if k and k not in seen:
                seen.add(k)
                out.append(n.strip())
    return out


def _refresh_linked_schedule_niches() -> None:
    """Keep cached niches_json on pack-linked schedules aligned with edited quick packs."""
    enabled = list_quick_packs(only_enabled=True)
    by_id = {p["id"]: p for p in enabled}
    all_niches = _dedupe_niches_from_packs(enabled)
    for s in db.list_schedules():
        pm = s.get("pack_mode", "custom")
        if pm == "all_enabled" and all_niches:
            if s.get("niches") != all_niches:
                db.update_schedule(s["id"], {"niches": all_niches})
        elif pm == "selected":
            chosen = [by_id[i] for i in (s.get("pack_ids") or []) if i in by_id]
            new_n = _dedupe_niches_from_packs(chosen)
            if new_n and s.get("niches") != new_n:
                db.update_schedule(s["id"], {"niches": new_n})


def sync_schedules_to_packs(pack_mode: str = "all_enabled", pack_ids: list[int] | None = None) -> list[dict[str, Any]]:
    enabled = list_quick_packs(only_enabled=True)
    if not enabled:
        raise ValueError("Enable at least one Quick Pack first.")
    by_id = {p["id"]: p for p in enabled}
    if pack_mode == "selected":
        ids = [int(i) for i in (pack_ids or []) if int(i) in by_id]
        if not ids:
            raise ValueError("Select at least one enabled Quick Pack.")
        niches = _dedupe_niches_from_packs([by_id[i] for i in ids])
    else:
        pack_mode = "all_enabled"
        ids = []
        niches = _dedupe_niches_from_packs(enabled)
    for s in db.list_schedules():
        db.update_schedule(s["id"], {"pack_mode": pack_mode, "pack_ids": ids, "niches": niches})
    return db.list_schedules()


def resolve_scan_niches(
    niches: list[str] | str | None,
    *,
    pack_ids: list[int] | str | None = None,
    pack_mode: str | None = None,
    source_kind: str = "manual",
) -> tuple[list[str], str, list[str]]:
    """Resolve the final niche list for a scan honoring Quick Packs & pack_only_mode.
    Returns (niches, pack_label, notes).
    """
    settings = db.get_settings(mask_secrets=False)
    pack_only = settings.get("pack_only_mode", "true") == "true"
    enabled = list_quick_packs(only_enabled=True)
    by_id = {p["id"]: p for p in enabled}
    notes: list[str] = []

    pm = str(pack_mode or "").strip().lower()
    parsed_ids: list[int] = []
    if isinstance(pack_ids, str):
        if pack_ids.strip().lower() == "all":
            pm = "all_enabled"
        else:
            parsed_ids = [int(x.strip()) for x in pack_ids.split(",") if x.strip().isdigit()]
    elif isinstance(pack_ids, list):
        parsed_ids = [int(x) for x in pack_ids if str(x).isdigit()]

    if pm == "all_enabled":
        if not enabled:
            raise ValueError("No enabled Quick Packs found. Enable at least one Quick Pack first.")
        return _dedupe_niches_from_packs(enabled), "All Active Packs", notes

    if parsed_ids:
        chosen = [by_id[i] for i in parsed_ids if i in by_id]
        if not chosen:
            if source_kind == "schedule" and pack_only and enabled:
                notes.append("Scheduled pack was disabled/removed — switched to All Active Quick Packs.")
                return _dedupe_niches_from_packs(enabled), "All Active Packs", notes
            raise ValueError("Selected Quick Pack is disabled or missing. Enable or choose another Quick Pack.")
        label = chosen[0]["name"] if len(chosen) == 1 else f"{chosen[0]['name']} +{len(chosen) - 1} packs"
        return _dedupe_niches_from_packs(chosen), label, notes

    raw_niches = _clean_niches_list(niches)
    if not pack_only:
        return (raw_niches or ["Dental clinic"]), "", notes

    # Packs-Only Mode active, no explicit pack_ids passed: allow only niches belonging to enabled Quick Packs
    if not enabled:
        raise ValueError("Packs-Only Mode is ON, but no Quick Packs are enabled. Enable a pack in Edit Packs first.")
    allowed_map: dict[str, str] = {}
    for p in enabled:
        for n in p.get("niches") or []:
            allowed_map.setdefault(n.strip().lower(), n.strip())

    kept = [allowed_map[n.lower()] for n in raw_niches if n.lower() in allowed_map]
    dropped = [n for n in raw_niches if n.lower() not in allowed_map]
    if kept:
        if dropped:
            notes.append(f"Packs-Only Mode skipped non-pack niches: {', '.join(dropped[:5])}")
        return kept, "Quick Packs", notes

    if source_kind == "schedule":
        notes.append("Packs-Only Mode redirected legacy schedule niches to All Active Quick Packs.")
        return _dedupe_niches_from_packs(enabled), "All Active Packs", notes

    bad_preview = ", ".join(raw_niches[:3]) if raw_niches else "empty"
    raise ValueError(
        f"Packs-Only Mode is active: '{bad_preview}' is not in any enabled Quick Pack. "
        "Select a Quick Pack, add it in Edit Packs, or turn off Packs-Only Mode."
    )


def _niche_tokens(text: str) -> set[str]:
    low = f" {re.sub(r'[^a-z0-9\s-]', ' ', (text or '').lower())} "
    toks = set()
    for w in re.split(r"[\s-]+", low.strip()):
        if not w or w in _PACK_STOPWORDS:
            continue
        if len(w) <= 1:
            continue
        if w.endswith("ies") and len(w) > 4:
            w = w[:-3] + "y"
        elif w.endswith("s") and not w.endswith("ss") and len(w) > 3:
            w = w[:-1]
        toks.add(w)
    return toks


def _matching_synonym_groups(text: str) -> set[int]:
    low = f" {re.sub(r'[^a-z0-9\s-]', ' ', (text or '').lower())} "
    hits: set[int] = set()
    for idx, grp in enumerate(_NICHE_SYNONYM_GROUPS):
        for kw in grp:
            if kw.endswith(" "):
                if f" {kw}" in low:
                    hits.add(idx)
                    break
            elif len(kw) <= 2:
                if f" {kw} " in low:
                    hits.add(idx)
                    break
            elif kw in low:
                hits.add(idx)
                break
    return hits


def lead_matches_niche(name: str, category: str, search_niche: str, target_niches: list[str] | None = None) -> bool:
    """Return True if a Google Maps business plausibly matches the searched/target Quick Pack niche(s)."""
    cand_text = f"{category or ''} {name or ''}".strip()
    if not cand_text:
        return False
    check_niches = list(target_niches or [])
    if search_niche and search_niche not in check_niches:
        check_niches.insert(0, search_niche)
    if not check_niches:
        return True

    # Exact substring match on normalized category/name against any target niche
    cand_low = re.sub(r"[^a-z0-9\s]", " ", cand_text.lower())
    cand_tokens = _niche_tokens(cand_text)
    cand_groups = _matching_synonym_groups(cand_text)

    for niche in check_niches:
        n_low = re.sub(r"[^a-z0-9\s]", " ", (niche or "").lower()).strip()
        if not n_low:
            continue
        if n_low in cand_low:
            return True
        n_toks = _niche_tokens(niche)
        # Direct token overlap or prefix stem match (len >= 4)
        for nt in n_toks:
            if nt in cand_tokens:
                return True
            if len(nt) >= 4 and any(ct.startswith(nt) or nt.startswith(ct) for ct in cand_tokens if len(ct) >= 4):
                return True
        # Known synonym group match (e.g. "Dental clinic" <-> "Orthodontist")
        n_groups = _matching_synonym_groups(niche)
        if n_groups & cand_groups:
            return True

    return False


def auto_organize_lists(
    groups: list[dict[str, Any]],
    *,
    prefix: str = "",
    overwrite: bool = True,
) -> dict[str, Any]:
    """Create or update one Saved List per organized group in a single transaction."""
    if not isinstance(groups, list) or not groups:
        raise ValueError("Provide at least one group to organize into lists.")
    palette = ["#06b6d4", "#10b981", "#6366f1", "#f59e0b", "#ec4899", "#8b5cf6", "#14b8a6", "#f97316"]
    pref = re.sub(r"\s+", " ", str(prefix or "").strip())[:24]
    now = db.utc_now_iso()
    created = 0
    updated = 0
    total_assigned = 0

    with db._lock:
        conn = db.get_conn()
        try:
            for idx, g in enumerate(groups[:60]):
                raw_name = re.sub(r"\s+", " ", str(g.get("name") or "").strip())
                if not raw_name:
                    continue
                ids = sorted({int(x) for x in (g.get("ids") or []) if str(x).isdigit()})
                if not ids:
                    continue
                list_name = f"{pref}: {raw_name}"[:80] if pref else raw_name[:80]
                color = str(g.get("color") or palette[idx % len(palette)]).strip()[:20]
                if not re.match(r"^#[0-9a-fA-F]{3,8}$", color):
                    color = palette[idx % len(palette)]
                desc = str(g.get("description") or f"Auto-organized group ({len(ids)} companies)").strip()[:240]

                existing = conn.execute("SELECT id FROM lead_lists WHERE name = ?", (list_name,)).fetchone()
                if existing:
                    lid = existing["id"]
                    if overwrite:
                        conn.execute("DELETE FROM lead_list_items WHERE list_id = ?", (lid,))
                    conn.execute("UPDATE lead_lists SET color = ?, description = ? WHERE id = ?", (color, desc, lid))
                    updated += 1
                else:
                    cur = conn.execute(
                        "INSERT INTO lead_lists (name, color, description, created_at) VALUES (?, ?, ?, ?)",
                        (list_name, color, desc, now),
                    )
                    lid = cur.lastrowid
                    created += 1

                for lead_id in ids:
                    try:
                        conn.execute(
                            "INSERT OR IGNORE INTO lead_list_items (list_id, lead_id, added_at) VALUES (?, ?, ?)",
                            (lid, lead_id, now),
                        )
                        total_assigned += 1
                    except sqlite3.IntegrityError:
                        pass
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": True,
        "created": created,
        "updated": updated,
        "total_assigned": total_assigned,
        "lists": list_lists(),
    }
