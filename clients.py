#!/usr/bin/env python3
"""MapScout AI — CLI command to list, compare, export, and tag Potential vs. Not Potential clients.

Examples:
  python3 clients.py potential
  python3 clients.py potential --city Ahmedabad --need no-web --phone --limit 20
  python3 clients.py not-potential --reason chain
  python3 clients.py summary
  python3 clients.py why 89
  python3 clients.py mark 123 not --note "Not our target niche"
  python3 clients.py export potential --out potential-clients.csv
  python3 clients.py "/potential in maninagar no-web top 10"
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import database as db
import qualifier
import scheduler as sched_mod


def _load_leads() -> list[dict]:
    db.init_db()
    tz = db.get_setting("timezone", "Asia/Kolkata")
    leads, _ = db.query_leads(limit=5000, sort="score", tz_name=tz)
    return leads


def _mutate(lead_id: int, override: str, note: str | None) -> dict | None:
    return db.update_lead_crm(lead_id, client_fit_override=override, client_fit_note=note)


def _print_result(res: dict, fmt: str) -> None:
    if not res.get("ok"):
        print(f"Error: {res.get('message', 'Unknown error')}", file=sys.stderr)
        sys.exit(1)
    if fmt == "json":
        print(json.dumps({
            "command": res.get("command"),
            "title": res.get("title"),
            "total_matched": res.get("total_matched"),
            "summary": res.get("summary"),
            "items": res.get("items", []),
        }, ensure_ascii=False, indent=2))
    elif fmt == "md":
        print(res.get("markdown_list") or res.get("text_list") or "")
    elif fmt == "whatsapp":
        print(res.get("whatsapp_list") or res.get("text_list") or "")
    elif fmt == "csv":
        sys.stdout.buffer.write(sched_mod.leads_to_csv_bytes(res.get("items") or []))
    else:
        print(res.get("text_list") or res.get("message") or "")


def main() -> None:
    # Support shorthand: `python3 clients.py "/potential ahmedabad top 10"` or `python3 clients.py /potential`
    if len(sys.argv) >= 2 and sys.argv[1].startswith("/"):
        raw = " ".join(sys.argv[1:])
        res = qualifier.run_command(raw, _load_leads(), mutate_fn=_mutate)
        _print_result(res, "text")
        return

    parser = argparse.ArgumentParser(
        prog="clients.py",
        description="List, inspect, export, or tag Potential vs. Not Potential clients in MapScout AI.",
    )
    sub = parser.add_subparsers(dest="subcmd")

    def add_filter_args(p: argparse.ArgumentParser, default_limit: int = 50) -> None:
        p.add_argument("--city", default="", help="Filter by city or neighborhood (e.g. Ahmedabad, Maninagar, Dubai)")
        p.add_argument("--need", choices=["no-web", "weak-web", "broken", "social", "outdated", "saas", "auto"], default="", help="Filter by work need")
        p.add_argument("--niche", default="", help="Filter by niche/category (e.g. dental, salon, property)")
        p.add_argument("--grade", choices=["high", "good", "lookup"], default="", help="Filter potential grade")
        p.add_argument("--phone", action="store_true", help="Only leads with phone number")
        p.add_argument("--email", action="store_true", help="Only leads with email")
        p.add_argument("--reason", default="", help="Filter not-potential by exclusion reason (chain, digital-ready, building, ghost, low-urgency, manual)")
        p.add_argument("--sort", choices=["fit", "intensity", "score", "reviews", "newest", "name"], default="fit")
        p.add_argument("--limit", type=int, default=default_limit, help="Max results to print (default: 50)")
        p.add_argument("--all", action="store_true", help="Return all matching companies")
        p.add_argument("--format", choices=["text", "md", "whatsapp", "json", "csv"], default="text")

    add_filter_args(sub.add_parser("potential", aliases=["list", "p"], help="List potential clients"))
    add_filter_args(sub.add_parser("not-potential", aliases=["not", "np"], help="List not-potential clients with reasons"))
    add_filter_args(sub.add_parser("all", help="List all companies with qualification badges"))

    p_sum = sub.add_parser("summary", aliases=["compare", "stats"], help="Show Potential vs. Not Potential breakdown")
    p_sum.add_argument("--format", choices=["text", "json"], default="text")

    p_why = sub.add_parser("why", aliases=["inspect"], help="Explain why a specific lead is Potential or Not Potential")
    p_why.add_argument("id", help="Lead ID (e.g. 2 or #2)")
    p_why.add_argument("--format", choices=["text", "json"], default="text")

    p_mark = sub.add_parser("mark", aliases=["set"], help="Override a lead's fit status")
    p_mark.add_argument("id", help="Lead ID (e.g. 123 or #123)")
    p_mark.add_argument("status", choices=["potential", "not", "not-potential", "auto"])
    p_mark.add_argument("--note", default="", help="Optional reason note")

    p_exp = sub.add_parser("export", help="Export potential or not-potential clients to CSV/XLSX/JSON")
    p_exp.add_argument("scope", choices=["potential", "not-potential", "all"], default="potential", nargs="?")
    p_exp.add_argument("--city", default="")
    p_exp.add_argument("--need", default="")
    p_exp.add_argument("--phone", action="store_true")
    p_exp.add_argument("--format", choices=["csv", "xlsx", "json"], default="csv")
    p_exp.add_argument("--out", default="", help="Output file path (default: mapscout-<scope>.<ext>)")

    p_run = sub.add_parser("run", help="Run any slash or plain-English command")
    p_run.add_argument("command", nargs="+", help="Command string")
    p_run.add_argument("--format", choices=["text", "md", "whatsapp", "json", "csv"], default="text")

    sub.add_parser("help-commands", help="Show all supported slash commands")

    args = parser.parse_args()
    cmd_name = args.subcmd or "potential"

    if cmd_name == "help-commands":
        res = qualifier.run_command("/help", _load_leads())
        _print_result(res, "text")
        return

    if cmd_name in ("summary", "compare", "stats"):
        res = qualifier.run_command("/compare", _load_leads())
        _print_result(res, getattr(args, "format", "text"))
        return

    if cmd_name in ("why", "inspect"):
        lid = str(args.id).lstrip("#")
        res = qualifier.run_command(f"/why #{lid}", _load_leads())
        _print_result(res, args.format)
        return

    if cmd_name in ("mark", "set"):
        lid = str(args.id).lstrip("#")
        raw = f"/mark #{lid} {args.status}" + (f" {args.note}" if args.note else "")
        res = qualifier.run_command(raw, _load_leads(), mutate_fn=_mutate)
        _print_result(res, "text")
        return

    if cmd_name == "run":
        raw = " ".join(args.command)
        res = qualifier.run_command(raw, _load_leads(), mutate_fn=_mutate)
        _print_result(res, args.format)
        return

    if cmd_name == "export":
        parts = [f"/{args.scope}", "all"]
        if args.city:
            parts.append(f"in {args.city}")
        if args.need:
            parts.append(args.need)
        if args.phone:
            parts.append("with-phone")
        res = qualifier.run_command(" ".join(parts), _load_leads())
        items = res.get("items") or []
        out_path = Path(args.out) if args.out else Path(f"mapscout-{args.scope}.{args.format}")
        if args.format == "xlsx":
            out_path.write_bytes(sched_mod.build_excel_bytes(items, res.get("title") or "MapScout Clients"))
        elif args.format == "json":
            out_path.write_text(json.dumps({"title": res.get("title"), "count": len(items), "leads": items}, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            out_path.write_bytes(sched_mod.leads_to_csv_bytes(items))
        print(f"Exported {len(items)} companies ({res.get('title')}) -> {out_path.resolve()}")
        return

    # potential / not-potential / all
    scope = "/potential" if cmd_name in ("potential", "list", "p") else ("/not-potential" if cmd_name in ("not-potential", "not", "np") else "/all")
    parts = [scope]
    if getattr(args, "grade", ""):
        parts.append(args.grade)
    if getattr(args, "need", ""):
        parts.append(args.need)
    if getattr(args, "niche", ""):
        parts.append(f"niche:{args.niche}")
    if getattr(args, "city", ""):
        parts.append(f"in {args.city}")
    if getattr(args, "phone", False):
        parts.append("with-phone")
    if getattr(args, "email", False):
        parts.append("with-email")
    if getattr(args, "reason", ""):
        parts.append(f"reason:{args.reason}")
    parts.append(f"sort:{getattr(args, 'sort', 'fit')}")
    if getattr(args, "all", False):
        parts.append("limit 1000")
    else:
        parts.append(f"limit {getattr(args, 'limit', 50)}")
    res = qualifier.run_command(" ".join(parts), _load_leads())
    _print_result(res, getattr(args, "format", "text"))


if __name__ == "__main__":
    main()
