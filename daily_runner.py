#!/usr/bin/env python3
"""Standalone CLI runner for cron, VPS, or GitHub Actions daily execution.

Examples:
  python3 daily_runner.py --run-schedules
  python3 daily_runner.py --location "Ahmedabad, Gujarat" --niches "Dental clinic,Gym" --grid 2 --radius 6 --max 12
  python3 daily_runner.py --report-only --notify
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import database as db
import scheduler as sched_mod
import scraper


async def print_event(event: str, data: dict[str, Any]) -> None:
    if event == "log":
        lvl = str(data.get("level", "info")).upper().ljust(7)
        print(f"[{lvl}] {data.get('message', '')}", flush=True)
    elif event == "scan_completed":
        print(
            f"=== SCAN {str(data.get('status','')).upper()}: "
            f"total={data.get('total_found',0)} new={data.get('new_found',0)} "
            f"no_web={data.get('no_website_found',0)} saas={data.get('needs_saas_found',0)} "
            f"auto={data.get('needs_automation_found',0)} hot={data.get('hot_found',0)} ===",
            flush=True,
        )


async def run_one(roam: scraper.RoamManager, **kwargs: Any) -> None:
    await roam.start_scan(**kwargs)
    while roam.is_running:
        await asyncio.sleep(1.0)


async def main() -> None:
    parser = argparse.ArgumentParser(description="MapScout AI Daily Google Maps Roamer CLI")
    parser.add_argument("--run-schedules", action="store_true", help="Run all enabled schedules scheduled for today")
    parser.add_argument("--all-enabled", action="store_true", help="Run all enabled schedules regardless of weekday")
    parser.add_argument("--location", type=str, default="", help="One-off location (e.g. 'Ahmedabad, Gujarat')")
    parser.add_argument("--niches", type=str, default="", help="Comma-separated niches")
    parser.add_argument("--radius", type=float, default=6.0, help="Radius in km")
    parser.add_argument("--grid", type=int, default=2, help="Grid size (1-4)")
    parser.add_argument("--max", type=int, default=12, help="Max businesses per sector")
    parser.add_argument("--deep", action="store_true", help="Also inspect recent reviews & owner reply rate")
    parser.add_argument("--report-only", action="store_true", help="Only compile today's daily report")
    parser.add_argument("--notify", action="store_true", help="Send digest to enabled notification channels")
    args = parser.parse_args()

    db.init_db()
    settings = db.get_settings(mask_secrets=False)
    tz_name = settings.get("timezone", "Asia/Kolkata")
    roam = scraper.RoamManager(emit=print_event)

    if not args.report_only:
        if args.location and args.niches:
            niches = [n.strip() for n in args.niches.split(",") if n.strip()]
            await run_one(
                roam,
                location=args.location,
                niches=niches,
                radius_km=args.radius,
                grid_size=args.grid,
                max_per_sector=args.max,
                deep_scan=args.deep,
                auto_report=False,
                auto_notify=False,
            )
        elif args.run_schedules or args.all_enabled:
            try:
                tz = ZoneInfo(tz_name)
            except Exception:
                tz = ZoneInfo("UTC")
            wd = sched_mod.WEEKDAY_MAP[datetime.now(tz).weekday()]
            schedules = [s for s in db.list_schedules() if s["enabled"]]
            for s in schedules:
                days = {d.strip().lower()[:3] for d in s["days_of_week"].split(",") if d.strip()}
                if not args.all_enabled and wd not in days:
                    continue
                print(f"\n>>> Running mission: {s['name']} ({s['location']})", flush=True)
                await run_one(
                    roam,
                    location=s["location"],
                    niches=s["niches"],
                    radius_km=s["radius_km"],
                    grid_size=s["grid_size"],
                    max_per_sector=s["max_per_sector"],
                    deep_scan=s["deep_scan"],
                    mission_name=f"[CLI Daily] {s['name']}",
                    schedule_id=s["id"],
                    auto_report=False,
                    auto_notify=False,
                    pack_ids=s.get("pack_ids"),
                    pack_mode=s.get("pack_mode"),
                    source_kind="schedule",
                )
        else:
            parser.print_help()
            return

    rep = await sched_mod.generate_daily_report(tz_name=tz_name, notify=args.notify, emit=print_event)
    print(f"\nDaily report saved for {rep['report_date']}:", flush=True)
    print(f"  HTML : {rep['html_path']}", flush=True)
    print(f"  XLSX : {rep['xlsx_path']}", flush=True)
    print(f"  CSV  : {rep['csv_path']}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
