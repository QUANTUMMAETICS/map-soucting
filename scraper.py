"""Google Maps multi-sector live roaming engine (Playwright + optional Places API / SerpAPI)."""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import math
import os
import re
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote_plus

import httpx

import analyzer
import database as db
import security

_COORD_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))

# Auto-detect sandbox Playwright browsers when running locally without env override
if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH") and Path("/opt/playwright/browsers").exists():
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "/opt/playwright/browsers"

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

CITY_FALLBACKS: dict[str, tuple[float, float]] = {
    "ahmedabad": (23.0225, 72.5714),
    "mumbai": (19.0760, 72.8777),
    "navi mumbai": (19.0330, 73.0297),
    "thane": (19.2183, 72.9781),
    "delhi": (28.6139, 77.2090),
    "new delhi": (28.6139, 77.2090),
    "noida": (28.5355, 77.3910),
    "gurgaon": (28.4595, 77.0266),
    "gurugram": (28.4595, 77.0266),
    "bengaluru": (12.9716, 77.5946),
    "bangalore": (12.9716, 77.5946),
    "hyderabad": (17.3850, 78.4867),
    "pune": (18.5204, 73.8567),
    "surat": (21.1702, 72.8311),
    "vadodara": (22.3072, 73.1812),
    "rajkot": (22.3039, 70.8022),
    "gandhinagar": (23.2156, 72.6369),
    "chennai": (13.0827, 80.2707),
    "kolkata": (22.5726, 88.3639),
    "jaipur": (26.9124, 75.7873),
    "indore": (22.7196, 75.8577),
    "chandigarh": (30.7333, 76.7794),
    "lucknow": (26.8467, 80.9462),
    "kochi": (9.9312, 76.2673),
    "gujarat": (23.0225, 72.5714),
    "dubai": (25.2048, 55.2708),
    "abu dhabi": (24.4539, 54.3773),
    "london": (51.5074, -0.1278),
    "manchester": (53.4808, -2.2426),
    "new york": (40.7128, -74.0060),
    "california": (34.0522, -118.2437),
    "los angeles": (34.0522, -118.2437),
    "san francisco": (37.7749, -122.4194),
    "san diego": (32.7157, -117.1611),
    "san jose": (37.3382, -121.8863),
    "sacramento": (38.5816, -121.4944),
    "oakland": (37.8044, -122.2712),
    "irvine": (33.6846, -117.8265),
    "anaheim": (33.8366, -117.9143),
    "santa monica": (34.0195, -118.4912),
    "fresno": (36.7378, -119.7871),
    "long beach": (33.7701, -118.1937),
    "pasadena": (34.1478, -118.1445),
    "texas": (29.7604, -95.3698),
    "houston": (29.7604, -95.3698),
    "dallas": (32.7767, -96.7970),
    "austin": (30.2672, -97.7431),
    "florida": (25.7617, -80.1918),
    "miami": (25.7617, -80.1918),
    "orlando": (28.5383, -81.3792),
    "chicago": (41.8781, -87.6298),
    "seattle": (47.6062, -122.3321),
    "boston": (42.3601, -71.0589),
    "atlanta": (33.7490, -84.3880),
    "denver": (39.7392, -104.9903),
    "phoenix": (33.4484, -112.0740),
    "las vegas": (36.1699, -115.1398),
    "toronto": (43.6532, -79.3832),
    "vancouver": (49.2827, -123.1207),
    "singapore": (1.3521, 103.8198),
    "sydney": (-33.8688, 151.2093),
    "melbourne": (-37.8136, 144.9631),
}

_STATE_METRO_NAMES: dict[str, str] = {
    "california": "Los Angeles, California, USA",
    "texas": "Houston, Texas, USA",
    "florida": "Miami, Florida, USA",
    "gujarat": "Ahmedabad, Gujarat, India",
}


async def geocode_location(location: str) -> tuple[float, float, str]:
    """Resolve a city/address string (or direct 'lat, lng' pin) to (lat, lng, display_name)."""
    loc = (location or "Ahmedabad, Gujarat").strip()
    m_coord = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", loc)
    if m_coord:
        lat, lng = float(m_coord.group(1)), float(m_coord.group(2))
        if -90 <= lat <= 90 and -180 <= lng <= 180:
            return lat, lng, f"Pinned Sector ({lat:.4f}, {lng:.4f})"

    # Prefer major metro center when user enters a bare state name (e.g. "California, USA")
    low = re.sub(r"\s+", " ", loc.lower()).strip()
    primary = low.split(",")[0].strip()
    if primary in _STATE_METRO_NAMES:
        lat, lng = CITY_FALLBACKS[primary]
        return lat, lng, _STATE_METRO_NAMES[primary]

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(
                "https://nominatim.openstreetmap.org/search",
                params={"q": loc, "format": "json", "limit": 1},
                headers={"User-Agent": "MapScoutAgent/1.0 (local prospecting tool)"},
            )
            if r.status_code == 200:
                arr = r.json()
                if arr:
                    item = arr[0]
                    return float(item["lat"]), float(item["lon"]), item.get("display_name", loc)
    except Exception:
        pass

    # Exact substring match against known cities/states
    for key in sorted(CITY_FALLBACKS.keys(), key=len, reverse=True):
        if key in low:
            lat, lng = CITY_FALLBACKS[key]
            return lat, lng, _STATE_METRO_NAMES.get(key, key.title())

    # Fuzzy typo match (e.g. "califrina,usa" -> "california", "ahmadabad" -> "ahmedabad")
    candidates = [primary, low]
    for cand in candidates:
        if len(cand) < 4:
            continue
        matches = difflib.get_close_matches(cand, CITY_FALLBACKS.keys(), n=1, cutoff=0.72)
        if matches:
            key = matches[0]
            lat, lng = CITY_FALLBACKS[key]
            return lat, lng, _STATE_METRO_NAMES.get(key, key.title())

    raise ValueError(
        f"Could not locate '{loc}'. Check spelling (e.g. 'Los Angeles, California' or 'Ahmedabad, Gujarat') or click the map to drop a pin."
    )


