"""Isolated test suite for the MapScout Automation Hub (v30).

Runs strictly against a temporary SQLite database and temporary reports
directory — NEVER reads or mutates the live data/mapscout.db.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import automation
import database as db
import security
import server


def _mk_lead(i: int, **over) -> None:
    """Insert a minimal synthetic lead into the isolated DB."""
    row = {
        "dedupe_key": f"test-lead-{i}",
        "place_id": f"p{i}",
        "name": f"TestBiz {i}",
        "category": "Dental clinic",
        "city": "Ahmedabad",
        "email": f"lead{i}@example.com",
        "phone": "+91 90000 0000{i}",
        "website_status": "none",
        "overall_score": 50,
        "needs_saas": 0,
        "needs_automation": 0,
        "tier": "WATCH",
        "stage": "new",
        "first_seen_at": "2026-12-18T10:00:00+00:00",
        "last_seen_at": "2026-12-18T10:00:00+00:00",
        "first_seen_date": "2026-12-18",
        "last_seen_date": "2026-12-18",
    }
    row.update(over)
    cols = ", ".join(row.keys())
    ph = ", ".join("?" * len(row))
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        conn.execute(f"INSERT INTO leads ({cols}) VALUES ({ph})", tuple(row.values()))
        conn.commit()
    finally:
        conn.close()


class IsolatedAutomationMixin:
    async def _start_isolated(self, env_overrides: dict[str, str] | None = None) -> None:
        self._tmpdir = Path(tempfile.mkdtemp(prefix="mapscout-autotest-"))
        self._orig_db_path = db.DB_PATH
        self._orig_data_dir = db.DATA_DIR
        self._orig_reports_dir = db.REPORTS_DIR
        self._orig_env = dict(os.environ)
        os.environ.pop("MAPSCOUT_PASSWORD", None)
        os.environ["MAPSCOUT_TRUST_PROXY"] = "auto"
        if env_overrides:
            os.environ.update(env_overrides)

        db.DATA_DIR = self._tmpdir / "data"
        db.REPORTS_DIR = db.DATA_DIR / "reports"
        db.DB_PATH = db.DATA_DIR / "mapscout.db"
        db.init_db()

        self.app = server.create_app()
        self.app["daily"].start = lambda: None  # type: ignore[method-assign]
        self.app["automation"].start = lambda: None  # type: ignore[method-assign]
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

    def _post(self, path: str, payload: dict, csrf: str):
        return self.client.post(path, json=payload, headers={security.CSRF_HEADER: csrf})

    def _mk_campaign(self, **over) -> dict:
        """Create a campaign using the first seeded template (mirrors the UI flow)."""
        tpls = automation.list_auto_templates()
        payload = {"name": "Test campaign", "template_id": tpls[0]["id"], "audience": {"preset": "all"}}
        payload.update(over)
        return automation.create_campaign(payload)


class TestTemplateRendering(unittest.TestCase):
    def test_render_tokens_and_defaults(self) -> None:
        lead = {
            "name": "Suman Dental",
            "category": "Dental clinic",
            "neighborhood": "Lunkow",
            "city": "Ahmedabad",
            "rating": 4.6,
            "review_count": 120,
            "website_status": "none",
            "overall_score": 71,
        }
        settings = {"sender_name": "Alex", "sender_company": "GrowthLab"}
        out = automation.render_template(
            "Hi {{company}} ({{category}}) in {{area}} — {{reviews}} reviews, score {{score}}, site {{website_status}}. — {{sender_name}}, {{sender_company}} / {{unknown_token}}",
            lead,
            settings,
        )
        self.assertIn("Suman Dental", out)
        self.assertIn("Lunkow", out)
        self.assertIn("120 reviews", out)
        self.assertIn("score 71", out)
        self.assertIn("site none", out)
        self.assertIn("GrowthLab", out)
        self.assertNotIn("{{", out)

    def test_clean_text_blocks_header_injection(self) -> None:
        bad = "Hello\r\nBcc: victim@evil.com"
        self.assertNotIn("\r", automation._clean_text(bad, 200))
        self.assertFalse(automation._valid_email("a@b.com\nBcc:x"))
        self.assertTrue(automation._valid_email("real@example.com"))


class TestAutomationEngineAndAPI(IsolatedAutomationMixin, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        await self._start_isolated()

    async def asyncTearDown(self) -> None:
        await self._stop_isolated()

    # ---- schema & seeding ----
    async def test_tables_seeded_with_defaults(self) -> None:
        tpls = automation.list_auto_templates()
        self.assertGreaterEqual(len(tpls), 3)
        seqs = automation.list_sequences()
        self.assertGreaterEqual(len(seqs), 1)
        self.assertGreaterEqual(len(seqs[0]["steps"]), 3)
        rules = automation.list_rules()
        self.assertGreaterEqual(len(rules), 3)

    # ---- audience ----
    async def test_resolve_audience_presets(self) -> None:
        _mk_lead(1, website_status="none", overall_score=40, stage="new")
        _mk_lead(2, website_status="active", overall_score=80, tier="HOT", stage="new", email="hot@example.com")
        _mk_lead(3, website_status="none", overall_score=90, city="Surat", needs_saas=1, stage="contacted")
        no_web = automation.resolve_audience({"preset": "no_website"})
        self.assertEqual({l["id"] for l in no_web}, {1, 3})
        hot = automation.resolve_audience({"preset": "hot"})
        self.assertEqual({l["id"] for l in hot}, {2})
        saas = automation.resolve_audience({"preset": "saas"})
        self.assertEqual({l["id"] for l in saas}, {3})
        scored = automation.resolve_audience({"preset": "all", "min_score": 85})
        self.assertEqual({l["id"] for l in scored}, {3})
        city_f = automation.resolve_audience({"preset": "all", "city": "surat"})
        self.assertEqual({l["id"] for l in city_f}, {3})
        by_id = automation.resolve_audience({"preset": "all", "lead_ids": [2, 3]})
        self.assertEqual({l["id"] for l in by_id}, {2, 3})

    # ---- campaigns & outbox ----
    async def test_campaign_generate_creates_personalized_drafts(self) -> None:
        _mk_lead(1, email="one@example.com")
        _mk_lead(2, email="")  # no email -> skipped
        _mk_lead(3, email="two@example.com")
        c = self._mk_campaign(name="Wave 1")
        res = automation.generate_campaign_outbox(c["id"])
        self.assertEqual(res["created"], 2)
        self.assertEqual(res["skipped"], 1)
        items, total = automation.list_outbox(status="draft", campaign_id=c["id"])
        self.assertEqual(total, 2)
        for it in items:
            self.assertEqual(it["status"], "draft")
            self.assertIn("TestBiz", it["subject"] + it["body"])
        # Release -> queued with manual_release
        n = automation.release_all_matching("draft", c["id"], None)
        self.assertEqual(n, 2)
        items, _ = automation.list_outbox(status="queued", campaign_id=c["id"])
        self.assertEqual(len(items), 2)
        self.assertTrue(all(i["manual_release"] for i in items))

    async def test_engine_tick_sends_released_mail(self) -> None:
        _mk_lead(1, email="send@example.com")
        c = self._mk_campaign(name="Send wave")
        automation.generate_campaign_outbox(c["id"])
        automation.release_all_matching("draft", c["id"], None)

        db.update_settings({
            "smtp_host": "smtp.example.com",
            "smtp_port": "587",
            "smtp_from": "me@example.com",
            "smtp_user": "me@example.com",
            "smtp_password": "pw",
            "outreach_rate_per_hour": "20",
            "outreach_send_delay_sec": "0",
            "email_auto_send": "false",
        })
        engine = self.app["automation"]
        with mock.patch("security.is_safe_public_host", return_value=True), mock.patch(
            "automation._send_mail_sync"
        ) as send_mock:
            res = await engine.tick()
        self.assertEqual(res["sent"], 1)
        self.assertEqual(send_mock.call_count, 1)
        items, _ = automation.list_outbox(status="sent")
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["sent_at"])

    async def test_engine_respects_rate_limit(self) -> None:
        for i in range(3):
            _mk_lead(i + 1, email=f"rl{i}@example.com")
        c = self._mk_campaign(name="RL")
        automation.generate_campaign_outbox(c["id"])
        automation.release_all_matching("draft", c["id"], None)
        db.update_settings({
            "smtp_host": "smtp.example.com", "smtp_port": "587",
            "smtp_from": "me@example.com", "smtp_user": "me@example.com",
            "outreach_rate_per_hour": "1", "outreach_send_delay_sec": "0",
        })
        engine = self.app["automation"]
        with mock.patch("security.is_safe_public_host", return_value=True), mock.patch("automation._send_mail_sync"):
            r1 = await engine.tick()
            engine._last_send_ts = 0.0  # bypass inter-send delay for the test
            r2 = await engine.tick()
        self.assertEqual(r1["sent"], 1)
        self.assertEqual(r2["sent"], 0)  # rate limit 1/hour reached

    async def test_send_email_validation_errors(self) -> None:
        # No SMTP configured
        res = await automation.send_email({}, "a@example.com", "Hi", "Body")
        self.assertFalse(res["ok"])
        self.assertIn("SMTP is not configured", res["error"])
        # Invalid recipient
        settings = {"smtp_host": "smtp.example.com", "smtp_from": "me@example.com"}
        res = await automation.send_email(settings, "not-an-email", "Hi", "Body")
        self.assertFalse(res["ok"])
        # Header injection in subject is neutralised (never an error that echoes it)
        res = await automation.send_email(settings, "a@example.com", "Hi\r\nBcc: x@y.com", "Body")
        self.assertFalse(res["ok"])

    async def test_outbox_api_and_csrf(self) -> None:
        csrf = await self._get_csrf()
        _mk_lead(1, email="api@example.com")
        tpl_id = automation.list_auto_templates()[0]["id"]
        r = await self._post("/api/automation/campaigns", {"name": "API wave", "template_id": tpl_id, "audience": {"preset": "all"}}, csrf)
        self.assertEqual(r.status, 201)
        cid = (await r.json())["id"]
        r = await self._post(f"/api/automation/campaigns/{cid}/generate", {}, csrf)
        self.assertEqual(r.status, 200)
        self.assertEqual((await r.json())["created"], 1)

        r = await self.client.get("/api/automation/outbox?status=draft")
        self.assertEqual(r.status, 200)
        data = await r.json()
        self.assertEqual(data["total"], 1)

        # CSRF: POST without token must fail
        r = await self.client.post("/api/automation/outbox/release", json={"status": "draft"})
        self.assertIn(r.status, (401, 403))
        # CSRF: cross-origin token rejected
        r = await self.client.post(
            "/api/automation/outbox/release",
            json={"status": "draft"},
            headers={security.CSRF_HEADER: "forged-token", "Origin": "https://evil.example"},
        )
        self.assertIn(r.status, (401, 403))

        r = await self._post("/api/automation/outbox/release", {"status": "draft"}, csrf)
        self.assertEqual(r.status, 200)
        self.assertEqual((await r.json())["queued"], 1)

    async def test_test_email_endpoint_reports_config_error(self) -> None:
        csrf = await self._get_csrf()
        r = await self._post("/api/automation/outbox/test", {"to": "someone@example.com"}, csrf)
        self.assertEqual(r.status, 200)
        data = await r.json()
        self.assertFalse(data["ok"])
        self.assertIn("SMTP", data["error"])

    # ---- sequences ----
    async def test_sequence_enroll_and_step_processing(self) -> None:
        _mk_lead(1, email="seq@example.com")
        tpls = automation.list_auto_templates()
        seq = automation.create_sequence({
            "name": "Drip",
            "steps": [
                {"delay_days": 0, "template_id": tpls[0]["id"]},
                {"delay_days": 3, "template_id": tpls[1]["id"]},
            ],
        })
        n = automation.enroll_leads(seq["id"], [1])
        self.assertEqual(n, 1)
        processed = automation.process_due_enrollments()
        self.assertEqual(processed, 1)
        items, total = automation.list_outbox(sequence_id=seq["id"])
        self.assertEqual(total, 1)
        self.assertEqual(items[0]["step_index"], 0)
        self.assertIn("TestBiz", items[0]["subject"] + items[0]["body"])
        enr = automation.list_enrollments(seq["id"])
        self.assertEqual(enr[0]["current_step"], 1)
        self.assertEqual(enr[0]["status"], "active")
        # Second step is in the future -> nothing due
        self.assertEqual(automation.process_due_enrollments(), 0)
        # Duplicate enrollment is ignored
        self.assertEqual(automation.enroll_leads(seq["id"], [1]), 0)

    # ---- rules ----
    async def test_auto_tag_and_auto_stage_rules(self) -> None:
        _mk_lead(1, website_status="none", overall_score=40, stage="new")
        _mk_lead(2, website_status="active", overall_score=90, stage="new", tier="HOT")
        tag_rule = automation.create_rule({
            "kind": "auto_tag", "name": "tag nw", "config": {"preset": "no_website", "tag": "needs-website"}, "enabled": True,
        })
        res = automation.run_rule(tag_rule["id"])
        self.assertTrue(res["ran"])
        self.assertIn("Tagged 1", res["summary"])
        conn = sqlite3.connect(str(db.DB_PATH))
        tags = json.loads(conn.execute("SELECT tags_json FROM leads WHERE id = 1").fetchone()[0])
        conn.close()
        self.assertIn("needs-website", tags)

        stage_rule = automation.create_rule({
            "kind": "auto_stage", "name": "qualify", "config": {"min_score": 75, "from_stages": ["new"], "to_stage": "qualified"}, "enabled": True,
        })
        res = automation.run_rule(stage_rule["id"])
        self.assertIn("Moved 1", res["summary"])
        conn = sqlite3.connect(str(db.DB_PATH))
        st1 = conn.execute("SELECT stage FROM leads WHERE id = 1").fetchone()[0]
        st2 = conn.execute("SELECT stage FROM leads WHERE id = 2").fetchone()[0]
        conn.close()
        self.assertEqual(st1, "new")
        self.assertEqual(st2, "qualified")

    async def test_stale_reminder_creates_tasks(self) -> None:
        _mk_lead(1, stage="contacted", last_contacted_at="2020-01-01T00:00:00+00:00")
        rule = automation.create_rule({
            "kind": "stale_reminder", "name": "stale", "config": {"stage": "contacted", "idle_days": 7}, "enabled": True,
        })
        res = automation.run_rule(rule["id"])
        self.assertIn("Created 1", res["summary"])
        conn = sqlite3.connect(str(db.DB_PATH))
        cnt = conn.execute("SELECT COUNT(*) FROM lead_tasks WHERE lead_id = 1 AND status = 'open'").fetchone()[0]
        conn.close()
        self.assertEqual(cnt, 1)
        # Running again does not duplicate (open followup task exists)
        res = automation.run_rule(rule["id"])
        self.assertIn("Created 0", res["summary"])

    async def test_invalid_rule_kind_rejected(self) -> None:
        csrf = await self._get_csrf()
        r = await self._post("/api/automation/rules", {"kind": "drop_tables", "name": "bad"}, csrf)
        self.assertEqual(r.status, 400)

    # ---- settings validation ----
    async def test_settings_bounds_enforced(self) -> None:
        csrf = await self._get_csrf()
        r = await self.client.put(
            "/api/settings",
            json={"outreach_rate_per_hour": "9999"},
            headers={security.CSRF_HEADER: csrf},
        )
        self.assertEqual(r.status, 400)
        r = await self.client.put(
            "/api/settings",
            json={"outreach_rate_per_hour": "20", "email_auto_send": "true", "outreach_send_delay_sec": "15"},
            headers={security.CSRF_HEADER: csrf},
        )
        self.assertEqual(r.status, 200)
        data = await r.json()
        self.assertEqual(data["outreach_rate_per_hour"], "20")
        self.assertEqual(data["email_auto_send"], "true")

    async def test_overview_payload_shape(self) -> None:
        r = await self.client.get("/api/automation/overview")
        self.assertEqual(r.status, 200)
        data = await r.json()
        for key in ("outbox", "campaigns", "sequences", "rules", "send", "log", "audience_presets"):
            self.assertIn(key, data)
        self.assertFalse(data["send"]["auto_send"])
        self.assertFalse(data["send"]["smtp_configured"])

    async def test_delete_campaign_cancels_pending(self) -> None:
        csrf = await self._get_csrf()
        _mk_lead(1, email="x@example.com")
        c = self._mk_campaign(name="tmp")
        automation.generate_campaign_outbox(c["id"])
        self.assertTrue(automation.delete_campaign(c["id"]))
        items, _ = automation.list_outbox(campaign_id=c["id"])
        self.assertTrue(all(i["status"] == "cancelled" for i in items))


if __name__ == "__main__":
    unittest.main()
