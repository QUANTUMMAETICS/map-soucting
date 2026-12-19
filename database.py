"""SQLite persistence layer for MapScout AI Lead Agent."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import qualifier
import security

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = DATA_DIR / "reports"
DB_PATH = Path(os.environ.get("MAPSCOUT_DB_PATH", str(DATA_DIR / "mapscout.db")))

SECRET_KEYS = {
    "google_places_api_key",
    "serpapi_key",
    "smtp_password",
    "telegram_bot_token",
    "slack_webhook_url",
    "discord_webhook_url",
    "custom_webhook_url",
    "llm_api_key",
    "auth_password_hash",
    "auth_session_secret",
}

DEFAULT_SETTINGS: dict[str, str] = {
    "timezone": "Asia/Kolkata",
    "data_source": "playwright",  # playwright | google_places | serpapi
    "google_places_api_key": "",
    "serpapi_key": "",
    "default_location": "Ahmedabad, Gujarat",
    "default_radius_km": "6",
    "default_grid_size": "2",
    "default_max_per_sector": "15",
    "auto_daily_report_time": "20:00",
    "auto_notify_on_daily": "false",
    "smtp_enabled": "false",
    "smtp_host": "smtp.gmail.com",
    "smtp_port": "587",
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
    "smtp_to": "",
    "telegram_enabled": "false",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "slack_enabled": "false",
    "slack_webhook_url": "",
    "discord_enabled": "false",
    "discord_webhook_url": "",
    "custom_webhook_enabled": "false",
    "custom_webhook_url": "",
    "llm_enabled": "false",
    "llm_base_url": "https://api.openai.com/v1",
    "llm_api_key": "",
    "llm_model": "gpt-4o-mini",
    "sender_name": "Alex",
    "sender_company": "GrowthLab Automation",
    "sender_offer": "custom websites, vertical SaaS tools, and AI workflow automation",
    "currency": "INR",
    "price_website_new": "35000",
    "price_website_fix": "22000",
    "price_saas": "30000",
    "price_automation": "18000",
    "default_followup_days": "3",
    "auth_enabled": "false",
    "auth_password_hash": "",
    "auth_session_secret": "",
    "pack_only_mode": "true",
    "strict_pack_match": "true",
    "active_pack_ids": "",
    "email_auto_send": "false",
    "outreach_rate_per_hour": "20",
    "outreach_send_delay_sec": "30",
}

DEFAULT_SCHEDULES = [
    {
        "name": "Ahmedabad Clinics & Healthcare",
        "location": "Ahmedabad, Gujarat",
        "niches": ["Dental clinic", "Dermatologist", "Physiotherapy clinic", "Diagnostic center"],
        "radius_km": 8.0,
        "grid_size": 2,
        "max_per_sector": 15,
        "deep_scan": 1,
        "run_time": "08:30",
        "days_of_week": "mon,tue,wed,thu,fri,sat",
        "auto_report": 1,
        "auto_notify": 1,
        "enabled": 1,
    },
    {
        "name": "Local Fitness, Salons & Wellness",
        "location": "Ahmedabad, Gujarat",
        "niches": ["Gym", "Beauty salon", "Spa", "Yoga studio"],
        "radius_km": 7.0,
        "grid_size": 2,
        "max_per_sector": 15,
        "deep_scan": 0,
        "run_time": "10:00",
        "days_of_week": "mon,tue,wed,thu,fri,sat",
        "auto_report": 1,
        "auto_notify": 0,
        "enabled": 1,
    },
    {
        "name": "B2B Services, Real Estate & Logistics",
        "location": "Ahmedabad, Gujarat",
        "niches": ["Real estate agency", "Chartered accountant", "Logistics company", "Packaging manufacturer"],
        "radius_km": 10.0,
        "grid_size": 2,
        "max_per_sector": 12,
        "deep_scan": 0,
        "run_time": "14:00",
        "days_of_week": "mon,wed,fri",
        "auto_report": 1,
        "auto_notify": 0,
        "enabled": 0,
    },
]

_lock = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def local_today_str(tz_name: str = "Asia/Kolkata") -> str:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")
    return datetime.now(tz).strftime("%Y-%m-%d")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn



# ---- Country / Location Normalization (v21) ----

_COUNTRY_ALIASES: dict[str, str] = {
    "usa": "United States", "u.s.a.": "United States", "u.s.": "United States",
    "u.s": "United States", "us": "United States", "united states": "United States",
    "united states of america": "United States", "america": "United States",
    "canada": "Canada",
    "mexico": "Mexico", "méxico": "Mexico",
    "uk": "United Kingdom", "u.k.": "United Kingdom", "gb": "United Kingdom",
    "great britain": "United Kingdom", "britain": "United Kingdom",
    "united kingdom": "United Kingdom", "england": "United Kingdom",
    "scotland": "United Kingdom", "wales": "United Kingdom",
    "northern ireland": "United Kingdom",
    "ireland": "Ireland", "éire": "Ireland",
    "finland": "Finland", "suomi": "Finland",
    "sweden": "Sweden", "sverige": "Sweden",
    "norway": "Norway", "norge": "Norway",
    "denmark": "Denmark", "danmark": "Denmark",
    "iceland": "Iceland", "ísland": "Iceland",
    "germany": "Germany", "deutschland": "Germany",
    "france": "France",
    "spain": "Spain", "españa": "Spain",
    "portugal": "Portugal",
    "italy": "Italy", "italia": "Italy",
    "netherlands": "Netherlands", "the netherlands": "Netherlands", "holland": "Netherlands", "nederland": "Netherlands",
    "belgium": "Belgium", "belgië": "Belgium", "belgique": "Belgium",
    "switzerland": "Switzerland", "schweiz": "Switzerland", "suisse": "Switzerland",
    "austria": "Austria", "österreich": "Austria",
    "poland": "Poland", "polska": "Poland",
    "czechia": "Czechia", "czech republic": "Czechia", "česko": "Czechia",
    "slovakia": "Slovakia", "slovensko": "Slovakia",
    "hungary": "Hungary", "magyarország": "Hungary",
    "romania": "Romania", "românia": "Romania",
    "bulgaria": "Bulgaria", "българия": "Bulgaria",
    "greece": "Greece", "ελλάδα": "Greece",
    "croatia": "Croatia", "hrvatska": "Croatia",
    "serbia": "Serbia", "slovenia": "Slovenia", "estonia": "Estonia",
    "latvia": "Latvia", "lithuania": "Lithuania", "ukraine": "Ukraine", "україна": "Ukraine",
    "belarus": "Belarus", "luxembourg": "Luxembourg", "malta": "Malta", "cyprus": "Cyprus",
    "russia": "Russia", "russian federation": "Russia", "россия": "Russia",
    "turkey": "Turkey", "türkiye": "Turkey",
    "india": "India", "भारत": "India", "bharat": "India",
    "thailand": "Thailand", "ประเทศไทย": "Thailand",
    "singapore": "Singapore",
    "malaysia": "Malaysia",
    "indonesia": "Indonesia",
    "philippines": "Philippines", "the philippines": "Philippines",
    "vietnam": "Vietnam", "viet nam": "Vietnam", "việt nam": "Vietnam",
    "cambodia": "Cambodia", "laos": "Laos", "myanmar": "Myanmar", "burma": "Myanmar",
    "brunei": "Brunei",
    "japan": "Japan", "日本": "Japan",
    "south korea": "South Korea", "korea": "South Korea", "republic of korea": "South Korea", "대한민국": "South Korea",
    "china": "China", "中国": "China", "hong kong": "Hong Kong", "taiwan": "Taiwan", "macau": "Macau",
    "pakistan": "Pakistan", "bangladesh": "Bangladesh", "sri lanka": "Sri Lanka",
    "nepal": "Nepal", "bhutan": "Bhutan", "maldives": "Maldives",
    "kazakhstan": "Kazakhstan", "uzbekistan": "Uzbekistan",
    "uae": "United Arab Emirates", "u.a.e.": "United Arab Emirates",
    "united arab emirates": "United Arab Emirates", "dubai": "United Arab Emirates",
    "saudi arabia": "Saudi Arabia", "ksa": "Saudi Arabia",
    "qatar": "Qatar", "kuwait": "Kuwait", "bahrain": "Bahrain", "oman": "Oman",
    "israel": "Israel", "jordan": "Jordan", "lebanon": "Lebanon", "iraq": "Iraq", "iran": "Iran",
    "georgia": "Georgia", "armenia": "Armenia", "azerbaijan": "Azerbaijan",
    "australia": "Australia", "new zealand": "New Zealand", "nz": "New Zealand", "fiji": "Fiji",
    "brazil": "Brazil", "brasil": "Brazil",
    "argentina": "Argentina", "chile": "Chile", "colombia": "Colombia",
    "peru": "Peru", "perú": "Peru", "ecuador": "Ecuador", "uruguay": "Uruguay",
    "paraguay": "Paraguay", "bolivia": "Bolivia", "venezuela": "Venezuela",
    "costa rica": "Costa Rica", "panama": "Panama", "guatemala": "Guatemala",
    "dominican republic": "Dominican Republic", "jamaica": "Jamaica", "puerto rico": "United States",
    "south africa": "South Africa", "nigeria": "Nigeria", "kenya": "Kenya",
    "egypt": "Egypt", "morocco": "Morocco", "ghana": "Ghana", "ethiopia": "Ethiopia",
    "tanzania": "Tanzania", "uganda": "Uganda", "rwanda": "Rwanda",
    "algeria": "Algeria", "tunisia": "Tunisia", "mauritius": "Mauritius",
}

_US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
    "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
    "VA", "WA", "WV", "WI", "WY", "DC", "PR",
}
_CA_PROVS = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}

_INDIA_STATES_CITIES = {
    "gujarat", "maharashtra", "karnataka", "tamil nadu", "telangana", "andhra pradesh",
    "rajasthan", "uttar pradesh", "madhya pradesh", "west bengal", "kerala", "punjab",
    "haryana", "delhi", "new delhi", "bihar", "odisha", "assam", "jharkhand",
    "chhattisgarh", "uttarakhand", "himachal pradesh", "goa", "chandigarh", "puducherry",
    "jammu and kashmir", "ladakh", "tripura", "meghalaya", "manipur", "nagaland", "sikkim",
    "ahmedabad", "surat", "vadodara", "rajkot", "gandhinagar", "bhavnagar", "jamnagar",
    "mumbai", "pune", "nagpur", "thane", "nashik", "bengaluru", "bangalore", "mysuru",
    "hyderabad", "chennai", "coimbatore", "madurai", "kolkata", "jaipur", "udaipur",
    "jodhpur", "lucknow", "kanpur", "noida", "ghaziabad", "agra", "varanasi", "indore",
    "bhopal", "gurugram", "gurgaon", "faridabad", "ludhiana", "amritsar", "kochi",
    "thiruvananthapuram", "patna", "bhubaneswar", "ranchi", "raipur", "dehradun",
    "visakhapatnam", "vijayawada", "guwahati", "navi mumbai", "vapi", "anand", "bharuch",
    "mehsana", "morbi", "junagadh", "navsari", "gandhidham", "sayan", "kalol", "sanand",
}

_PHONE_PREFIXES: list[tuple[str, str]] = [
    ("+358", "Finland"), ("+971", "United Arab Emirates"), ("+966", "Saudi Arabia"),
    ("+974", "Qatar"), ("+965", "Kuwait"), ("+973", "Bahrain"), ("+968", "Oman"),
    ("+972", "Israel"), ("+962", "Jordan"), ("+961", "Lebanon"), ("+353", "Ireland"),
    ("+351", "Portugal"), ("+352", "Luxembourg"), ("+354", "Iceland"), ("+356", "Malta"),
    ("+357", "Cyprus"), ("+359", "Bulgaria"), ("+370", "Lithuania"), ("+371", "Latvia"),
    ("+372", "Estonia"), ("+380", "Ukraine"), ("+381", "Serbia"), ("+385", "Croatia"),
    ("+386", "Slovenia"), ("+420", "Czechia"), ("+421", "Slovakia"), ("+852", "Hong Kong"),
    ("+855", "Cambodia"), ("+856", "Laos"), ("+880", "Bangladesh"), ("+886", "Taiwan"),
    ("+977", "Nepal"), ("+234", "Nigeria"), ("+254", "Kenya"), ("+233", "Ghana"),
    ("+212", "Morocco"), ("+251", "Ethiopia"), ("+255", "Tanzania"), ("+256", "Uganda"),
    ("+230", "Mauritius"), ("+506", "Costa Rica"), ("+507", "Panama"), ("+593", "Ecuador"),
    ("+91", "India"), ("+92", "Pakistan"), ("+94", "Sri Lanka"), ("+90", "Turkey"),
    ("+86", "China"), ("+84", "Vietnam"), ("+82", "South Korea"), ("+81", "Japan"),
    ("+66", "Thailand"), ("+65", "Singapore"), ("+64", "New Zealand"), ("+63", "Philippines"),
    ("+62", "Indonesia"), ("+61", "Australia"), ("+60", "Malaysia"), ("+58", "Venezuela"),
    ("+57", "Colombia"), ("+56", "Chile"), ("+55", "Brazil"), ("+54", "Argentina"),
    ("+52", "Mexico"), ("+51", "Peru"), ("+49", "Germany"), ("+48", "Poland"),
    ("+47", "Norway"), ("+46", "Sweden"), ("+45", "Denmark"), ("+44", "United Kingdom"),
    ("+43", "Austria"), ("+41", "Switzerland"), ("+40", "Romania"), ("+39", "Italy"),
    ("+36", "Hungary"), ("+34", "Spain"), ("+33", "France"), ("+32", "Belgium"),
    ("+31", "Netherlands"), ("+30", "Greece"), ("+27", "South Africa"), ("+20", "Egypt"),
    ("+7", "Russia"),
]

_US_ST_ZIP_RE = re.compile(r"\b([A-Z]{2})\s+\d{5}(?:-\d{4})?\b")
_CA_POST_RE = re.compile(r"\b([A-Z]{2})\s+[A-Z]\d[A-Z]\s*\d[A-Z]\d\b")
_UK_POST_RE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}\b")
_AU_POST_RE = re.compile(r"\b(NSW|VIC|QLD|WA|SA|TAS|ACT|NT)\s+\d{4}\b")
_IN_PIN_RE = re.compile(r"\b[1-8]\d{5}\b")
_US_PAREN_PHONE_RE = re.compile(r"^\(?[2-9]\d{2}\)?[-.\s]\d{3}[-.\s]\d{4}$")


def infer_country(
    address: str = "",
    city: str = "",
    phone: str = "",
    fallback_location: str = "",
) -> str:
    """Best-effort offline country inference from address, phone, city, and scan location."""
    addr = (address or "").strip()
    if addr:
        parts = [p.strip() for p in (addr.split(",") if "," in addr else re.split(r"\s+[-–—]\s+", addr)) if p.strip()]
        if parts:
            tail = parts[-1]
            tail_low = tail.lower().strip(".")
            # Check state+postal patterns BEFORE 2-letter aliases (e.g. "IN 46394" = Indiana, USA)
            m_us = _US_ST_ZIP_RE.search(tail)
            if m_us and m_us.group(1) in _US_STATES:
                return "United States"
            m_ca = _CA_POST_RE.search(tail)
            if m_ca and m_ca.group(1) in _CA_PROVS:
                return "Canada"
            if _AU_POST_RE.search(tail):
                return "Australia"
            if tail_low in _COUNTRY_ALIASES:
                return _COUNTRY_ALIASES[tail_low]
            tail_alpha = re.sub(r"[\d\-\s]+$", "", tail_low).strip()
            if tail_alpha in _COUNTRY_ALIASES:
                return _COUNTRY_ALIASES[tail_alpha]
            tail_lead = re.sub(r"^[\d\-\s]+", "", tail_low).strip()
            if tail_lead in _COUNTRY_ALIASES:
                return _COUNTRY_ALIASES[tail_lead]
            if _UK_POST_RE.search(tail):
                return "United Kingdom"
            if _IN_PIN_RE.search(tail) and any(st in tail_low for st in _INDIA_STATES_CITIES):
                return "India"
        if len(parts) >= 2 and re.fullmatch(r"[\d\s\-]+", parts[-1]):
            prev_low = parts[-2].lower().strip()
            if prev_low in _COUNTRY_ALIASES:
                return _COUNTRY_ALIASES[prev_low]

    ph = re.sub(r"[^\d+]", "", (phone or "").strip())
    if ph.startswith("+"):
        for pref, cname in _PHONE_PREFIXES:
            if ph.startswith(pref):
                return cname
        if ph.startswith("+1") and len(ph) == 12:
            return "United States"

    fb = (fallback_location or "").strip()
    if fb:
        fb_parts = [p.strip().lower() for p in fb.split(",") if p.strip()]
        for fp in reversed(fb_parts):
            if fp in _COUNTRY_ALIASES:
                return _COUNTRY_ALIASES[fp]
            if fp in _INDIA_STATES_CITIES:
                return "India"
        m_us = _US_ST_ZIP_RE.search(fb)
        if m_us and m_us.group(1) in _US_STATES:
            return "United States"

    c_low = (city or "").strip().lower()
    if c_low:
        if c_low in _INDIA_STATES_CITIES:
            return "India"
        if c_low in _COUNTRY_ALIASES:
            return _COUNTRY_ALIASES[c_low]

    addr_low = addr.lower()
    if addr_low and _IN_PIN_RE.search(addr_low) and any(st in addr_low for st in _INDIA_STATES_CITIES):
        return "India"

    if _US_PAREN_PHONE_RE.match((phone or "").strip()):
        return "United States"

    return ""


def clean_city_for_country(city: str, address: str, country: str) -> str:
    """When city equals the country name itself (e.g. 'thailand'), extract the district/city if present."""
    c = (city or "").strip()
    co = (country or "").strip()
    if not co or c.lower() != co.lower():
        return c
    parts = [p.strip() for p in (address or "").split(",") if p.strip()]
    if parts and parts[-1].strip().lower() in (co.lower(), *_COUNTRY_ALIASES.keys()):
        parts = parts[:-1]
    if len(parts) >= 2:
        cand = parts[-2].strip()
        m_dist = re.search(r"([A-Za-z][A-Za-z\s\-]{2,32}\s+District)$", cand)
        if m_dist:
            return m_dist.group(1).strip()
        prov = re.sub(r"\d+", "", parts[-1]).strip()
        if prov and len(prov) < 40 and prov.lower() != co.lower():
            return prov
    elif len(parts) == 1:
        prov = re.sub(r"\d+", "", parts[0]).strip()
        if "ปทุมธานี" in prov:
            return "Pathum Thani"
        if prov and len(prov) < 32 and prov.lower() != co.lower():
            return prov
    return co


def backfill_countries(conn: sqlite3.Connection) -> int:
    """Populate missing leads.country using address, phone, city, and scan_runs.location."""
    run_locs = {
        r[0]: (r[1] or "")
        for r in conn.execute("SELECT id, location FROM scan_runs").fetchall()
    }
    rows = conn.execute(
        "SELECT id, country, city, address, phone, first_run_id, last_run_id FROM leads "
        "WHERE COALESCE(TRIM(country), '') = '' OR LOWER(TRIM(city)) = LOWER(TRIM(country))"
    ).fetchall()
    updated = 0
    for r in rows:
        lid, cur_co, cur_city, addr, phone, frid, lrid = r
        fb = run_locs.get(lrid) or run_locs.get(frid) or ""
        co = (cur_co or "").strip() or infer_country(addr or "", cur_city or "", phone or "", fb)
        new_city = clean_city_for_country(cur_city or "", addr or "", co) if co else (cur_city or "")
        if co != (cur_co or "").strip() or new_city != (cur_city or "").strip():
            conn.execute("UPDATE leads SET country = ?, city = ? WHERE id = ?", (co, new_city, lid))
            updated += 1
    return updated


def get_location_tree(q: str = "") -> dict[str, Any]:
    """Return hierarchical Country -> City -> Area counts and summaries for all leads."""
    import crm_store
    ql = (q or "").strip().lower()
    with _lock:
        conn = get_conn()
        try:
            settings = get_settings(mask_secrets=False)
            rows = conn.execute("SELECT * FROM leads").fetchall()
        finally:
            conn.close()
    tree: dict[str, dict[str, Any]] = {}
    total = 0
    for r in rows:
        l = row_to_lead(r)
        co = (l.get("country") or "").strip() or "Other / Unlisted"
        ci = (l.get("city") or "").strip() or "Other City"
        ar = (l.get("neighborhood") or "").strip() or "General Area"
        if ql and ql not in f"{co} {ci} {ar} {l.get('name','')} {l.get('address','')}".lower():
            continue
        total += 1
        cn = tree.setdefault(co, {"country": co, "count": 0, "potential": 0, "no_website": 0, "hot": 0, "score_sum": 0, "est_value": 0.0, "_cities": {}})
        cin = cn["_cities"].setdefault(ci, {"city": ci, "count": 0, "potential": 0, "no_website": 0, "hot": 0, "score_sum": 0, "est_value": 0.0, "_areas": {}})
        arn = cin["_areas"].setdefault(ar, {"area": ar, "count": 0, "potential": 0, "no_website": 0, "hot": 0, "score_sum": 0, "est_value": 0.0})
        pot = 1 if l.get("client_fit") == "potential" else 0
        nw = 1 if (l.get("website_status") or "none") == "none" else 0
        hot = 1 if l.get("tier") == "HOT" else 0
        sc = int(l.get("overall_score") or 0)
        val = crm_store.estimate_deal_value(l, settings)
        for node in (cn, cin, arn):
            node["count"] += 1
            node["potential"] += pot
            node["no_website"] += nw
            node["hot"] += hot
            node["score_sum"] += sc
            node["est_value"] += val

    countries_out = []
    city_total = 0
    area_total = 0
    for cn in tree.values():
        cities_out = []
        for cin in cn.pop("_cities").values():
            areas_out = []
            for arn in cin.pop("_areas").values():
                arn["avg_score"] = round(arn.pop("score_sum") / arn["count"], 1) if arn["count"] else 0
                arn["est_value"] = round(arn["est_value"], 2)
                areas_out.append(arn)
            areas_out.sort(key=lambda x: (-x["count"], x["area"].lower()))
            area_total += len(areas_out)
            cin["avg_score"] = round(cin.pop("score_sum") / cin["count"], 1) if cin["count"] else 0
            cin["est_value"] = round(cin["est_value"], 2)
            cin["area_count"] = len(areas_out)
            cin["areas"] = areas_out
            cities_out.append(cin)
        cities_out.sort(key=lambda x: (-x["count"], x["city"].lower()))
        city_total += len(cities_out)
        cn["avg_score"] = round(cn.pop("score_sum") / cn["count"], 1) if cn["count"] else 0
        cn["est_value"] = round(cn["est_value"], 2)
        cn["city_count"] = len(cities_out)
        cn["area_count"] = sum(c["area_count"] for c in cities_out)
        cn["cities"] = cities_out
        countries_out.append(cn)
    countries_out.sort(key=lambda x: (-x["count"], x["country"].lower()))
    return {
        "total": total,
        "country_count": len(countries_out),
        "city_count": city_total,
        "area_count": area_total,
        "countries": countries_out,
    }


def init_db() -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scan_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    schedule_id INTEGER,
                    mission_name TEXT NOT NULL,
                    location TEXT NOT NULL,
                    niches_json TEXT NOT NULL,
                    center_lat REAL,
                    center_lng REAL,
                    radius_km REAL DEFAULT 5,
                    grid_size INTEGER DEFAULT 2,
                    max_per_sector INTEGER DEFAULT 15,
                    deep_scan INTEGER DEFAULT 0,
                    data_source TEXT DEFAULT 'playwright',
                    status TEXT NOT NULL DEFAULT 'running', -- running | completed | stopped | failed
                    sectors_total INTEGER DEFAULT 0,
                    sectors_done INTEGER DEFAULT 0,
                    total_found INTEGER DEFAULT 0,
                    new_found INTEGER DEFAULT 0,
                    no_website_found INTEGER DEFAULT 0,
                    needs_saas_found INTEGER DEFAULT 0,
                    needs_automation_found INTEGER DEFAULT 0,
                    hot_found INTEGER DEFAULT 0,
                    error_message TEXT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    scan_date TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scan_sectors (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
                    sector_index INTEGER NOT NULL,
                    label TEXT NOT NULL,
                    niche TEXT NOT NULL,
                    lat REAL NOT NULL,
                    lng REAL NOT NULL,
                    radius_m INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued', -- queued | scanning | done | failed
                    found_count INTEGER DEFAULT 0,
                    started_at TEXT,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedupe_key TEXT UNIQUE NOT NULL,
                    place_id TEXT,
                    name TEXT NOT NULL,
                    category TEXT DEFAULT '',
                    vertical TEXT DEFAULT 'general',
                    search_niche TEXT DEFAULT '',
                    city TEXT DEFAULT '',
                    neighborhood TEXT DEFAULT '',
                    address TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    email TEXT DEFAULT '',
                    emails_json TEXT DEFAULT '[]',
                    lat REAL,
                    lng REAL,
                    rating REAL,
                    review_count INTEGER DEFAULT 0,
                    price_level TEXT DEFAULT '',
                    open_status TEXT DEFAULT '',
                    hours_text TEXT DEFAULT '',
                    is_claimed INTEGER DEFAULT 1,
                    has_maps_booking INTEGER DEFAULT 0,
                    google_maps_url TEXT DEFAULT '',
                    source TEXT DEFAULT 'google_maps',

                    -- Website intelligence
                    website_raw TEXT DEFAULT '',
                    website_url TEXT DEFAULT '',
                    website_domain TEXT DEFAULT '',
                    website_status TEXT DEFAULT 'none', -- none | social_only | broken | outdated | active
                    http_status INTEGER,
                    has_ssl INTEGER DEFAULT 0,
                    load_time_ms INTEGER,
                    is_mobile_friendly INTEGER DEFAULT 0,
                    page_title TEXT DEFAULT '',
                    has_meta_desc INTEGER DEFAULT 0,
                    has_contact_form INTEGER DEFAULT 0,
                    has_chat_widget INTEGER DEFAULT 0,
                    has_whatsapp_link INTEGER DEFAULT 0,
                    has_online_booking INTEGER DEFAULT 0,
                    has_analytics INTEGER DEFAULT 0,
                    has_crm_marketing INTEGER DEFAULT 0,
                    cms_detected TEXT DEFAULT '',
                    copyright_year INTEGER,
                    social_links_json TEXT DEFAULT '{}',
                    website_issues_json TEXT DEFAULT '[]',
                    website_audited_at TEXT,

                    -- Review intelligence
                    reviews_checked INTEGER DEFAULT 0,
                    reviews_replied INTEGER DEFAULT 0,
                    owner_reply_rate REAL,
                    pain_keywords_json TEXT DEFAULT '[]',
                    review_snippets_json TEXT DEFAULT '[]',

                    -- Opportunity scoring
                    overall_score INTEGER DEFAULT 0,
                    saas_score INTEGER DEFAULT 0,
                    automation_score INTEGER DEFAULT 0,
                    web_score INTEGER DEFAULT 0,
                    needs_saas INTEGER DEFAULT 0,
                    needs_automation INTEGER DEFAULT 0,
                    needs_website INTEGER DEFAULT 0,
                    tier TEXT DEFAULT 'WATCH', -- HOT | WARM | WATCH
                    primary_angle TEXT DEFAULT '',
                    signals_json TEXT DEFAULT '[]',
                    saas_opportunities_json TEXT DEFAULT '[]',
                    saas_reasons_json TEXT DEFAULT '[]',
                    automation_opportunities_json TEXT DEFAULT '[]',
                    automation_reasons_json TEXT DEFAULT '[]',

                    -- Outreach
                    outreach_json TEXT DEFAULT '{}',

                    -- CRM fields
                    stage TEXT DEFAULT 'new', -- new | qualified | contacted | replied | won | ignored
                    notes TEXT DEFAULT '',
                    first_run_id INTEGER,
                    last_run_id INTEGER,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    first_seen_date TEXT NOT NULL,
                    last_seen_date TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_leads_score ON leads(overall_score DESC);
                CREATE INDEX IF NOT EXISTS idx_leads_website_status ON leads(website_status);
                CREATE INDEX IF NOT EXISTS idx_leads_first_seen_date ON leads(first_seen_date);
                CREATE INDEX IF NOT EXISTS idx_leads_stage ON leads(stage);
                CREATE INDEX IF NOT EXISTS idx_leads_needs ON leads(needs_saas, needs_automation, needs_website);

                CREATE TABLE IF NOT EXISTS schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    location TEXT NOT NULL,
                    niches_json TEXT NOT NULL,
                    radius_km REAL DEFAULT 6,
                    grid_size INTEGER DEFAULT 2,
                    max_per_sector INTEGER DEFAULT 15,
                    deep_scan INTEGER DEFAULT 0,
                    run_time TEXT NOT NULL DEFAULT '08:30', -- HH:MM in configured tz
                    days_of_week TEXT NOT NULL DEFAULT 'mon,tue,wed,thu,fri,sat,sun',
                    auto_report INTEGER DEFAULT 1,
                    auto_notify INTEGER DEFAULT 0,
                    enabled INTEGER DEFAULT 1,
                    last_run_at TEXT,
                    last_run_date TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS daily_reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    report_date TEXT UNIQUE NOT NULL,
                    timezone TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    markdown_text TEXT NOT NULL,
                    html_path TEXT DEFAULT '',
                    xlsx_path TEXT DEFAULT '',
                    csv_path TEXT DEFAULT '',
                    notified_channels_json TEXT DEFAULT '[]',
                    generated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER,
                    level TEXT NOT NULL DEFAULT 'info', -- info | success | warn | error | signal
                    message TEXT NOT NULL,
                    meta_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_logs_id ON activity_logs(id DESC);
                """
            )
            # Idempotent column migrations for manual client-fit overrides
            existing_cols = {r[1] for r in conn.execute("PRAGMA table_info(leads)").fetchall()}
            if "client_fit_override" not in existing_cols:
                conn.execute("ALTER TABLE leads ADD COLUMN client_fit_override TEXT DEFAULT ''")
            if "client_fit_note" not in existing_cols:
                conn.execute("ALTER TABLE leads ADD COLUMN client_fit_note TEXT DEFAULT ''")
            if "country" not in existing_cols:
                conn.execute("ALTER TABLE leads ADD COLUMN country TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_leads_country ON leads(country)")
            backfill_countries(conn)
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS revoked_sessions (
                    token_hash TEXT PRIMARY KEY,
                    expires_at INTEGER NOT NULL,
                    revoked_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_revoked_exp ON revoked_sessions(expires_at);

                CREATE TABLE IF NOT EXISTS security_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'info',
                    client_ip TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_sec_events_id ON security_events(id DESC);
                """
            )
            import crm_store
            crm_store.init_crm_tables(conn)
            import automation
            automation.init_automation_tables(conn)
            # Seed defaults if missing
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
                )
            sched_count = conn.execute("SELECT COUNT(*) FROM schedules").fetchone()[0]
            if sched_count == 0:
                now = utc_now_iso()
                for s in DEFAULT_SCHEDULES:
                    conn.execute(
                        """
                        INSERT INTO schedules (
                            name, location, niches_json, radius_km, grid_size,
                            max_per_sector, deep_scan, run_time, days_of_week,
                            auto_report, auto_notify, enabled, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s["name"],
                            s["location"],
                            json.dumps(s["niches"]),
                            s["radius_km"],
                            s["grid_size"],
                            s["max_per_sector"],
                            s["deep_scan"],
                            s["run_time"],
                            s["days_of_week"],
                            s["auto_report"],
                            s["auto_notify"],
                            s["enabled"],
                            now,
                        ),
                    )
            # Recover any stale "running" scan runs from a previous process exit
            conn.execute(
                """
                UPDATE scan_runs
                SET status = 'stopped', finished_at = COALESCE(finished_at, ?),
                    error_message = COALESCE(error_message, 'Server restarted during scan')
                WHERE status = 'running'
                """,
                (utc_now_iso(),),
            )
            conn.commit()
        finally:
            conn.close()
    # Tighten on-disk permissions for database & data directories (owner-only 0700 / 0600)
    security.tighten_path_permissions(DATA_DIR, 0o700)
    security.tighten_path_permissions(REPORTS_DIR, 0o700)
    if DB_PATH.exists():
        security.tighten_path_permissions(DB_PATH, 0o600)
    for suf in ("-wal", "-shm"):
        side = Path(str(DB_PATH) + suf)
        if side.exists():
            security.tighten_path_permissions(side, 0o600)