def build_roam_grid(
    center_lat: float,
    center_lng: float,
    radius_km: float,
    grid_size: int,
    niches: list[str],
) -> list[dict[str, Any]]:
    """Generate a 2D roaming grid of (lat, lng) sectors paired with target niches."""
    g = max(1, min(4, int(grid_size)))
    r_km = max(1.0, min(50.0, float(radius_km)))
    lat_deg_per_km = 1.0 / 110.574
    lng_deg_per_km = 1.0 / max(15.0, 111.320 * math.cos(math.radians(center_lat)))

    # Spread sector centers inside radius
    if g == 1:
        offsets = [0.0]
        sector_radius_m = int(r_km * 1000)
    else:
        span_km = r_km * 0.72
        offsets = [-span_km + (2 * span_km) * (i / (g - 1)) for i in range(g)]
        sector_radius_m = int((r_km / g) * 1150)

    def compass(ri: int, ci: int) -> str:
        if g == 1:
            return "Center"
        v = "N" if ri < g / 2 - 0.35 else ("S" if ri > g / 2 - 0.65 else "")
        h = "W" if ci < g / 2 - 0.35 else ("E" if ci > g / 2 - 0.65 else "")
        if g == 3:
            v = ["N", "", "S"][ri]
            h = ["W", "", "E"][ci]
        elif g == 2:
            v = ["N", "S"][ri]
            h = ["W", "E"][ci]
        return (v + h) or "Center"

    coords: list[tuple[str, float, float]] = []
    # Reverse rows so ri=0 is North (+lat)
    for ri, dy_km in enumerate(reversed(offsets)):
        # Snake pattern so the radar visibly roams smoothly across the map!
        cols = list(enumerate(offsets))
        if ri % 2 == 1:
            cols.reverse()
        for ci, dx_km in cols:
            slat = round(center_lat + dy_km * lat_deg_per_km, 5)
            slng = round(center_lng + dx_km * lng_deg_per_km, 5)
            lbl = f"{compass(ri, ci)} · Z{ri + 1}{ci + 1}"
            coords.append((lbl, slat, slng))

    sectors: list[dict[str, Any]] = []
    clean_niches = [n.strip() for n in niches if n and n.strip()] or ["Dental clinic"]
    for niche in clean_niches:
        for lbl, slat, slng in coords:
            sectors.append({
                "label": lbl,
                "niche": niche,
                "lat": slat,
                "lng": slng,
                "radius_m": sector_radius_m,
            })
    return sectors


def _parse_int(text: str) -> int:
    if not text:
        return 0
    m = re.search(r"[\d,]+", text.replace(".", ""))
    if not m:
        return 0
    try:
        return int(m.group(0).replace(",", ""))
    except Exception:
        return 0


def _parse_float(text: str) -> float | None:
    if not text:
        return None
    m = re.search(r"\d+(?:\.\d+)?", text.replace(",", "."))
    if not m:
        return None
    try:
        v = float(m.group(0))
        return v if 0 <= v <= 5.0 else None
    except Exception:
        return None


def _extract_place_id(href: str) -> str:
    if not href:
        return ""
    m = re.search(r"!1s(0x[0-9a-fA-F]+:0x[0-9a-fA-F]+)", href)
    if m:
        return m.group(1)
    m2 = re.search(r"19s(ChI[A-Za-z0-9_-]+)", href)
    if m2:
        return m2.group(1)
    return ""


def _extract_coords(href: str) -> tuple[float | None, float | None]:
    if not href:
        return None, None
    m = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", href)
    if m:
        return float(m.group(1)), float(m.group(2))
    return None, None


def _make_dedupe_key(place_id: str, name: str, address: str, phone: str) -> str:
    if place_id:
        return f"pid:{place_id}"
    norm = re.sub(r"[^a-z0-9]+", "", f"{name}|{phone or address[:40]}".lower())
    return "hash:" + hashlib.sha1(norm.encode("utf-8")).hexdigest()[:20]


_GENERIC_HOOD_RE = re.compile(
    r"^(road|rd|street|st|lane|ln|marg|extension|ext|extn|circle|cir|cross\s*road|cross\s*rd|"
    r"brts|highway|hwy|avenue|ave|phase\s*\d*|sector|block|india|gujarat|near|opp\.?|nr\.?|behind|beside)$",
    re.I,
)
_NOISE_PREFIX_RE = re.compile(
    r"^(floor|flr|shop|office|plot|no\.?|near|opp\.?|0pp\.?|nr\.?|behind|beside|opposite|above|below|"
    r"ground|first|second|third|gf|ff|sf|tf|house|flat|bldg|building|tower|complex|chambers|plaza|\d)",
    re.I,
)
_COORD_LOC_RE = re.compile(r"^\s*-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?\s*$")


