"""Daily digest compiler (HTML, Markdown, Excel, CSV), multi-channel notifier, and async scheduler."""

from __future__ import annotations

import asyncio
import csv
import html
import io
import re
import smtplib
import ssl
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

import httpx
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import analyzer
import database as db
import security

EventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

WEEKDAY_MAP = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

EXPORT_COLUMNS = [
    ("ID", "id"),
    ("Company Name", "name"),
    ("Category", "category"),
    ("Client Fit", "_fit_label"),
    ("Fit Grade", "client_fit_grade"),
    ("Fit Score", "client_fit_score"),
    ("Fit Source", "client_fit_source"),
    ("Work Intensity", "work_intensity"),
    ("Fit Verdict / Why", "fit_summary"),
    ("Recommended Offer", "recommended_offer"),
    ("Tier", "tier"),
    ("Overall Score", "overall_score"),
    ("SaaS Score", "saas_score"),
    ("Automation Score", "automation_score"),
    ("Website Status", "website_status"),
    ("Website URL", "website_url"),
    ("Phone", "phone"),
    ("Email", "email"),
    ("Rating", "rating"),
    ("Reviews", "review_count"),
    ("Needs SaaS", "needs_saas"),
    ("Needs Automation", "needs_automation"),
    ("Primary Pitch Angle", "primary_angle"),
    ("Top SaaS Opportunity", "_top_saas"),
    ("Top Automation Opportunity", "_top_auto"),
    ("Key Signals", "_signals"),
    ("Website Issues", "_issues"),
    ("Country", "country"),
    ("City", "city"),
    ("Neighborhood", "neighborhood"),
    ("Address", "address"),
    ("CMS", "cms_detected"),
    ("Stage", "stage"),
    ("Deal Value", "deal_value"),
    ("Decision Maker", "decision_maker"),
    ("Next Follow-up", "next_followup_at"),
    ("Tags", "_tags"),
    ("Google Maps URL", "google_maps_url"),
    ("Email Subject", "_email_subj"),
    ("Email Body", "_email_body"),
    ("WhatsApp Pitch", "_wa_pitch"),
    ("First Seen Date", "first_seen_date"),
]


def _extract_col(lead: dict[str, Any], key: str) -> Any:
    if key == "_tags":
        return ", ".join(lead.get("tags") or [])
    if key == "_fit_label":
        return "Potential Client" if lead.get("client_fit") == "potential" else "Not Potential"
    if key == "_top_saas":
        opps = lead.get("saas_opportunities") or []
        return opps[0].get("title", "") if opps else ""
    if key == "_top_auto":
        opps = lead.get("automation_opportunities") or []
        return opps[0].get("title", "") if opps else ""
    if key == "_signals":
        return ", ".join(lead.get("signals") or [])
    if key == "_issues":
        return "; ".join(lead.get("website_issues") or [])
    if key == "_email_subj":
        return (lead.get("outreach") or {}).get("email_subject", "")
    if key == "_email_body":
        return (lead.get("outreach") or {}).get("email_body", "")
    if key == "_wa_pitch":
        return (lead.get("outreach") or {}).get("whatsapp", "")
    val = lead.get(key)
    if isinstance(val, bool):
        return "Yes" if val else "No"
    return "" if val is None else val


def _write_safe_xl_cell(ws: Any, row: int, col: int, value: Any) -> Any:
    safe_val = security.sanitize_spreadsheet_cell(value)
    c = ws.cell(row=row, column=col, value=safe_val)
    if isinstance(safe_val, str) and safe_val.startswith("'") and isinstance(value, str) and safe_val != value:
        c.data_type = "s"
    return c