# ---- Revoked Sessions & Security Audit Log ----

def revoke_session_hash(token_hash: str, expires_at: int) -> None:
    if not token_hash:
        return
    now_iso = utc_now_iso()
    now_ts = int(datetime.now(timezone.utc).timestamp())
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "INSERT OR REPLACE INTO revoked_sessions (token_hash, expires_at, revoked_at) VALUES (?, ?, ?)",
                (token_hash[:128], int(expires_at), now_iso),
            )
            conn.execute("DELETE FROM revoked_sessions WHERE expires_at < ?", (now_ts,))
            conn.commit()
        finally:
            conn.close()


def is_session_hash_revoked(token_hash: str) -> bool:
    if not token_hash:
        return False
    with _lock:
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT 1 FROM revoked_sessions WHERE token_hash = ? LIMIT 1",
                (token_hash[:128],),
            ).fetchone()
            return row is not None
        finally:
            conn.close()


def log_security_event(event_type: str, severity: str = "info", client_ip: str = "", detail: str = "") -> None:
    """Record a sanitized security audit entry (never store passwords, tokens, or secrets)."""
    sev = severity if severity in ("info", "warn", "high") else "info"
    ev = re.sub(r"[^a-z0-9_.-]+", "_", str(event_type or "event").lower())[:64]
    ip = str(client_ip or "")[:64]
    det = security.CONTROL_CHARS_RE.sub(" ", str(detail or "")).strip()[:240]
    try:
        with _lock:
            conn = get_conn()
            try:
                conn.execute(
                    "INSERT INTO security_events (created_at, event_type, severity, client_ip, detail) VALUES (?, ?, ?, ?, ?)",
                    (utc_now_iso(), ev, sev, ip, det),
                )
                conn.execute(
                    "DELETE FROM security_events WHERE id NOT IN (SELECT id FROM security_events ORDER BY id DESC LIMIT 500)"
                )
                conn.commit()
            finally:
                conn.close()
    except Exception:
        pass