def _clean_hood_token(raw: str) -> str:
    s = re.sub(r"\s+", " ", (raw or "").strip(" ,.-/"))
    if not s or len(s) < 3 or len(s) > 38:
        return ""
    if _GENERIC_HOOD_RE.match(s) or _NOISE_PREFIX_RE.match(s):
        return ""
    if re.search(r"\d{4,}", s):
        return ""
    # Strip trailing generic road/circle/BRTS words when a real locality precedes them
    s = re.sub(r"\s+(?:cross\s+road|cross\s+rd|brts|road|rd\.?|circle|cir\.?)$", "", s, flags=re.I).strip()
    if not s or len(s) < 3 or _GENERIC_HOOD_RE.match(s):
        return ""
    if s.lower() == "university":
        return "University Area"
    if s.lower() == "s g" or s.lower() == "sg":
        return "SG Highway"
    # Title-case all-lowercase or all-uppercase tokens (preserve acronyms like C.T.M / SG / Bopal)
    if s.islower() or (s.isupper() and "." not in s and len(s) > 4):
        s = " ".join(w.capitalize() if len(w) > 2 else w.upper() for w in s.split())
    return s


def _extract_city_neighborhood(address: str, fallback_location: str) -> tuple[str, str]:
    city = ""
    if fallback_location and not _COORD_LOC_RE.match(fallback_location):
        city = fallback_location.split(",")[0].strip()
    neighborhood = ""
    if not address:
        return city or "Tracked Area", neighborhood
    parts = [p.strip() for p in address.split(",") if p.strip()]
    if len(parts) >= 4:
        # e.g. "..., Navrangpura, Ahmedabad, Gujarat 380009, India"
        cand_city = re.sub(r"\d+", "", parts[-3]).strip()
        if cand_city and len(cand_city) < 40 and not _GENERIC_HOOD_RE.match(cand_city):
            city = cand_city
        # Walk backwards from parts[-4] skipping generic tokens / shop numbers / "near..."
        for idx in range(len(parts) - 4, -1, -1):
            cleaned = _clean_hood_token(parts[idx])
            if cleaned and cleaned.lower() != city.lower():
                neighborhood = cleaned
                break
    elif len(parts) == 3:
        cand_city = re.sub(r"\d+", "", parts[1]).strip()
        if cand_city:
            city = cand_city
        neighborhood = _clean_hood_token(parts[0])
    return city or "Tracked Area", neighborhood


def _clean_aria_prefix(val: str | None, prefix: str) -> str:
    if not val:
        return ""
    s = val.strip()
    if s.lower().startswith(prefix.lower()):
        s = s[len(prefix):].strip()
    return s


def _zoom_for_radius_m(radius_m: int) -> int:
    if radius_m <= 1200:
        return 15
    if radius_m <= 3000:
        return 14
    if radius_m <= 7000:
        return 13
    if radius_m <= 15000:
        return 12
    return 11