def leads_to_csv_bytes(leads: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([security.sanitize_spreadsheet_cell(label) for label, _ in EXPORT_COLUMNS])
    for lead in leads:
        writer.writerow([security.sanitize_spreadsheet_cell(_extract_col(lead, k)) for _, k in EXPORT_COLUMNS])
    return buf.getvalue().encode("utf-8-sig")


def build_excel_bytes(
    leads: list[dict[str, Any]],
    title: str = "MapScout Daily Lead Digest",
    summary: dict[str, Any] | None = None,
) -> bytes:
    wb = Workbook()
    # Styles
    hdr_fill = PatternFill("solid", fgColor="141413")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    accent_fill = PatternFill("solid", fgColor="F4F4F1")
    hot_fill = PatternFill("solid", fgColor="FEE2E2")
    saas_fill = PatternFill("solid", fgColor="E0E7FF")
    auto_fill = PatternFill("solid", fgColor="FEF3C7")

    # Summary sheet
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum["A1"] = security.sanitize_spreadsheet_cell(title)
    ws_sum["A1"].font = Font(name="Calibri", size=16, bold=True, color="141413")
    ws_sum["A2"] = f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    ws_sum["A2"].font = Font(name="Calibri", size=10, color="666660")

    s = summary or {}
    pot_leads = [l for l in leads if l.get("client_fit") == "potential"]
    not_pot_leads = [l for l in leads if l.get("client_fit") != "potential"]
    no_web = [l for l in leads if l.get("website_status") == "none"]
    weak_web = [l for l in leads if l.get("website_status") in ("none", "social_only", "broken", "outdated")]
    saas = [l for l in leads if l.get("needs_saas")]
    auto = [l for l in leads if l.get("needs_automation")]
    hot = [l for l in leads if l.get("tier") == "HOT"]
    pot_fill = PatternFill("solid", fgColor="DCFCE7")
    not_fill = PatternFill("solid", fgColor="F1F5F9")

    metrics = [
        ("Total Companies Included", len(leads)),
        ("Potential Clients", len(pot_leads)),
        ("Not Potential Clients", len(not_pot_leads)),
        ("No Website (Direct Build)", len(no_web)),
        ("Weak / Social / Broken Website", len(weak_web)),
        ("Needs SaaS", len(saas)),
        ("Needs Automation / AI", len(auto)),
        ("HOT Tier (Score 76+)", len(hot)),
        ("With Phone Number", sum(1 for l in leads if l.get("phone"))),
        ("With Public Email", sum(1 for l in leads if l.get("email"))),
    ]
    if s.get("new_today") is not None:
        metrics.insert(1, ("New Companies Found Today", s["new_today"]))

    ws_sum["A4"] = "Metric"
    ws_sum["B4"] = "Count"
    for cell in (ws_sum["A4"], ws_sum["B4"]):
        cell.fill = hdr_fill
        cell.font = hdr_font
    for i, (m_label, m_val) in enumerate(metrics, start=5):
        ws_sum[f"A{i}"] = m_label
        ws_sum[f"B{i}"] = m_val
        ws_sum[f"A{i}"].fill = accent_fill
        ws_sum[f"B{i}"].font = Font(bold=True)
    ws_sum.column_dimensions["A"].width = 34
    ws_sum.column_dimensions["B"].width = 16

    def write_sheet(sheet_name: str, rows: list[dict[str, Any]], tab_color: str) -> None:
        ws = wb.create_sheet(title=sheet_name[:31])
        ws.sheet_properties.tabColor = tab_color
        ws.freeze_panes = "C2"
        for ci, (label, _) in enumerate(EXPORT_COLUMNS, start=1):
            c = ws.cell(row=1, column=ci, value=label)
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(vertical="center", horizontal="left")
        for ri, lead in enumerate(rows, start=2):
            for ci, (_, k) in enumerate(EXPORT_COLUMNS, start=1):
                val = _extract_col(lead, k)
                c = _write_safe_xl_cell(ws, ri, ci, val)
                c.alignment = Alignment(vertical="top", wrap_text=(k in ("_email_body", "_wa_pitch", "_issues")))
                if k == "_fit_label":
                    c.fill = pot_fill if val == "Potential Client" else not_fill
                elif k == "website_status" and val == "none":
                    c.fill = hot_fill
                elif k == "saas_score" and isinstance(val, (int, float)) and val >= 58:
                    c.fill = saas_fill
                elif k == "automation_score" and isinstance(val, (int, float)) and val >= 58:
                    c.fill = auto_fill
        width_by_key = {
            "id": 6, "name": 30, "category": 22, "_fit_label": 16, "client_fit_grade": 11,
            "client_fit_score": 10, "client_fit_source": 10, "work_intensity": 13,
            "fit_summary": 36, "recommended_offer": 28, "tier": 9, "overall_score": 12,
            "saas_score": 11, "automation_score": 14, "website_status": 14, "website_url": 28,
            "phone": 18, "email": 24, "primary_angle": 28, "_top_saas": 30, "_top_auto": 30,
            "_signals": 28, "_issues": 32, "address": 34, "_email_subj": 28,
            "_email_body": 44, "_wa_pitch": 42,
        }
        for ci, (_, k) in enumerate(EXPORT_COLUMNS, start=1):
            ws.column_dimensions[get_column_letter(ci)].width = width_by_key.get(k, 15)

    write_sheet("Potential Clients", sorted(pot_leads, key=lambda x: (-int(x.get("client_fit_score") or 0), -int(x.get("overall_score") or 0))), "16A34A")
    write_sheet("Not Potential", not_pot_leads, "64748B")
    write_sheet("All Leads", leads, "141413")
    write_sheet("No Website", no_web, "DC2626")
    write_sheet("Needs SaaS", sorted(saas, key=lambda x: x.get("saas_score", 0), reverse=True), "4F46E5")
    write_sheet("Needs Automation", sorted(auto, key=lambda x: x.get("automation_score", 0), reverse=True), "D97706")

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()



def _safe_sheet_title(raw: str, used: set[str]) -> str:
    cleaned = re.sub(r"[\[\]:*?/\\]+", " ", str(raw or "Group")).strip().strip("'")
    cleaned = re.sub(r"\s+", " ", cleaned) or "Group"
    base = cleaned[:31]
    cand = base
    n = 2
    while cand.lower() in used:
        suf = f" ({n})"
        cand = f"{base[:31 - len(suf)]}{suf}"
        n += 1
    used.add(cand.lower())
    return cand


def build_organized_csv_bytes(
    groups: list[dict[str, Any]],
    leads_by_id: dict[int, dict[str, Any]],
    group_label: str = "Group",
    sub_group_label: str = "",
) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    prefix_hdr = [security.sanitize_spreadsheet_cell(group_label or "Group")] + ([security.sanitize_spreadsheet_cell(sub_group_label)] if sub_group_label else [])
    writer.writerow(prefix_hdr + [security.sanitize_spreadsheet_cell(label) for label, _ in EXPORT_COLUMNS])
    for g in groups:
        gname = str(g.get("name") or "Other")
        sgname = str(g.get("sub_group") or "")
        for lid in g.get("ids") or []:
            if not str(lid).isdigit():
                continue
            lead = leads_by_id.get(int(lid))
            if not lead:
                continue
            prefix_vals = [security.sanitize_spreadsheet_cell(gname)] + ([security.sanitize_spreadsheet_cell(sgname)] if sub_group_label else [])
            writer.writerow(prefix_vals + [security.sanitize_spreadsheet_cell(_extract_col(lead, k)) for _, k in EXPORT_COLUMNS])
    return buf.getvalue().encode("utf-8-sig")


def build_organized_excel_bytes(
    groups: list[dict[str, Any]],
    leads_by_id: dict[int, dict[str, Any]],
    title: str = "MapScout Organized Leads",
    group_label: str = "Group",
    sub_group_label: str = "",
    settings: dict[str, str] | None = None,
) -> bytes:
    import crm_store

    wb = Workbook()
    hdr_fill = PatternFill("solid", fgColor="0F172A")
    hdr_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    tot_fill = PatternFill("solid", fgColor="E2E8F0")
    tot_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    pot_fill = PatternFill("solid", fgColor="DCFCE7")
    not_fill = PatternFill("solid", fgColor="F1F5F9")
    hot_fill = PatternFill("solid", fgColor="FEE2E2")
    saas_fill = PatternFill("solid", fgColor="E0E7FF")
    auto_fill = PatternFill("solid", fgColor="FEF3C7")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")

    st_map = settings if settings is not None else db.get_settings(mask_secrets=False)
    cur_sym = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£", "AED": "AED "}.get(st_map.get("currency", "INR"), "")
    has_sub = bool(sub_group_label)

    # Collapse groups into ordered rows with resolved leads
    resolved_rows: list[tuple[str, str, str, list[dict[str, Any]]]] = []
    seen_total = 0
    for g in groups:
        gname = str(g.get("name") or "Other").strip() or "Other"
        sgname = str(g.get("sub_group") or "").strip()
        raw_c = re.sub(r"[^0-9A-Fa-f]", "", str(g.get("color") or ""))
        color = raw_c[:6] if len(raw_c) >= 6 else "06B6D4"
        g_leads = [leads_by_id[int(lid)] for lid in (g.get("ids") or []) if str(lid).isdigit() and int(lid) in leads_by_id]
        if g_leads:
            resolved_rows.append((gname, sgname, color, g_leads))
            seen_total += len(g_leads)

    # Sheet 1: Summary
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum.sheet_properties.tabColor = "06B6D4"
    ws_sum["A1"] = security.sanitize_spreadsheet_cell(title)
    ws_sum["A1"].font = Font(name="Calibri", size=15, bold=True, color="0F172A")
    sub_desc = f" → {sub_group_label}" if has_sub else ""
    ws_sum["A2"] = f"Organized by {group_label}{sub_desc} · {seen_total} leads across {len(resolved_rows)} bucket(s) · Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    ws_sum["A2"].font = Font(name="Calibri", size=10, color="475569")

    sum_headers = [group_label or "Group"]
    if has_sub:
        sum_headers.append(sub_group_label)
    sum_headers += ["Leads", "% Share", "Potential", "No Website", "Needs SaaS", "Needs Auto", "HOT", "Avg Score", "With Phone", "With Email", f"Est. Value ({cur_sym.strip() or 'Val'})"]

    for ci, h in enumerate(sum_headers, start=1):
        c = _write_safe_xl_cell(ws_sum, 4, ci, h)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(vertical="center", horizontal="left" if ci <= (2 if has_sub else 1) else "right")

    totals = {"n": 0, "pot": 0, "nw": 0, "saas": 0, "auto": 0, "hot": 0, "score": 0, "ph": 0, "em": 0, "val": 0.0}
    for idx, (gname, sgname, _, g_leads) in enumerate(resolved_rows, start=5):
        n = len(g_leads)
        pot = sum(1 for l in g_leads if l.get("client_fit") == "potential")
        nw = sum(1 for l in g_leads if l.get("website_status") == "none")
        saas = sum(1 for l in g_leads if l.get("needs_saas"))
        auto = sum(1 for l in g_leads if l.get("needs_automation"))
        hot = sum(1 for l in g_leads if l.get("tier") == "HOT")
        sc_sum = sum(int(l.get("overall_score") or 0) for l in g_leads)
        avg_sc = round(sc_sum / n, 1) if n else 0
        ph = sum(1 for l in g_leads if (l.get("phone") or "").strip())
        em = sum(1 for l in g_leads if (l.get("email") or "").strip())
        val = sum(crm_store.estimate_deal_value(l, st_map) for l in g_leads)
        pct = f"{(n * 100.0 / seen_total):.1f}%" if seen_total else "0%"

        totals["n"] += n; totals["pot"] += pot; totals["nw"] += nw; totals["saas"] += saas
        totals["auto"] += auto; totals["hot"] += hot; totals["score"] += sc_sum
        totals["ph"] += ph; totals["em"] += em; totals["val"] += val

        vals: list[Any] = [gname]
        if has_sub:
            vals.append(sgname or "—")
        vals += [n, pct, pot, nw, saas, auto, hot, avg_sc, ph, em, round(val)]
        for ci, v in enumerate(vals, start=1):
            c = _write_safe_xl_cell(ws_sum, idx, ci, v)
            if idx % 2 == 0:
                c.fill = zebra_fill
            if ci > (2 if has_sub else 1):
                c.alignment = Alignment(horizontal="right")

    tr = 5 + len(resolved_rows)
    tvals: list[Any] = ["TOTAL"] + ([""] if has_sub else []) + [
        totals["n"], "100%" if seen_total else "0%", totals["pot"], totals["nw"],
        totals["saas"], totals["auto"], totals["hot"],
        round(totals["score"] / totals["n"], 1) if totals["n"] else 0,
        totals["ph"], totals["em"], round(totals["val"]),
    ]
    for ci, v in enumerate(tvals, start=1):
        c = ws_sum.cell(row=tr, column=ci, value=v)
        c.fill = tot_fill
        c.font = tot_font
        if ci > (2 if has_sub else 1):
            c.alignment = Alignment(horizontal="right")

    ws_sum.freeze_panes = "A5"
    ws_sum.column_dimensions["A"].width = 28
    if has_sub:
        ws_sum.column_dimensions["B"].width = 22
    for ci in range((3 if has_sub else 2), len(sum_headers) + 1):
        ws_sum.column_dimensions[get_column_letter(ci)].width = 14 if ci < len(sum_headers) else 18

    # Group by top-level group name for individual worksheet tabs (max 40 tabs; rest roll into Other Groups)
    by_top: dict[str, dict[str, Any]] = {}
    top_order: list[str] = []
    for gname, sgname, color, g_leads in resolved_rows:
        if gname not in by_top:
            by_top[gname] = {"color": color, "items": []}
            top_order.append(gname)
        for l in g_leads:
            by_top[gname]["items"].append((gname, sgname, l))

    width_by_key = {
        "id": 6, "name": 30, "category": 22, "_fit_label": 16, "client_fit_grade": 11,
        "client_fit_score": 10, "client_fit_source": 10, "work_intensity": 13,
        "fit_summary": 36, "recommended_offer": 28, "tier": 9, "overall_score": 12,
        "saas_score": 11, "automation_score": 14, "website_status": 14, "website_url": 28,
        "phone": 18, "email": 24, "primary_angle": 28, "_top_saas": 30, "_top_auto": 30,
        "_signals": 28, "_issues": 32, "address": 34, "_email_subj": 28,
        "_email_body": 44, "_wa_pitch": 42,
    }
    used_titles = {"summary"}

    def _write_group_sheet(tab_name: str, tab_color: str, items: list[tuple[str, str, dict[str, Any]]]) -> None:
        ws = wb.create_sheet(title=_safe_sheet_title(tab_name, used_titles))
        ws.sheet_properties.tabColor = tab_color
        prefix_cols = [group_label or "Group"] + ([sub_group_label] if has_sub else [])
        all_hdr = prefix_cols + [label for label, _ in EXPORT_COLUMNS]
        for ci, h in enumerate(all_hdr, start=1):
            c = _write_safe_xl_cell(ws, 1, ci, h)
            c.fill = hdr_fill
            c.font = hdr_font
            c.alignment = Alignment(vertical="center", horizontal="left")
        off = len(prefix_cols)
        for ri, (gn, sgn, lead) in enumerate(items, start=2):
            _write_safe_xl_cell(ws, ri, 1, gn)
            if has_sub:
                _write_safe_xl_cell(ws, ri, 2, sgn)
            for ci, (_, k) in enumerate(EXPORT_COLUMNS, start=1):
                val = _extract_col(lead, k)
                c = _write_safe_xl_cell(ws, ri, off + ci, val)
                c.alignment = Alignment(vertical="top", wrap_text=(k in ("_email_body", "_wa_pitch", "_issues")))
                if k == "_fit_label":
                    c.fill = pot_fill if val == "Potential Client" else not_fill
                elif k == "website_status" and val == "none":
                    c.fill = hot_fill
                elif k == "saas_score" and isinstance(val, (int, float)) and val >= 58:
                    c.fill = saas_fill
                elif k == "automation_score" and isinstance(val, (int, float)) and val >= 58:
                    c.fill = auto_fill
        ws.freeze_panes = f"{get_column_letter(off + 2)}2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(all_hdr))}{max(1, len(items) + 1)}"
        ws.column_dimensions["A"].width = 22
        if has_sub:
            ws.column_dimensions["B"].width = 18
        for ci, (_, k) in enumerate(EXPORT_COLUMNS, start=1):
            ws.column_dimensions[get_column_letter(off + ci)].width = width_by_key.get(k, 15)

    for gname in top_order[:40]:
        _write_group_sheet(gname, by_top[gname]["color"], by_top[gname]["items"])
    if len(top_order) > 40:
        overflow_items: list[tuple[str, str, dict[str, Any]]] = []
        for gname in top_order[40:]:
            overflow_items.extend(by_top[gname]["items"])
        if overflow_items:
            _write_group_sheet("Other Groups", "64748B", overflow_items)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()

def _slim_lead(l: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": l["id"],
        "name": l["name"],
        "category": l["category"],
        "city": l["city"],
        "neighborhood": l["neighborhood"],
        "phone": l["phone"],
        "email": l["email"],
        "rating": l["rating"],
        "review_count": l["review_count"],
        "website_status": l["website_status"],
        "website_domain": l["website_domain"],
        "website_url": l["website_url"],
        "overall_score": l["overall_score"],
        "saas_score": l["saas_score"],
        "automation_score": l["automation_score"],
        "tier": l["tier"],
        "primary_angle": l["primary_angle"],
        "top_saas": (l.get("saas_opportunities") or [{}])[0].get("title", ""),
        "top_auto": (l.get("automation_opportunities") or [{}])[0].get("title", ""),
        "signals": (l.get("signals") or [])[:4],
        "google_maps_url": l.get("google_maps_url", ""),
        "first_seen_date": l.get("first_seen_date", ""),
    }


def _render_markdown(report_date: str, summary: dict[str, Any]) -> str:
    c = summary["counts"]
    lines = [
        f"# MapScout Daily Lead Briefing — {report_date}",
        "",
        f"- **Scanned / Seen Today:** {c['seen_today']} ({c['new_today']} brand new)",
        f"- **No Website:** {c['no_website']} (plus {c['social_or_broken']} social-only/broken)",
        f"- **Needs SaaS:** {c['needs_saas']}",
        f"- **Needs Automation / AI:** {c['needs_automation']}",
        f"- **HOT Leads (76+):** {c['hot']}",
        f"- **Total Database:** {c['total_db']} companies",
        "",
    ]

    def section(title: str, items: list[dict[str, Any]], note_fn: Callable[[dict[str, Any]], str]) -> None:
        lines.append(f"## {title}")
        if not items:
            lines.append("_None captured yet for this date._")
            lines.append("")
            return
        for i, it in enumerate(items[:15], 1):
            rat = f"{it['rating']}★ ({it['review_count']})" if it.get("rating") else "No rating"
            contact = it.get("phone") or it.get("email") or "No direct contact"
            lines.append(
                f"{i}. **{it['name']}** ({it['category']}, {it['neighborhood'] or it['city']}) — "
                f"Score **{it['overall_score']}** | {rat} | `{contact}` — {note_fn(it)}"
            )
        lines.append("")

    section("No Website (Immediate Build Targets)", summary["no_website_top"], lambda x: x["primary_angle"])
    section("Top SaaS Opportunities", summary["saas_top"], lambda x: f"SaaS {x['saas_score']} · {x['top_saas']}")
    section("Top Automation & AI Opportunities", summary["automation_top"], lambda x: f"Auto {x['automation_score']} · {x['top_auto']}")
    return "\n".join(lines)


def _render_html(report_date: str, summary: dict[str, Any]) -> str:
    e = html.escape
    c = summary["counts"]

    def table_rows(items: list[dict[str, Any]], mode: str) -> str:
        if not items:
            return "<tr><td colspan='6' style='color:#6b6b66;padding:14px;'>No companies in this bucket yet for this date.</td></tr>"
        out = []
        for it in items[:25]:
            badge = (
                "<span style='background:#fee2e2;color:#b91c1c;padding:2px 7px;border-radius:99px;font-size:11px;font-weight:600;'>NO WEBSITE</span>"
                if it["website_status"] == "none"
                else f"<span style='background:#f3f4f6;color:#374151;padding:2px 7px;border-radius:99px;font-size:11px;'>{e(it['website_status'].replace('_',' ').upper())}</span>"
            )
            pitch = it["primary_angle"]
            if mode == "saas":
                pitch = f"<strong>SaaS {it['saas_score']}</strong> — {e(it['top_saas'])}"
            elif mode == "auto":
                pitch = f"<strong>Auto {it['automation_score']}</strong> — {e(it['top_auto'])}"
            else:
                pitch = e(pitch)
            rat = f"{it['rating']}★ ({it['review_count']})" if it.get("rating") else "—"
            contact = e(it.get("phone") or "—")
            if it.get("email"):
                contact += f"<br><span style='color:#4f46e5;font-size:11px;'>{e(it['email'])}</span>"
            safe_gmaps = security.safe_http_url(it.get("google_maps_url") or "")
            link = f"<a href='{e(safe_gmaps)}' rel='noopener noreferrer' target='_blank' style='color:#141413;text-decoration:none;font-weight:600;'>{e(it['name'])}</a>" if safe_gmaps else f"<strong>{e(it['name'])}</strong>"
            out.append(
                f"<tr>"
                f"<td style='padding:10px 12px;border-bottom:1px solid #ecece8;'>{link}<br><span style='color:#6b6b66;font-size:12px;'>{e(it['category'])} · {e(it['neighborhood'] or it['city'])}</span></td>"
                f"<td style='padding:10px 12px;border-bottom:1px solid #ecece8;'>{badge}</td>"
                f"<td style='padding:10px 12px;border-bottom:1px solid #ecece8;font-variant-numeric:tabular-nums;'>{rat}</td>"
                f"<td style='padding:10px 12px;border-bottom:1px solid #ecece8;font-size:12px;'>{pitch}</td>"
                f"<td style='padding:10px 12px;border-bottom:1px solid #ecece8;font-size:12px;white-space:nowrap;'>{contact}</td>"
                f"<td style='padding:10px 12px;border-bottom:1px solid #ecece8;font-weight:700;text-align:right;'>{it['overall_score']}</td>"
                f"</tr>"
            )
        return "".join(out)

    def block(title: str, subtitle: str, items: list[dict[str, Any]], mode: str) -> str:
        return f"""
        <div style="margin-top:26px;background:#fff;border:1px solid #e6e6e2;border-radius:10px;overflow:hidden;">
          <div style="padding:14px 16px;border-bottom:1px solid #ecece8;background:#fafaf8;">
            <div style="font-size:15px;font-weight:700;color:#141413;">{e(title)}</div>
            <div style="font-size:12px;color:#6b6b66;margin-top:2px;">{e(subtitle)}</div>
          </div>
          <table style="width:100%;border-collapse:collapse;font-size:13px;">
            <thead>
              <tr style="text-align:left;background:#f7f7f5;color:#575752;font-size:11px;text-transform:uppercase;letter-spacing:.04em;">
                <th style="padding:8px 12px;">Company</th>
                <th style="padding:8px 12px;">Website</th>
                <th style="padding:8px 12px;">Rating</th>
                <th style="padding:8px 12px;">Recommended Pitch</th>
                <th style="padding:8px 12px;">Contact</th>
                <th style="padding:8px 12px;text-align:right;">Score</th>
              </tr>
            </thead>
            <tbody>{table_rows(items, mode)}</tbody>
          </table>
        </div>
        """

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MapScout Daily Briefing — {e(report_date)}</title></head>
<body style="margin:0;padding:24px;background:#f4f4f1;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#141413;">
  <div style="max-width:920px;margin:0 auto;">
    <div style="display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:18px;">
      <div>
        <div style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:#0f766e;font-weight:700;">MapScout AI · Daily Lead Briefing</div>
        <h1 style="margin:4px 0 0;font-size:24px;letter-spacing:-.02em;">{e(report_date)}</h1>
      </div>
      <div style="font-size:12px;color:#6b6b66;">Timezone: {e(summary.get('timezone','Asia/Kolkata'))}</div>
    </div>
    <table style="width:100%;border-collapse:separate;border-spacing:8px 0;margin:0 -8px;">
      <tr>
        <td style="background:#fff;border:1px solid #e6e6e2;border-radius:10px;padding:12px 14px;width:20%;"><div style="font-size:11px;color:#6b6b66;">Seen Today</div><div style="font-size:22px;font-weight:700;">{c['seen_today']}</div><div style="font-size:11px;color:#059669;">+{c['new_today']} new</div></td>
        <td style="background:#fff;border:1px solid #e6e6e2;border-radius:10px;padding:12px 14px;width:20%;"><div style="font-size:11px;color:#6b6b66;">No Website</div><div style="font-size:22px;font-weight:700;color:#dc2626;">{c['no_website']}</div><div style="font-size:11px;color:#6b6b66;">+{c['social_or_broken']} social/broken</div></td>
        <td style="background:#fff;border:1px solid #e6e6e2;border-radius:10px;padding:12px 14px;width:20%;"><div style="font-size:11px;color:#6b6b66;">Needs SaaS</div><div style="font-size:22px;font-weight:700;color:#4f46e5;">{c['needs_saas']}</div><div style="font-size:11px;color:#6b6b66;">score 60+</div></td>
        <td style="background:#fff;border:1px solid #e6e6e2;border-radius:10px;padding:12px 14px;width:20%;"><div style="font-size:11px;color:#6b6b66;">Needs Automation</div><div style="font-size:22px;font-weight:700;color:#d97706;">{c['needs_automation']}</div><div style="font-size:11px;color:#6b6b66;">score 60+</div></td>
        <td style="background:#fff;border:1px solid #e6e6e2;border-radius:10px;padding:12px 14px;width:20%;"><div style="font-size:11px;color:#6b6b66;">HOT Leads</div><div style="font-size:22px;font-weight:700;color:#0f766e;">{c['hot']}</div><div style="font-size:11px;color:#6b6b66;">score 76+</div></td>
      </tr>
    </table>
    {block("No Website & Weak Web Presence", "Businesses without a dedicated website on Google Maps", summary["no_website_top"], "web")}
    {block("Top SaaS Opportunities", "Companies missing online booking, CRM, ordering, or client portals", summary["saas_top"], "saas")}
    {block("Top Automation & AI Opportunities", "High-friction listings needing WhatsApp/AI bots, review replies, or reminders", summary["automation_top"], "auto")}
    <div style="margin-top:24px;font-size:11px;color:#787872;text-align:center;">Generated automatically by MapScout Google Maps Lead Agent.</div>
  </div>
</body></html>"""


async def generate_daily_report(
    report_date: str | None = None,
    tz_name: str | None = None,
    notify: bool = False,
    emit: EventCallback | None = None,
) -> dict[str, Any]:
    settings = db.get_settings(mask_secrets=False)
    tz = tz_name or settings.get("timezone", "Asia/Kolkata")
    rdate = report_date or db.local_today_str(tz)

    # Fetch leads seen/discovered on rdate (if empty, also record 0 cleanly)
    day_leads, _ = db.query_leads(date=rdate, sort="score", limit=1000, tz_name=tz)
    stats = db.get_stats(tz_name=tz)
    runs = db.get_runs_for_date(rdate)

    new_today = sum(1 for l in day_leads if l.get("first_seen_date") == rdate)
    no_web = [l for l in day_leads if l.get("website_status") == "none"]
    social_broken = [l for l in day_leads if l.get("website_status") in ("social_only", "broken")]
    outdated = [l for l in day_leads if l.get("website_status") == "outdated"]
    saas = sorted([l for l in day_leads if l.get("needs_saas")], key=lambda x: (x["saas_score"], x["overall_score"]), reverse=True)
    auto = sorted([l for l in day_leads if l.get("needs_automation")], key=lambda x: (x["automation_score"], x["overall_score"]), reverse=True)
    hot = [l for l in day_leads if l.get("tier") == "HOT"]

    # Breakdown by category
    cat_counts: dict[str, int] = {}
    for l in day_leads:
        k = l.get("category") or "Other"
        cat_counts[k] = cat_counts.get(k, 0) + 1
    top_cats = sorted(cat_counts.items(), key=lambda x: x[1], reverse=True)[:10]

    summary = {
        "report_date": rdate,
        "timezone": tz,
        "counts": {
            "seen_today": len(day_leads),
            "new_today": new_today,
            "no_website": len(no_web),
            "social_or_broken": len(social_broken),
            "outdated_website": len(outdated),
            "needs_saas": len(saas),
            "needs_automation": len(auto),
            "hot": len(hot),
            "with_phone": sum(1 for l in day_leads if l.get("phone")),
            "with_email": sum(1 for l in day_leads if l.get("email")),
            "runs_today": len(runs),
            "total_db": stats["total"],
        },
        "top_categories": [{"category": k, "count": v} for k, v in top_cats],
        "no_website_top": [_slim_lead(l) for l in no_web[:25]],
        "weak_website_top": [_slim_lead(l) for l in (social_broken + outdated)[:15]],
        "saas_top": [_slim_lead(l) for l in saas[:25]],
        "automation_top": [_slim_lead(l) for l in auto[:25]],
        "hot_top": [_slim_lead(l) for l in hot[:20]],
        "runs": [
            {
                "id": r["id"],
                "mission_name": r["mission_name"],
                "location": r["location"],
                "status": r["status"],
                "total_found": r["total_found"],
                "new_found": r["new_found"],
                "no_website_found": r["no_website_found"],
                "started_at": r["started_at"],
            }
            for r in runs[:15]
        ],
    }

    md = _render_markdown(rdate, summary)
    html_str = _render_html(rdate, summary)

    db.REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    html_path = db.REPORTS_DIR / f"daily-briefing-{rdate}.html"
    xlsx_path = db.REPORTS_DIR / f"daily-leads-{rdate}.xlsx"
    csv_path = db.REPORTS_DIR / f"daily-leads-{rdate}.csv"

    html_path.write_text(html_str, encoding="utf-8")
    xlsx_path.write_bytes(build_excel_bytes(day_leads, title=f"MapScout Daily Briefing — {rdate}", summary=summary["counts"]))
    csv_path.write_bytes(leads_to_csv_bytes(day_leads))

    report = db.save_daily_report(
        report_date=rdate,
        tz_name=tz,
        summary=summary,
        markdown_text=md,
        html_path=str(html_path),
        xlsx_path=str(xlsx_path),
        csv_path=str(csv_path),
    )

    if notify:
        sent = await dispatch_notifications(report, settings)
        if sent.get("sent"):
            db.update_report_notified(rdate, sent["sent"])
            report = db.get_daily_report(rdate) or report

    if emit:
        await emit("report_generated", report)
    return report


async def dispatch_notifications(
    report: dict[str, Any] | None,
    settings: dict[str, str],
    test_channel: str | None = None,
) -> dict[str, Any]:
    """Send daily digest (or test ping) to enabled notification channels."""
    sent: list[str] = []
    errors: dict[str, str] = {}

    if report:
        rdate = report["report_date"]
        c = report["summary"]["counts"]
        short_text = (
            f"MapScout Daily Briefing ({rdate})\n"
            f"• Seen today: {c['seen_today']} (+{c['new_today']} new)\n"
            f"• No website: {c['no_website']} (+{c['social_or_broken']} social/broken)\n"
            f"• Needs SaaS: {c['needs_saas']}\n"
            f"• Needs Automation: {c['needs_automation']}\n"
            f"• HOT leads: {c['hot']}\n\n"
            + "\n".join(
                f"🔥 {x['name']} ({x['category']}) — {x['primary_angle']} | {x.get('phone') or 'no phone'}"
                for x in (report["summary"].get("hot_top") or [])[:5]
            )
        )
        subject = f"MapScout Daily Leads ({rdate}) — {c['new_today']} new, {c['no_website']} no website"
        html_body = Path(report["html_path"]).read_text(encoding="utf-8") if report.get("html_path") and Path(report["html_path"]).exists() else f"<pre>{html.escape(short_text)}</pre>"
        payload_json = {"event": "daily_report", "report_date": rdate, "counts": c, "summary": report["summary"]}
    else:
        short_text = "MapScout Agent: Test notification successful! Daily Google Maps lead briefings will arrive here."
        subject = "MapScout Agent — Test Notification"
        html_body = f"<p>{html.escape(short_text)}</p>"
        payload_json = {"event": "test", "message": short_text}

    def want(ch: str) -> bool:
        if test_channel:
            return test_channel == ch
        return settings.get(f"{ch}_enabled") == "true"

    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False, verify=True) as client:
        # Telegram
        if want("telegram"):
            tok = settings.get("telegram_bot_token", "").strip()
            cid = settings.get("telegram_chat_id", "").strip()
            if tok and cid:
                if not security.is_valid_telegram_token(tok):
                    errors["telegram"] = "Invalid Telegram Bot Token format."
                elif not security.is_valid_telegram_chat_id(cid):
                    errors["telegram"] = "Invalid Telegram Chat ID format."
                else:
                    try:
                        r = await client.post(
                            f"https://api.telegram.org/bot{tok}/sendMessage",
                            json={"chat_id": cid, "text": short_text[:4000]},
                        )
                        r.raise_for_status()
                        sent.append("telegram")
                    except Exception as exc:
                        # Never include raw exception string (may contain the bot token URL)
                        errors["telegram"] = security.safe_outbound_error(exc, "Telegram")
            elif test_channel == "telegram":
                errors["telegram"] = "Enter Telegram Bot Token and Chat ID first."

        # Slack
        if want("slack"):
            url = settings.get("slack_webhook_url", "").strip()
            if url:
                if await asyncio.to_thread(analyzer.is_safe_public_url, url):
                    try:
                        r = await client.post(url, json={"text": short_text})
                        r.raise_for_status()
                        sent.append("slack")
                    except Exception as exc:
                        errors["slack"] = security.safe_outbound_error(exc, "Slack webhook")
                else:
                    db.log_security_event("ssrf_blocked", "warn", detail="Blocked non-public Slack webhook URL")
                    errors["slack"] = "Webhook URL must be a public HTTP(S) URL."
            elif test_channel == "slack":
                errors["slack"] = "Enter Slack Webhook URL first."

        # Discord
        if want("discord"):
            url = settings.get("discord_webhook_url", "").strip()
            if url:
                if await asyncio.to_thread(analyzer.is_safe_public_url, url):
                    try:
                        r = await client.post(url, json={"content": short_text[:1900]})
                        r.raise_for_status()
                        sent.append("discord")
                    except Exception as exc:
                        errors["discord"] = security.safe_outbound_error(exc, "Discord webhook")
                else:
                    db.log_security_event("ssrf_blocked", "warn", detail="Blocked non-public Discord webhook URL")
                    errors["discord"] = "Webhook URL must be a public HTTP(S) URL."
            elif test_channel == "discord":
                errors["discord"] = "Enter Discord Webhook URL first."

        # Custom / WhatsApp webhook
        if want("custom_webhook"):
            url = settings.get("custom_webhook_url", "").strip()
            if url:
                if await asyncio.to_thread(analyzer.is_safe_public_url, url):
                    try:
                        r = await client.post(url, json=payload_json)
                        r.raise_for_status()
                        sent.append("custom_webhook")
                    except Exception as exc:
                        errors["custom_webhook"] = security.safe_outbound_error(exc, "Custom webhook")
                else:
                    db.log_security_event("ssrf_blocked", "warn", detail="Blocked non-public Custom webhook URL")
                    errors["custom_webhook"] = "Webhook URL must be a public HTTP(S) URL."
            elif test_channel == "custom_webhook":
                errors["custom_webhook"] = "Enter Custom Webhook URL first."

    # SMTP Email
    if want("smtp"):
        host = settings.get("smtp_host", "").strip()
        try:
            port = int(settings.get("smtp_port") or 587)
        except Exception:
            port = 587
        user = settings.get("smtp_user", "").strip()
        pw = settings.get("smtp_password", "").strip()
        to_addr = settings.get("smtp_to", "").strip()
        from_addr = settings.get("smtp_from", "").strip() or user
        if host and to_addr and from_addr:
            if port not in security.SMTP_ALLOWED_PORTS:
                errors["smtp"] = "SMTP port must be 25, 465, 587, or 2525."
            elif security.has_header_injection(host) or security.has_header_injection(from_addr) or security.has_header_injection(to_addr) or security.has_header_injection(subject):
                errors["smtp"] = "SMTP fields contain invalid newline/control characters."
            elif not await asyncio.to_thread(security.is_safe_public_host, host, port):
                db.log_security_event("ssrf_blocked", "warn", detail="Blocked non-public SMTP host")
                errors["smtp"] = "SMTP host must resolve to a public address."
            else:
                try:
                    def _send_mail() -> None:
                        tls_ctx = ssl.create_default_context()
                        msg = MIMEMultipart("alternative")
                        msg["Subject"] = subject
                        msg["From"] = from_addr
                        msg["To"] = to_addr
                        msg.attach(MIMEText(short_text, "plain", "utf-8"))
                        msg.attach(MIMEText(html_body, "html", "utf-8"))
                        recipients = [a.strip() for a in to_addr.split(",") if a.strip() and not security.has_header_injection(a)][:20]
                        if port == 465:
                            with smtplib.SMTP_SSL(host, port, timeout=15, context=tls_ctx) as srv:
                                if user and pw:
                                    srv.login(user, pw)
                                srv.sendmail(from_addr, recipients, msg.as_string())
                        else:
                            with smtplib.SMTP(host, port, timeout=15) as srv:
                                srv.ehlo()
                                srv.starttls(context=tls_ctx)
                                srv.ehlo()
                                if user and pw:
                                    srv.login(user, pw)
                                srv.sendmail(from_addr, recipients, msg.as_string())

                    await asyncio.to_thread(_send_mail)
                    sent.append("smtp")
                except Exception as exc:
                    if isinstance(exc, smtplib.SMTPAuthenticationError):
                        errors["smtp"] = "SMTP authentication failed."
                    elif isinstance(exc, (smtplib.SMTPException, OSError)):
                        errors["smtp"] = "SMTP delivery failed (check host, port, and TLS settings)."
                    else:
                        errors["smtp"] = "SMTP delivery failed."
        elif test_channel == "smtp":
            errors["smtp"] = "Fill in SMTP host, From, and To email first."

    return {"sent": sent, "errors": errors}


class DailyScheduler:
    """Lightweight async loop that executes enabled daily missions at their configured local time."""

    def __init__(self, roam_manager: Any, emit: EventCallback):
        self.roam = roam_manager
        self.emit = emit
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._last_auto_digest_date: str | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except Exception:
                pass

    def next_scheduled_info(self) -> dict[str, Any] | None:
        tz_name = db.get_setting("timezone", "Asia/Kolkata")
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = ZoneInfo("UTC")
        now = datetime.now(tz)
        schedules = [s for s in db.list_schedules() if s["enabled"]]
        if not schedules:
            return None
        best = None
        best_mins = 10**9
        for s in schedules:
            try:
                hh, mm = map(int, s["run_time"].split(":"))
            except Exception:
                continue
            days = {d.strip().lower()[:3] for d in s["days_of_week"].split(",") if d.strip()}
            for add_day in range(8):
                wd = WEEKDAY_MAP[(now.weekday() + add_day) % 7]
                if wd not in days:
                    continue
                delta = add_day * 1440 + (hh * 60 + mm) - (now.hour * 60 + now.minute)
                if delta <= 0:
                    continue
                if delta < best_mins:
                    best_mins = delta
                    best = {
                        "schedule_id": s["id"],
                        "name": s["name"],
                        "run_time": s["run_time"],
                        "in_minutes": delta,
                        "day": "Today" if add_day == 0 else ("Tomorrow" if add_day == 1 else wd.upper()),
                        "timezone": tz_name,
                    }
                break
        return best

    async def _loop(self) -> None:
        await asyncio.sleep(5)
        while not self._stop.is_set():
            try:
                settings = db.get_settings(mask_secrets=False)
                tz_name = settings.get("timezone", "Asia/Kolkata")
                try:
                    tz = ZoneInfo(tz_name)
                except Exception:
                    tz = ZoneInfo("UTC")
                now = datetime.now(tz)
                today = now.strftime("%Y-%m-%d")
                hm = now.strftime("%H:%M")
                wd = WEEKDAY_MAP[now.weekday()]

                # Check due scheduled missions (1-minute exact window, once per day)
                if not self.roam.is_running:
                    for s in db.list_schedules():
                        if not s["enabled"]:
                            continue
                        if s.get("last_run_date") == today:
                            continue
                        days = {d.strip().lower()[:3] for d in s["days_of_week"].split(",") if d.strip()}
                        if wd not in days:
                            continue
                        if s["run_time"] == hm:
                            await self.roam.log(f"Scheduled daily mission triggered: {s['name']}", "info")
                            db.mark_schedule_ran(s["id"], tz_name=tz_name)
                            await self.roam.start_scan(
                                location=s["location"],
                                niches=s["niches"],
                                radius_km=s["radius_km"],
                                grid_size=s["grid_size"],
                                max_per_sector=s["max_per_sector"],
                                deep_scan=s["deep_scan"],
                                mission_name=f"[Daily] {s['name']}",
                                schedule_id=s["id"],
                                auto_report=s["auto_report"],
                                auto_notify=s["auto_notify"],
                                pack_ids=s.get("pack_ids"),
                                pack_mode=s.get("pack_mode"),
                                source_kind="schedule",
                            )
                            break

                # End-of-day digest check
                digest_time = (settings.get("auto_daily_report_time") or "20:00").strip()
                if digest_time == hm and self._last_auto_digest_date != today:
                    self._last_auto_digest_date = today
                    await generate_daily_report(
                        report_date=today,
                        tz_name=tz_name,
                        notify=(settings.get("auto_notify_on_daily") == "true"),
                        emit=self.emit,
                    )
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(25)