def list_security_events(limit: int = 30) -> list[dict[str, Any]]:
    lim = max(1, min(200, int(limit)))
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT id, created_at, event_type, severity, client_ip, detail "
                "FROM security_events ORDER BY id DESC LIMIT ?",
                (lim,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


# ---- Settings ----

INTERNAL_AUTH_SECRET_KEYS = frozenset({"auth_password_hash", "auth_session_secret"})


def get_settings(mask_secrets: bool = False) -> dict[str, str]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            out = dict(DEFAULT_SETTINGS)
            for r in rows:
                out[r["key"]] = r["value"]
            if mask_secrets:
                for k in SECRET_KEYS:
                    if k in INTERNAL_AUTH_SECRET_KEYS:
                        # Never disclose even trailing characters of password hashes or session keys
                        out[k] = ""
                        continue
                    val = out.get(k, "")
                    if val:
                        out[k] = "••••••••" + val[-4:] if len(val) > 6 else "••••••••"
            return out
        finally:
            conn.close()


def get_setting(key: str, default: str = "") -> str:
    return get_settings(mask_secrets=False).get(key, default)


def update_settings(updates: dict[str, Any]) -> dict[str, str]:
    with _lock:
        conn = get_conn()
        try:
            for k, v in updates.items():
                if k not in DEFAULT_SETTINGS:
                    continue
                if isinstance(v, bool):
                    sval = "true" if v else "false"
                else:
                    sval = str(v if v is not None else "").strip()
                # Do not overwrite secret with masked placeholder
                if k in SECRET_KEYS and sval.startswith("••••"):
                    continue
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, sval),
                )
            conn.commit()
        finally:
            conn.close()
    return get_settings(mask_secrets=True)