class RoamManager:
    """Manages active scan execution, live SSE emission, and cancellation."""

    def __init__(self, emit: EventCallback):
        self.emit = emit
        self.active_run_id: int | None = None
        self._cancel_event = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def status_dict(self) -> dict[str, Any]:
        run = db.get_scan_run(self.active_run_id, include_sectors=True) if self.active_run_id else None
        return {
            "running": self.is_running,
            "active_run_id": self.active_run_id if self.is_running else None,
            "active_run": run if self.is_running else None,
        }

    async def log(self, message: str, level: str = "info", run_id: int | None = None, meta: dict[str, Any] | None = None) -> None:
        entry = db.add_log(message, level=level, run_id=run_id, meta=meta)
        await self.emit("log", entry)

    async def start_scan(
        self,
        location: str,
        niches: list[str] | str | None = None,
        radius_km: float = 5.0,
        grid_size: int = 2,
        max_per_sector: int = 12,
        deep_scan: bool = False,
        mission_name: str | None = None,
        schedule_id: int | None = None,
        auto_report: bool = False,
        auto_notify: bool = False,
        pack_ids: list[int] | str | None = None,
        pack_mode: str | None = None,
        source_kind: str = "manual",
    ) -> dict[str, Any]:
        async with self._lock:
            if self.is_running:
                raise RuntimeError("A Google Maps roaming scan is already running. Stop it first or wait for completion.")
            self._cancel_event.clear()
            location = security.CONTROL_CHARS_RE.sub(" ", str(location or "")).strip()[:140]
            if not location:
                raise ValueError("Location is required.")
            radius_km = security.safe_float(radius_km, 5.0, min_val=0.5, max_val=50.0)
            grid_size = security.safe_int(grid_size, 2, min_val=1, max_val=6)
            max_per_sector = security.safe_int(max_per_sector, 12, min_val=1, max_val=40)
            if mission_name is not None:
                mission_name = security.CONTROL_CHARS_RE.sub(" ", str(mission_name)).strip()[:120] or None
            if isinstance(niches, list):
                niches = [security.CONTROL_CHARS_RE.sub(" ", str(n)).strip()[:80] for n in niches if str(n).strip()][:25]
            elif isinstance(niches, str):
                niches = [security.CONTROL_CHARS_RE.sub(" ", n).strip()[:80] for n in niches.split(",") if n.strip()][:25]
            import crm_store
            settings = db.get_settings(mask_secrets=False)
            tz_name = settings.get("timezone", "Asia/Kolkata")
            data_source = settings.get("data_source", "playwright")
            resolved_niches, pack_label, pack_notes = crm_store.resolve_scan_niches(
                niches,
                pack_ids=pack_ids,
                pack_mode=pack_mode,
                source_kind="schedule" if schedule_id is not None else source_kind,
            )
            clean_niches = resolved_niches[:25] or ["Dental clinic"]
            if mission_name:
                m_name = mission_name
            elif pack_label and pack_label != "Quick Packs":
                m_name = f"[{pack_label}] · {location}"
            else:
                m_name = f"{', '.join(clean_niches[:2])}{' +' + str(len(clean_niches)-2) if len(clean_niches)>2 else ''} · {location}"

            run = db.create_scan_run(
                mission_name=m_name[:140],
                location=location,
                niches=clean_niches,
                radius_km=float(radius_km),
                grid_size=max(1, min(4, int(grid_size))),
                max_per_sector=max(3, min(50, int(max_per_sector))),
                deep_scan=bool(deep_scan),
                data_source=data_source,
                schedule_id=schedule_id,
                tz_name=tz_name,
            )
            self.active_run_id = run["id"]
            self._task = asyncio.create_task(
                self._execute_run(
                    run, settings, auto_report=auto_report, auto_notify=auto_notify,
                    pack_label=pack_label, pack_notes=pack_notes,
                )
            )
            return run

    async def stop_scan(self) -> bool:
        if not self.is_running:
            return False
        self._cancel_event.set()
        await self.log("Stop signal received — finishing current business cleanly...", "warn", self.active_run_id)
        return True

    async def _execute_run(
        self,
        run: dict[str, Any],
        settings: dict[str, str],
        auto_report: bool = False,
        auto_notify: bool = False,
        pack_label: str = "",
        pack_notes: list[str] | None = None,
    ) -> None:
        import crm_store
        run_id = run["id"]
        tz_name = settings.get("timezone", "Asia/Kolkata")
        data_source = settings.get("data_source", "playwright")
        strict_pack = settings.get("strict_pack_match", "true") == "true"
        sender = {
            "sender_name": settings.get("sender_name", "Alex"),
            "sender_company": settings.get("sender_company", "GrowthLab Automation"),
        }
        counters = {
            "total": 0, "new": 0, "no_web": 0, "saas": 0, "auto": 0, "hot": 0,
            "skipped_offpack": 0, "skipped_far": 0,
        }
        seen_keys: set[str] = set()
        audit_sem = asyncio.Semaphore(5)

        try:
            focus_tag = f", pack focus: {pack_label or 'ON'}" if strict_pack else ""
            await self.log(
                f"Launching roam mission \"{run['mission_name']}\" ({run['grid_size']}×{run['grid_size']} grid, {run['radius_km']} km radius, source: {data_source}{focus_tag})",
                "info", run_id,
            )
            for pn in (pack_notes or []):
                await self.log(pn, "warn", run_id)
            clat, clng, display = await geocode_location(run["location"])
            db.update_scan_run(run_id, center_lat=clat, center_lng=clng)
            await self.log(f"Locked target center: {display.split(',')[0]} ({clat:.4f}, {clng:.4f})", "info", run_id)

            raw_sectors = build_roam_grid(clat, clng, run["radius_km"], run["grid_size"], run["niches"])
            sectors = db.create_scan_sectors(run_id, raw_sectors)
            run_with_sectors = db.get_scan_run(run_id, include_sectors=True)
            await self.emit("scan_started", run_with_sectors or run)

            async def process_raw_place(raw: dict[str, Any], niche: str) -> None:
                if self._cancel_event.is_set():
                    return
                name = (raw.get("name") or "").strip()
                if not name:
                    return
                pid = raw.get("place_id") or ""
                dkey = _make_dedupe_key(pid, name, raw.get("address", ""), raw.get("phone", ""))
                if dkey in seen_keys:
                    return
                seen_keys.add(dkey)

                # Guard against stray results far outside the target scan area
                rlat, rlng = raw.get("lat"), raw.get("lng")
                if rlat is not None and rlng is not None:
                    try:
                        max_dist_km = max(float(run.get("radius_km") or 6) * 3.0, 25.0)
                        if _haversine_km(clat, clng, float(rlat), float(rlng)) > max_dist_km:
                            counters["skipped_far"] += 1
                            return
                    except Exception:
                        pass

                # Strict Quick Pack relevance filter: drop off-pack businesses before website audit
                if strict_pack and not crm_store.lead_matches_niche(name, raw.get("category") or "", niche, run.get("niches") or []):
                    counters["skipped_offpack"] += 1
                    return

                city, hood = _extract_city_neighborhood(raw.get("address", ""), run["location"])
                country = db.infer_country(raw.get("address", ""), city, raw.get("phone", ""), fallback_location=run["location"])
                city = db.clean_city_for_country(city, raw.get("address", ""), country)
                base_lead = {
                    "dedupe_key": dkey,
                    "place_id": pid or None,
                    "name": name,
                    "category": raw.get("category") or niche,
                    "search_niche": niche,
                    "country": country,
                    "city": city,
                    "neighborhood": hood,
                    "address": raw.get("address", ""),
                    "phone": raw.get("phone", ""),
                    "lat": raw.get("lat"),
                    "lng": raw.get("lng"),
                    "rating": raw.get("rating"),
                    "review_count": int(raw.get("review_count") or 0),
                    "price_level": raw.get("price_level", ""),
                    "open_status": raw.get("open_status", ""),
                    "hours_text": raw.get("hours_text", ""),
                    "is_claimed": raw.get("is_claimed", True),
                    "has_maps_booking": raw.get("has_maps_booking", False),
                    "google_maps_url": raw.get("google_maps_url", ""),
                    "source": raw.get("source", "google_maps"),
                    "reviews_checked": raw.get("reviews_checked", 0),
                    "reviews_replied": raw.get("reviews_replied", 0),
                    "owner_reply_rate": raw.get("owner_reply_rate"),
                    "review_snippets": raw.get("review_snippets", []),
                }

                # Live website audit
                async with audit_sem:
                    audit = await analyzer.audit_website(raw.get("website_raw", ""))
                base_lead.update(audit)
                enriched = analyzer.score_and_enrich_lead(base_lead, sender=sender)
                saved, is_new = db.upsert_lead(enriched, run_id=run_id, tz_name=tz_name)

                counters["total"] += 1
                if is_new:
                    counters["new"] += 1
                if saved["website_status"] == "none":
                    counters["no_web"] += 1
                if saved["needs_saas"]:
                    counters["saas"] += 1
                if saved["needs_automation"]:
                    counters["auto"] += 1
                if saved["tier"] == "HOT":
                    counters["hot"] += 1

                db.update_scan_run(
                    run_id,
                    total_found=counters["total"],
                    new_found=counters["new"],
                    no_website_found=counters["no_web"],
                    needs_saas_found=counters["saas"],
                    needs_automation_found=counters["auto"],
                    hot_found=counters["hot"],
                )

                flags = []
                if saved["website_status"] == "none":
                    flags.append("NO WEBSITE")
                elif saved["website_status"] in ("social_only", "broken"):
                    flags.append(saved["website_status"].replace("_", " ").upper())
                if saved["needs_saas"]:
                    flags.append(f"SaaS {saved['saas_score']}")
                if saved["needs_automation"]:
                    flags.append(f"Auto {saved['automation_score']}")
                lvl = "signal" if (saved["tier"] == "HOT" or saved["website_status"] == "none") else "info"
                tag_str = " · ".join(flags) if flags else f"Score {saved['overall_score']}"
                await self.log(
                    f"{'NEW' if is_new else 'UPD'} {saved['name'][:46]} ({saved['category'][:24]}) — {tag_str}",
                    lvl, run_id, {"lead_id": saved["id"], "tier": saved["tier"]},
                )
                await self.emit("lead_discovered", {
                    "lead": saved,
                    "is_new": is_new,
                    "run_id": run_id,
                    "counters": dict(counters),
                })

            if data_source == "google_places" and settings.get("google_places_api_key"):
                await self._roam_google_places(run, sectors, settings["google_places_api_key"], process_raw_place)
            elif data_source == "serpapi" and settings.get("serpapi_key"):
                await self._roam_serpapi(run, sectors, settings["serpapi_key"], process_raw_place)
            else:
                if data_source != "playwright":
                    await self.log(f"{data_source} key missing — falling back to live Playwright Google Maps roamer.", "warn", run_id)
                await self._roam_playwright(run, sectors, seen_keys, process_raw_place)

            final_status = "stopped" if self._cancel_event.is_set() else "completed"
            finished = db.update_scan_run(
                run_id,
                status=final_status,
                finished_at=db.utc_now_iso(),
            )
            if run.get("schedule_id") and final_status == "completed":
                db.mark_schedule_ran(run["schedule_id"], tz_name=tz_name)

            skip_parts = []
            if counters["skipped_offpack"]:
                skip_parts.append(f"{counters['skipped_offpack']} off-pack")
            if counters["skipped_far"]:
                skip_parts.append(f"{counters['skipped_far']} out-of-area")
            skip_note = f" — filtered out {', '.join(skip_parts)}" if skip_parts else ""
            await self.log(
                f"Roam {final_status}: {counters['total']} companies ({counters['new']} new, {counters['no_web']} no website, {counters['saas']} need SaaS, {counters['auto']} need automation, {counters['hot']} HOT){skip_note}.",
                "success" if final_status == "completed" else "warn",
                run_id,
            )
            await self.emit("scan_completed", finished or {"id": run_id, "status": final_status})

            if auto_report and counters["total"] >= 0:
                try:
                    import scheduler as sched_mod
                    rep = await sched_mod.generate_daily_report(tz_name=tz_name, notify=auto_notify, emit=self.emit)
                    await self.log(f"Daily digest updated for {rep['report_date']}.", "success", run_id)
                except Exception as re_err:
                    await self.log(f"Daily report generation note: {re_err}", "warn", run_id)

        except Exception as exc:
            err_msg = str(exc)[:400]
            finished = db.update_scan_run(
                run_id, status="failed", error_message=err_msg, finished_at=db.utc_now_iso()
            )
            await self.log(f"Roam failed: {err_msg}", "error", run_id)
            await self.emit("scan_completed", finished or {"id": run_id, "status": "failed"})
        finally:
            if self.active_run_id == run_id:
                self.active_run_id = None

    async def _roam_playwright(
        self,
        run: dict[str, Any],
        sectors: list[dict[str, Any]],
        seen_keys: set[str],
        on_place: Callable[[dict[str, Any], str], Awaitable[None]],
    ) -> None:
        from playwright.async_api import async_playwright

        run_id = run["id"]
        max_per = int(run["max_per_sector"])
        deep_scan = bool(run["deep_scan"])

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-gpu",
                    "--disable-extensions",
                    "--disable-background-networking",
                    "--renderer-process-limit=2",
                ],
            )
            context = await browser.new_context(
                locale="en-US",
                viewport={"width": 1280, "height": 900},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
            )
            page = await context.new_page()
            # Block heavy binary assets for fast roaming
            await page.route(
                "**/*.{png,jpg,jpeg,gif,webp,woff,woff2,mp4,webm,svg}",
                lambda route: route.abort(),
            )
            # Also block Google Maps map tile imagery
            await page.route("**/maps/vt**", lambda route: route.abort())

            consent_handled = False
            try:
                for idx, sector in enumerate(sectors):
                    if self._cancel_event.is_set():
                        break
                    db.update_scan_sector(sector["id"], "scanning")
                    await self.emit("sector_started", {
                        "run_id": run_id,
                        "sector": {**sector, "status": "scanning"},
                        "sectors_done": idx,
                        "sectors_total": len(sectors),
                    })
                    await self.log(
                        f"Roaming [{idx + 1}/{len(sectors)}] {sector['label']} · \"{sector['niche']}\" @ {sector['lat']:.4f}, {sector['lng']:.4f}",
                        "info", run_id,
                    )

                    found_in_sector = 0
                    try:
                        zoom = _zoom_for_radius_m(sector["radius_m"])
                        # For multi-sector grids or raw coordinate pins, drop the location token so Google Maps centers on @lat,lng
                        if int(run.get("grid_size", 1)) > 1 or _COORD_RE.match(str(run.get("location") or "")):
                            q_str = sector["niche"]
                        else:
                            q_str = f"{sector['niche']} {run['location'].split(',')[0]}"
                        url = f"https://www.google.com/maps/search/{quote_plus(q_str)}/@{sector['lat']},{sector['lng']},{zoom}z?hl=en"
                        await page.goto(url, timeout=28000, wait_until="domcontentloaded")

                        if not consent_handled:
                            try:
                                btn = page.locator("button:has-text('Accept all'), button:has-text('Reject all')").first
                                if await btn.count() > 0:
                                    await btn.click(timeout=2500)
                                    await page.wait_for_timeout(1200)
                            except Exception:
                                pass
                            consent_handled = True

                        # Wait for feed OR single place
                        has_feed = False
                        try:
                            await page.wait_for_selector("div[role='feed']", timeout=12000)
                            has_feed = True
                        except Exception:
                            await page.wait_for_timeout(2000)

                        if has_feed:
                            feed = page.locator("div[role='feed']").first
                            prev_count = 0
                            stagnant = 0
                            scroll_limit = min(14, max(3, (max_per // 5) + 2))
                            for _ in range(scroll_limit):
                                if self._cancel_event.is_set():
                                    break
                                cur_count = await page.locator("div[role='feed'] a[href*='/maps/place/']").count()
                                if cur_count >= max_per + 6:
                                    break
                                if cur_count == prev_count:
                                    stagnant += 1
                                    if stagnant >= 2:
                                        break
                                else:
                                    stagnant = 0
                                    prev_count = cur_count
                                try:
                                    await feed.evaluate("el => el.scrollTop = el.scrollHeight")
                                except Exception:
                                    break
                                await page.wait_for_timeout(1100)
                                # Stop if "reached the end"
                                try:
                                    end_cnt = await page.locator("span.HlvSq").count()
                                    if end_cnt > 0:
                                        break
                                except Exception:
                                    pass

                            cards = page.locator("div[role='feed'] a[href*='/maps/place/']")
                            total_cards = await cards.count()
                            await self.log(
                                f"Sector {sector['label']}: spotted {total_cards} listings for \"{sector['niche']}\" — inspecting up to {max_per}...",
                                "info", run_id,
                            )

                            audit_tasks: list[asyncio.Task] = []
                            inspected = 0
                            for ci in range(total_cards):
                                if self._cancel_event.is_set() or inspected >= max_per:
                                    break
                                try:
                                    card = cards.nth(ci)
                                    href = (await card.get_attribute("href")) or ""
                                    aria_name = (await card.get_attribute("aria-label")) or ""
                                    if not aria_name or not href:
                                        continue
                                    pid = _extract_place_id(href)
                                    if pid and f"pid:{pid}" in seen_keys:
                                        continue

                                    # Fast check from card snippet
                                    parent_text = ""
                                    try:
                                        parent_text = await card.locator("..").inner_text(timeout=1500)
                                    except Exception:
                                        pass
                                    card_has_booking = bool(
                                        re.search(r"book online|reserve|order online|appointment", parent_text, re.I)
                                    )
                                    open_status = ""
                                    ms = re.search(r"(Open 24 hours|Open\s*·[^·\n]+|Closed\s*·[^·\n]+|Temporarily closed|Permanently closed)", parent_text)
                                    if ms:
                                        open_status = ms.group(1).strip()
                                    if "permanently closed" in open_status.lower():
                                        continue

                                    # Click card to load detail pane
                                    await card.scroll_into_view_if_needed(timeout=2000)
                                    await card.click(timeout=3500)
                                    try:
                                        await page.wait_for_function(
                                            "(expected) => { const h = document.querySelector('h1.DUwDvf'); return h && h.textContent && h.textContent.trim().length > 0 && h.textContent.toLowerCase().includes(expected); }",
                                            arg=aria_name[:12].lower(),
                                            timeout=4000,
                                        )
                                    except Exception:
                                        await page.wait_for_timeout(1200)
                                    await page.wait_for_timeout(250)

                                    detail = await self._scrape_detail_pane(
                                        page, aria_name, href, open_status, card_has_booking, deep_scan
                                    )
                                    if not detail:
                                        continue
                                    inspected += 1
                                    found_in_sector += 1
                                    audit_tasks.append(asyncio.create_task(on_place(detail, sector["niche"])))
                                except Exception:
                                    continue

                            if audit_tasks:
                                results = await asyncio.gather(*audit_tasks, return_exceptions=True)
                                for res in results:
                                    if isinstance(res, Exception):
                                        await self.log(f"Audit task warning: {str(res)[:160]}", "warn", run_id)

                        db.update_scan_sector(sector["id"], "done", found_count=found_in_sector)
                    except Exception as sec_err:
                        db.update_scan_sector(sector["id"], "failed", found_count=found_in_sector)
                        await self.log(f"Sector {sector['label']} warning: {str(sec_err)[:160]}", "warn", run_id)

                    db.update_scan_run(run_id, sectors_done=idx + 1)
                    await self.emit("sector_completed", {
                        "run_id": run_id,
                        "sector": {**sector, "status": "done", "found_count": found_in_sector},
                        "sectors_done": idx + 1,
                        "sectors_total": len(sectors),
                    })
            finally:
                await context.close()
                await browser.close()

    async def _scrape_detail_pane(
        self,
        page: Any,
        fallback_name: str,
        href: str,
        open_status: str,
        card_has_booking: bool,
        deep_scan: bool,
    ) -> dict[str, Any] | None:
        async def safe_text(sel: str) -> str:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    return (await loc.inner_text(timeout=1200)).strip()
            except Exception:
                pass
            return ""

        async def safe_attr(sel: str, attr: str) -> str:
            try:
                loc = page.locator(sel).first
                if await loc.count() > 0:
                    return (await loc.get_attribute(attr, timeout=1200)) or ""
            except Exception:
                pass
            return ""

        name = await safe_text("h1.DUwDvf") or fallback_name
        if not name:
            return None
        category = await safe_text("button.DkEaL")
        rating_str = await safe_text("div.F7nice span[aria-hidden='true']")
        reviews_aria = await safe_attr("div.F7nice span[aria-label*='review']", "aria-label")
        if not reviews_aria:
            reviews_aria = await safe_text("div.F7nice span:has-text('(')")
        website_raw = await safe_attr("a[data-item-id='authority']", "href")
        phone_aria = await safe_attr("button[data-item-id^='phone:tel:']", "aria-label")
        phone = _clean_aria_prefix(phone_aria, "Phone:")
        addr_aria = await safe_attr("button[data-item-id='address']", "aria-label")
        address = _clean_aria_prefix(addr_aria, "Address:")
        price_level = await safe_text("span[aria-label^='Price:']")
        hours_aria = await safe_attr("div.t39EBf, button[data-item-id='oh']", "aria-label")

        # Claim status (if "Claim this business" link appears, it is unclaimed!)
        unclaimed = 0
        try:
            unclaimed = await page.locator("a:has-text('Claim this business'), button:has-text('Claim this business')").count()
        except Exception:
            pass

        booking_btn = 0
        try:
            booking_btn = await page.locator(
                "a[data-item-id='action:3'], a[aria-label*='Book'], a[aria-label*='Appointment'], a[aria-label*='Reserve'], a[aria-label*='Order']"
            ).count()
        except Exception:
            pass

        lat, lng = _extract_coords(href)
        pid = _extract_place_id(href)
        review_count = _parse_int(reviews_aria)
        rating = _parse_float(rating_str)

        # Optional deep review check (owner reply rate + pain snippets)
        reviews_checked = 0
        reviews_replied = 0
        owner_reply_rate = None
        review_snippets: list[dict[str, Any]] = []
        if deep_scan and review_count >= 3:
            try:
                rev_tab = page.locator("button[role='tab'][aria-label*='Reviews']").first
                if await rev_tab.count() > 0:
                    await rev_tab.click(timeout=2000)
                    await page.wait_for_timeout(1200)
                    rev_cards = page.locator("div.jftiEf")
                    rc = min(5, await rev_cards.count())
                    for ri in range(rc):
                        rcard = rev_cards.nth(ri)
                        rtxt = ""
                        try:
                            tloc = rcard.locator("span.wiI7pd").first
                            if await tloc.count() > 0:
                                rtxt = (await tloc.inner_text(timeout=700)).strip()[:340]
                        except Exception:
                            pass
                        stars_aria = ""
                        try:
                            sloc = rcard.locator("span.kvMYJc").first
                            if await sloc.count() > 0:
                                stars_aria = (await sloc.get_attribute("aria-label", timeout=500)) or ""
                        except Exception:
                            pass
                        author = ""
                        try:
                            aloc = rcard.locator("div.d4r55").first
                            if await aloc.count() > 0:
                                author = (await aloc.inner_text(timeout=500)).strip()[:50]
                        except Exception:
                            pass
                        has_reply = False
                        try:
                            has_reply = (await rcard.locator("div.CDe7pd, :scope span:has-text('Response from the owner')").count()) > 0
                        except Exception:
                            pass
                        reviews_checked += 1
                        if has_reply:
                            reviews_replied += 1
                        if rtxt:
                            review_snippets.append({
                                "author": author,
                                "rating": _parse_float(stars_aria),
                                "text": rtxt,
                                "owner_replied": has_reply,
                            })
                    if reviews_checked > 0:
                        owner_reply_rate = round(reviews_replied / reviews_checked, 2)
                    # Return to Overview tab for stability
                    ov_tab = page.locator("button[role='tab'][aria-label*='Overview']").first
                    if await ov_tab.count() > 0:
                        await ov_tab.click(timeout=1500)
            except Exception:
                pass

        return {
            "place_id": pid,
            "name": name,
            "category": category,
            "rating": rating,
            "review_count": review_count,
            "website_raw": website_raw,
            "phone": phone,
            "address": address,
            "price_level": price_level[:12],
            "open_status": open_status[:60],
            "hours_text": (hours_aria or "")[:240],
            "is_claimed": unclaimed == 0,
            "has_maps_booking": bool(card_has_booking or booking_btn > 0),
            "lat": lat,
            "lng": lng,
            "google_maps_url": href[:500],
            "source": "google_maps_playwright",
            "reviews_checked": reviews_checked,
            "reviews_replied": reviews_replied,
            "owner_reply_rate": owner_reply_rate,
            "review_snippets": review_snippets,
        }

    async def _roam_google_places(
        self,
        run: dict[str, Any],
        sectors: list[dict[str, Any]],
        api_key: str,
        on_place: Callable[[dict[str, Any], str], Awaitable[None]],
    ) -> None:
        """Optional official Google Places API (New) text search adapter."""
        run_id = run["id"]
        max_per = min(20, int(run["max_per_sector"]))
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": (
                "places.id,places.displayName,places.primaryTypeDisplayName,"
                "places.formattedAddress,places.internationalPhoneNumber,"
                "places.websiteUri,places.rating,places.userRatingCount,"
                "places.location,places.googleMapsUri,places.businessStatus,"
                "places.currentOpeningHours.openNow"
            ),
        }
        async with httpx.AsyncClient(timeout=18.0) as client:
            for idx, sector in enumerate(sectors):
                if self._cancel_event.is_set():
                    break
                db.update_scan_sector(sector["id"], "scanning")
                await self.emit("sector_started", {"run_id": run_id, "sector": {**sector, "status": "scanning"}, "sectors_done": idx, "sectors_total": len(sectors)})
                found = 0
                try:
                    payload = {
                        "textQuery": f"{sector['niche']} in {run['location']}",
                        "maxResultCount": max_per,
                        "locationBias": {
                            "circle": {
                                "center": {"latitude": sector["lat"], "longitude": sector["lng"]},
                                "radius": float(min(50000, sector["radius_m"])),
                            }
                        },
                    }
                    r = await client.post("https://places.googleapis.com/v1/places:searchText", headers=headers, json=payload)
                    r.raise_for_status()
                    places = r.json().get("places", [])
                    tasks = []
                    for pl in places:
                        if pl.get("businessStatus") == "CLOSED_PERMANENTLY":
                            continue
                        loc = pl.get("location") or {}
                        raw = {
                            "place_id": pl.get("id", ""),
                            "name": (pl.get("displayName") or {}).get("text", ""),
                            "category": (pl.get("primaryTypeDisplayName") or {}).get("text", sector["niche"]),
                            "rating": pl.get("rating"),
                            "review_count": pl.get("userRatingCount") or 0,
                            "website_raw": pl.get("websiteUri") or "",
                            "phone": pl.get("internationalPhoneNumber") or "",
                            "address": pl.get("formattedAddress") or "",
                            "lat": loc.get("latitude"),
                            "lng": loc.get("longitude"),
                            "google_maps_url": pl.get("googleMapsUri") or "",
                            "open_status": "Open" if (pl.get("currentOpeningHours") or {}).get("openNow") else "",
                            "source": "google_places_api",
                        }
                        found += 1
                        tasks.append(asyncio.create_task(on_place(raw, sector["niche"])))
                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)
                    db.update_scan_sector(sector["id"], "done", found_count=found)
                except Exception as exc:
                    db.update_scan_sector(sector["id"], "failed", found_count=found)
                    await self.log(f"Places API error in {sector['label']}: {str(exc)[:180]}", "error", run_id)
                db.update_scan_run(run_id, sectors_done=idx + 1)
                await self.emit("sector_completed", {"run_id": run_id, "sector": {**sector, "status": "done", "found_count": found}, "sectors_done": idx + 1, "sectors_total": len(sectors)})

    async def _roam_serpapi(
        self,
        run: dict[str, Any],
        sectors: list[dict[str, Any]],
        api_key: str,
        on_place: Callable[[dict[str, Any], str], Awaitable[None]],
    ) -> None:
        """Optional SerpAPI Google Maps adapter."""
        run_id = run["id"]
        max_per = int(run["max_per_sector"])
        async with httpx.AsyncClient(timeout=20.0) as client:
            for idx, sector in enumerate(sectors):
                if self._cancel_event.is_set():
                    break
                db.update_scan_sector(sector["id"], "scanning")
                await self.emit("sector_started", {"run_id": run_id, "sector": {**sector, "status": "scanning"}, "sectors_done": idx, "sectors_total": len(sectors)})
                found = 0
                try:
                    zoom = _zoom_for_radius_m(sector["radius_m"])
                    r = await client.get(
                        "https://serpapi.com/search.json",
                        params={
                            "engine": "google_maps",
                            "q": sector["niche"],
                            "ll": f"@{sector['lat']},{sector['lng']},{zoom}z",
                            "type": "search",
                            "hl": "en",
                            "api_key": api_key,
                        },
                    )
                    r.raise_for_status()
                    results = r.json().get("local_results", [])[:max_per]
                    tasks = []
                    for item in results:
                        gps = item.get("gps_coordinates") or {}
                        raw = {
                            "place_id": item.get("place_id") or item.get("data_id") or "",
                            "name": item.get("title", ""),
                            "category": item.get("type") or sector["niche"],
                            "rating": item.get("rating"),
                            "review_count": item.get("reviews") or 0,
                            "website_raw": item.get("website") or "",
                            "phone": item.get("phone") or "",
                            "address": item.get("address") or "",
                            "lat": gps.get("latitude"),
                            "lng": gps.get("longitude"),
                            "open_status": item.get("open_state") or "",
                            "is_claimed": not bool(item.get("unclaimed_listing")),
                            "google_maps_url": item.get("place_id_search") or f"https://www.google.com/maps/search/?api=1&query={quote_plus(item.get('title',''))}",
                            "source": "serpapi",
                        }
                        found += 1
                        tasks.append(asyncio.create_task(on_place(raw, sector["niche"])))
                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)
                    db.update_scan_sector(sector["id"], "done", found_count=found)
                except Exception as exc:
                    db.update_scan_sector(sector["id"], "failed", found_count=found)
                    await self.log(f"SerpAPI error in {sector['label']}: {str(exc)[:180]}", "error", run_id)
                db.update_scan_run(run_id, sectors_done=idx + 1)
                await self.emit("sector_completed", {"run_id": run_id, "sector": {**sector, "status": "done", "found_count": found}, "sectors_done": idx + 1, "sectors_total": len(sectors)})
