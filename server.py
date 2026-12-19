"""MapScout AI — Async HTTP Server, REST API, SSE Live Stream & Static UI."""

from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import secrets
import stat
from datetime import datetime
from pathlib import Path
from typing import Any

from aiohttp import web

mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("application/octet-stream", ".task")

import analyzer
import automation
import database as db
import crm_store
import qualifier
import scheduler as sched_mod
import scraper
import security

logger = logging.getLogger("mapscout")

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class EventBus:
    """In-memory pub/sub for Server-Sent Events."""

    def __init__(self) -> None:
        self._queues: set[asyncio.Queue[tuple[str, dict[str, Any]]]] = set()

    def subscribe(self) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        q: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue(maxsize=300)
        self._queues.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[tuple[str, dict[str, Any]]]) -> None:
        self._queues.discard(q)

    async def emit(self, event: str, data: dict[str, Any]) -> None:
        dead = []
        for q in list(self._queues):
            try:
                q.put_nowait((event, data))
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait((event, data))
                except Exception:
                    dead.append(q)
        for q in dead:
            self._queues.discard(q)


def json_ok(data: Any, status: int = 200) -> web.Response:
    return web.Response(
        text=json.dumps(data, ensure_ascii=False),
        status=status,
        content_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


def json_err(message: str, status: int = 400) -> web.Response:
    return json_ok({"error": message}, status=status)


async def read_json(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except web.HTTPException:
        raise
    except Exception:
        return {}


AUTH_COOKIE = security.AUTH_COOKIE
AUTH_PUBLIC_PATHS = {"/", "/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/logout"}
HEAVY_RATE_PATHS = frozenset({
    "/api/scans/start",
    "/api/leads/import",
    "/api/leads/export",
    "/api/leads/organize-export",
    "/api/backup/db",
    "/api/backup/json",
    "/api/notifications/test",
    "/api/workspace/reset",
    "/api/reports/generate",
    "/api/daily/run-now",
    "/api/maintenance/duplicates",
    "/api/maintenance/merge",
})
SETTINGS_ALLOWLIST = frozenset(db.DEFAULT_SETTINGS.keys()) - {
    "auth_enabled",
    "auth_password_hash",
    "auth_session_secret",
}
SETTINGS_URL_KEYS = frozenset({
    "slack_webhook_url",
    "discord_webhook_url",
    "custom_webhook_url",
    "llm_base_url",
})


@web.middleware
async def security_headers_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    try:
        resp = await handler(request)
    except web.HTTPException as http_exc:
        security.apply_security_headers(request, http_exc)
        raise
    if not resp.prepared:
        security.apply_security_headers(request, resp)
    return resp


@web.middleware
async def error_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    try:
        return await handler(request)
    except web.HTTPRequestEntityTooLarge:
        return json_err("Request payload too large (max 4 MB).", 413)
    except web.HTTPException:
        raise
    except ValueError as ve:
        return json_err(str(ve)[:220], 400)
    except RuntimeError as re_err:
        return json_err(str(re_err)[:220], 409)
    except Exception:
        ref = secrets.token_hex(4)
        logger.exception("Unhandled error ref=%s %s %s", ref, request.method, request.path)
        return json_err(f"Internal server error (ref: {ref}).", 500)


def _is_heavy_path(path: str) -> bool:
    if path in HEAVY_RATE_PATHS:
        return True
    if path.startswith("/api/leads/") and (path.endswith("/reaudit") or path.endswith("/ai-outreach")):
        return True
    if path.startswith("/api/reports/") and path.endswith("/download"):
        return True
    return False


@web.middleware
async def rate_limit_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    path = request.path
    if path.startswith("/static/") or path == "/" or path == "/api/health":
        return await handler(request)
    rl: security.RateLimiter = request.app["rate_limiter"]
    ip = security.get_client_ip(request)

    if path in ("/api/auth/login", "/api/auth/configure", "/api/auth/revoke-all") and request.method == "POST":
        ok, retry = rl.check("auth", ip, limit=12, window_seconds=60.0)
    elif _is_heavy_path(path):
        ok, retry = rl.check("heavy", ip, limit=24, window_seconds=60.0)
    elif request.method in security.MUTATING_METHODS:
        ok, retry = rl.check("mutate", ip, limit=100, window_seconds=60.0)
    else:
        ok, retry = rl.check("read", ip, limit=260, window_seconds=60.0)

    if not ok:
        db.log_security_event("rate_limited", "warn", ip, f"{request.method} {path} (retry {retry}s)")
        resp = json_err(f"Too many requests. Please retry in {retry}s.", 429)
        resp.headers["Retry-After"] = str(retry)
        return resp
    return await handler(request)


@web.middleware
async def csrf_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    if request.method not in security.MUTATING_METHODS or not request.path.startswith("/api/"):
        return await handler(request)
    st = crm_store.get_auth_state()
    form_tok = ""
    ct = (request.content_type or "").lower()
    if not request.headers.get(security.CSRF_HEADER) and ct in ("application/x-www-form-urlencoded", "multipart/form-data"):
        try:
            data = await request.post()
            form_tok = str(data.get("_csrf") or "")
        except web.HTTPRequestEntityTooLarge:
            return json_err("Request payload too large (max 4 MB).", 413)
        except Exception:
            form_tok = ""
    ok, reason = security.verify_csrf(request, auth_enabled=st["enabled"], form_token=form_tok)
    if not ok:
        ip = security.get_client_ip(request)
        db.log_security_event("csrf_blocked", "warn", ip, f"{request.method} {request.path}: {reason}")
        return json_err(f"CSRF check failed: {reason}. Reload the page and retry.", 403)
    return await handler(request)


@web.middleware
async def auth_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    path = request.path
    if path in AUTH_PUBLIC_PATHS or path.startswith("/static/"):
        return await handler(request)
    st = crm_store.get_auth_state()
    if not st["enabled"]:
        return await handler(request)
    tok = request.cookies.get(AUTH_COOKIE, "")
    if tok and crm_store.verify_session(tok):
        return await handler(request)
    return json_ok({"error": "Authentication required", "auth_required": True}, status=401)


async def _mask_server_header(request: web.Request, response: web.StreamResponse) -> None:
    response.headers["Server"] = "MapScout"
    security.apply_security_headers(request, response)


# ---- API Handlers ----

async def handle_index(request: web.Request) -> web.StreamResponse:
    resp = web.FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
    security.ensure_csrf_cookie(request, resp)
    return resp


async def handle_health(request: web.Request) -> web.Response:
    return json_ok({"ok": True, "service": "mapscout-agent"})


async def handle_bootstrap(request: web.Request) -> web.Response:
    tz = db.get_setting("timezone", "Asia/Kolkata")
    roam: scraper.RoamManager = request.app["roam"]
    daily: sched_mod.DailyScheduler = request.app["daily"]
    latest_run, latest_sectors = db.get_latest_sectors()
    all_sectors = db.get_all_tracked_sectors()
    leads, total = db.query_leads(limit=1000, sort="score", tz_name=tz)
    return json_ok({
        "stats": db.get_stats(tz_name=tz),
        "agent": roam.status_dict(),
        "next_schedule": daily.next_scheduled_info(),
        "latest_run": latest_run,
        "latest_sectors": latest_sectors,
        "all_sectors": all_sectors,
        "leads": leads,
        "leads_total": total,
        "runs": db.list_scan_runs(25),
        "schedules": db.list_schedules(),
        "reports": db.list_daily_reports(30),
        "logs": db.get_logs(100),
        "settings": db.get_settings(mask_secrets=True),
        "tasks": crm_store.list_tasks(limit=500),
        "task_counts": crm_store.task_counts(tz),
        "templates": crm_store.list_templates(),
        "lists": crm_store.list_lists(),
        "saved_filters": crm_store.list_saved_filters(),
        "quick_packs": crm_store.list_quick_packs(),
        "auth": crm_store.get_auth_state(),
    })


async def handle_areas(request: web.Request) -> web.Response:
    tz = db.get_setting("timezone", "Asia/Kolkata")
    leads, _ = db.query_leads(limit=1500, sort="score", tz_name=tz)
    areas: dict[str, dict[str, Any]] = {}
    for l in leads:
        name = (l.get("neighborhood") or l.get("city") or "Other Area").strip() or "Other Area"
        bucket = areas.setdefault(name, {
            "name": name,
            "city": l.get("city") or "",
            "count": 0,
            "no_website": 0,
            "needs_saas": 0,
            "needs_automation": 0,
            "hot": 0,
            "top_score": 0,
            "lat_sum": 0.0,
            "lng_sum": 0.0,
            "coord_count": 0,
        })
        bucket["count"] += 1
        if l.get("website_status") == "none":
            bucket["no_website"] += 1
        if l.get("needs_saas"):
            bucket["needs_saas"] += 1
        if l.get("needs_automation"):
            bucket["needs_automation"] += 1
        if l.get("tier") == "HOT":
            bucket["hot"] += 1
        bucket["top_score"] = max(bucket["top_score"], int(l.get("overall_score") or 0))
        if l.get("lat") is not None and l.get("lng") is not None:
            bucket["lat_sum"] += float(l["lat"])
            bucket["lng_sum"] += float(l["lng"])
            bucket["coord_count"] += 1
    out = []
    for b in areas.values():
        cc = b.pop("coord_count")
        ls = b.pop("lat_sum")
        gs = b.pop("lng_sum")
        b["lat"] = round(ls / cc, 5) if cc else None
        b["lng"] = round(gs / cc, 5) if cc else None
        out.append(b)
    out.sort(key=lambda x: (-x["count"], -x["hot"], -x["top_score"], x["name"]))
    return json_ok({"areas": out, "sectors": db.get_all_tracked_sectors(), "total_leads": len(leads)})


async def handle_events(request: web.Request) -> web.StreamResponse:
    bus: EventBus = request.app["bus"]
    roam: scraper.RoamManager = request.app["roam"]
    sse: security.SSETracker = request.app["sse_tracker"]
    ip = security.get_client_ip(request)
    if not sse.acquire(ip):
        db.log_security_event("rate_limited", "warn", ip, "SSE concurrent connection cap reached")
        return json_err("Too many live event streams open. Close unused tabs.", 429)
    try:
        resp = web.StreamResponse(
            status=200,
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )
        security.apply_security_headers(request, resp)
        await resp.prepare(request)
    except Exception:
        sse.release(ip)
        raise
    q = bus.subscribe()
    try:
        # Send immediate hello
        init_payload = json.dumps({"agent": roam.status_dict()}, ensure_ascii=False)
        await resp.write(f"event: connected\ndata: {init_payload}\n\n".encode("utf-8"))
        while True:
            try:
                ev, payload = await asyncio.wait_for(q.get(), timeout=15.0)
                data_str = json.dumps(payload, ensure_ascii=False)
                await resp.write(f"event: {ev}\ndata: {data_str}\n\n".encode("utf-8"))
            except asyncio.TimeoutError:
                await resp.write(b": ping\n\n")
    except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError):
        pass
    finally:
        bus.unsubscribe(q)
        sse.release(ip)
    return resp


async def handle_stats(request: web.Request) -> web.Response:
    tz = db.get_setting("timezone", "Asia/Kolkata")
    daily: sched_mod.DailyScheduler = request.app["daily"]
    roam: scraper.RoamManager = request.app["roam"]
    return json_ok({
        "stats": db.get_stats(tz_name=tz),
        "task_counts": crm_store.task_counts(tz),
        "agent": roam.status_dict(),
        "next_schedule": daily.next_scheduled_info(),
    })


async def handle_list_leads(request: web.Request) -> web.Response:
    qp = request.query
    tz = db.get_setting("timezone", "Asia/Kolkata")
    limit = security.safe_int(qp.get("limit"), 250, min_val=1, max_val=1000)
    offset = security.safe_int(qp.get("offset"), 0, min_val=0, max_val=100_000)
    leads, total = db.query_leads(
        q=qp.get("q", ""),
        segment=qp.get("segment", "all"),
        website_status=qp.get("website_status", ""),
        category=qp.get("category", ""),
        vertical=qp.get("vertical", ""),
        country=qp.get("country", ""),
        city=qp.get("city", ""),
        stage=qp.get("stage", ""),
        date=qp.get("date", ""),
        fit=qp.get("fit", ""),
        grade=qp.get("grade", ""),
        need=qp.get("need", ""),
        exclusion=qp.get("exclusion", ""),
        has_phone=qp.get("has_phone", "") in ("1", "true", "yes"),
        has_email=qp.get("has_email", "") in ("1", "true", "yes"),
        sort=qp.get("sort", "score"),
        limit=limit,
        offset=offset,
        tz_name=tz,
    )
    return json_ok({"leads": leads, "total": total})


async def handle_get_lead(request: web.Request) -> web.Response:
    lead_id = int(request.match_info["id"])
    lead = db.get_lead(lead_id)
    if not lead:
        return json_err("Lead not found", 404)
    return json_ok(lead)


async def handle_patch_lead(request: web.Request) -> web.Response:
    lead_id = int(request.match_info["id"])
    before = db.get_lead(lead_id)
    if not before:
        return json_err("Lead not found", 404)
    body = await read_json(request)
    updated = db.update_lead_crm(
        lead_id,
        stage=body.get("stage"),
        notes=body.get("notes"),
        client_fit_override=body.get("client_fit_override"),
        client_fit_note=body.get("client_fit_note"),
        deal_value=body.get("deal_value") if "deal_value" in body else None,
        tags=body.get("tags") if "tags" in body else None,
        next_followup_at=body.get("next_followup_at") if "next_followup_at" in body else None,
        decision_maker=body.get("decision_maker") if "decision_maker" in body else None,
        owner_name=body.get("owner_name") if "owner_name" in body else None,
        country=body.get("country") if "country" in body else None,
        city=body.get("city") if "city" in body else None,
        neighborhood=body.get("neighborhood") if "neighborhood" in body else None,
    )
    if not updated:
        return json_err("Lead not found", 404)
    if updated["stage"] != before["stage"]:
        crm_store.add_activity(lead_id, "stage", f"Stage changed: {before['stage'].title()} → {updated['stage'].title()}")
    if updated.get("client_fit_override") != before.get("client_fit_override"):
        lbl = "Potential Client" if updated["client_fit_override"] == "potential" else ("Not Potential" if updated["client_fit_override"] == "not_potential" else "Auto")
        crm_store.add_activity(lead_id, "fit", f"Qualification set to {lbl}")
    if "deal_value" in body and float(updated.get("deal_value") or 0) != float(before.get("deal_value") or 0):
        cur = db.get_setting("currency", "INR")
        crm_store.add_activity(lead_id, "value", f"Deal value set to {cur} {updated['deal_value']:,.0f}")
    await request.app["bus"].emit("lead_updated", {"lead": updated})
    return json_ok(updated)


async def handle_delete_lead(request: web.Request) -> web.Response:
    lead_id = int(request.match_info["id"])
    ok = db.delete_lead(lead_id)
    if not ok:
        return json_err("Lead not found", 404)
    return json_ok({"deleted": True, "id": lead_id})


async def handle_reaudit_lead(request: web.Request) -> web.Response:
    lead_id = int(request.match_info["id"])
    lead = db.get_lead(lead_id)
    if not lead:
        return json_err("Lead not found", 404)
    settings = db.get_settings(mask_secrets=False)
    audit = await analyzer.audit_website(lead.get("website_raw") or lead.get("website_url") or "")
    lead.update(audit)
    enriched = analyzer.score_and_enrich_lead(
        lead,
        sender={"sender_name": settings.get("sender_name", "Alex"), "sender_company": settings.get("sender_company", "GrowthLab")},
    )
    saved, _ = db.upsert_lead(enriched, run_id=lead.get("last_run_id"), tz_name=settings.get("timezone", "Asia/Kolkata"))
    return json_ok(saved)


async def handle_ai_outreach(request: web.Request) -> web.Response:
    lead_id = int(request.match_info["id"])
    lead = db.get_lead(lead_id)
    if not lead:
        return json_err("Lead not found", 404)
    settings = db.get_settings(mask_secrets=False)
    if settings.get("llm_api_key"):
        outreach = await analyzer.enhance_outreach_with_llm(lead, settings)
    else:
        outreach = analyzer.build_outreach(lead, settings)
    updated = db.update_lead_outreach(lead_id, outreach)
    return json_ok(updated)


async def handle_export_leads(request: web.Request) -> web.Response:
    qp = request.query
    fmt = (qp.get("format") or "csv").lower()
    tz = db.get_setting("timezone", "Asia/Kolkata")
    ids_raw = (qp.get("ids") or "").strip()
    if ids_raw:
        want_ids = {int(x) for x in ids_raw.split(",")[:5000] if x.strip().isdigit()}
        all_l, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
        leads = [l for l in all_l if l["id"] in want_ids]
    else:
        leads, _ = db.query_leads(
            q=qp.get("q", ""),
            segment=qp.get("segment", "all"),
            website_status=qp.get("website_status", ""),
            category=qp.get("category", ""),
            city=qp.get("city", ""),
            stage=qp.get("stage", ""),
            date=qp.get("date", ""),
            fit=qp.get("fit", ""),
            grade=qp.get("grade", ""),
            need=qp.get("need", ""),
            exclusion=qp.get("exclusion", ""),
            has_phone=qp.get("has_phone", "") in ("1", "true", "yes"),
            has_email=qp.get("has_email", "") in ("1", "true", "yes"),
            sort=qp.get("sort", "score"),
            limit=2000,
            tz_name=tz,
        )
    today = db.local_today_str(tz)
    raw_slug = qp.get("fit") or qp.get("segment") or "all"
    seg_slug = security.safe_filename_slug(raw_slug, default="all", max_len=48)
    if fmt == "json":
        return web.Response(
            text=json.dumps({"exported_at": db.utc_now_iso(), "count": len(leads), "leads": leads}, ensure_ascii=False, indent=2),
            content_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="mapscout-leads-{seg_slug}-{today}.json"'},
        )
    if fmt == "xlsx":
        data = await asyncio.to_thread(sched_mod.build_excel_bytes, leads, f"MapScout Leads ({seg_slug}) — {today}")
        return web.Response(
            body=data,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="mapscout-leads-{seg_slug}-{today}.xlsx"'},
        )
    data = sched_mod.leads_to_csv_bytes(leads)
    return web.Response(
        body=data,
        content_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="mapscout-leads-{seg_slug}-{today}.csv"'},
    )


async def handle_clients(request: web.Request) -> web.Response:
    qp = request.query
    tz = db.get_setting("timezone", "Asia/Kolkata")
    all_leads, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
    summary = qualifier.summarize_fit(all_leads)
    limit = max(1, min(1000, int(qp.get("limit", "500") or 500)))
    offset = max(0, int(qp.get("offset", "0") or 0))
    leads, total = db.query_leads(
        q=qp.get("q", ""),
        city=qp.get("city", ""),
        fit=qp.get("fit", ""),
        grade=qp.get("grade", ""),
        need=qp.get("need", ""),
        exclusion=qp.get("exclusion", ""),
        has_phone=qp.get("has_phone", "") in ("1", "true", "yes"),
        has_email=qp.get("has_email", "") in ("1", "true", "yes"),
        sort=qp.get("sort", "fit"),
        limit=limit,
        offset=offset,
        tz_name=tz,
    )
    return json_ok({
        "summary": summary,
        "rules": qualifier.QUALIFICATION_RULES,
        "leads": leads,
        "total": total,
    })


async def handle_command(request: web.Request) -> web.Response:
    body = await read_json(request)
    raw_cmd = security.CONTROL_CHARS_RE.sub(" ", str(body.get("command") or "/potential"))[:500]
    tz = db.get_setting("timezone", "Asia/Kolkata")
    all_leads, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
    bus: EventBus = request.app["bus"]
    mutated: list[dict[str, Any]] = []

    def mutate(lead_id: int, override: str, note: str | None) -> dict[str, Any] | None:
        u = db.update_lead_crm(lead_id, client_fit_override=override, client_fit_note=note)
        if u:
            mutated.append(u)
        return u

    def crm_action(kind: str, lead_id: int, arg: str) -> dict[str, Any]:
        lead = db.get_lead(lead_id)
        if not lead:
            raise ValueError(f"Lead #{lead_id} not found")
        if kind == "stage":
            st = arg.strip().lower()
            if st not in {"new", "qualified", "contacted", "replied", "won", "ignored"}:
                raise ValueError("Stage must be: new, qualified, contacted, replied, won, or ignored")
            u = db.update_lead_crm(lead_id, stage=st)
            crm_store.add_activity(lead_id, "stage", f"Stage moved to {st.title()} via command")
            mutated.append(u)
            return {"lead": u, "message": f"#{lead_id} ({u['name']}) moved to {st.title()}"}
        if kind == "value":
            num = float(re.sub(r"[^0-9.]", "", arg) or "0")
            u = db.update_lead_crm(lead_id, deal_value=num)
            cur = db.get_setting("currency", "INR")
            crm_store.add_activity(lead_id, "value", f"Deal value set to {cur} {num:,.0f}")
            mutated.append(u)
            return {"lead": u, "message": f"#{lead_id} ({u['name']}) deal value set to {cur} {num:,.0f}"}
        if kind == "tag":
            tags = list(lead.get("tags") or [])
            clean = re.sub(r"[^a-zA-Z0-9 _-]", "", arg).strip()[:32]
            if not clean:
                raise ValueError("Invalid tag")
            if clean.lower() not in [t.lower() for t in tags]:
                tags.append(clean)
            u = db.update_lead_crm(lead_id, tags=tags)
            mutated.append(u)
            return {"lead": u, "message": f"Added tag '{clean}' to #{lead_id} ({u['name']})"}
        if kind == "task":
            t = crm_store.create_task({"lead_id": lead_id, "title": arg, "due_at": db.local_today_str(tz)})
            u = db.get_lead(lead_id)
            mutated.append(u)
            return {"lead": u, "task": t, "message": f"Created task for #{lead_id} ({u['name']}): {arg}"}
        raise ValueError("Unsupported CRM command")

    result = qualifier.run_command(raw_cmd, all_leads, mutate_fn=mutate, crm_fn=crm_action)
    if mutated:
        result["task_counts"] = crm_store.task_counts(tz)
        refreshed, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
        result["summary"] = qualifier.summarize_fit(refreshed)
        result["stats"] = db.get_stats(tz_name=tz)
        for u in mutated:
            await bus.emit("lead_updated", {"lead": u})
    return json_ok(result)


async def handle_start_scan(request: web.Request) -> web.Response:
    body = await read_json(request)
    location = str(body.get("location") or db.get_setting("default_location", "Ahmedabad, Gujarat")).strip()
    niches_raw = body.get("niches")
    if isinstance(niches_raw, str):
        niches = [n.strip() for n in niches_raw.split(",") if n.strip()]
    elif isinstance(niches_raw, list):
        niches = [str(n).strip() for n in niches_raw if str(n).strip()]
    else:
        niches = ["Dental clinic"]
    pack_ids = body.get("pack_ids")
    pack_mode = body.get("pack_mode")
    if not location:
        return json_err("Location is required")
    if not niches and not pack_ids and pack_mode != "all_enabled":
        return json_err("Select at least one Quick Pack or enter a niche")

    roam: scraper.RoamManager = request.app["roam"]
    run = await roam.start_scan(
        location=location[:140],
        niches=niches[:25],
        radius_km=security.safe_float(body.get("radius_km"), 5.0, min_val=0.5, max_val=50.0),
        grid_size=security.safe_int(body.get("grid_size"), 2, min_val=1, max_val=6),
        max_per_sector=security.safe_int(body.get("max_per_sector"), 12, min_val=1, max_val=40),
        deep_scan=bool(body.get("deep_scan", False)),
        mission_name=body.get("mission_name"),
        auto_report=bool(body.get("auto_report", True)),
        auto_notify=bool(body.get("auto_notify", False)),
        pack_ids=pack_ids,
        pack_mode=pack_mode,
        source_kind="manual",
    )
    db.log_security_event("scan_started", "info", security.get_client_ip(request), f"Run #{run.get('id')} · {location[:60]}")
    return json_ok(run, 201)


async def handle_stop_scan(request: web.Request) -> web.Response:
    roam: scraper.RoamManager = request.app["roam"]
    stopped = await roam.stop_scan()
    return json_ok({"stopping": stopped})


async def handle_list_scans(request: web.Request) -> web.Response:
    return json_ok({"runs": db.list_scan_runs(40)})


async def handle_get_scan(request: web.Request) -> web.Response:
    run_id = int(request.match_info["id"])
    run = db.get_scan_run(run_id, include_sectors=True)
    if not run:
        return json_err("Scan run not found", 404)
    return json_ok(run)


async def handle_logs(request: web.Request) -> web.Response:
    limit = max(10, min(500, int(request.query.get("limit", "120") or 120)))
    return json_ok({"logs": db.get_logs(limit=limit)})


# ---- Schedules ----

async def handle_list_schedules(request: web.Request) -> web.Response:
    daily: sched_mod.DailyScheduler = request.app["daily"]
    return json_ok({"schedules": db.list_schedules(), "next_schedule": daily.next_scheduled_info()})


async def handle_create_schedule(request: web.Request) -> web.Response:
    body = await read_json(request)
    pm = str(body.get("pack_mode") or "").strip().lower()
    if pm in ("all_enabled", "selected"):
        niches, _, _ = crm_store.resolve_scan_niches(None, pack_ids=body.get("pack_ids"), pack_mode=pm, source_kind="schedule")
        body["niches"] = niches
    created = db.create_schedule(body)
    return json_ok(created, 201)


async def handle_update_schedule(request: web.Request) -> web.Response:
    sid = int(request.match_info["id"])
    body = await read_json(request)
    pm = str(body.get("pack_mode") or "").strip().lower()
    if pm in ("all_enabled", "selected"):
        niches, _, _ = crm_store.resolve_scan_niches(None, pack_ids=body.get("pack_ids"), pack_mode=pm, source_kind="schedule")
        body["niches"] = niches
    updated = db.update_schedule(sid, body)
    if not updated:
        return json_err("Schedule not found", 404)
    return json_ok(updated)


async def handle_delete_schedule(request: web.Request) -> web.Response:
    sid = int(request.match_info["id"])
    if not db.delete_schedule(sid):
        return json_err("Schedule not found", 404)
    return json_ok({"deleted": True})


async def handle_run_schedule(request: web.Request) -> web.Response:
    sid = int(request.match_info["id"])
    sched = db.get_schedule(sid)
    if not sched:
        return json_err("Schedule not found", 404)
    roam: scraper.RoamManager = request.app["roam"]
    run = await roam.start_scan(
        location=sched["location"],
        niches=sched["niches"],
        radius_km=sched["radius_km"],
        grid_size=sched["grid_size"],
        max_per_sector=sched["max_per_sector"],
        deep_scan=sched["deep_scan"],
        mission_name=f"[Mission] {sched['name']}",
        schedule_id=sched["id"],
        auto_report=sched["auto_report"],
        auto_notify=sched["auto_notify"],
        pack_ids=sched.get("pack_ids"),
        pack_mode=sched.get("pack_mode"),
        source_kind="schedule",
    )
    return json_ok(run, 201)


async def handle_run_daily_sweep(request: web.Request) -> web.Response:
    """Run the first enabled schedule (or all enabled niches combined) and generate today's digest."""
    roam: scraper.RoamManager = request.app["roam"]
    enabled = [s for s in db.list_schedules() if s["enabled"]]
    if not enabled:
        return json_err("No enabled daily schedules found. Enable at least one mission first.", 400)
    first = enabled[0]
    run = await roam.start_scan(
        location=first["location"],
        niches=first["niches"],
        radius_km=first["radius_km"],
        grid_size=first["grid_size"],
        max_per_sector=first["max_per_sector"],
        deep_scan=first["deep_scan"],
        mission_name=f"[Daily Sweep] {first['name']}",
        schedule_id=first["id"],
        auto_report=True,
        auto_notify=(db.get_setting("auto_notify_on_daily") == "true"),
        pack_ids=first.get("pack_ids"),
        pack_mode=first.get("pack_mode"),
        source_kind="schedule",
    )
    return json_ok(run, 201)


# ---- Daily Reports ----

async def handle_list_reports(request: web.Request) -> web.Response:
    return json_ok({"reports": db.list_daily_reports(45)})


async def handle_get_report(request: web.Request) -> web.Response:
    rdate = request.match_info["date"]
    if not DATE_RE.match(rdate):
        return json_err("Invalid date format (expected YYYY-MM-DD)", 400)
    rep = db.get_daily_report(rdate)
    if not rep:
        return json_err("Report not found", 404)
    return json_ok(rep)


async def handle_generate_report(request: web.Request) -> web.Response:
    body = await read_json(request)
    rdate = body.get("date")
    if rdate and not DATE_RE.match(str(rdate)):
        return json_err("Invalid date format", 400)
    notify = bool(body.get("notify", False))
    bus: EventBus = request.app["bus"]
    rep = await sched_mod.generate_daily_report(report_date=rdate, notify=notify, emit=bus.emit)
    return json_ok(rep)


async def handle_send_report(request: web.Request) -> web.Response:
    rdate = request.match_info["date"]
    if not DATE_RE.match(rdate):
        return json_err("Invalid date format", 400)
    rep = db.get_daily_report(rdate)
    if not rep:
        return json_err("Report not found", 404)
    settings = db.get_settings(mask_secrets=False)
    res = await sched_mod.dispatch_notifications(rep, settings)
    if res["sent"]:
        merged = list(set((rep.get("notified_channels") or []) + res["sent"]))
        db.update_report_notified(rdate, merged)
    return json_ok(res)


async def handle_download_report(request: web.Request) -> web.StreamResponse:
    rdate = request.match_info["date"]
    fmt = (request.query.get("format") or "html").lower()
    if not DATE_RE.match(rdate):
        return json_err("Invalid date", 400)
    try:
        datetime.strptime(rdate, "%Y-%m-%d")
    except ValueError:
        return json_err("Invalid calendar date", 400)
    if fmt == "xlsx":
        fname = f"daily-leads-{rdate}.xlsx"
        ctype = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif fmt == "csv":
        fname = f"daily-leads-{rdate}.csv"
        ctype = "text/csv; charset=utf-8"
    else:
        fname = f"daily-briefing-{rdate}.html"
        ctype = "text/html; charset=utf-8"
    reports_root = db.REPORTS_DIR.resolve()
    fpath = (reports_root / fname).resolve()
    if not fpath.is_relative_to(reports_root) or fpath.parent != reports_root:
        db.log_security_event("path_traversal_blocked", "high", security.get_client_ip(request), f"Report date={rdate[:30]}")
        return json_err("Forbidden path", 403)
    if not fpath.exists():
        # Auto-regenerate only after path boundary check passes
        await sched_mod.generate_daily_report(report_date=rdate)
    if not fpath.exists() or not fpath.is_file():
        return json_err("Report file not found", 404)
    dl_headers = {
        "Content-Type": ctype,
        "Content-Disposition": f'attachment; filename="{fname}"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }
    if fname.endswith(".html"):
        dl_headers["Content-Security-Policy"] = "sandbox"
    return web.FileResponse(fpath, headers=dl_headers)


# ---- Settings ----

async def handle_get_settings(request: web.Request) -> web.Response:
    return json_ok(db.get_settings(mask_secrets=True))


async def handle_put_settings(request: web.Request) -> web.Response:
    body = await read_json(request)
    clean: dict[str, Any] = {}
    ip = security.get_client_ip(request)
    for k, v in body.items():
        if k not in SETTINGS_ALLOWLIST:
            continue
        if isinstance(v, bool):
            clean[k] = v
            continue
        sval = str(v if v is not None else "").strip()
        if len(sval) > 2000:
            return json_err(f"Setting '{k}' exceeds maximum length (2000 chars).", 400)
        # Skip masked placeholders for secret fields
        if k in db.SECRET_KEYS and sval.startswith("••••"):
            continue
        if k in SETTINGS_URL_KEYS and sval:
            if not security.safe_http_url(sval) or not await asyncio.to_thread(security.is_safe_public_url, sval, allowed_ports=security.WEBHOOK_ALLOWED_PORTS):
                db.log_security_event("ssrf_blocked", "warn", ip, f"Rejected non-public URL in setting {k}")
                return json_err(f"{k.replace('_', ' ').title()} must be a valid public HTTP(S) URL.", 400)
        if k == "smtp_port" and sval:
            p = security.safe_int(sval, 587)
            if p not in security.SMTP_ALLOWED_PORTS:
                return json_err("SMTP port must be 25, 465, 587, or 2525.", 400)
            sval = str(p)
        if k == "outreach_rate_per_hour" and sval:
            p = security.safe_int(sval, 20)
            if p < 1 or p > 200:
                return json_err("Outreach rate per hour must be between 1 and 200.", 400)
            sval = str(p)
        if k == "outreach_send_delay_sec" and sval:
            p = security.safe_int(sval, 30)
            if p < 0 or p > 3600:
                return json_err("Outreach send delay must be between 0 and 3600 seconds.", 400)
            sval = str(p)
        if k == "email_auto_send" and sval:
            sval = "true" if sval.lower() in ("true", "1", "yes", "on") else "false"
        if k == "smtp_host" and sval:
            if security.has_header_injection(sval) or not await asyncio.to_thread(security.is_safe_public_host, sval, 587):
                db.log_security_event("ssrf_blocked", "warn", ip, "Rejected non-public SMTP host")
                return json_err("SMTP host must resolve to a public address.", 400)
        if k in ("smtp_from", "smtp_to", "smtp_user") and security.has_header_injection(sval):
            return json_err(f"{k.replace('_', ' ').title()} contains invalid newline characters.", 400)
        if k == "telegram_bot_token" and sval and not security.is_valid_telegram_token(sval):
            return json_err("Invalid Telegram Bot Token format (expected digits:token).", 400)
        if k == "telegram_chat_id" and sval and not security.is_valid_telegram_chat_id(sval):
            return json_err("Invalid Telegram Chat ID format.", 400)
        clean[k] = sval
    updated = db.update_settings(clean)
    if clean:
        db.log_security_event("settings_updated", "info", ip, f"Updated keys: {', '.join(sorted(clean.keys())[:12])}")
    return json_ok(updated)


async def handle_test_notification(request: web.Request) -> web.Response:
    body = await read_json(request)
    channel = str(body.get("channel") or "").strip()
    if channel not in ("telegram", "slack", "discord", "smtp", "custom_webhook"):
        return json_err("Unsupported channel", 400)
    settings = db.get_settings(mask_secrets=False)
    res = await sched_mod.dispatch_notifications(None, settings, test_channel=channel)
    return json_ok(res)


# ---- CRM, Tasks, Templates, Lists, Analytics, Maintenance & Auth ----

async def handle_create_lead(request: web.Request) -> web.Response:
    body = await read_json(request)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    lead = crm_store.create_manual_lead(body, tz_name=tz)
    await request.app["bus"].emit("lead_updated", {"lead": lead})
    return json_ok(lead, status=201)


async def handle_import_leads(request: web.Request) -> web.Response:
    body = await read_json(request)
    csv_text = str(body.get("csv") or "")
    if len(csv_text.encode("utf-8", errors="ignore")) > security.MAX_CSV_IMPORT_BYTES:
        return json_err("CSV import exceeds 2 MB limit.", 413)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    res = await asyncio.to_thread(crm_store.import_csv_leads, csv_text, tz)
    return json_ok(res)


async def handle_bulk_leads(request: web.Request) -> web.Response:
    body = await read_json(request)
    ids = body.get("ids") or []
    action = str(body.get("action") or "").strip()
    res = crm_store.bulk_update_leads(ids, action, body.get("value"), body.get("extra"))
    return json_ok(res)


async def handle_promote_top(request: web.Request) -> web.Response:
    body = await read_json(request)
    count = int(body.get("count") or 10)
    city = str(body.get("city") or "").strip()
    promoted = crm_store.promote_top_potential(count=count, city=city)
    return json_ok({"promoted": len(promoted), "leads": promoted})


async def handle_lead_activities(request: web.Request) -> web.Response:
    lead_id = int(request.match_info["id"])
    return json_ok({"activities": crm_store.list_activities(lead_id=lead_id, limit=120)})


async def handle_log_outreach(request: web.Request) -> web.Response:
    lead_id = int(request.match_info["id"])
    body = await read_json(request)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    res = crm_store.log_outreach(
        lead_id=lead_id,
        channel=str(body.get("channel") or "whatsapp"),
        template_name=str(body.get("template_name") or ""),
        message=str(body.get("message") or ""),
        outcome=str(body.get("outcome") or "sent"),
        advance_stage=bool(body.get("advance_stage", True)),
        followup_days=int(body.get("followup_days") or 0),
        tz_name=tz,
    )
    res["task_counts"] = crm_store.task_counts(tz)
    if res.get("lead"):
        await request.app["bus"].emit("lead_updated", {"lead": res["lead"]})
    return json_ok(res)


async def handle_outreach_history(request: web.Request) -> web.Response:
    limit = max(1, min(500, int(request.query.get("limit", "200") or 200)))
    acts = crm_store.list_activities(limit=limit, kinds=("call", "whatsapp", "email", "meeting", "outreach"))
    return json_ok({"history": acts})


async def handle_recent_activities(request: web.Request) -> web.Response:
    limit = max(1, min(200, int(request.query.get("limit", "60") or 60)))
    return json_ok({"activities": crm_store.list_activities(limit=limit)})


async def handle_list_tasks(request: web.Request) -> web.Response:
    qp = request.query
    tz = db.get_setting("timezone", "Asia/Kolkata")
    lid = int(qp["lead_id"]) if qp.get("lead_id", "").isdigit() else None
    return json_ok({
        "tasks": crm_store.list_tasks(status=qp.get("status", ""), lead_id=lid),
        "counts": crm_store.task_counts(tz),
    })


async def handle_create_task(request: web.Request) -> web.Response:
    body = await read_json(request)
    task = crm_store.create_task(body)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    return json_ok({"task": task, "counts": crm_store.task_counts(tz), "lead": db.get_lead(task["lead_id"])}, status=201)


async def handle_patch_task(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    body = await read_json(request)
    task = crm_store.update_task(tid, body)
    if not task:
        return json_err("Task not found", 404)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    return json_ok({"task": task, "counts": crm_store.task_counts(tz)})


async def handle_complete_task(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    body = await read_json(request)
    done = bool(body.get("done", True))
    task = crm_store.complete_task(tid, done=done)
    if not task:
        return json_err("Task not found", 404)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    return json_ok({"task": task, "counts": crm_store.task_counts(tz), "lead": db.get_lead(task["lead_id"])})


async def handle_snooze_task(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    body = await read_json(request)
    days = int(body.get("days") or 1)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    task = crm_store.snooze_task(tid, days=days, tz_name=tz)
    if not task:
        return json_err("Task not found", 404)
    return json_ok({"task": task, "counts": crm_store.task_counts(tz), "lead": db.get_lead(task["lead_id"])})


async def handle_delete_task(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    ok = crm_store.delete_task(tid)
    if not ok:
        return json_err("Task not found", 404)
    tz = db.get_setting("timezone", "Asia/Kolkata")
    return json_ok({"deleted": True, "counts": crm_store.task_counts(tz)})


async def handle_list_templates(request: web.Request) -> web.Response:
    return json_ok({"templates": crm_store.list_templates()})


async def handle_create_template(request: web.Request) -> web.Response:
    tpl = crm_store.create_template(await read_json(request))
    return json_ok(tpl, status=201)


async def handle_update_template(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    tpl = crm_store.update_template(tid, await read_json(request))
    return json_ok(tpl) if tpl else json_err("Template not found", 404)


async def handle_delete_template(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    return json_ok({"deleted": True}) if crm_store.delete_template(tid) else json_err("Template not found", 404)


async def handle_list_lists(request: web.Request) -> web.Response:
    return json_ok({"lists": crm_store.list_lists()})


async def handle_create_list(request: web.Request) -> web.Response:
    lst = crm_store.create_list(await read_json(request))
    return json_ok(lst, status=201)


async def handle_delete_list(request: web.Request) -> web.Response:
    lid = int(request.match_info["id"])
    return json_ok({"deleted": True}) if crm_store.delete_list(lid) else json_err("List not found", 404)


async def handle_add_list_members(request: web.Request) -> web.Response:
    lid = int(request.match_info["id"])
    body = await read_json(request)
    added = crm_store.add_leads_to_list(lid, body.get("lead_ids") or [])
    return json_ok({"added": added, "lists": crm_store.list_lists()})


async def handle_remove_list_member(request: web.Request) -> web.Response:
    lid = int(request.match_info["id"])
    lead_id = int(request.match_info["lead_id"])
    crm_store.remove_lead_from_list(lid, lead_id)
    return json_ok({"removed": True, "lists": crm_store.list_lists()})


async def handle_analytics(request: web.Request) -> web.Response:
    tz = db.get_setting("timezone", "Asia/Kolkata")
    data = await asyncio.to_thread(crm_store.compute_analytics, tz)
    return json_ok(data)


async def handle_duplicates(request: web.Request) -> web.Response:
    groups = await asyncio.to_thread(crm_store.find_duplicates)
    return json_ok({"groups": groups, "total_groups": len(groups)})


async def handle_merge_duplicates(request: web.Request) -> web.Response:
    body = await read_json(request)
    res = crm_store.merge_duplicates(int(body.get("keep_id") or 0), body.get("remove_ids") or [])
    return json_ok(res)


async def handle_backup_db(request: web.Request) -> web.Response:
    tz = db.get_setting("timezone", "Asia/Kolkata")
    today = db.local_today_str(tz)
    data = await asyncio.to_thread(crm_store.export_sqlite_backup_bytes, strip_secrets=True)
    db.log_security_event("backup_download", "info", security.get_client_ip(request), f"SQLite backup ({len(data)} bytes, secrets scrubbed)")
    return web.Response(
        body=data,
        content_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="mapscout-backup-{today}.db"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


async def handle_backup_json(request: web.Request) -> web.Response:
    tz = db.get_setting("timezone", "Asia/Kolkata")
    today = db.local_today_str(tz)
    leads, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
    payload = {
        "exported_at": db.utc_now_iso(),
        "version": "2.0",
        "leads": leads,
        "tasks": crm_store.list_tasks(limit=2000),
        "templates": crm_store.list_templates(),
        "lists": crm_store.list_lists(),
        "activities": crm_store.list_activities(limit=1000),
        "schedules": db.list_schedules(),
    }
    db.log_security_event("backup_download", "info", security.get_client_ip(request), f"JSON archive ({len(leads)} leads)")
    return web.Response(
        text=json.dumps(payload, ensure_ascii=False, indent=2),
        content_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="mapscout-backup-{today}.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


async def handle_auth_status(request: web.Request) -> web.Response:
    st = crm_store.get_auth_state()
    authed = True
    if st["enabled"]:
        tok = request.cookies.get(AUTH_COOKIE, "")
        authed = bool(tok and crm_store.verify_session(tok))
    existing = request.cookies.get(security.CSRF_COOKIE, "").strip()
    need_set = not (existing and 32 <= len(existing) <= 128 and re.fullmatch(r"[A-Za-z0-9_-]+", existing))
    csrf_tok = security.new_csrf_token() if need_set else existing
    resp = json_ok({**st, "authenticated": authed, "csrf_token": csrf_tok})
    if need_set:
        resp.set_cookie(security.CSRF_COOKIE, csrf_tok, **security.cookie_kwargs(request, httponly=False, max_age=86400 * 7))
    return resp


async def handle_auth_login(request: web.Request) -> web.Response:
    ip = security.get_client_ip(request)
    lockout: security.LoginLockout = request.app["login_lockout"]
    st = crm_store.get_auth_state()
    if not st["enabled"]:
        existing = request.cookies.get(security.CSRF_COOKIE, "").strip()
        need_set = not (existing and 32 <= len(existing) <= 128 and re.fullmatch(r"[A-Za-z0-9_-]+", existing))
        csrf_tok = security.new_csrf_token() if need_set else existing
        resp = json_ok({"ok": True, "authenticated": True, "csrf_token": csrf_tok})
        if need_set:
            resp.set_cookie(security.CSRF_COOKIE, csrf_tok, **security.cookie_kwargs(request, httponly=False, max_age=86400 * 7))
        return resp

    locked_for = lockout.check_locked(ip)
    if locked_for > 0:
        resp = json_err(f"Too many failed login attempts. Try again in {locked_for}s.", 429)
        resp.headers["Retry-After"] = str(locked_for)
        return resp

    body = await read_json(request)
    pw = body.get("password")
    if not isinstance(pw, str) or len(pw) > security.MAX_PASSWORD_LENGTH:
        lockout.record_failure(ip)
        db.log_security_event("login_fail", "warn", ip, "Invalid or oversized password payload")
        return json_err("Incorrect password", 401)

    if not await asyncio.to_thread(crm_store.check_login_password, pw):
        newly_locked, lock_sec = lockout.record_failure(ip)
        if newly_locked:
            db.log_security_event("login_lockout", "high", ip, f"IP locked for {lock_sec}s after repeated failures")
            resp = json_err(f"Too many failed login attempts. Locked for {lock_sec}s.", 429)
            resp.headers["Retry-After"] = str(lock_sec)
            return resp
        db.log_security_event("login_fail", "warn", ip, "Incorrect password")
        return json_err("Incorrect password", 401)

    lockout.record_success(ip)
    tok = crm_store.sign_session()
    csrf_tok = security.new_csrf_token()
    resp = json_ok({"ok": True, "authenticated": True, "csrf_token": csrf_tok})
    resp.set_cookie(AUTH_COOKIE, tok, **security.cookie_kwargs(request, httponly=True, max_age=86400 * 7))
    resp.set_cookie(security.CSRF_COOKIE, csrf_tok, **security.cookie_kwargs(request, httponly=False, max_age=86400 * 7))
    db.log_security_event("login_ok", "info", ip, "Dashboard unlocked")
    return resp


async def handle_auth_logout(request: web.Request) -> web.Response:
    tok = request.cookies.get(AUTH_COOKIE, "")
    if tok:
        crm_store.revoke_session(tok)
        db.log_security_event("logout", "info", security.get_client_ip(request), "Session revoked on logout")
    resp = json_ok({"ok": True, "authenticated": False})
    resp.del_cookie(AUTH_COOKIE, path="/")
    return resp


async def handle_auth_revoke_all(request: web.Request) -> web.Response:
    ip = security.get_client_ip(request)
    body = await read_json(request)
    include_self = bool(body.get("include_self", False))
    crm_store.revoke_all_sessions()
    db.log_security_event("sessions_revoked", "warn", ip, "All active sessions rotated/invalidated")
    st = crm_store.get_auth_state()
    if include_self or not st["enabled"]:
        resp = json_ok({"ok": True, "authenticated": not st["enabled"], "revoked_all": True})
        resp.del_cookie(AUTH_COOKIE, path="/")
        return resp
    new_tok = crm_store.sign_session()
    new_csrf = security.new_csrf_token()
    resp = json_ok({"ok": True, "authenticated": True, "revoked_all": True, "csrf_token": new_csrf})
    resp.set_cookie(AUTH_COOKIE, new_tok, **security.cookie_kwargs(request, httponly=True, max_age=86400 * 7))
    resp.set_cookie(security.CSRF_COOKIE, new_csrf, **security.cookie_kwargs(request, httponly=False, max_age=86400 * 7))
    return resp


async def handle_auth_configure(request: web.Request) -> web.Response:
    ip = security.get_client_ip(request)
    st = crm_store.get_auth_state()
    if st["via_env"]:
        return json_err("Password lock is managed via MAPSCOUT_PASSWORD environment variable.", 400)
    body = await read_json(request)
    enable = bool(body.get("enabled", False))
    new_pw = str(body.get("password") or "")
    cur_pw = str(body.get("current_password") or "")

    # Require current password whenever altering or disabling an already-enabled lock
    if st["enabled"] and (not enable or new_pw):
        if not cur_pw or not await asyncio.to_thread(crm_store.check_login_password, cur_pw):
            db.log_security_event("auth_change_denied", "warn", ip, "Missing or invalid current password")
            return json_err("Enter your current password to change or disable the lock.", 403)

    if enable and not new_pw and not st["has_password"]:
        return json_err(f"Please enter a password (at least {security.MIN_PASSWORD_LENGTH} characters) to enable lock.", 400)
    if new_pw:
        ok_pw, err_pw = security.validate_password_strength(new_pw)
        if not ok_pw:
            return json_err(err_pw, 400)

    updates: dict[str, str] = {"auth_enabled": "true" if enable else "false"}
    if new_pw or not enable:
        updates["auth_session_secret"] = os.urandom(32).hex()
    if new_pw:
        updates["auth_password_hash"] = await asyncio.to_thread(crm_store.hash_password, new_pw)
    db.update_settings(updates)

    if enable and not st["enabled"]:
        db.log_security_event("auth_enabled", "info", ip, "Password lock enabled")
    elif not enable and st["enabled"]:
        db.log_security_event("auth_disabled", "warn", ip, "Password lock disabled")
    elif new_pw:
        db.log_security_event("password_changed", "warn", ip, "Dashboard password updated; prior sessions revoked")

    new_st = crm_store.get_auth_state()
    new_csrf = security.new_csrf_token()
    resp = json_ok({"ok": True, "auth": new_st, "csrf_token": new_csrf})
    resp.set_cookie(security.CSRF_COOKIE, new_csrf, **security.cookie_kwargs(request, httponly=False, max_age=86400 * 7))
    if enable:
        resp.set_cookie(AUTH_COOKIE, crm_store.sign_session(), **security.cookie_kwargs(request, httponly=True, max_age=86400 * 7))
    else:
        resp.del_cookie(AUTH_COOKIE, path="/")
    return resp


async def handle_security_status(request: web.Request) -> web.Response:
    st = crm_store.get_auth_state()
    lockout: security.LoginLockout = request.app["login_lockout"]
    sse: security.SSETracker = request.app["sse_tracker"]
    db_mode = stat.S_IMODE(db.DB_PATH.stat().st_mode) if db.DB_PATH.exists() else 0
    db_perms_ok = (db_mode & 0o077) == 0 if db.DB_PATH.exists() else True
    is_https = security.is_https_request(request)
    strict_frame = security.strict_framing_enabled()
    checks = [
        {"id": "csp", "label": "Strict CSP (no inline scripts)", "ok": True, "detail": "script-src 'self' 'wasm-unsafe-eval'; object-src 'none'"},
        {"id": "headers", "label": "HTTP Security Headers", "ok": True, "detail": "nosniff, Referrer-Policy, COOP, Permissions-Policy, masked Server"},
        {"id": "csrf", "label": "CSRF & Origin Protection", "ok": True, "detail": "Origin/Referer/Sec-Fetch-Site + double-submit X-CSRF-Token"},
        {"id": "ratelimit", "label": "Rate Limit & Brute-Force Lockout", "ok": True, "detail": "Sliding-window API limits + 5-try exponential login lockout + SSE cap"},
        {"id": "ssrf", "label": "SSRF & Outbound Guard", "ok": True, "detail": "Blocks private/loopback/CGNAT/metadata IPs, 512 KB audit cap, safe redirects"},
        {"id": "xss", "label": "XSS & URL/Color Sanitization", "ok": True, "detail": "HTML-escaped safeHref, scheme whitelist, zero inline handlers"},
        {"id": "sqli", "label": "Parameterized SQL Queries", "ok": True, "detail": "All filters & writes use ? placeholders and strict allowlists"},
        {"id": "formula", "label": "CSV/Excel Formula Guard", "ok": True, "detail": "Neutralizes leading = + - @ cells (CWE-1236) on all exports"},
        {"id": "backups", "label": "Secret-Scrubbed Backups", "ok": True, "detail": "SQLite export strips SECRET_KEYS & runs VACUUM + secure_delete"},
        {"id": "sessions", "label": "Session Revocation & scrypt", "ok": True, "detail": "scrypt n=32768 hashing, HttpOnly HMAC cookies, server-side logout revoke"},
        {"id": "perms", "label": "Owner-Only DB Permissions", "ok": db_perms_ok, "detail": f"data/mapscout.db mode {oct(db_mode)}" if db.DB_PATH.exists() else "DB not yet created"},
        {"id": "auth", "label": "Dashboard Password Lock", "ok": bool(st["enabled"]), "detail": "Active (" + ("ENV" if st["via_env"] else "Password") + ")" if st["enabled"] else "OFF — turn on before exposing publicly"},
    ]
    passed = sum(1 for c in checks if c["ok"])
    score = round((passed / len(checks)) * 100)
    return json_ok({
        "score": score,
        "passed": passed,
        "total": len(checks),
        "auth": st,
        "https": is_https,
        "strict_framing": strict_frame,
        "strict_cookies": security.strict_cookies_enabled(),
        "client_max_mb": security.MAX_REQUEST_BODY_BYTES // (1024 * 1024),
        "active_lockouts": lockout.active_count(),
        "active_sse": sse.total,
        "db_mode": oct(db_mode) if db.DB_PATH.exists() else "",
        "checks": checks,
        "events": db.list_security_events(30),
    })


# ---- Automation Hub (v30): campaigns, drip sequences, auto-pilot rules ----

async def handle_auto_overview(request: web.Request) -> web.Response:
    return json_ok(automation.overview())


async def handle_auto_log(request: web.Request) -> web.Response:
    limit = security.safe_int(request.query.get("limit", "40"), 40)
    return json_ok({"log": automation.list_auto_log(limit)})


async def handle_auto_engine_tick(request: web.Request) -> web.Response:
    res = await request.app["automation"].tick()
    return json_ok(res)


# Templates
async def handle_auto_templates(request: web.Request) -> web.Response:
    return json_ok({"templates": automation.list_auto_templates()})


async def handle_auto_create_template(request: web.Request) -> web.Response:
    body = await read_json(request)
    if not str(body.get("body") or "").strip():
        return json_err("Template body is required.", 400)
    return json_ok(automation.create_auto_template(body), status=201)


async def handle_auto_update_template(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    body = await read_json(request)
    tpl = automation.update_auto_template(tid, body)
    return json_ok(tpl) if tpl else json_err("Template not found", 404)


async def handle_auto_delete_template(request: web.Request) -> web.Response:
    tid = int(request.match_info["id"])
    return json_ok({"deleted": True}) if automation.delete_auto_template(tid) else json_err("Template not found", 404)


# Campaigns
async def handle_auto_campaigns(request: web.Request) -> web.Response:
    return json_ok({"campaigns": automation.list_campaigns()})


async def handle_auto_create_campaign(request: web.Request) -> web.Response:
    body = await read_json(request)
    if not str(body.get("name") or "").strip():
        return json_err("Campaign name is required.", 400)
    return json_ok(automation.create_campaign(body), status=201)


async def handle_auto_update_campaign(request: web.Request) -> web.Response:
    cid = int(request.match_info["id"])
    body = await read_json(request)
    c = automation.update_campaign(cid, body)
    return json_ok(c) if c else json_err("Campaign not found", 404)


async def handle_auto_delete_campaign(request: web.Request) -> web.Response:
    cid = int(request.match_info["id"])
    return json_ok({"deleted": True}) if automation.delete_campaign(cid) else json_err("Campaign not found", 404)


async def handle_auto_generate_campaign(request: web.Request) -> web.Response:
    cid = int(request.match_info["id"])
    body = await read_json(request)
    if isinstance(body.get("audience"), dict):
        automation.update_campaign(cid, {"audience": body["audience"]})
    res = await asyncio.to_thread(automation.generate_campaign_outbox, cid)
    if res.get("error"):
        return json_err(res["error"], 400)
    request.app["automation"].wake()
    return json_ok(res)


async def handle_auto_release_campaign(request: web.Request) -> web.Response:
    cid = int(request.match_info["id"])
    if not automation.get_campaign(cid):
        return json_err("Campaign not found", 404)
    n = await asyncio.to_thread(automation.release_all_matching, "draft", cid, None)
    request.app["automation"].wake()
    return json_ok({"queued": n})


# Outbox
async def handle_auto_outbox(request: web.Request) -> web.Response:
    q = request.query
    status = str(q.get("status") or "")
    if status and status not in ("draft", "queued", "sent", "failed", "cancelled"):
        return json_err("Invalid status filter", 400)
    items, total = await asyncio.to_thread(
        automation.list_outbox,
        status,
        int(q["campaign_id"]) if q.get("campaign_id", "").isdigit() else None,
        int(q["sequence_id"]) if q.get("sequence_id", "").isdigit() else None,
        int(q["lead_id"]) if q.get("lead_id", "").isdigit() else None,
        security.safe_int(q.get("limit", "50"), 50),
        security.safe_int(q.get("offset", "0"), 0),
    )
    return json_ok({"items": items, "total": total, "counts": automation.outbox_counts()})


async def handle_auto_release_outbox(request: web.Request) -> web.Response:
    body = await read_json(request)
    ids = body.get("ids")
    status = str(body.get("status") or "draft")
    if status not in ("draft", "failed"):
        status = "draft"
    if isinstance(ids, list) and ids:
        n = await asyncio.to_thread(automation.release_outbox, [int(i) for i in ids if str(i).isdigit()], None)
    else:
        n = await asyncio.to_thread(automation.release_all_matching, status, None, None)
    request.app["automation"].wake()
    return json_ok({"queued": n})


async def handle_auto_send_outbox(request: web.Request) -> web.Response:
    """Send one outbox item immediately (explicit user action)."""
    oid = int(request.match_info["id"])
    item = automation.get_outbox_item(oid)
    if not item:
        return json_err("Outbox item not found", 404)
    if item["status"] == "sent":
        return json_err("Item was already sent.", 400)
    if item["status"] == "cancelled":
        return json_err("Item was cancelled.", 400)
    settings = db.get_settings(mask_secrets=False)
    res = await automation.send_email(settings, item["to_email"], item["subject"], item["body"])
    if res.get("ok"):
        item = automation.set_outbox_status(oid, "sent")
        automation.log_auto("outbox", f"Sent email to {item['to_email'][:60]} (item #{oid}).")
        return json_ok({"sent": True, "item": item})
    item = automation.set_outbox_status(oid, "failed", error=str(res.get("error") or "send failed"))
    return json_ok({"sent": False, "error": res.get("error"), "item": item})


async def handle_auto_cancel_outbox(request: web.Request) -> web.Response:
    oid = int(request.match_info["id"])
    item = automation.get_outbox_item(oid)
    if not item:
        return json_err("Outbox item not found", 404)
    if item["status"] in ("sent", "cancelled"):
        return json_err("Only draft/queued/failed items can be cancelled.", 400)
    item = automation.set_outbox_status(oid, "cancelled", error="cancelled by user")
    return json_ok({"item": item})


async def handle_auto_test_email(request: web.Request) -> web.Response:
    body = await read_json(request)
    settings = db.get_settings(mask_secrets=False)
    to_addr = str(body.get("to") or "").strip() or settings.get("smtp_to", "").strip() or settings.get("smtp_user", "").strip()
    subject = str(body.get("subject") or "MapScout Automation — Test Email")
    text = str(body.get("body") or "This is a test email from the MapScout Automation Hub. SMTP sending works!")
    res = await automation.send_email(settings, to_addr, subject, text)
    if res.get("ok"):
        automation.log_auto("outbox", f"Test email sent to {to_addr[:60]}.")
    return json_ok(res)


# Sequences
async def handle_auto_sequences(request: web.Request) -> web.Response:
    return json_ok({"sequences": automation.list_sequences(), "templates": automation.list_auto_templates()})


async def handle_auto_create_sequence(request: web.Request) -> web.Response:
    body = await read_json(request)
    if not str(body.get("name") or "").strip():
        return json_err("Sequence name is required.", 400)
    steps = body.get("steps")
    if not isinstance(steps, list) or not steps:
        return json_err("Sequence needs at least one step.", 400)
    return json_ok(automation.create_sequence(body), status=201)


async def handle_auto_update_sequence(request: web.Request) -> web.Response:
    sid = int(request.match_info["id"])
    body = await read_json(request)
    s = automation.update_sequence(sid, body)
    return json_ok(s) if s else json_err("Sequence not found", 404)


async def handle_auto_delete_sequence(request: web.Request) -> web.Response:
    sid = int(request.match_info["id"])
    return json_ok({"deleted": True}) if automation.delete_sequence(sid) else json_err("Sequence not found", 404)


async def handle_auto_enroll(request: web.Request) -> web.Response:
    sid = int(request.match_info["id"])
    body = await read_json(request)
    lead_ids = body.get("lead_ids")
    if isinstance(lead_ids, list) and lead_ids:
        n = await asyncio.to_thread(automation.enroll_leads, sid, [int(i) for i in lead_ids if str(i).isdigit()])
    elif isinstance(body.get("audience"), dict):
        leads = await asyncio.to_thread(automation.resolve_audience, body["audience"])
        n = await asyncio.to_thread(automation.enroll_leads, sid, [int(l["id"]) for l in leads])
    else:
        return json_err("Provide a non-empty lead_ids list or an audience preset.", 400)
    request.app["automation"].wake()
    return json_ok({"enrolled": n})


async def handle_auto_enrollments(request: web.Request) -> web.Response:
    q = request.query
    rows = await asyncio.to_thread(
        automation.list_enrollments,
        int(q["sequence_id"]) if q.get("sequence_id", "").isdigit() else None,
        str(q.get("status") or ""),
        security.safe_int(q.get("limit", "100"), 100),
    )
    return json_ok({"enrollments": rows})


# Rules
async def handle_auto_rules(request: web.Request) -> web.Response:
    return json_ok({"rules": automation.list_rules(), "kinds": automation.RULE_KINDS, "presets": {k: v["label"] for k, v in automation.AUDIENCE_PRESETS.items()}})


async def handle_auto_create_rule(request: web.Request) -> web.Response:
    body = await read_json(request)
    rule = automation.create_rule(body)
    return json_ok(rule, status=201) if rule else json_err("Invalid rule kind.", 400)


async def handle_auto_update_rule(request: web.Request) -> web.Response:
    rid = int(request.match_info["id"])
    body = await read_json(request)
    rule = automation.update_rule(rid, body)
    return json_ok(rule) if rule else json_err("Rule not found", 404)


async def handle_auto_delete_rule(request: web.Request) -> web.Response:
    rid = int(request.match_info["id"])
    return json_ok({"deleted": True}) if automation.delete_rule(rid) else json_err("Rule not found", 404)


async def handle_auto_run_rule(request: web.Request) -> web.Response:
    rid = int(request.match_info["id"])
    if not automation.get_rule(rid):
        return json_err("Rule not found", 404)
    res = await asyncio.to_thread(automation.run_rule, rid)
    if res.get("alert"):
        try:
            sent = await automation._notify_channels_async(
                db.get_settings(mask_secrets=False),
                list(res["alert"].get("channels") or []),
                str(res["alert"].get("text") or ""),
                str(res["alert"].get("subject") or "MapScout Automation Alert"),
            )
            res["notify"] = sent
        except Exception:
            res["notify"] = {"sent": [], "errors": {"internal": "notification dispatch failed"}}
    request.app["automation"].wake()
    return json_ok(res)


async def handle_list_filters(request: web.Request) -> web.Response:
    return json_ok({"filters": crm_store.list_saved_filters()})


async def handle_create_filter(request: web.Request) -> web.Response:
    body = await read_json(request)
    sf = crm_store.create_saved_filter(body.get("name", ""), body.get("filters") or {})
    return json_ok(sf, status=201)


async def handle_delete_filter(request: web.Request) -> web.Response:
    fid = int(request.match_info["id"])
    return json_ok({"deleted": True}) if crm_store.delete_saved_filter(fid) else json_err("Filter not found", 404)


async def handle_export_leads_post(request: web.Request) -> web.Response:
    """Export an exact list of filtered lead IDs (supports JSON or form POST for >1000 rows)."""
    ct = (request.content_type or "").lower()
    if "json" in ct:
        body = await read_json(request)
        fmt = str(body.get("format") or "csv").lower()
        raw_ids = body.get("ids") or []
        ids_list = [int(x) for x in raw_ids[:5000] if str(x).isdigit()]
        label = str(body.get("label") or "filtered")
    else:
        data = await request.post()
        fmt = str(data.get("format") or "csv").lower()
        ids_str = str(data.get("ids") or "")
        ids_list = [int(x) for x in ids_str.split(",")[:5000] if x.strip().isdigit()]
        label = str(data.get("label") or "filtered")

    tz = db.get_setting("timezone", "Asia/Kolkata")
    all_l, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
    by_id = {l["id"]: l for l in all_l}
    if ids_list:
        leads = [by_id[i] for i in ids_list if i in by_id]
    else:
        leads = []
    today = db.local_today_str(tz)
    slug = security.safe_filename_slug(label, default="filtered", max_len=48)
    if fmt == "json":
        return web.Response(
            text=json.dumps({"exported_at": db.utc_now_iso(), "count": len(leads), "leads": leads}, ensure_ascii=False, indent=2),
            content_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="mapscout-{slug}-{today}.json"'},
        )
    if fmt == "xlsx":
        xbytes = await asyncio.to_thread(sched_mod.build_excel_bytes, leads, f"MapScout Leads ({slug}) — {today}")
        return web.Response(
            body=xbytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="mapscout-{slug}-{today}.xlsx"'},
        )
    csv_bytes = sched_mod.leads_to_csv_bytes(leads)
    return web.Response(
        body=csv_bytes,
        content_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="mapscout-{slug}-{today}.csv"'},
    )


async def handle_workspace_reset(request: web.Request) -> web.Response:
    body = await read_json(request)
    if body.get("confirm") != "DELETE":
        return json_err("Please type exact uppercase DELETE to confirm resetting the workspace.", 400)

    roam: scraper.RoamManager = request.app["roam"]
    if roam.is_running:
        await roam.stop_scan()
        task = roam._task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=15)
            except asyncio.TimeoutError:
                task.cancel()
                try:
                    await task
                except BaseException:
                    pass
            except BaseException:
                pass

    def _save_pre_reset_backup() -> str | None:
        try:
            bdir = db.DB_PATH.parent / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            security.tighten_path_permissions(bdir, 0o700)
            ts = db.utc_now_iso().replace(":", "").replace("-", "").split("+")[0]
            bfile = bdir / f"pre-reset-{ts}.db"
            bfile.write_bytes(crm_store.export_sqlite_backup_bytes(strip_secrets=True))
            security.tighten_path_permissions(bfile, 0o600)
            existing = sorted(bdir.glob("pre-reset-*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old_f in existing[2:]:
                old_f.unlink(missing_ok=True)
            return bfile.name
        except Exception:
            return None

    backup_file = await asyncio.to_thread(_save_pre_reset_backup)
    deleted = await asyncio.to_thread(
        crm_store.reset_workspace,
        clear_reports=bool(body.get("clear_reports", True)),
        clear_lists=bool(body.get("clear_lists", False)),
        clear_templates=bool(body.get("clear_templates", False)),
        clear_schedules=bool(body.get("clear_schedules", False)),
        clear_saved_filters=bool(body.get("clear_saved_filters", False)),
    )
    db.log_security_event("workspace_reset", "high", security.get_client_ip(request), f"Deleted leads={deleted.get('leads', 0)}, runs={deleted.get('scan_runs', 0)}")
    await request.app["bus"].emit("workspace_reset", {"deleted": deleted})

    started_run = None
    scan_error = None
    scan_cfg = body.get("start_scan")
    if isinstance(scan_cfg, dict) and scan_cfg.get("location") and (
        scan_cfg.get("niches") or scan_cfg.get("pack_ids") or scan_cfg.get("pack_mode") == "all_enabled"
    ):
        location = str(scan_cfg.get("location") or "").strip()
        niches_raw = scan_cfg.get("niches")
        if isinstance(niches_raw, str):
            niches = [n.strip() for n in niches_raw.split(",") if n.strip()]
        elif isinstance(niches_raw, list):
            niches = [str(n).strip() for n in niches_raw if str(n).strip()]
        else:
            niches = []
        if location and (niches or scan_cfg.get("pack_ids") or scan_cfg.get("pack_mode") == "all_enabled"):
            try:
                started_run = await roam.start_scan(
                    location=location,
                    niches=niches,
                    radius_km=float(scan_cfg.get("radius_km") or 6),
                    grid_size=int(scan_cfg.get("grid_size") or 2),
                    max_per_sector=int(scan_cfg.get("max_per_sector") or 10),
                    deep_scan=bool(scan_cfg.get("deep_scan", False)),
                    auto_report=True,
                    auto_notify=False,
                    pack_ids=scan_cfg.get("pack_ids"),
                    pack_mode=scan_cfg.get("pack_mode"),
                    source_kind="manual",
                )
            except Exception as exc:
                scan_error = str(exc)

    return json_ok({"ok": True, "deleted": deleted, "backup_file": backup_file, "started_run": started_run, "scan_error": scan_error})



# ---- Quick Packs ----

def _packs_payload() -> dict[str, Any]:
    s = db.get_settings(mask_secrets=False)
    return {
        "packs": crm_store.list_quick_packs(),
        "pack_only_mode": s.get("pack_only_mode", "true") == "true",
        "strict_pack_match": s.get("strict_pack_match", "true") == "true",
        "active_pack_ids": s.get("active_pack_ids", ""),
        "schedules": db.list_schedules(),
    }


async def handle_list_packs(request: web.Request) -> web.Response:
    return json_ok(_packs_payload())


async def handle_create_pack(request: web.Request) -> web.Response:
    body = await read_json(request)
    created = crm_store.create_quick_pack(body)
    payload = _packs_payload()
    await request.app["bus"].emit("packs_updated", payload)
    return json_ok({"pack": created, **payload}, 201)


async def handle_update_pack(request: web.Request) -> web.Response:
    pid = int(request.match_info["id"])
    body = await read_json(request)
    updated = crm_store.update_quick_pack(pid, body)
    if not updated:
        return json_err("Quick Pack not found", 404)
    payload = _packs_payload()
    await request.app["bus"].emit("packs_updated", payload)
    return json_ok({"pack": updated, **payload})


async def handle_delete_pack(request: web.Request) -> web.Response:
    pid = int(request.match_info["id"])
    if not crm_store.delete_quick_pack(pid):
        return json_err("Quick Pack not found", 404)
    payload = _packs_payload()
    await request.app["bus"].emit("packs_updated", payload)
    return json_ok({"deleted": True, **payload})


async def handle_reset_packs(request: web.Request) -> web.Response:
    crm_store.reset_quick_packs()
    payload = _packs_payload()
    await request.app["bus"].emit("packs_updated", payload)
    return json_ok(payload)


async def handle_put_pack_settings(request: web.Request) -> web.Response:
    body = await read_json(request)
    upd: dict[str, Any] = {}
    if "pack_only_mode" in body:
        want = bool(body["pack_only_mode"])
        if want and not crm_store.list_quick_packs(only_enabled=True):
            return json_err("Enable at least 1 Quick Pack before turning on Packs-Only Mode.", 400)
        upd["pack_only_mode"] = want
    if "strict_pack_match" in body:
        upd["strict_pack_match"] = bool(body["strict_pack_match"])
    if "active_pack_ids" in body:
        val = body["active_pack_ids"]
        if isinstance(val, list):
            upd["active_pack_ids"] = ",".join(str(x) for x in val if str(x).isdigit())
        else:
            upd["active_pack_ids"] = str(val or "").strip()
    if upd:
        db.update_settings(upd)
    payload = _packs_payload()
    if "pack_only_mode" in upd or "strict_pack_match" in upd:
        await request.app["bus"].emit("packs_updated", payload)
    return json_ok(payload)


async def handle_sync_schedules_packs(request: web.Request) -> web.Response:
    body = await read_json(request)
    pack_mode = str(body.get("pack_mode") or "all_enabled").strip().lower()
    pack_ids = body.get("pack_ids") if isinstance(body.get("pack_ids"), list) else None
    crm_store.sync_schedules_to_packs(pack_mode=pack_mode, pack_ids=pack_ids)
    payload = _packs_payload()
    await request.app["bus"].emit("packs_updated", payload)
    return json_ok(payload)


async def handle_locations(request: web.Request) -> web.Response:
    q = request.query.get("q", "")
    return json_ok(db.get_location_tree(q=q))


async def handle_organize_export(request: web.Request) -> web.Response:
    """Export organized lead groups as a multi-sheet Excel workbook or grouped CSV."""
    ct = (request.content_type or "").lower()
    if "json" in ct:
        body = await read_json(request)
    else:
        form = await request.post()
        raw_payload = form.get("payload") or "{}"
        try:
            body = json.loads(str(raw_payload))
        except Exception:
            return json_err("Invalid export payload", 400)

    fmt = str(body.get("format") or "xlsx").strip().lower()
    groups = body.get("groups") or []
    if not isinstance(groups, list) or not groups:
        return json_err("No organized groups to export", 400)
    groups = groups[:200]
    group_label = str(body.get("group_label") or "Niche").strip()[:40] or "Group"
    sub_group_label = str(body.get("sub_group_label") or "").strip()[:40]
    title = str(body.get("title") or f"MapScout Leads by {group_label}").strip()[:100]

    tz = db.get_setting("timezone", "Asia/Kolkata")
    all_l, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
    by_id = {l["id"]: l for l in all_l}
    today = db.local_today_str(tz)
    slug = security.safe_filename_slug(group_label, default="grouped", max_len=48)

    if fmt == "csv":
        data = sched_mod.build_organized_csv_bytes(groups, by_id, group_label=group_label, sub_group_label=sub_group_label)
        return web.Response(
            body=data,
            content_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="mapscout-organized-{slug}-{today}.csv"'},
        )
    settings = db.get_settings(mask_secrets=False)
    data = await asyncio.to_thread(
        sched_mod.build_organized_excel_bytes,
        groups, by_id, title=title, group_label=group_label, sub_group_label=sub_group_label, settings=settings,
    )
    return web.Response(
        body=data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="mapscout-organized-{slug}-{today}.xlsx"'},
    )


async def handle_auto_organize_lists(request: web.Request) -> web.Response:
    body = await read_json(request)
    res = crm_store.auto_organize_lists(
        body.get("groups") or [],
        prefix=str(body.get("prefix") or ""),
        overwrite=bool(body.get("overwrite", True)),
    )
    return json_ok(res)

def create_app() -> web.Application:
    db.init_db()
    app = web.Application(
        client_max_size=security.MAX_REQUEST_BODY_BYTES,
        middlewares=[
            security_headers_middleware,
            error_middleware,
            rate_limit_middleware,
            csrf_middleware,
            auth_middleware,
        ],
    )
    bus = EventBus()
    roam = scraper.RoamManager(emit=bus.emit)
    daily = sched_mod.DailyScheduler(roam_manager=roam, emit=bus.emit)
    auto_engine = automation.AutomationEngine(emit=bus.emit)
    app["bus"] = bus
    app["roam"] = roam
    app["daily"] = daily
    app["automation"] = auto_engine
    app["rate_limiter"] = security.RateLimiter()
    app["login_lockout"] = security.LoginLockout()
    app["sse_tracker"] = security.SSETracker(max_per_ip=12, max_total=40)
    app.on_response_prepare.append(_mask_server_header)

    async def on_startup(a: web.Application) -> None:
        daily.start()
        auto_engine.start()

    async def on_cleanup(a: web.Application) -> None:
        await daily.stop()
        await auto_engine.stop()
        await roam.stop_scan()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    app.router.add_get("/", handle_index)
    app.router.add_get("/api/health", handle_health)
    app.router.add_get("/api/bootstrap", handle_bootstrap)
    app.router.add_get("/api/events", handle_events)
    app.router.add_get("/api/stats", handle_stats)
    app.router.add_get("/api/areas", handle_areas)
    app.router.add_get("/api/locations", handle_locations)
    app.router.add_get("/api/logs", handle_logs)

    app.router.add_get("/api/clients", handle_clients)
    app.router.add_post("/api/command", handle_command)
    app.router.add_get("/api/leads", handle_list_leads)
    app.router.add_get("/api/leads/export", handle_export_leads)
    app.router.add_get("/api/leads/{id:\\d+}", handle_get_lead)
    app.router.add_patch("/api/leads/{id:\\d+}", handle_patch_lead)
    app.router.add_delete("/api/leads/{id:\\d+}", handle_delete_lead)
    app.router.add_post("/api/leads/{id:\\d+}/reaudit", handle_reaudit_lead)
    app.router.add_post("/api/leads/{id:\\d+}/ai-outreach", handle_ai_outreach)

    app.router.add_post("/api/scans/start", handle_start_scan)
    app.router.add_post("/api/scans/stop", handle_stop_scan)
    app.router.add_get("/api/scans", handle_list_scans)
    app.router.add_get("/api/scans/{id:\\d+}", handle_get_scan)

    app.router.add_get("/api/schedules", handle_list_schedules)
    app.router.add_post("/api/schedules", handle_create_schedule)
    app.router.add_put("/api/schedules/{id:\\d+}", handle_update_schedule)
    app.router.add_delete("/api/schedules/{id:\\d+}", handle_delete_schedule)
    app.router.add_post("/api/schedules/{id:\\d+}/run", handle_run_schedule)
    app.router.add_post("/api/daily/run-sweep", handle_run_daily_sweep)

    app.router.add_get("/api/reports", handle_list_reports)
    app.router.add_post("/api/reports/generate", handle_generate_report)
    app.router.add_get("/api/reports/{date}", handle_get_report)
    app.router.add_post("/api/reports/{date}/send", handle_send_report)
    app.router.add_get("/api/reports/{date}/download", handle_download_report)

    app.router.add_get("/api/settings", handle_get_settings)
    app.router.add_put("/api/settings", handle_put_settings)
    app.router.add_post("/api/settings/test-notification", handle_test_notification)

    app.router.add_post("/api/leads", handle_create_lead)
    app.router.add_post("/api/leads/import", handle_import_leads)
    app.router.add_post("/api/leads/bulk", handle_bulk_leads)
    app.router.add_post("/api/leads/promote-top", handle_promote_top)
    app.router.add_get("/api/leads/{id:\\d+}/activities", handle_lead_activities)
    app.router.add_post("/api/leads/{id:\\d+}/outreach-log", handle_log_outreach)
    app.router.add_get("/api/outreach/history", handle_outreach_history)
    app.router.add_get("/api/activities", handle_recent_activities)

    app.router.add_get("/api/tasks", handle_list_tasks)
    app.router.add_post("/api/tasks", handle_create_task)
    app.router.add_patch("/api/tasks/{id:\\d+}", handle_patch_task)
    app.router.add_post("/api/tasks/{id:\\d+}/complete", handle_complete_task)
    app.router.add_post("/api/tasks/{id:\\d+}/snooze", handle_snooze_task)
    app.router.add_delete("/api/tasks/{id:\\d+}", handle_delete_task)

    app.router.add_get("/api/templates", handle_list_templates)
    app.router.add_post("/api/templates", handle_create_template)
    app.router.add_put("/api/templates/{id:\\d+}", handle_update_template)
    app.router.add_delete("/api/templates/{id:\\d+}", handle_delete_template)

    app.router.add_get("/api/lists", handle_list_lists)
    app.router.add_post("/api/lists", handle_create_list)
    app.router.add_delete("/api/lists/{id:\\d+}", handle_delete_list)
    app.router.add_post("/api/lists/{id:\\d+}/members", handle_add_list_members)
    app.router.add_delete("/api/lists/{id:\\d+}/members/{lead_id:\\d+}", handle_remove_list_member)

    app.router.add_get("/api/packs", handle_list_packs)
    app.router.add_post("/api/packs", handle_create_pack)
    app.router.add_put(r"/api/packs/{id:\d+}", handle_update_pack)
    app.router.add_delete(r"/api/packs/{id:\d+}", handle_delete_pack)
    app.router.add_post("/api/packs/reset", handle_reset_packs)
    app.router.add_put("/api/packs/settings", handle_put_pack_settings)
    app.router.add_post("/api/packs/sync-schedules", handle_sync_schedules_packs)

    app.router.add_get("/api/filters", handle_list_filters)
    app.router.add_post("/api/filters", handle_create_filter)
    app.router.add_delete(r"/api/filters/{id:\d+}", handle_delete_filter)
    app.router.add_post("/api/leads/export", handle_export_leads_post)
    app.router.add_post("/api/leads/organize-export", handle_organize_export)
    app.router.add_post("/api/lists/auto-organize", handle_auto_organize_lists)
    app.router.add_post("/api/workspace/reset", handle_workspace_reset)
    app.router.add_get("/api/analytics", handle_analytics)
    app.router.add_get("/api/maintenance/duplicates", handle_duplicates)
    app.router.add_post("/api/maintenance/merge", handle_merge_duplicates)
    app.router.add_get("/api/backup/db", handle_backup_db)
    app.router.add_get("/api/backup/json", handle_backup_json)

    app.router.add_get("/api/auth/status", handle_auth_status)
    app.router.add_post("/api/auth/login", handle_auth_login)
    app.router.add_post("/api/auth/logout", handle_auth_logout)
    app.router.add_post("/api/auth/configure", handle_auth_configure)
    app.router.add_post("/api/auth/revoke-all", handle_auth_revoke_all)
    app.router.add_get("/api/security/status", handle_security_status)

    # Automation Hub (v30)
    app.router.add_get("/api/automation/overview", handle_auto_overview)
    app.router.add_get("/api/automation/log", handle_auto_log)
    app.router.add_post("/api/automation/engine/tick", handle_auto_engine_tick)
    app.router.add_get("/api/automation/templates", handle_auto_templates)
    app.router.add_post("/api/automation/templates", handle_auto_create_template)
    app.router.add_put("/api/automation/templates/{id:\\d+}", handle_auto_update_template)
    app.router.add_delete("/api/automation/templates/{id:\\d+}", handle_auto_delete_template)
    app.router.add_get("/api/automation/campaigns", handle_auto_campaigns)
    app.router.add_post("/api/automation/campaigns", handle_auto_create_campaign)
    app.router.add_put("/api/automation/campaigns/{id:\\d+}", handle_auto_update_campaign)
    app.router.add_delete("/api/automation/campaigns/{id:\\d+}", handle_auto_delete_campaign)
    app.router.add_post("/api/automation/campaigns/{id:\\d+}/generate", handle_auto_generate_campaign)
    app.router.add_post("/api/automation/campaigns/{id:\\d+}/release", handle_auto_release_campaign)
    app.router.add_get("/api/automation/outbox", handle_auto_outbox)
    app.router.add_post("/api/automation/outbox/release", handle_auto_release_outbox)
    app.router.add_post("/api/automation/outbox/{id:\\d+}/send", handle_auto_send_outbox)
    app.router.add_post("/api/automation/outbox/{id:\\d+}/cancel", handle_auto_cancel_outbox)
    app.router.add_post("/api/automation/outbox/test", handle_auto_test_email)
    app.router.add_get("/api/automation/sequences", handle_auto_sequences)
    app.router.add_post("/api/automation/sequences", handle_auto_create_sequence)
    app.router.add_put("/api/automation/sequences/{id:\\d+}", handle_auto_update_sequence)
    app.router.add_delete("/api/automation/sequences/{id:\\d+}", handle_auto_delete_sequence)
    app.router.add_post("/api/automation/sequences/{id:\\d+}/enroll", handle_auto_enroll)
    app.router.add_get("/api/automation/enrollments", handle_auto_enrollments)
    app.router.add_get("/api/automation/rules", handle_auto_rules)
    app.router.add_post("/api/automation/rules", handle_auto_create_rule)
    app.router.add_put("/api/automation/rules/{id:\\d+}", handle_auto_update_rule)
    app.router.add_delete("/api/automation/rules/{id:\\d+}", handle_auto_delete_rule)
    app.router.add_post("/api/automation/rules/{id:\\d+}/run", handle_auto_run_rule)

    app.router.add_static("/static/", STATIC_DIR, show_index=False)
    return app


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Starting MapScout AI Google Maps Agent on http://{host}:{port}", flush=True)
    web.run_app(create_app(), host=host, port=port, print=None)