# ---- Activity Logs ----

def add_log(
    message: str,
    level: str = "info",
    run_id: int | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    meta_str = json.dumps(meta or {}, ensure_ascii=False)
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                "INSERT INTO activity_logs (run_id, level, message, meta_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (run_id, level, message[:1000], meta_str, now),
            )
            log_id = cur.lastrowid
            # Keep last 2500 logs
            conn.execute(
                "DELETE FROM activity_logs WHERE id <= (SELECT COALESCE(MAX(id), 0) - 2500 FROM activity_logs)"
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "id": log_id,
        "run_id": run_id,
        "level": level,
        "message": message[:1000],
        "meta": meta or {},
        "created_at": now,
    }


def get_logs(limit: int = 120, run_id: int | None = None) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            if run_id is not None:
                rows = conn.execute(
                    "SELECT * FROM activity_logs WHERE run_id = ? ORDER BY id DESC LIMIT ?",
                    (run_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [
                {
                    "id": r["id"],
                    "run_id": r["run_id"],
                    "level": r["level"],
                    "message": r["message"],
                    "meta": _safe_json(r["meta_json"], {}),
                    "created_at": r["created_at"],
                }
                for r in reversed(rows)
            ]
        finally:
            conn.close()


# ---- Scan Runs & Sectors ----

def create_scan_run(
    mission_name: str,
    location: str,
    niches: list[str],
    radius_km: float,
    grid_size: int,
    max_per_sector: int,
    deep_scan: bool,
    data_source: str,
    schedule_id: int | None = None,
    center_lat: float | None = None,
    center_lng: float | None = None,
    tz_name: str = "Asia/Kolkata",
) -> dict[str, Any]:
    now = utc_now_iso()
    scan_date = local_today_str(tz_name)
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO scan_runs (
                    schedule_id, mission_name, location, niches_json,
                    center_lat, center_lng, radius_km, grid_size, max_per_sector,
                    deep_scan, data_source, status, started_at, scan_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', ?, ?)
                """,
                (
                    schedule_id,
                    mission_name,
                    location,
                    json.dumps(niches, ensure_ascii=False),
                    center_lat,
                    center_lng,
                    radius_km,
                    grid_size,
                    max_per_sector,
                    1 if deep_scan else 0,
                    data_source,
                    now,
                    scan_date,
                ),
            )
            run_id = cur.lastrowid
            conn.commit()
            return get_scan_run(run_id)  # type: ignore
        finally:
            conn.close()


def update_scan_run(run_id: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "center_lat", "center_lng", "status", "sectors_total", "sectors_done",
        "total_found", "new_found", "no_website_found", "needs_saas_found",
        "needs_automation_found", "hot_found", "error_message", "finished_at",
    }
    clean = {k: v for k, v in fields.items() if k in allowed}
    if not clean:
        return get_scan_run(run_id)
    cols = ", ".join(f"{k} = ?" for k in clean)
    vals = list(clean.values()) + [run_id]
    with _lock:
        conn = get_conn()
        try:
            conn.execute(f"UPDATE scan_runs SET {cols} WHERE id = ?", vals)
            conn.commit()
        finally:
            conn.close()
    return get_scan_run(run_id)


def create_scan_sectors(run_id: int, sectors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            out = []
            for idx, s in enumerate(sectors):
                cur = conn.execute(
                    """
                    INSERT INTO scan_sectors (
                        run_id, sector_index, label, niche, lat, lng, radius_m, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued')
                    """,
                    (run_id, idx, s["label"], s["niche"], s["lat"], s["lng"], int(s["radius_m"])),
                )
                out.append({**s, "id": cur.lastrowid, "sector_index": idx, "status": "queued", "found_count": 0})
            conn.execute(
                "UPDATE scan_runs SET sectors_total = ? WHERE id = ?", (len(sectors), run_id)
            )
            conn.commit()
            return out
        finally:
            conn.close()


def update_scan_sector(sector_id: int, status: str, found_count: int | None = None) -> None:
    now = utc_now_iso()
    with _lock:
        conn = get_conn()
        try:
            if status == "scanning":
                conn.execute(
                    "UPDATE scan_sectors SET status = ?, started_at = ? WHERE id = ?",
                    (status, now, sector_id),
                )
            elif found_count is not None:
                conn.execute(
                    "UPDATE scan_sectors SET status = ?, found_count = ?, finished_at = ? WHERE id = ?",
                    (status, found_count, now, sector_id),
                )
            else:
                conn.execute(
                    "UPDATE scan_sectors SET status = ?, finished_at = ? WHERE id = ?",
                    (status, now, sector_id),
                )
            conn.commit()
        finally:
            conn.close()


def _row_to_run(r: sqlite3.Row, sectors: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    d = dict(r)
    d["niches"] = _safe_json(d.pop("niches_json", "[]"), [])
    d["deep_scan"] = bool(d.get("deep_scan"))
    if sectors is not None:
        d["sectors"] = sectors
    return d


def get_scan_run(run_id: int, include_sectors: bool = False) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            r = conn.execute("SELECT * FROM scan_runs WHERE id = ?", (run_id,)).fetchone()
            if not r:
                return None
            sectors = None
            if include_sectors:
                srows = conn.execute(
                    "SELECT * FROM scan_sectors WHERE run_id = ? ORDER BY sector_index ASC",
                    (run_id,),
                ).fetchall()
                sectors = [dict(sr) for sr in srows]
            return _row_to_run(r, sectors)
        finally:
            conn.close()


def list_scan_runs(limit: int = 30) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM scan_runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [_row_to_run(r) for r in rows]
        finally:
            conn.close()


def get_latest_sectors() -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    with _lock:
        conn = get_conn()
        try:
            r = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
            if not r:
                return None, []
            srows = conn.execute(
                "SELECT * FROM scan_sectors WHERE run_id = ? ORDER BY sector_index ASC",
                (r["id"],),
            ).fetchall()
            return _row_to_run(r), [dict(sr) for sr in srows]
        finally:
            conn.close()

def get_all_tracked_sectors() -> list[dict[str, Any]]:
    """Return deduplicated radar grid sectors tracked across all scan runs."""
    status_rank = {"scanning": 4, "queued": 3, "done": 2, "failed": 1}
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                """
                SELECT s.*, r.location AS run_location, r.status AS run_status
                FROM scan_sectors s
                LEFT JOIN scan_runs r ON r.id = s.run_id
                ORDER BY s.id DESC
                """
            ).fetchall()
        finally:
            conn.close()

    merged: dict[str, dict[str, Any]] = {}
    for row in rows:
        s = dict(row)
        lat = float(s.get("lat") or 0)
        lng = float(s.get("lng") or 0)
        rad = int(s.get("radius_m") or 1800)
        lbl = (s.get("label") or "Zone").strip()
        key = f"{lbl}|{round(lat, 2):.2f},{round(lng, 2):.2f}"
        niche = (s.get("niche") or "").strip()
        st = s.get("status") or "done"
        if st == "scanning" and s.get("run_status") not in ("running", "queued"):
            st = "done"
        if key not in merged:
            merged[key] = {
                "key": key,
                "id": s["id"],
                "run_id": s["run_id"],
                "label": s.get("label") or "Zone",
                "location": s.get("run_location") or "",
                "lat": lat,
                "lng": lng,
                "radius_m": rad,
                "status": st,
                "niche": niche,
                "niches": [niche] if niche else [],
                "found_count": int(s.get("found_count") or 0),
                "scans_count": 1,
                "last_scanned_at": s.get("finished_at") or s.get("started_at") or "",
            }
        else:
            cur = merged[key]
            cur["scans_count"] += 1
            cur["found_count"] += int(s.get("found_count") or 0)
            cur["radius_m"] = max(int(cur.get("radius_m") or 0), rad)
            if niche and niche not in cur["niches"]:
                cur["niches"].append(niche)
            if status_rank.get(st, 0) > status_rank.get(cur["status"], 0):
                cur["status"] = st
                cur["niche"] = niche or cur["niche"]
                cur["label"] = s.get("label") or cur["label"]
            ts = s.get("finished_at") or s.get("started_at") or ""
            if ts and ts > (cur["last_scanned_at"] or ""):
                cur["last_scanned_at"] = ts

    result = list(merged.values())
    result.sort(key=lambda x: (-status_rank.get(x["status"], 0), x["label"]))
    return result


# ---- Leads ----

def _safe_json(s: str | None, fallback: Any) -> Any:
    if not s:
        return fallback
    try:
        return json.loads(s)
    except Exception:
        return fallback


def row_to_lead(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for k, fb in [
        ("emails_json", []),
        ("social_links_json", {}),
        ("website_issues_json", []),
        ("pain_keywords_json", []),
        ("review_snippets_json", []),
        ("signals_json", []),
        ("saas_opportunities_json", []),
        ("saas_reasons_json", []),
        ("automation_opportunities_json", []),
        ("automation_reasons_json", []),
        ("outreach_json", {}),
        ("tags_json", []),
    ]:
        clean_key = k[:-5]
        d[clean_key] = _safe_json(d.pop(k, None), fb)
    for bk in [
        "is_claimed", "has_maps_booking", "has_ssl", "is_mobile_friendly",
        "has_meta_desc", "has_contact_form", "has_chat_widget", "has_whatsapp_link",
        "has_online_booking", "has_analytics", "has_crm_marketing",
        "needs_saas", "needs_automation", "needs_website",
    ]:
        d[bk] = bool(d.get(bk))
    d["deal_value"] = float(d.get("deal_value") or 0)
    d["contact_count"] = int(d.get("contact_count") or 0)
    d.setdefault("next_followup_at", "")
    d.setdefault("last_contacted_at", "")
    d.setdefault("owner_name", "")
    d.setdefault("decision_maker", "")
    d.setdefault("country", "")
    if not isinstance(d.get("tags"), list):
        d["tags"] = []
    return qualifier.enrich_lead_fit(d)


def upsert_lead(data: dict[str, Any], run_id: int | None = None, tz_name: str = "Asia/Kolkata") -> tuple[dict[str, Any], bool]:
    """Insert or update a lead by dedupe_key. Returns (lead_dict, is_new)."""
    now = utc_now_iso()
    today = local_today_str(tz_name)
    dedupe_key = data["dedupe_key"]

    def jb(val: Any, default: Any) -> str:
        return json.dumps(val if val is not None else default, ensure_ascii=False)

    with _lock:
        conn = get_conn()
        try:
            existing = conn.execute(
                "SELECT id, stage, notes, first_seen_at, first_seen_date, first_run_id "
                "FROM leads WHERE dedupe_key = ?",
                (dedupe_key,),
            ).fetchone()

            fb_loc = str(data.get("fallback_location") or "")
            if not fb_loc and run_id is not None:
                rr = conn.execute("SELECT location FROM scan_runs WHERE id = ?", (run_id,)).fetchone()
                if rr:
                    fb_loc = rr["location"] or ""
            resolved_country = (str(data.get("country") or "").strip()) or infer_country(
                str(data.get("address") or ""),
                str(data.get("city") or ""),
                str(data.get("phone") or ""),
                fb_loc,
            )
            resolved_city = clean_city_for_country(str(data.get("city") or ""), str(data.get("address") or ""), resolved_country)

            if existing is None:
                insert_row = {
                    "dedupe_key": dedupe_key,
                    "place_id": data.get("place_id"),
                    "name": data.get("name", "Unknown"),
                    "category": data.get("category", ""),
                    "vertical": data.get("vertical", "general"),
                    "search_niche": data.get("search_niche", ""),
                    "country": resolved_country,
                    "city": resolved_city,
                    "neighborhood": data.get("neighborhood", ""),
                    "address": data.get("address", ""),
                    "phone": data.get("phone", ""),
                    "email": data.get("email", ""),
                    "emails_json": jb(data.get("emails"), []),
                    "lat": data.get("lat"),
                    "lng": data.get("lng"),
                    "rating": data.get("rating"),
                    "review_count": int(data.get("review_count") or 0),
                    "price_level": data.get("price_level", ""),
                    "open_status": data.get("open_status", ""),
                    "hours_text": data.get("hours_text", ""),
                    "is_claimed": int(bool(data.get("is_claimed", True))),
                    "has_maps_booking": int(bool(data.get("has_maps_booking", False))),
                    "google_maps_url": data.get("google_maps_url", ""),
                    "source": data.get("source", "google_maps"),
                    "website_raw": data.get("website_raw", ""),
                    "website_url": data.get("website_url", ""),
                    "website_domain": data.get("website_domain", ""),
                    "website_status": data.get("website_status", "none"),
                    "http_status": data.get("http_status"),
                    "has_ssl": int(bool(data.get("has_ssl", False))),
                    "load_time_ms": data.get("load_time_ms"),
                    "is_mobile_friendly": int(bool(data.get("is_mobile_friendly", False))),
                    "page_title": data.get("page_title", ""),
                    "has_meta_desc": int(bool(data.get("has_meta_desc", False))),
                    "has_contact_form": int(bool(data.get("has_contact_form", False))),
                    "has_chat_widget": int(bool(data.get("has_chat_widget", False))),
                    "has_whatsapp_link": int(bool(data.get("has_whatsapp_link", False))),
                    "has_online_booking": int(bool(data.get("has_online_booking", False))),
                    "has_analytics": int(bool(data.get("has_analytics", False))),
                    "has_crm_marketing": int(bool(data.get("has_crm_marketing", False))),
                    "cms_detected": data.get("cms_detected", ""),
                    "copyright_year": data.get("copyright_year"),
                    "social_links_json": jb(data.get("social_links"), {}),
                    "website_issues_json": jb(data.get("website_issues"), []),
                    "website_audited_at": data.get("website_audited_at"),
                    "reviews_checked": int(data.get("reviews_checked") or 0),
                    "reviews_replied": int(data.get("reviews_replied") or 0),
                    "owner_reply_rate": data.get("owner_reply_rate"),
                    "pain_keywords_json": jb(data.get("pain_keywords"), []),
                    "review_snippets_json": jb(data.get("review_snippets"), []),
                    "overall_score": int(data.get("overall_score") or 0),
                    "saas_score": int(data.get("saas_score") or 0),
                    "automation_score": int(data.get("automation_score") or 0),
                    "web_score": int(data.get("web_score") or 0),
                    "needs_saas": int(bool(data.get("needs_saas", False))),
                    "needs_automation": int(bool(data.get("needs_automation", False))),
                    "needs_website": int(bool(data.get("needs_website", False))),
                    "tier": data.get("tier", "WATCH"),
                    "primary_angle": data.get("primary_angle", ""),
                    "signals_json": jb(data.get("signals"), []),
                    "saas_opportunities_json": jb(data.get("saas_opportunities"), []),
                    "saas_reasons_json": jb(data.get("saas_reasons"), []),
                    "automation_opportunities_json": jb(data.get("automation_opportunities"), []),
                    "automation_reasons_json": jb(data.get("automation_reasons"), []),
                    "outreach_json": jb(data.get("outreach"), {}),
                    "stage": "new",
                    "notes": "",
                    "first_run_id": run_id,
                    "last_run_id": run_id,
                    "first_seen_at": now,
                    "last_seen_at": now,
                    "first_seen_date": today,
                    "last_seen_date": today,
                }
                cols = ", ".join(insert_row.keys())
                placeholders = ", ".join(["?"] * len(insert_row))
                cur = conn.execute(
                    f"INSERT INTO leads ({cols}) VALUES ({placeholders})",
                    list(insert_row.values()),
                )
                lead_id = cur.lastrowid
                is_new = True
            else:
                lead_id = existing["id"]
                is_new = False
                conn.execute(
                    """
                    UPDATE leads SET
                        place_id = COALESCE(?, place_id),
                        name = ?, category = ?, vertical = ?,
                        search_niche = CASE WHEN ? != '' THEN ? ELSE search_niche END,
                        country = CASE WHEN ? != '' THEN ? ELSE country END,
                        city = CASE WHEN ? != '' THEN ? ELSE city END,
                        neighborhood = CASE WHEN ? != '' THEN ? ELSE neighborhood END,
                        address = CASE WHEN ? != '' THEN ? ELSE address END,
                        phone = CASE WHEN ? != '' THEN ? ELSE phone END,
                        email = CASE WHEN ? != '' THEN ? ELSE email END,
                        emails_json = ?, lat = COALESCE(?, lat), lng = COALESCE(?, lng),
                        rating = COALESCE(?, rating),
                        review_count = MAX(review_count, ?),
                        price_level = CASE WHEN ? != '' THEN ? ELSE price_level END,
                        open_status = CASE WHEN ? != '' THEN ? ELSE open_status END,
                        hours_text = CASE WHEN ? != '' THEN ? ELSE hours_text END,
                        is_claimed = ?, has_maps_booking = ?,
                        google_maps_url = CASE WHEN ? != '' THEN ? ELSE google_maps_url END,
                        website_raw = ?, website_url = ?, website_domain = ?, website_status = ?,
                        http_status = ?, has_ssl = ?, load_time_ms = ?, is_mobile_friendly = ?,
                        page_title = ?, has_meta_desc = ?, has_contact_form = ?, has_chat_widget = ?,
                        has_whatsapp_link = ?, has_online_booking = ?, has_analytics = ?, has_crm_marketing = ?,
                        cms_detected = ?, copyright_year = ?, social_links_json = ?, website_issues_json = ?,
                        website_audited_at = ?,
                        reviews_checked = CASE WHEN ? > 0 THEN ? ELSE reviews_checked END,
                        reviews_replied = CASE WHEN ? > 0 THEN ? ELSE reviews_replied END,
                        owner_reply_rate = COALESCE(?, owner_reply_rate),
                        pain_keywords_json = CASE WHEN ? > 0 THEN ? ELSE pain_keywords_json END,
                        review_snippets_json = CASE WHEN ? != '[]' THEN ? ELSE review_snippets_json END,
                        overall_score = ?, saas_score = ?, automation_score = ?, web_score = ?,
                        needs_saas = ?, needs_automation = ?, needs_website = ?, tier = ?, primary_angle = ?,
                        signals_json = ?, saas_opportunities_json = ?, saas_reasons_json = ?,
                        automation_opportunities_json = ?, automation_reasons_json = ?,
                        outreach_json = ?,
                        last_run_id = COALESCE(?, last_run_id),
                        last_seen_at = ?, last_seen_date = ?
                    WHERE id = ?
                    """,
                    (
                        data.get("place_id"),
                        data.get("name", "Unknown"), data.get("category", ""), data.get("vertical", "general"),
                        data.get("search_niche", ""), data.get("search_niche", ""),
                        resolved_country, resolved_country,
                        resolved_city, resolved_city,
                        data.get("neighborhood", ""), data.get("neighborhood", ""),
                        data.get("address", ""), data.get("address", ""),
                        data.get("phone", ""), data.get("phone", ""),
                        data.get("email", ""), data.get("email", ""),
                        jb(data.get("emails"), []), data.get("lat"), data.get("lng"),
                        data.get("rating"), int(data.get("review_count") or 0),
                        data.get("price_level", ""), data.get("price_level", ""),
                        data.get("open_status", ""), data.get("open_status", ""),
                        data.get("hours_text", ""), data.get("hours_text", ""),
                        int(bool(data.get("is_claimed", True))), int(bool(data.get("has_maps_booking", False))),
                        data.get("google_maps_url", ""), data.get("google_maps_url", ""),
                        data.get("website_raw", ""), data.get("website_url", ""), data.get("website_domain", ""),
                        data.get("website_status", "none"),
                        data.get("http_status"), int(bool(data.get("has_ssl", False))),
                        data.get("load_time_ms"), int(bool(data.get("is_mobile_friendly", False))),
                        data.get("page_title", ""), int(bool(data.get("has_meta_desc", False))),
                        int(bool(data.get("has_contact_form", False))), int(bool(data.get("has_chat_widget", False))),
                        int(bool(data.get("has_whatsapp_link", False))), int(bool(data.get("has_online_booking", False))),
                        int(bool(data.get("has_analytics", False))), int(bool(data.get("has_crm_marketing", False))),
                        data.get("cms_detected", ""), data.get("copyright_year"),
                        jb(data.get("social_links"), {}), jb(data.get("website_issues"), []),
                        data.get("website_audited_at"),
                        int(data.get("reviews_checked") or 0), int(data.get("reviews_checked") or 0),
                        int(data.get("reviews_checked") or 0), int(data.get("reviews_replied") or 0),
                        data.get("owner_reply_rate"),
                        int(data.get("reviews_checked") or 0), jb(data.get("pain_keywords"), []),
                        jb(data.get("review_snippets"), []), jb(data.get("review_snippets"), []),
                        int(data.get("overall_score") or 0), int(data.get("saas_score") or 0),
                        int(data.get("automation_score") or 0), int(data.get("web_score") or 0),
                        int(bool(data.get("needs_saas", False))), int(bool(data.get("needs_automation", False))),
                        int(bool(data.get("needs_website", False))), data.get("tier", "WATCH"),
                        data.get("primary_angle", ""),
                        jb(data.get("signals"), []), jb(data.get("saas_opportunities"), []),
                        jb(data.get("saas_reasons"), []),
                        jb(data.get("automation_opportunities"), []), jb(data.get("automation_reasons"), []),
                        jb(data.get("outreach"), {}),
                        run_id, now, today, lead_id,
                    ),
                )
            conn.commit()
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            return row_to_lead(row), is_new
        finally:
            conn.close()


def get_lead(lead_id: int) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            r = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            return row_to_lead(r) if r else None
        finally:
            conn.close()


def update_lead_crm(
    lead_id: int,
    stage: str | None = None,
    notes: str | None = None,
    client_fit_override: str | None = None,
    client_fit_note: str | None = None,
    deal_value: float | None = None,
    tags: list[str] | None = None,
    next_followup_at: str | None = None,
    decision_maker: str | None = None,
    owner_name: str | None = None,
    country: str | None = None,
    city: str | None = None,
    neighborhood: str | None = None,
) -> dict[str, Any] | None:
    valid_stages = {"new", "qualified", "contacted", "replied", "won", "ignored"}
    valid_overrides = {"", "potential", "not_potential"}
    sets, vals = [], []
    if stage is not None and stage in valid_stages:
        sets.append("stage = ?")
        vals.append(stage)
    if notes is not None:
        sets.append("notes = ?")
        vals.append(notes[:5000])
    if client_fit_override is not None:
        ov = str(client_fit_override).strip().lower()
        if ov in ("auto", "reset", "none"):
            ov = ""
        if ov in valid_overrides:
            sets.append("client_fit_override = ?")
            vals.append(ov)
    if client_fit_note is not None:
        sets.append("client_fit_note = ?")
        vals.append(str(client_fit_note).strip()[:500])
    if deal_value is not None:
        try:
            dv = max(0.0, float(deal_value))
        except Exception:
            dv = 0.0
        sets.append("deal_value = ?")
        vals.append(round(dv, 2))
    if tags is not None:
        clean_tags = []
        seen = set()
        for t in tags[:20]:
            ts = str(t).strip()[:32]
            if ts and ts.lower() not in seen:
                seen.add(ts.lower())
                clean_tags.append(ts)
        sets.append("tags_json = ?")
        vals.append(json.dumps(clean_tags, ensure_ascii=False))
    if next_followup_at is not None:
        sets.append("next_followup_at = ?")
        vals.append(str(next_followup_at).strip()[:32])
    if decision_maker is not None:
        sets.append("decision_maker = ?")
        vals.append(str(decision_maker).strip()[:120])
    if owner_name is not None:
        sets.append("owner_name = ?")
        vals.append(str(owner_name).strip()[:80])
    if country is not None:
        sets.append("country = ?")
        vals.append(str(country).strip()[:80])
    if city is not None:
        sets.append("city = ?")
        vals.append(str(city).strip()[:120])
    if neighborhood is not None:
        sets.append("neighborhood = ?")
        vals.append(str(neighborhood).strip()[:120])
    if not sets:
        return get_lead(lead_id)
    vals.append(lead_id)
    with _lock:
        conn = get_conn()
        try:
            conn.execute(f"UPDATE leads SET {', '.join(sets)} WHERE id = ?", vals)
            conn.commit()
        finally:
            conn.close()
    return get_lead(lead_id)


def update_lead_outreach(lead_id: int, outreach: dict[str, Any]) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE leads SET outreach_json = ? WHERE id = ?",
                (json.dumps(outreach, ensure_ascii=False), lead_id),
            )
            conn.commit()
        finally:
            conn.close()
    return get_lead(lead_id)


def delete_lead(lead_id: int) -> bool:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def query_leads(
    q: str = "",
    segment: str = "all",
    website_status: str = "",
    category: str = "",
    vertical: str = "",
    country: str = "",
    city: str = "",
    stage: str = "",
    date: str = "",
    fit: str = "",
    grade: str = "",
    need: str = "",
    exclusion: str = "",
    has_phone: bool = False,
    has_email: bool = False,
    sort: str = "score",
    limit: int = 200,
    offset: int = 0,
    tz_name: str = "Asia/Kolkata",
) -> tuple[list[dict[str, Any]], int]:
    where: list[str] = []
    params: list[Any] = []
    today = local_today_str(tz_name)

    if q.strip():
        like = f"%{q.strip()}%"
        where.append(
            "(name LIKE ? OR category LIKE ? OR address LIKE ? OR country LIKE ? OR city LIKE ? "
            "OR neighborhood LIKE ? OR phone LIKE ? OR email LIKE ? OR search_niche LIKE ? "
            "OR primary_angle LIKE ? OR signals_json LIKE ?)"
        )
        params.extend([like] * 11)

    if segment == "no_website":
        where.append("website_status = 'none'")
    elif segment == "weak_website":
        where.append("website_status IN ('none', 'social_only', 'broken', 'outdated')")
    elif segment == "social_broken":
        where.append("website_status IN ('social_only', 'broken')")
    elif segment == "needs_saas":
        where.append("needs_saas = 1")
    elif segment == "needs_automation":
        where.append("needs_automation = 1")
    elif segment == "hot":
        where.append("tier = 'HOT'")
    elif segment == "new_today":
        where.append("first_seen_date = ?")
        params.append(today)
    elif segment == "seen_today":
        where.append("last_seen_date = ?")
        params.append(today)
    elif segment == "uncontacted":
        where.append("stage IN ('new', 'qualified')")
    elif segment == "has_email":
        where.append("email != ''")

    if website_status:
        where.append("website_status = ?")
        params.append(website_status)
    if category:
        where.append("LOWER(category) = LOWER(?)")
        params.append(category)
    if vertical:
        where.append("vertical = ?")
        params.append(vertical)
    if country:
        where.append("LOWER(TRIM(country)) = LOWER(TRIM(?))")
        params.append(country)
    if city:
        clike = f"%{city}%"
        where.append("(LOWER(city) LIKE LOWER(?) OR LOWER(neighborhood) LIKE LOWER(?) OR LOWER(address) LIKE LOWER(?))")
        params.extend([clike, clike, clike])
    if has_phone:
        where.append("TRIM(COALESCE(phone, '')) != ''")
    if has_email:
        where.append("TRIM(COALESCE(email, '')) != ''")
    if stage:
        where.append("stage = ?")
        params.append(stage)
    if date:
        where.append("(first_seen_date = ? OR last_seen_date = ?)")
        params.extend([date, date])

    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    sort_map = {
        "score": "overall_score DESC, review_count DESC, id DESC",
        "newest": "id DESC",
        "recent": "last_seen_at DESC, id DESC",
        "saas": "saas_score DESC, overall_score DESC",
        "automation": "automation_score DESC, overall_score DESC",
        "reviews": "review_count DESC, overall_score DESC",
        "rating_low": "COALESCE(rating, 99) ASC, review_count DESC",
        "rating_high": "COALESCE(rating, 0) DESC, review_count DESC",
        "name": "name ASC",
    }
    order_sql = sort_map.get(sort, sort_map["score"])

    effective_fit = fit or (segment if segment in ("potential", "not_potential") else "")
    needs_post = bool(effective_fit or grade or need or exclusion or sort in ("fit", "intensity"))
    with _lock:
        conn = get_conn()
        try:
            if not needs_post:
                total = conn.execute(f"SELECT COUNT(*) FROM leads {where_sql}", params).fetchone()[0]
                rows = conn.execute(
                    f"SELECT * FROM leads {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                    params + [limit, offset],
                ).fetchall()
                return [row_to_lead(r) for r in rows], total
            rows = conn.execute(f"SELECT * FROM leads {where_sql} ORDER BY {order_sql}", params).fetchall()
        finally:
            conn.close()

    enriched = [row_to_lead(r) for r in rows]
    filtered = []
    for l in enriched:
        if effective_fit == "potential" and l["client_fit"] != "potential":
            continue
        if effective_fit == "not_potential" and l["client_fit"] != "not_potential":
            continue
        if effective_fit == "manual" and l["client_fit_source"] != "manual":
            continue
        if grade and l["client_fit_grade"] != grade:
            continue
        if need == "no_website" and l["website_status"] != "none":
            continue
        if need == "weak_website" and l["website_status"] not in ("none", "broken", "social_only", "outdated"):
            continue
        if need in ("broken", "social_only", "outdated") and l["website_status"] != need:
            continue
        if need == "saas" and not l["needs_saas"]:
            continue
        if need == "automation" and not l["needs_automation"]:
            continue
        if exclusion and l["exclusion_bucket"] != exclusion:
            continue
        filtered.append(l)
    if sort == "fit":
        g_ord = {"high": 0, "good": 1, "lookup": 2, "not_fit": 3}
        filtered.sort(key=lambda l: (g_ord.get(l["client_fit_grade"], 3), -l["client_fit_score"], -l["work_intensity"], -(l.get("review_count") or 0)))
    elif sort == "intensity":
        filtered.sort(key=lambda l: (-l["work_intensity"], -l["client_fit_score"], -(l.get("review_count") or 0)))
    return filtered[offset : offset + limit], len(filtered)


def get_stats(tz_name: str = "Asia/Kolkata") -> dict[str, Any]:
    today = local_today_str(tz_name)
    with _lock:
        conn = get_conn()
        try:
            def c(sql: str, params: tuple = ()) -> int:
                return int(conn.execute(sql, params).fetchone()[0] or 0)

            total = c("SELECT COUNT(*) FROM leads")
            no_web = c("SELECT COUNT(*) FROM leads WHERE website_status = 'none'")
            social_only = c("SELECT COUNT(*) FROM leads WHERE website_status = 'social_only'")
            broken_web = c("SELECT COUNT(*) FROM leads WHERE website_status = 'broken'")
            outdated_web = c("SELECT COUNT(*) FROM leads WHERE website_status = 'outdated'")
            active_web = c("SELECT COUNT(*) FROM leads WHERE website_status = 'active'")
            needs_saas = c("SELECT COUNT(*) FROM leads WHERE needs_saas = 1")
            needs_auto = c("SELECT COUNT(*) FROM leads WHERE needs_automation = 1")
            hot = c("SELECT COUNT(*) FROM leads WHERE tier = 'HOT'")
            warm = c("SELECT COUNT(*) FROM leads WHERE tier = 'WARM'")
            new_today = c("SELECT COUNT(*) FROM leads WHERE first_seen_date = ?", (today,))
            seen_today = c("SELECT COUNT(*) FROM leads WHERE last_seen_date = ?", (today,))
            with_phone = c("SELECT COUNT(*) FROM leads WHERE phone != ''")
            with_email = c("SELECT COUNT(*) FROM leads WHERE email != ''")
            contacted = c("SELECT COUNT(*) FROM leads WHERE stage IN ('contacted','replied','won')")

            avg_score = float(conn.execute("SELECT COALESCE(AVG(overall_score), 0) FROM leads").fetchone()[0])

            cat_rows = conn.execute(
                "SELECT CASE WHEN category = '' THEN 'Uncategorized' ELSE category END AS label, "
                "COUNT(*) AS cnt, "
                "SUM(CASE WHEN website_status = 'none' THEN 1 ELSE 0 END) AS no_web "
                "FROM leads GROUP BY label ORDER BY cnt DESC LIMIT 12"
            ).fetchall()

            city_rows = conn.execute(
                "SELECT DISTINCT city FROM leads WHERE city != '' ORDER BY city ASC LIMIT 300"
            ).fetchall()
            country_rows = conn.execute(
                "SELECT country, COUNT(*) AS count FROM leads WHERE TRIM(country) != '' GROUP BY country ORDER BY count DESC, country ASC LIMIT 200"
            ).fetchall()

            all_cats = conn.execute(
                "SELECT DISTINCT category FROM leads WHERE category != '' ORDER BY category ASC LIMIT 100"
            ).fetchall()

            daily_rows = conn.execute(
                """
                SELECT first_seen_date AS day,
                       COUNT(*) AS total,
                       SUM(CASE WHEN website_status = 'none' THEN 1 ELSE 0 END) AS no_website,
                       SUM(CASE WHEN needs_saas = 1 THEN 1 ELSE 0 END) AS needs_saas,
                       SUM(CASE WHEN needs_automation = 1 THEN 1 ELSE 0 END) AS needs_automation
                FROM leads
                GROUP BY first_seen_date
                ORDER BY first_seen_date DESC
                LIMIT 14
                """
            ).fetchall()

            total_runs = c("SELECT COUNT(*) FROM scan_runs")
            runs_today = c("SELECT COUNT(*) FROM scan_runs WHERE scan_date = ?", (today,))
            fit_rows = conn.execute(
                "SELECT id, name, category, city, neighborhood, website_status, website_domain, "
                "web_score, saas_score, automation_score, overall_score, needs_saas, needs_automation, "
                "needs_website, tier, rating, review_count, phone, email, open_status, stage, "
                "is_claimed, reviews_checked, owner_reply_rate, client_fit_override, client_fit_note FROM leads"
            ).fetchall()
            fit_summary = qualifier.summarize_fit([qualifier.enrich_lead_fit(dict(fr)) for fr in fit_rows])

            return {
                "potential_clients": fit_summary["potential"],
                "not_potential_clients": fit_summary["not_potential"],
                "potential_high": fit_summary["high"],
                "potential_reachable": fit_summary["reachable"],
                "potential_pitch_ready": fit_summary["pitch_ready"],
                "fit_manual_count": fit_summary["manual"],
                "fit_summary": fit_summary,
                "stage_counts": {r[0]: r[1] for r in conn.execute("SELECT stage, COUNT(*) FROM leads GROUP BY stage").fetchall()},
                "today": today,
                "timezone": tz_name,
                "total": total,
                "no_website": no_web,
                "social_only": social_only,
                "broken_website": broken_web,
                "outdated_website": outdated_web,
                "active_website": active_web,
                "weak_website": no_web + social_only + broken_web + outdated_web,
                "needs_saas": needs_saas,
                "needs_automation": needs_auto,
                "hot": hot,
                "warm": warm,
                "new_today": new_today,
                "seen_today": seen_today,
                "with_phone": with_phone,
                "with_email": with_email,
                "contacted": contacted,
                "avg_score": round(avg_score, 1),
                "total_runs": total_runs,
                "runs_today": runs_today,
                "by_category": [dict(r) for r in cat_rows],
                "countries": sorted(r["country"] for r in country_rows),
                "by_country": [dict(r) for r in country_rows],
                "cities": [r["city"] for r in city_rows],
                "categories": [r["category"] for r in all_cats],
                "daily_trend": list(reversed([dict(r) for r in daily_rows])),
                "db_size_kb": round(DB_PATH.stat().st_size / 1024, 1) if DB_PATH.exists() else 0,
            }
        finally:
            conn.close()


# ---- Schedules ----

def _row_to_schedule(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["niches"] = _safe_json(d.pop("niches_json", "[]"), [])
    raw_pids = _safe_json(d.pop("pack_ids_json", "[]"), [])
    d["pack_ids"] = [int(x) for x in raw_pids if str(x).isdigit()] if isinstance(raw_pids, list) else []
    pm = str(d.get("pack_mode") or "custom").strip().lower()
    d["pack_mode"] = pm if pm in ("all_enabled", "selected", "custom") else "custom"
    d["deep_scan"] = bool(d.get("deep_scan"))
    d["auto_report"] = bool(d.get("auto_report"))
    d["auto_notify"] = bool(d.get("auto_notify"))
    d["enabled"] = bool(d.get("enabled"))
    return d


def list_schedules() -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT * FROM schedules ORDER BY enabled DESC, run_time ASC, id ASC").fetchall()
            return [_row_to_schedule(r) for r in rows]
        finally:
            conn.close()


def get_schedule(sched_id: int) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            r = conn.execute("SELECT * FROM schedules WHERE id = ?", (sched_id,)).fetchone()
            return _row_to_schedule(r) if r else None
        finally:
            conn.close()


def create_schedule(data: dict[str, Any]) -> dict[str, Any]:
    niches = data.get("niches") or []
    if isinstance(niches, str):
        niches = [n.strip() for n in niches.split(",") if n.strip()]
    raw_pids = data.get("pack_ids") or []
    if isinstance(raw_pids, str):
        raw_pids = [x.strip() for x in raw_pids.split(",") if x.strip()]
    pack_ids = [int(x) for x in raw_pids if str(x).isdigit()]
    pack_mode = str(data.get("pack_mode") or ("selected" if pack_ids else "custom")).strip().lower()
    if pack_mode not in ("all_enabled", "selected", "custom"):
        pack_mode = "custom"
    now = utc_now_iso()
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute(
                """
                INSERT INTO schedules (
                    name, location, niches_json, pack_mode, pack_ids_json, radius_km, grid_size, max_per_sector,
                    deep_scan, run_time, days_of_week, auto_report, auto_notify, enabled, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(data.get("name") or "Daily Roam Mission").strip()[:120],
                    str(data.get("location") or "Ahmedabad, Gujarat").strip()[:160],
                    json.dumps(niches or ["Dental clinic"], ensure_ascii=False),
                    pack_mode,
                    json.dumps(pack_ids),
                    float(data.get("radius_km") or 6),
                    max(1, min(4, int(data.get("grid_size") or 2))),
                    max(3, min(60, int(data.get("max_per_sector") or 15))),
                    int(bool(data.get("deep_scan", False))),
                    str(data.get("run_time") or "08:30").strip()[:5],
                    str(data.get("days_of_week") or "mon,tue,wed,thu,fri,sat,sun").lower(),
                    int(bool(data.get("auto_report", True))),
                    int(bool(data.get("auto_notify", False))),
                    int(bool(data.get("enabled", True))),
                    now,
                ),
            )
            conn.commit()
            return get_schedule(cur.lastrowid)  # type: ignore
        finally:
            conn.close()


def update_schedule(sched_id: int, data: dict[str, Any]) -> dict[str, Any] | None:
    cur_sched = get_schedule(sched_id)
    if not cur_sched:
        return None
    niches = data.get("niches", cur_sched["niches"])
    if isinstance(niches, str):
        niches = [n.strip() for n in niches.split(",") if n.strip()]
    if "pack_ids" in data:
        raw_pids = data.get("pack_ids") or []
        if isinstance(raw_pids, str):
            raw_pids = [x.strip() for x in raw_pids.split(",") if x.strip()]
        pack_ids = [int(x) for x in raw_pids if str(x).isdigit()]
    else:
        pack_ids = cur_sched.get("pack_ids", [])
    pack_mode = str(data.get("pack_mode", cur_sched.get("pack_mode", "custom"))).strip().lower()
    if pack_mode not in ("all_enabled", "selected", "custom"):
        pack_mode = "custom"
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                UPDATE schedules SET
                    name = ?, location = ?, niches_json = ?, pack_mode = ?, pack_ids_json = ?, radius_km = ?,
                    grid_size = ?, max_per_sector = ?, deep_scan = ?,
                    run_time = ?, days_of_week = ?, auto_report = ?,
                    auto_notify = ?, enabled = ?
                WHERE id = ?
                """,
                (
                    str(data.get("name", cur_sched["name"])).strip()[:120],
                    str(data.get("location", cur_sched["location"])).strip()[:160],
                    json.dumps(niches, ensure_ascii=False),
                    pack_mode,
                    json.dumps(pack_ids),
                    float(data.get("radius_km", cur_sched["radius_km"])),
                    max(1, min(4, int(data.get("grid_size", cur_sched["grid_size"])))),
                    max(3, min(60, int(data.get("max_per_sector", cur_sched["max_per_sector"])))),
                    int(bool(data.get("deep_scan", cur_sched["deep_scan"]))),
                    str(data.get("run_time", cur_sched["run_time"])).strip()[:5],
                    str(data.get("days_of_week", cur_sched["days_of_week"])).lower(),
                    int(bool(data.get("auto_report", cur_sched["auto_report"]))),
                    int(bool(data.get("auto_notify", cur_sched["auto_notify"]))),
                    int(bool(data.get("enabled", cur_sched["enabled"]))),
                    sched_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_schedule(sched_id)


def mark_schedule_ran(sched_id: int, tz_name: str = "Asia/Kolkata") -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE schedules SET last_run_at = ?, last_run_date = ? WHERE id = ?",
                (utc_now_iso(), local_today_str(tz_name), sched_id),
            )
            conn.commit()
        finally:
            conn.close()


def delete_schedule(sched_id: int) -> bool:
    with _lock:
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM schedules WHERE id = ?", (sched_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# ---- Daily Reports ----

def _row_to_report(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    d["summary"] = _safe_json(d.pop("summary_json", "{}"), {})
    d["notified_channels"] = _safe_json(d.pop("notified_channels_json", "[]"), [])
    return d


def save_daily_report(
    report_date: str,
    tz_name: str,
    summary: dict[str, Any],
    markdown_text: str,
    html_path: str,
    xlsx_path: str,
    csv_path: str,
    notified_channels: list[str] | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT INTO daily_reports (
                    report_date, timezone, summary_json, markdown_text,
                    html_path, xlsx_path, csv_path, notified_channels_json, generated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(report_date) DO UPDATE SET
                    timezone = excluded.timezone,
                    summary_json = excluded.summary_json,
                    markdown_text = excluded.markdown_text,
                    html_path = excluded.html_path,
                    xlsx_path = excluded.xlsx_path,
                    csv_path = excluded.csv_path,
                    notified_channels_json = CASE
                        WHEN excluded.notified_channels_json != '[]' THEN excluded.notified_channels_json
                        ELSE daily_reports.notified_channels_json
                    END,
                    generated_at = excluded.generated_at
                """,
                (
                    report_date,
                    tz_name,
                    json.dumps(summary, ensure_ascii=False),
                    markdown_text,
                    html_path,
                    xlsx_path,
                    csv_path,
                    json.dumps(notified_channels or [], ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
            r = conn.execute(
                "SELECT * FROM daily_reports WHERE report_date = ?", (report_date,)
            ).fetchone()
            return _row_to_report(r)
        finally:
            conn.close()


def update_report_notified(report_date: str, channels: list[str]) -> None:
    with _lock:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE daily_reports SET notified_channels_json = ? WHERE report_date = ?",
                (json.dumps(sorted(set(channels)), ensure_ascii=False), report_date),
            )
            conn.commit()
        finally:
            conn.close()


def list_daily_reports(limit: int = 45) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM daily_reports ORDER BY report_date DESC LIMIT ?", (limit,)
            ).fetchall()
            return [_row_to_report(r) for r in rows]
        finally:
            conn.close()


def get_daily_report(report_date: str) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        try:
            r = conn.execute(
                "SELECT * FROM daily_reports WHERE report_date = ?", (report_date,)
            ).fetchone()
            return _row_to_report(r) if r else None
        finally:
            conn.close()


def get_runs_for_date(report_date: str) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM scan_runs WHERE scan_date = ? ORDER BY id DESC",
                (report_date,),
            ).fetchall()
            return [_row_to_run(r) for r in rows]
        finally:
            conn.close()
