"""Comprehensive isolated cybersecurity test suite for MapScout AI.

Runs strictly against a temporary SQLite database and temporary reports directory —
NEVER reads or mutates the live data/mapscout.db.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import httpx
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from openpyxl import load_workbook

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import analyzer
import crm_store
import database as db
import scheduler as sched_mod
import scraper
import security
import server


STRONG_PW = "M@pSc0ut!Cyber#2026"
STRONG_PW_2 = "V@ultK3y!Second#2026"
SENTINEL_SECRET = "SUPER_SECRET_SENTINEL_9988776655"
SENTINEL_TG_TOKEN = "123456789:AAH_FakeSecretToken_998877665544332211"


class IsolatedAppMixin:
    """Sets up an isolated temp DB + reports dir + TestClient for each test class/method."""

    async def _start_isolated(self, *, env_overrides: dict[str, str] | None = None) -> None:
        self._tmpdir = Path(tempfile.mkdtemp(prefix="mapscout-sectest-"))
        self._orig_db_path = db.DB_PATH
        self._orig_data_dir = db.DATA_DIR
        self._orig_reports_dir = db.REPORTS_DIR
        self._orig_env = dict(os.environ)

        os.environ.pop("MAPSCOUT_PASSWORD", None)
        os.environ.pop("MAPSCOUT_STRICT_FRAMING", None)
        os.environ.pop("MAPSCOUT_STRICT_COOKIES", None)
        os.environ["MAPSCOUT_TRUST_PROXY"] = "auto"
        if env_overrides:
            os.environ.update(env_overrides)

        db.DATA_DIR = self._tmpdir / "data"
        db.REPORTS_DIR = db.DATA_DIR / "reports"
        db.DB_PATH = db.DATA_DIR / "mapscout.db"
        db.init_db()

        self.app = server.create_app()
        # Disable background daily scheduler loop inside fast unit tests
        self.app["daily"].start = lambda: None  # type: ignore[method-assign]
        self.server = TestServer(self.app)
        self.client = TestClient(self.server)
        await self.client.start_server()

    async def _stop_isolated(self) -> None:
        if getattr(self, "client", None) is not None:
            await self.client.close()
        db.DB_PATH = self._orig_db_path
        db.DATA_DIR = self._orig_data_dir
        db.REPORTS_DIR = self._orig_reports_dir
        os.environ.clear()
        os.environ.update(self._orig_env)
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    async def _get_csrf(self) -> str:
        r = await self.client.get("/api/auth/status")
        assert r.status == 200
        data = await r.json()
        return str(data.get("csrf_token") or "")

    async def _enable_lock(self, password: str = STRONG_PW) -> str:
        tok = await self._get_csrf()
        r = await self.client.post(
            "/api/auth/configure",
            json={"enabled": True, "password": password},
            headers={security.CSRF_HEADER: tok},
        )
        assert r.status == 200, await r.text()
        data = await r.json()
        return str(data.get("csrf_token") or tok)


class TestSecurityHeadersAndCSP(IsolatedAppMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await self._start_isolated()

    async def asyncTearDown(self) -> None:
        await self._stop_isolated()

    async def test_default_security_headers_and_strict_csp(self) -> None:
        r = await self.client.get("/")
        self.assertEqual(r.status, 200)
        h = r.headers
        self.assertEqual(h.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(h.get("Referrer-Policy"), "strict-origin-when-cross-origin")
        self.assertEqual(h.get("X-Permitted-Cross-Domain-Policies"), "none")
        self.assertEqual(h.get("Cross-Origin-Opener-Policy"), "same-origin")
        self.assertEqual(h.get("Server"), "MapScout")
        self.assertNotIn("aiohttp", h.get("Server", "").lower())

        pp = h.get("Permissions-Policy", "")
        self.assertIn("geolocation=()", pp)
        self.assertIn("microphone=()", pp)
        self.assertIn("usb=()", pp)
        self.assertNotIn("camera=()", pp)  # Holo Hands camera remains allowed when user consents

        csp = h.get("Content-Security-Policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self' 'wasm-unsafe-eval'", csp)
        # Ensure 'unsafe-inline' is NOT in script-src (only style-src may use it)
        script_dir = [d.strip() for d in csp.split(";") if d.strip().startswith("script-src")][0]
        self.assertNotIn("unsafe-inline", script_dir)
        self.assertNotIn("'unsafe-eval'", script_dir)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("base-uri 'self'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertIn("frame-ancestors 'self' https://arena.ai", csp)
        self.assertNotIn("Strict-Transport-Security", h)

    async def test_hsts_on_https_and_no_store_on_api(self) -> None:
        r = await self.client.get("/api/health", headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(r.status, 200)
        self.assertIn("max-age=31536000", r.headers.get("Strict-Transport-Security", ""))
        self.assertIn("no-store", r.headers.get("Cache-Control", ""))
        self.assertEqual(r.headers.get("Pragma"), "no-cache")

    async def test_strict_framing_env_blocks_all_iframes(self) -> None:
        os.environ["MAPSCOUT_STRICT_FRAMING"] = "true"
        r = await self.client.get("/")
        self.assertEqual(r.headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", r.headers.get("Content-Security-Policy", ""))


class TestAuthSessionsAndLockout(IsolatedAppMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await self._start_isolated()

    async def asyncTearDown(self) -> None:
        await self._stop_isolated()

    def test_scrypt2_hashing_and_legacy_upgrade(self) -> None:
        h1 = crm_store.hash_password(STRONG_PW)
        h2 = crm_store.hash_password(STRONG_PW)
        self.assertTrue(h1.startswith("scrypt2$32768$8$1$"))
        self.assertNotEqual(h1, h2)
        self.assertTrue(crm_store.verify_password(STRONG_PW, h1))
        self.assertFalse(crm_store.verify_password("wrong", h1))
        # Oversized password rejected cleanly without hanging
        t0 = time.monotonic()
        self.assertFalse(crm_store.verify_password("A" * 50_000, h1))
        self.assertLess(time.monotonic() - t0, 0.5)

        # Legacy n=16384 hash verification + transparent upgrade
        salt = secrets.token_bytes(16)
        dk = hashlib.scrypt(STRONG_PW.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
        legacy = f"scrypt${salt.hex()}${dk.hex()}"
        db.update_settings({"auth_password_hash": legacy, "auth_enabled": "true"})
        self.assertTrue(crm_store.check_login_password(STRONG_PW))
        upgraded = db.get_setting("auth_password_hash", "")
        self.assertTrue(upgraded.startswith("scrypt2$32768$"))

    async def test_weak_passwords_rejected(self) -> None:
        tok = await self._get_csrf()
        for bad in ("short", "123456789", "abcdefghij", "1234567890", "password123", "A" * 300):
            self.app["rate_limiter"]._hits.clear()
            r = await self.client.post(
                "/api/auth/configure",
                json={"enabled": True, "password": bad},
                headers={security.CSRF_HEADER: tok},
            )
            self.assertEqual(r.status, 400, f"Weak password accepted: {bad!r}")

    async def test_auth_gate_blocks_protected_routes(self) -> None:
        await self._enable_lock()
        # Clear cookies to simulate unauthenticated attacker
        self.client.session.cookie_jar.clear()

        for method, path in [
            ("GET", "/api/bootstrap"),
            ("GET", "/api/leads"),
            ("GET", "/api/stats"),
            ("GET", "/api/settings"),
            ("GET", "/api/backup/db"),
            ("GET", "/api/backup/json"),
            ("GET", "/api/security/status"),
            ("GET", "/api/events"),
            ("POST", "/api/command"),
            ("POST", "/api/workspace/reset"),
            ("POST", "/api/auth/configure"),
            ("POST", "/api/auth/revoke-all"),
        ]:
            r = await self.client.request(method, path, json={} if method == "POST" else None)
            self.assertEqual(r.status, 401, f"{method} {path} returned {r.status} instead of 401")

        # Public routes still work
        self.assertEqual((await self.client.get("/")).status, 200)
        self.assertEqual((await self.client.get("/api/health")).status, 200)
        self.assertEqual((await self.client.get("/api/auth/status")).status, 200)

    async def test_cookie_flags_http_https_and_iframe(self) -> None:
        await self._enable_lock()
        self.client.session.cookie_jar.clear()
        csrf = await self._get_csrf()

        # Local HTTP -> HttpOnly, SameSite=Lax, no Secure
        r1 = await self.client.post("/api/auth/login", json={"password": STRONG_PW}, headers={security.CSRF_HEADER: csrf})
        self.assertEqual(r1.status, 200)
        sc1 = "\n".join(r1.headers.getall("Set-Cookie", []))
        self.assertIn("HttpOnly", sc1)
        self.assertIn("SameSite=Lax", sc1)
        self.assertNotIn("Secure", sc1)

        # Cross-site HTTPS iframe -> HttpOnly, SameSite=None, Secure
        self.client.session.cookie_jar.clear()
        self.app["rate_limiter"]._hits.clear()
        r2 = await self.client.post(
            "/api/auth/login",
            json={"password": STRONG_PW},
            headers={"X-Forwarded-Proto": "https", "Sec-Fetch-Dest": "iframe"},
        )
        self.assertEqual(r2.status, 200)
        sc2 = "\n".join(r2.headers.getall("Set-Cookie", []))
        self.assertIn("SameSite=None", sc2)
        self.assertIn("Secure", sc2)

    async def test_session_tampering_logout_revocation_and_revoke_all(self) -> None:
        csrf = await self._enable_lock()
        # Capture session cookie from session A
        sess_a = self.client.session.cookie_jar.filter_cookies(self.server.make_url("/"))[security.AUTH_COOKIE].value

        # Tampered / malformed cookies rejected
        for bad_tok in ("", "abc", "1.2.3", sess_a[:-1] + ("0" if sess_a[-1] != "0" else "1"), "1.deadbeef." + "0" * 64):
            self.client.session.cookie_jar.clear()
            r = await self.client.get("/api/stats", headers={"Cookie": f"{security.AUTH_COOKIE}={bad_tok}"})
            self.assertEqual(r.status, 401)

        # Logout revokes sess_a
        r_out = await self.client.post(
            "/api/auth/logout",
            headers={"Cookie": f"{security.AUTH_COOKIE}={sess_a}; {security.CSRF_COOKIE}={csrf}", security.CSRF_HEADER: csrf},
        )
        self.assertEqual(r_out.status, 200)
        r_replay = await self.client.get("/api/stats", headers={"Cookie": f"{security.AUTH_COOKIE}={sess_a}"})
        self.assertEqual(r_replay.status, 401, "Replayed logged-out cookie was accepted!")

        # Revoke all sessions invalidates another valid session while keeping caller alive
        self.client.session.cookie_jar.clear()
        self.app["rate_limiter"]._hits.clear()
        other_tok = crm_store.sign_session()
        self.assertTrue(crm_store.verify_session(other_tok))
        r_login = await self.client.post("/api/auth/login", json={"password": STRONG_PW})
        csrf2 = (await r_login.json())["csrf_token"]
        r_rev = await self.client.post("/api/auth/revoke-all", json={"include_self": False}, headers={security.CSRF_HEADER: csrf2})
        self.assertEqual(r_rev.status, 200)
        self.assertFalse(crm_store.verify_session(other_tok), "Revoke-all did not invalidate prior session!")
        # Caller stays authenticated with rotated cookie
        self.assertEqual((await self.client.get("/api/stats")).status, 200)

    async def test_change_or_disable_requires_current_password(self) -> None:
        csrf = await self._enable_lock()
        # Disable without current_password -> 403
        r1 = await self.client.post("/api/auth/configure", json={"enabled": False}, headers={security.CSRF_HEADER: csrf})
        self.assertEqual(r1.status, 403)
        # Change password with wrong current_password -> 403
        r2 = await self.client.post(
            "/api/auth/configure",
            json={"enabled": True, "password": STRONG_PW_2, "current_password": "wrong-pw"},
            headers={security.CSRF_HEADER: csrf},
        )
        self.assertEqual(r2.status, 403)
        # Change password with valid current_password -> 200
        r3 = await self.client.post(
            "/api/auth/configure",
            json={"enabled": True, "password": STRONG_PW_2, "current_password": STRONG_PW},
            headers={security.CSRF_HEADER: csrf},
        )
        self.assertEqual(r3.status, 200)
        csrf3 = (await r3.json())["csrf_token"]
        # Disable with new password -> 200
        r4 = await self.client.post(
            "/api/auth/configure",
            json={"enabled": False, "current_password": STRONG_PW_2},
            headers={security.CSRF_HEADER: csrf3},
        )
        self.assertEqual(r4.status, 200)
        self.assertFalse((await r4.json())["auth"]["enabled"])

    async def test_brute_force_lockout_and_xff_spoof_resistance(self) -> None:
        await self._enable_lock()
        self.client.session.cookie_jar.clear()
        os.environ["MAPSCOUT_TRUST_PROXY"] = "false"

        # 4 wrong tries -> 401; 5th triggers 429 lockout
        for i in range(4):
            self.app["rate_limiter"]._hits.clear()
            r = await self.client.post(
                "/api/auth/login",
                json={"password": f"WrongPass!{i}"},
                headers={"X-Forwarded-For": f"198.51.100.{i + 10}"},
            )
            self.assertEqual(r.status, 401)
        self.app["rate_limiter"]._hits.clear()
        r5 = await self.client.post(
            "/api/auth/login",
            json={"password": "WrongPass!5"},
            headers={"X-Forwarded-For": "198.51.100.99"},
        )
        self.assertEqual(r5.status, 429)
        self.assertIn("Retry-After", r5.headers)

        # Even the CORRECT password + spoofed XFF is blocked during lockout
        self.app["rate_limiter"]._hits.clear()
        r6 = await self.client.post(
            "/api/auth/login",
            json={"password": STRONG_PW},
            headers={"X-Forwarded-For": "203.0.113.77"},
        )
        self.assertEqual(r6.status, 429)

        # Audit log recorded login_lockout and NEVER stored the password
        evs = db.list_security_events(20)
        self.assertTrue(any(e["event_type"] == "login_lockout" for e in evs))
        dump = json.dumps(evs)
        self.assertNotIn("WrongPass!", dump)
        self.assertNotIn(STRONG_PW, dump)


class TestCSRFAndRateLimits(IsolatedAppMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await self._start_isolated()

    async def asyncTearDown(self) -> None:
        await self._stop_isolated()

    async def test_origin_referer_sec_fetch_and_double_submit_csrf(self) -> None:
        # Cross-origin Origin -> 403
        r1 = await self.client.post("/api/command", json={"command": "/potential"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r1.status, 403)
        # Null Origin -> 403
        r2 = await self.client.post("/api/command", json={"command": "/potential"}, headers={"Origin": "null"})
        self.assertEqual(r2.status, 403)
        # Cross-origin Referer -> 403
        r3 = await self.client.post("/api/command", json={"command": "/potential"}, headers={"Referer": "https://evil.example/phish"})
        self.assertEqual(r3.status, 403)
        # Sec-Fetch-Site: cross-site without matching Origin -> 403
        r4 = await self.client.post("/api/command", json={"command": "/potential"}, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(r4.status, 403)

        # Once CSRF cookie is issued, mutating POST must send matching X-CSRF-Token
        csrf = await self._get_csrf()
        r5 = await self.client.post("/api/command", json={"command": "/potential"})
        self.assertEqual(r5.status, 403)
        r6 = await self.client.post("/api/command", json={"command": "/potential"}, headers={security.CSRF_HEADER: "wrong"})
        self.assertEqual(r6.status, 403)
        r7 = await self.client.post("/api/command", json={"command": "/potential"}, headers={security.CSRF_HEADER: csrf})
        self.assertEqual(r7.status, 200)

        # Form-encoded POST export checks hidden _csrf field
        r8 = await self.client.post("/api/leads/export", data={"format": "csv", "ids": "", "label": "x"})
        self.assertEqual(r8.status, 403)
        r9 = await self.client.post("/api/leads/export", data={"format": "csv", "ids": "", "label": "x", "_csrf": csrf})
        self.assertEqual(r9.status, 200)

        # Organize export form POST with valid _csrf
        r10 = await self.client.post(
            "/api/leads/organize-export",
            data={"payload": json.dumps({"format": "csv", "groups": [{"name": "G", "ids": []}]}), "_csrf": csrf},
        )
        self.assertEqual(r10.status, 200)

    async def test_rate_limit_and_sse_cap(self) -> None:
        # Auth bucket limit is 12/min
        got_429 = False
        for _ in range(16):
            r = await self.client.post("/api/auth/login", json={"password": "x"})
            if r.status == 429:
                got_429 = True
                self.assertIn("Retry-After", r.headers)
                break
        self.assertTrue(got_429, "Auth endpoint did not enforce rate limit")

        # SSE per-IP tracker cap
        tracker = self.app["sse_tracker"]
        for _ in range(tracker.max_per_ip):
            self.assertTrue(tracker.acquire("127.0.0.1"))
        r_sse = await self.client.get("/api/events")
        self.assertEqual(r_sse.status, 429)
        for _ in range(tracker.max_per_ip):
            tracker.release("127.0.0.1")

        # Static assets exempt from API rate limit
        r_static = await self.client.get("/static/styles.css")
        self.assertEqual(r_static.status, 200)


class TestInjectionSSRFAndDataProtection(IsolatedAppMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await self._start_isolated()

    async def asyncTearDown(self) -> None:
        await self._stop_isolated()

    async def test_sql_injection_payloads(self) -> None:
        crm_store.create_manual_lead({"name": "Alpha Dental", "city": "Ahmedabad", "category": "Dentist"})
        payloads = [
            "' OR '1'='1",
            "'; DROP TABLE leads; --",
            "' UNION SELECT key,value FROM settings --",
            "\" OR 1=1--",
            "1; ATTACH DATABASE '/tmp/pwn.db' AS pwn;--",
        ]
        for p in payloads:
            r1 = await self.client.get("/api/leads", params={"q": p, "sort": p, "country": p, "stage": p})
            self.assertEqual(r1.status, 200)
            r2 = await self.client.get("/api/locations", params={"q": p})
            self.assertEqual(r2.status, 200)
            r3 = await self.client.post("/api/command", json={"command": f"/potential {p}"})
            self.assertIn(r3.status, (200, 400))

        # Verify leads table completely intact
        leads, total = db.query_leads(limit=50)
        self.assertEqual(total, 1)
        self.assertEqual(leads[0]["name"], "Alpha Dental")

    def test_ssrf_url_and_host_guard(self) -> None:
        blocked = [
            "http://127.0.0.1/",
            "http://127.0.0.1:8000/api/stats",
            "http://localhost/",
            "http://localhost./",
            "http://0.0.0.0/",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/",
            "http://172.16.0.1/",
            "http://192.168.1.1/",
            "http://100.64.0.1/",
            "http://127.1/",
            "http://0177.0.0.1/",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://[fe80::1]/",
            "http://[fd00:ec2::254]/latest/meta-data/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://redis:6379/",
            "http://db.internal/",
            "http://printer.local/",
            "file:///etc/passwd",
            "ftp://1.1.1.1/file",
            "gopher://127.0.0.1:6379/_INFO",
            "javascript:alert(1)",
            "http://user:pass@1.1.1.1/",
            "http://1.1.1.1:22/",
            "http://1.1.1.1:6379/",
            "http://1.1.1.1\\@127.0.0.1/",
            "http://1.1.1.1\r\nX-Injected: 1",
        ]
        for u in blocked:
            self.assertFalse(analyzer.is_safe_public_url(u), f"SSRF guard allowed: {u!r}")

        self.assertTrue(analyzer.is_safe_public_url("https://1.1.1.1/"))
        self.assertTrue(analyzer.is_safe_public_url("https://8.8.8.8:443/dns"))
        self.assertFalse(security.is_safe_public_host("127.0.0.1", 587))
        self.assertFalse(security.is_safe_public_host("localhost", 587))

    async def test_audit_website_streams_with_512kb_cap(self) -> None:
        bytes_emitted = 0

        class FakeStreamResp:
            status_code = 200
            url = httpx.URL("https://1.1.1.1/big")
            headers = {"content-type": "text/html; charset=utf-8"}
            encoding = "utf-8"

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def aiter_bytes(self, chunk_size: int = 16384):
                nonlocal bytes_emitted
                for _ in range(128):  # 2 MB if un-capped
                    chunk = b"<p>hello</p>" * 1365
                    bytes_emitted += len(chunk)
                    yield chunk

        with mock.patch("analyzer.is_safe_public_url", return_value=True), \
             mock.patch("httpx.AsyncClient.stream", return_value=FakeStreamResp()):
            res = await analyzer.audit_website("https://1.1.1.1/big")
        self.assertEqual(res["http_status"], 200)
        self.assertLessEqual(bytes_emitted, security.MAX_AUDIT_RESPONSE_BYTES + 32768)

    async def test_notifications_ssrf_and_secret_redaction(self) -> None:
        # Telegram token path traversal rejected
        res1 = await sched_mod.dispatch_notifications(
            None,
            {"telegram_bot_token": "123456:../../getMe?x=", "telegram_chat_id": "12345"},
            test_channel="telegram",
        )
        self.assertIn("Invalid Telegram Bot Token", res1["errors"].get("telegram", ""))

        # Telegram HTTPStatusError must NEVER echo bot token
        req = httpx.Request("POST", f"https://api.telegram.org/bot{SENTINEL_TG_TOKEN}/sendMessage")
        resp = httpx.Response(401, request=req)
        with mock.patch("httpx.AsyncClient.post", side_effect=httpx.HTTPStatusError(f"401 for {req.url}", request=req, response=resp)):
            res2 = await sched_mod.dispatch_notifications(
                None,
                {"telegram_bot_token": SENTINEL_TG_TOKEN, "telegram_chat_id": "123456789"},
                test_channel="telegram",
            )
        err_msg = res2["errors"].get("telegram", "")
        self.assertNotIn(SENTINEL_TG_TOKEN, err_msg)
        self.assertIn("401", err_msg)

        # Private Slack webhook blocked
        res3 = await sched_mod.dispatch_notifications(
            None,
            {"slack_webhook_url": "http://169.254.169.254/latest/meta-data/"},
            test_channel="slack",
        )
        self.assertIn("public HTTP(S)", res3["errors"].get("slack", ""))

        # Private SMTP host & CRLF header injection blocked
        res4 = await sched_mod.dispatch_notifications(
            None,
            {"smtp_host": "127.0.0.1", "smtp_port": "587", "smtp_from": "a@b.com", "smtp_to": "c@d.com"},
            test_channel="smtp",
        )
        self.assertIn("public address", res4["errors"].get("smtp", ""))
        res5 = await sched_mod.dispatch_notifications(
            None,
            {"smtp_host": "1.1.1.1", "smtp_port": "587", "smtp_from": "a@b.com\r\nBcc: evil@x.com", "smtp_to": "c@d.com"},
            test_channel="smtp",
        )
        self.assertIn("invalid newline", res5["errors"].get("smtp", "").lower())

    async def test_xss_url_color_and_zero_inline_handlers(self) -> None:
        # 1. Manual lead rejects dangerous URLs
        for bad_url in (
            "javascript:alert(1)",
            "JaVaScRiPt:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "file:///etc/passwd",
            "//evil.com/x",
            'https://evil.com" onclick="alert(1)',
            "https://evil.com'><script>alert(1)</script>",
        ):
            r = await self.client.post("/api/leads", json={"name": "Test Co", "website": bad_url})
            self.assertEqual(r.status, 400, f"create_manual_lead accepted dangerous URL: {bad_url!r}")

        # 2. List color rejects CSS injection
        lst = crm_store.create_list({"name": "CSS Test", "color": "red;background:url(https://evil.com)"})
        self.assertEqual(lst["color"], "#06b6d4")

        # 3. HTML briefing escapes <script> & drops javascript: google_maps_url
        lead = crm_store.create_manual_lead({"name": "<script>alert(1)</script>Clinic", "city": "Ahmedabad"})
        with db._lock:
            conn = db.get_conn()
            conn.execute("UPDATE leads SET google_maps_url = ? WHERE id = ?", ("javascript:alert(9)", lead["id"]))
            conn.commit()
            conn.close()
        today = db.local_today_str("Asia/Kolkata")
        rep = await sched_mod.generate_daily_report(report_date=today)
        html_path = db.REPORTS_DIR / f"daily-briefing-{today}.html"
        html_txt = html_path.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)</script>", html_txt)
        self.assertNotIn("javascript:alert(9)", html_txt)
        self.assertIn("&lt;script&gt;", html_txt)

        # 4. Zero inline on*= attributes across static/*.js and static/index.html
        for f in list((APP_DIR / "static").glob("*.js")) + [APP_DIR / "static/index.html"]:
            txt = f.read_text(encoding="utf-8")
            m = re.search(r'\bon(?:click|error|load|change|input|submit|mouseover|focus|blur|keydown|keyup)\s*=\s*["\']', txt, re.I)
            self.assertIsNone(m, f"Found inline event handler in {f.name}: {m.group(0) if m else ''}")

        # 5. Extract and execute app.js safeHref & safeColor via Node.js
        app_js = (APP_DIR / "static/app.js").read_text(encoding="utf-8")
        esc_m = re.search(r"function esc\(s\)\s*\{.*?\n  \}", app_js, re.S)
        sh_m = re.search(r"function safeHref\(url\)\s*\{.*?\n  \}", app_js, re.S)
        sc_m = re.search(r"function safeColor\(.*?\)\s*\{.*?\n  \}", app_js, re.S)
        self.assertIsNotNone(esc_m and sh_m and sc_m)
        probe = f"""
        {esc_m.group(0)}
        {sh_m.group(0)}
        {sc_m.group(0)}
        const cases = [
          [safeHref("javascript:alert(1)"), "#"],
          [safeHref("  JaVaScRiPt:alert(1)"), "#"],
          [safeHref("java\\tscript:alert(1)"), "#"],
          [safeHref("data:text/html,hi"), "#"],
          [safeHref("//evil.com"), "#"],
          [safeHref('https://evil.com" onclick="alert(1)'), "https://evil.com&quot; onclick=&quot;alert(1)"],
          [safeHref("https://example.com/ok"), "https://example.com/ok"],
          [safeColor("red;url(x)"), "#06b6d4"],
          [safeColor("#38bdf8"), "#38bdf8"],
        ];
        for (const [got, exp] of cases) {{
          if (got !== exp) {{ console.error("MISMATCH:", got, "!==", exp); process.exit(1); }}
        }}
        console.log("JS_HELPERS_OK");
        """
        out = subprocess.run(["node", "-e", probe], capture_output=True, text=True, check=False)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("JS_HELPERS_OK", out.stdout)

    def test_csv_and_excel_formula_injection_neutralized(self) -> None:
        evil_leads = [
            {"id": 1, "name": "=CMD|' /C calc'!A0", "category": "+1+1", "city": "-2+3", "phone": "+91-9876543210", "email": "@SUM(1,2)", "address": "\t=1+1", "neighborhood": "\r=2+2", "overall_score": 88, "saas_score": 70, "automation_score": 60, "client_fit": "potential"},
        ]
        # CSV
        csv_txt = sched_mod.leads_to_csv_bytes(evil_leads).decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(csv_txt)))
        hdr, row = rows[0], rows[1]
        by_col = dict(zip(hdr, row))
        self.assertEqual(by_col["Company Name"], "'=CMD|' /C calc'!A0")
        self.assertEqual(by_col["Category"], "'+1+1")
        self.assertTrue(by_col["Phone"].startswith("'+91"))
        self.assertTrue(by_col["Email"].startswith("'@SUM"))

        # Organized CSV
        ocsv = sched_mod.build_organized_csv_bytes([{"name": "=HYPERLINK(\"http://x\")", "ids": [1]}], {1: evil_leads[0]}, group_label="=1").decode("utf-8-sig")
        orows = list(csv.reader(io.StringIO(ocsv)))
        self.assertTrue(orows[0][0].startswith("'=1"))
        self.assertTrue(orows[1][0].startswith("'=HYPERLINK"))

        # Excel
        xb = sched_mod.build_excel_bytes(evil_leads, title="=1+2")
        wb = load_workbook(io.BytesIO(xb))
        self.assertTrue(str(wb["Summary"]["A1"].value).startswith("'=1+2"))
        ws = wb["All Leads"]
        self.assertEqual(ws.cell(2, 2).value, "'=CMD|' /C calc'!A0")
        self.assertEqual(ws.cell(2, 2).data_type, "s")
        # Numeric overall_score remains numeric
        score_col = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)].index("Overall Score") + 1
        self.assertEqual(ws.cell(2, score_col).value, 88)

    async def test_path_traversal_and_report_sandbox(self) -> None:
        for bad in (
            "/api/reports/../../etc/passwd/download",
            "/api/reports/2026-99-99/download",
            "/api/reports/2026-02-30/download",
            "/api/reports/notadate/download",
            "/static/%2e%2e/server.py",
            "/static/..%2fserver.py",
        ):
            r = await self.client.get(bad)
            self.assertIn(r.status, (400, 403, 404), f"Traversal path returned {r.status}: {bad}")

        r_ok = await self.client.get("/api/reports/2026-12-17/download?format=html")
        self.assertEqual(r_ok.status, 200)
        self.assertIn("attachment", r_ok.headers.get("Content-Disposition", ""))
        self.assertEqual(r_ok.headers.get("Content-Security-Policy"), "sandbox")
        self.assertEqual(r_ok.headers.get("X-Content-Type-Options"), "nosniff")

    async def test_settings_allowlist_and_backup_secret_scrubbing(self) -> None:
        # Attempt to escalate auth via PUT /api/settings
        r_esc = await self.client.put(
            "/api/settings",
            json={
                "auth_enabled": "true",
                "auth_password_hash": "scrypt$00$00",
                "auth_session_secret": "forged",
                "evil_injected_key": "boom",
                "llm_api_key": SENTINEL_SECRET,
                "smtp_password": SENTINEL_SECRET,
            },
        )
        self.assertEqual(r_esc.status, 200)
        raw_settings = db.get_settings(mask_secrets=False)
        self.assertEqual(raw_settings.get("auth_enabled"), "false")
        self.assertNotEqual(raw_settings.get("auth_password_hash"), "scrypt$00$00")
        self.assertNotIn("evil_injected_key", raw_settings)

        # Reject private webhook URL / bad SMTP host / bad Telegram token in PUT /api/settings
        for bad_payload in (
            {"slack_webhook_url": "http://127.0.0.1:9000/hook"},
            {"llm_base_url": "http://169.254.169.254/v1"},
            {"smtp_host": "localhost"},
            {"smtp_port": "22"},
            {"telegram_bot_token": "not-a-token/../hack"},
        ):
            rb = await self.client.put("/api/settings", json=bad_payload)
            self.assertEqual(rb.status, 400, f"Settings accepted unsafe payload: {bad_payload}")

        # GET /api/settings must mask secrets and never reveal auth hashes
        db.update_settings({"auth_password_hash": crm_store.hash_password(STRONG_PW), "auth_session_secret": SENTINEL_SECRET})
        rg = await self.client.get("/api/settings")
        ms = await rg.json()
        self.assertEqual(ms.get("auth_password_hash"), "")
        self.assertEqual(ms.get("auth_session_secret"), "")
        self.assertNotIn(SENTINEL_SECRET, json.dumps(ms))

        # GET /api/backup/db must contain ZERO secret rows AND ZERO raw secret bytes
        r_bk = await self.client.get("/api/backup/db")
        self.assertEqual(r_bk.status, 200)
        bk_bytes = await r_bk.read()
        self.assertNotIn(SENTINEL_SECRET.encode("utf-8"), bk_bytes, "Secret leaked in raw SQLite backup bytes!")
        self.assertNotIn(b"scrypt2$", bk_bytes, "Password hash leaked in raw SQLite backup bytes!")
        bk_file = self._tmpdir / "verify_bk.db"
        bk_file.write_bytes(bk_bytes)
        conn = sqlite3.connect(str(bk_file))
        try:
            keys = {r[0] for r in conn.execute("SELECT key FROM settings").fetchall()}
            self.assertTrue(keys.isdisjoint(db.SECRET_KEYS), f"SECRET_KEYS present in backup: {keys & db.SECRET_KEYS}")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM revoked_sessions").fetchone()[0], 0)
        finally:
            conn.close()

    async def test_dos_bounds_reset_and_error_sanitization(self) -> None:
        # > 4 MB body -> 413
        huge = b'{"x":"' + (b"A" * (4 * 1024 * 1024 + 1024)) + b'"}'
        r_big = await self.client.post("/api/command", data=huge, headers={"Content-Type": "application/json"})
        self.assertEqual(r_big.status, 413)

        # > 2 MB CSV import -> 413
        big_csv = "name\n" + ("A" * 1000 + "\n") * 2200
        r_csv = await self.client.post("/api/leads/import", json={"csv": big_csv})
        self.assertEqual(r_csv.status, 413)

        # NaN / invalid integer params -> 400
        r_nan = await self.client.post("/api/scans/start", json={"location": "Ahmedabad", "radius_km": "nan"})
        self.assertEqual(r_nan.status, 400)
        r_int = await self.client.get("/api/leads?limit=notanint")
        self.assertEqual(r_int.status, 400)

        # Slug length capped in export Content-Disposition
        r_slug = await self.client.post("/api/leads/export", json={"format": "csv", "ids": [], "label": "a" * 300})
        self.assertEqual(r_slug.status, 200)
        self.assertLess(len(r_slug.headers["Content-Disposition"]), 120)

        # Destructive workspace reset requires exact uppercase DELETE
        crm_store.create_manual_lead({"name": "Keep Me", "city": "Ahmedabad"})
        for bad_confirm in ("", "delete", "Delete", "DELETE ", " DELETE", "yes", None):
            rr = await self.client.post("/api/workspace/reset", json={"confirm": bad_confirm})
            self.assertEqual(rr.status, 400)
        self.assertEqual(db.query_leads(limit=10)[1], 1)

        r_del = await self.client.post("/api/workspace/reset", json={"confirm": "DELETE"})
        self.assertEqual(r_del.status, 200)
        self.assertEqual(db.query_leads(limit=10)[1], 0)
        # Pre-reset backup created with 0600 inside 0700 dir
        bdir = db.DB_PATH.parent / "backups"
        self.assertEqual(stat.S_IMODE(bdir.stat().st_mode), 0o700)
        bfiles = list(bdir.glob("pre-reset-*.db"))
        self.assertEqual(len(bfiles), 1)
        self.assertEqual(stat.S_IMODE(bfiles[0].stat().st_mode), 0o600)

        # Unhandled 500 error must NOT leak exception message or secret
        with mock.patch("database.get_stats", side_effect=OSError(f"boom {SENTINEL_SECRET} /etc/shadow")):
            r_500 = await self.client.get("/api/stats")
        self.assertEqual(r_500.status, 500)
        txt_500 = await r_500.text()
        self.assertNotIn(SENTINEL_SECRET, txt_500)
        self.assertNotIn("/etc/shadow", txt_500)
        self.assertIn("ref:", txt_500)

    async def test_security_status_and_file_permissions(self) -> None:
        self.assertEqual(stat.S_IMODE(db.DATA_DIR.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(db.DB_PATH.stat().st_mode), 0o600)

        r = await self.client.get("/api/security/status")
        self.assertEqual(r.status, 200)
        st = await r.json()
        self.assertEqual(st["total"], 12)
        self.assertEqual(st["passed"], 11)  # Only password lock OFF by default

        await self._enable_lock()
        r2 = await self.client.get("/api/security/status")
        st2 = await r2.json()
        self.assertEqual(st2["passed"], 12)
        self.assertEqual(st2["score"], 100)


class TestInfrastructureHardening(unittest.TestCase):
    def test_dockerfile_dockerignore_workflow_startsh(self) -> None:
        df = (APP_DIR / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("USER pwuser", df)
        self.assertIn("HEALTHCHECK", df)
        self.assertIn("MAPSCOUT_STRICT_FRAMING=true", df)
        self.assertIn("PYTHONDONTWRITEBYTECODE=1", df)
        self.assertIn("chmod 700 /app/data", df)

        di = (APP_DIR / ".dockerignore").read_text(encoding="utf-8")
        self.assertIn("data/", di)
        self.assertIn("*.db", di)
        self.assertIn(".env", di)

        sh = (APP_DIR / "start.sh").read_text(encoding="utf-8")
        self.assertIn("umask 077", sh)

        wf = (APP_DIR / ".github/workflows/daily-scan.yml").read_text(encoding="utf-8")
        self.assertIn("permissions:", wf)
        self.assertIn("contents: read", wf)
        self.assertIn("unittest discover", wf)


if __name__ == "__main__":
    unittest.main(verbosity=2)
