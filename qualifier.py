"""Client qualification engine (Potential vs. Not Potential) and command parser for MapScout AI."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Callable
from urllib.parse import urlencode

# Major national/global chains & enterprise brands with corporate digital teams
# (disqualified automatically ONLY when they already have an active website).
ENTERPRISE_NAME_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b" + pat + r"\b", re.IGNORECASE)
    for pat in [
        r"starbucks", r"third wave coffee", r"blue tokai", r"tim hortons",
        r"costa coffee", r"cafe coffee day", r"dunkin", r"barista coffee",
        r"mcdonald'?s", r"burger king", r"kfc", r"domino'?s", r"pizza hut", r"subway", r"taco bell",
        r"lakme salon", r"geetanjali salon", r"enrich salon", r"enrich beauty",
        r"jawed habib", r"toni\s*&\s*guy", r"vlcc", r"naturals salon", r"green trends",
        r"clove dental", r"sabka dentist", r"apollo dental", r"apollo clinic",
        r"apollo hospital", r"fortis hospital", r"max healthcare", r"manipal hospital",
        r"dr lal pathlabs", r"metropolis healthcare", r"thyrocare", r"1mg",
        r"living spaces", r"ikea", r"ashley furniture", r"pepperfry", r"urban ladder",
        r"cbre", r"jll", r"jones lang lasalle", r"colliers", r"cushman\s*&\s*wakefield",
        r"knight frank", r"savills", r"keller williams", r"re/max", r"remax",
        r"century 21", r"coldwell banker", r"sotheby'?s", r"berkshire hathaway",
        r"compass real estate", r"douglas elliman", r"redfin", r"zillow", r"corcoran",
        r"greystar", r"avalonbay", r"equity residential", r"bozzuto", r"lincoln property",
        r"wework", r"regus", r"iwg", r"awfis", r"smartworks", r"innov8",
        r"emaar", r"damac", r"nakheel", r"aldar", r"meraas", r"binghatti", r"sobha realty",
        r"dlf", r"godrej properties", r"lodha", r"oberoi realty", r"prestige group",
        r"brigade group", r"tata housing", r"adani realty", r"piramal realty",
        r"shapoorji pallonji", r"hiranandani", r"l\s*&\s*t realty", r"mahindra lifespaces",
        r"deloitte", r"pwc", r"pricewaterhousecoopers", r"ernst\s*&\s*young", r"kpmg",
        r"grant thornton", r"bdo\b", r"mckinsey", r"boston consulting", r"accenture",
        r"anytime fitness", r"gold'?s gym", r"cult\.?fit", r"planet fitness", r"la fitness",
        r"equinox", r"24 hour fitness", r"crunch fitness", r"orangetheory",
        r"marriott", r"hilton", r"hyatt", r"sheraton", r"radisson", r"taj hotel",
        r"itc hotel", r"oberoi hotel", r"novotel", r"holiday inn", r"oyo",
        r"walmart", r"target", r"costco", r"home depot", r"lowe'?s", r"best buy",
        r"reliance digital", r"reliance smart", r"dmart", r"croma",
    ]
]

ENTERPRISE_DOMAINS: tuple[str, ...] = (
    "starbucks.com", "thirdwavecoffeeroasters.com", "lakmesalon.in",
    "geetanjalisalon.com", "enrichbeauty.com", "clovedental.in", "apollohospitals.com",
    "apolloclinic.com", "livingspaces.com", "ikea.com", "cbre.com", "jll.com",
    "colliers.com", "cushmanwakefield.com", "knightfrank.com", "savills.com",
    "kw.com", "remax.com", "century21.com", "coldwellbanker.com", "sothebysrealty.com",
    "compass.com", "redfin.com", "wework.com", "regus.com", "greystar.com",
    "emaar.com", "damacproperties.com", "dlf.in", "godrejproperties.com",
    "deloitte.com", "pwc.com", "ey.com", "kpmg.com", "accenture.com",
    "mcdonalds.com", "dominos.com", "kfc.com", "subway.com",
    "goldsgym.com", "anytimefitness.com", "cult.fit", "planetfitness.com",
    "marriott.com", "hilton.com", "hyatt.com", "zillow.com", "apartments.com",
    "nobroker.in", "magicbricks.com", "99acres.com", "housing.com",
)

RESIDENTIAL_BUILDING_CATEGORIES: set[str] = {
    "apartment building",
    "apartment complex",
    "condominium complex",
    "housing complex",
    "housing development",
    "housing society",
    "residential building",
    "gated community",
    "townhouse complex",
    "student dormitory",
    "building",
}

EXCLUSION_LABELS: dict[str, str] = {
    "digital_ready": "Already Digitally Ready",
    "enterprise_chain": "Major Chain / Enterprise",
    "no_contact_building": "Residential Pin (No Contact)",
    "ghost_listing": "Ghost Listing (0 Reviews, No Contact)",
    "no_contact_low_signal": "No Contact & Low Traction",
    "low_urgency": "Active Site · Low Urgency",
    "closed": "Permanently Closed",
    "stage_ignored": "Ignored in CRM",
    "manual_excluded": "Marked Not Potential",
}

QUALIFICATION_RULES: dict[str, list[str]] = {
    "potential": [
        "Missing, broken, social-only, or outdated website — or an active site with strong SaaS/automation gaps (60+).",
        "Independent / local or mid-sized business (not a global franchise with an active corporate portal).",
        "Reachable via phone or email — OR an established active business (15+ reviews) worth looking up directly.",
        "Open and active on Google Maps (not permanently closed or ignored in CRM).",
        "Manually marked as Potential by you always takes priority.",
    ],
    "not_potential": [
        "Already digitally ready: active website with no flagged SaaS or automation gaps.",
        "Active website with only a minor single gap and low urgency/traction (score < 64 and < 25 reviews).",
        "Major national/global franchise or enterprise brand with an active corporate site (e.g. Starbucks, Lakme, CBRE, Enrich).",
        "Residential apartment/housing building pin with no phone or email (not a reachable office/broker).",
        "Ghost or unverified listing (0 reviews and no phone/email), or no contact with < 15 reviews.",
        "Permanently closed, marked Ignored in CRM, or manually marked Not Potential by you.",
    ],
}

CITY_ALIASES: dict[str, str] = {
    "amd": "ahmedabad",
    "ahmd": "ahmedabad",
    "la": "los angeles",
    "sf": "san franciso",
    "san francisco": "san franciso",
    "dxb": "dubai",
    "gnr": "gandhinagar",
}

NICHE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "dental": ("dental", "dentist", "orthodont"),
    "salon": ("salon", "hair", "beauty", "parlour", "parlor", "barber", "spa", "nail"),
    "clinic": ("clinic", "hospital", "doctor", "dermatolog", "physio", "medical", "diagnostic"),
    "real estate": ("real estate", "realtor", "property", "broker", "estate"),
    "property": ("property", "real estate", "builder", "construction", "housing", "flat", "apartment", "pg", "co-living", "coliving", "rental"),
    "builder": ("builder", "developer", "construction", "architect", "interior"),
    "pg": ("pg", "hostel", "co-living", "coliving", "paying guest"),
    "flat": ("flat", "apartment", "housing", "condo", "residential"),
    "cafe": ("cafe", "coffee", "bakery", "tea"),
    "restaurant": ("restaurant", "dining", "food", "pizza", "kitchen", "hotel"),
    "gym": ("gym", "fitness", "yoga", "pilates", "crossfit"),
    "accountant": ("accountant", "chartered", "tax", "audit", "cpa", "ca "),
    "ca": ("chartered accountant", "accountant", "tax consultant"),
    "law": ("law", "lawyer", "attorney", "advocate", "legal"),
    "auto": ("auto", "car ", "motor", "garage", "mechanic", "two wheeler", "repair"),
    "logistics": ("logistics", "freight", "courier", "transport", "warehouse", "moving"),
}


def compute_work_intensity(lead: dict[str, Any], mode: str = "need") -> int:
    """Calibrated 0-100 work-need intensity (mirrors static/map.js computeWorkIntensity)."""
    ws = lead.get("website_status") or "none"
    raw_web = float(lead.get("web_score") or 0)
    web_base_map = {"none": 76, "broken": 68, "social_only": 54, "outdated": 40, "active": 10}
    web_base = web_base_map.get(ws, 10)
    if ws == "active":
        web_s = min(24.0, max(6.0, raw_web * 0.32))
    else:
        web_s = max(float(web_base), min(88.0, raw_web * 0.88))
    saas_s = float(lead.get("saas_score") or 0)
    auto_s = float(lead.get("automation_score") or 0)
    rev = int(lead.get("review_count") or 0)
    demand_boost = min(13.0, math.log10(max(1, rev)) * 4.0)
    is_claimed = lead.get("is_claimed")
    unclaimed_boost = 3.5 if (is_claimed is False or is_claimed == 0) else 0.0
    rev_checked = int(lead.get("reviews_checked") or 0)
    reply_rate = lead.get("owner_reply_rate")
    reply_boost = 4.5 if (rev_checked >= 3 and reply_rate is not None and float(reply_rate) < 0.25) else 0.0

    if mode == "web":
        if ws == "active":
            return max(4, min(18, round(raw_web * 0.20)))
        return min(99, round(web_s + demand_boost * 0.95 + unclaimed_boost * 0.5))
    if mode == "saas":
        if saas_s < 20:
            return round(saas_s * 0.6)
        return min(99, round(saas_s * 0.92 + (demand_boost * 0.72 if saas_s >= 55 else 0.0)))
    if mode == "auto":
        if auto_s < 20:
            return round(auto_s * 0.6)
        return min(99, round(auto_s * 0.92 + (demand_boost * 0.62 if auto_s >= 55 else 0.0) + reply_boost))
    if mode == "urgent":
        u = 0.36 * web_s + 0.28 * saas_s + 0.28 * auto_s + demand_boost * 1.45 + reply_boost * 1.2 + unclaimed_boost
        if lead.get("tier") == "HOT":
            u += 5.0
        if ws in ("none", "broken") and rev >= 80:
            u += 6.0
        if rev < 15 and ws != "none":
            u -= 8.0
        if ws == "active" and saas_s < 60 and auto_s < 60:
            u *= 0.55
        return min(100, max(4, round(u)))
    core = (
        0.35 * web_s
        + 0.29 * saas_s
        + 0.29 * auto_s
        + demand_boost * 1.05
        + unclaimed_boost * 0.6
        + reply_boost * 0.7
        + (3.0 if lead.get("tier") == "HOT" else 0.0)
    )
    return min(99, max(8, round(core)))


def is_enterprise_chain(name: str, domain: str) -> bool:
    nm = (name or "").strip()
    dom = (domain or "").strip().lower().lstrip("www.")
    if dom:
        for ed in ENTERPRISE_DOMAINS:
            if dom == ed or dom.endswith("." + ed):
                return True
    if nm:
        for pat in ENTERPRISE_NAME_PATTERNS:
            if pat.search(nm):
                return True
    return False


def _recommended_offer(ws: str, needs_saas: bool, needs_auto: bool) -> str:
    parts: list[str] = []
    if ws == "none":
        parts.append("New Website")
    elif ws == "broken":
        parts.append("Website Rebuild")
    elif ws == "social_only":
        parts.append("Own Website")
    elif ws == "outdated":
        parts.append("Site Redesign")
    if needs_saas:
        parts.append("SaaS / Booking")
    if needs_auto:
        parts.append("AI Automation")
    return " + ".join(parts) if parts else "No pitch needed"


def classify_client(lead: dict[str, Any]) -> dict[str, Any]:
    """Classify a lead into 'potential' or 'not_potential' with transparent reasons."""
    name = (lead.get("name") or "").strip()
    cat = (lead.get("category") or "").strip()
    cat_l = cat.lower()
    ws = lead.get("website_status") or "none"
    weak_web = ws in ("none", "broken", "social_only", "outdated")
    domain = (lead.get("website_domain") or "").strip().lower()
    needs_saas = bool(lead.get("needs_saas"))
    needs_auto = bool(lead.get("needs_automation"))
    saas_s = int(lead.get("saas_score") or 0)
    auto_s = int(lead.get("automation_score") or 0)
    overall = int(lead.get("overall_score") or 0)
    tier = (lead.get("tier") or "WATCH").upper()
    rev = int(lead.get("review_count") or 0)
    rating_raw = lead.get("rating")
    rating = float(rating_raw) if rating_raw is not None and str(rating_raw) != "" else None
    has_phone = bool((lead.get("phone") or "").strip())
    has_email = bool((lead.get("email") or "").strip())
    is_reachable = has_phone or has_email
    open_st = (lead.get("open_status") or "").lower()
    stage = (lead.get("stage") or "new").lower()
    override = (lead.get("client_fit_override") or "").strip().lower()
    if override not in ("potential", "not_potential"):
        override = ""
    note = (lead.get("client_fit_note") or "").strip()

    is_perm_closed = "permanently closed" in open_st
    chain = is_enterprise_chain(name, domain)
    res_pin = (cat_l in RESIDENTIAL_BUILDING_CATEGORIES) and (not is_reachable)
    ghost = (rev == 0) and (not is_reachable)
    intensity = compute_work_intensity(lead, "need")
    gap_count = int(weak_web) + int(needs_saas) + int(needs_auto)

    reasons: list[str] = []
    blockers: list[str] = []

    # Collect positive buying signals
    if ws == "none":
        reasons.append("No website")
    elif ws == "broken":
        reasons.append("Broken website")
    elif ws == "social_only":
        reasons.append("Social/directory link only")
    elif ws == "outdated":
        reasons.append("Outdated website")

    if needs_saas:
        reasons.append(f"Needs SaaS ({saas_s})")
    if needs_auto:
        reasons.append(f"Needs automation ({auto_s})")
    if tier == "HOT":
        reasons.append(f"HOT priority ({overall})")
    if rev >= 100:
        reasons.append(f"Strong demand ({rev:,} reviews)")
    elif rev >= 20:
        reasons.append(f"Active business ({rev} reviews)")
    if has_phone and has_email:
        reasons.append("Phone & email available")
    elif has_phone:
        reasons.append("Direct phone available")
    elif has_email:
        reasons.append("Email available")

    rev_checked = int(lead.get("reviews_checked") or 0)
    reply_rate = lead.get("owner_reply_rate")
    if rev_checked >= 3 and reply_rate is not None and float(reply_rate) < 0.25:
        reasons.append(f"Low review replies ({round(float(reply_rate) * 100)}%)")

    # Collect negative / risk signals
    if is_perm_closed:
        blockers.append("Permanently closed on Google Maps")
    if stage == "ignored":
        blockers.append("Marked Ignored in CRM")
    if chain and ws == "active":
        blockers.append("Major chain / enterprise brand")
    if res_pin:
        blockers.append(f"{cat} pin with no contact info")
    if ghost:
        blockers.append("0 reviews & no phone/email")
    elif not is_reachable and not res_pin:
        blockers.append("No phone or email listed")
    if ws == "active" and not needs_saas and not needs_auto:
        blockers.append("Active website · no SaaS/auto gap")
    elif ws == "active" and (needs_saas ^ needs_auto) and overall < 64 and rev < 25:
        blockers.append("Active website · minor gap & low reviews")
    if rating is not None and rating < 3.0 and rev >= 5:
        blockers.append(f"Low rating ({rating}★)")

    # Auto verdict
    excl_bucket = ""
    if is_perm_closed:
        auto_fit, excl_bucket = "not_potential", "closed"
    elif stage == "ignored":
        auto_fit, excl_bucket = "not_potential", "stage_ignored"
    elif chain and ws == "active":
        auto_fit, excl_bucket = "not_potential", "enterprise_chain"
    elif res_pin:
        auto_fit, excl_bucket = "not_potential", "no_contact_building"
    elif ghost:
        auto_fit, excl_bucket = "not_potential", "ghost_listing"
    elif not weak_web and not needs_saas and not needs_auto:
        auto_fit, excl_bucket = "not_potential", "digital_ready"
    elif not weak_web and (overall < 56 or (gap_count == 1 and overall < 64 and rev < 25)):
        auto_fit, excl_bucket = "not_potential", "low_urgency"
        if "Active website · low urgency" not in blockers and not any("minor gap" in b for b in blockers):
            blockers.append(f"Active website · low urgency (score {overall})")
    elif not is_reachable and rev < 15:
        auto_fit, excl_bucket = "not_potential", "no_contact_low_signal"
        blockers.append(f"Only {rev} review{'s' if rev != 1 else ''} & unreachable")
    else:
        auto_fit = "potential"

    # Compute buyer-readiness fit_score (0..100)
    fit_score = intensity * 0.62 + overall * 0.24
    if is_reachable:
        fit_score += 9.0
        if has_phone and has_email:
            fit_score += 2.0
    else:
        fit_score -= 14.0
    if rev >= 50:
        fit_score += 5.0
    elif rev == 0:
        fit_score -= 10.0
    if gap_count == 3:
        fit_score += 5.0
    if auto_fit == "not_potential":
        fit_score = min(fit_score * 0.55, 44.0)
        if excl_bucket in ("closed", "enterprise_chain", "ghost_listing", "no_contact_building"):
            fit_score = min(fit_score, 28.0)
    fit_score_i = max(2, min(99, round(fit_score)))

    # Apply manual user override if present
    source = "auto"
    final_fit = auto_fit
    if override == "potential":
        final_fit = "potential"
        source = "manual"
        excl_bucket = ""
        fit_score_i = max(fit_score_i, 72)
        reasons.insert(0, f"Manually marked Potential{': ' + note if note else ''}")
    elif override == "not_potential":
        final_fit = "not_potential"
        source = "manual"
        excl_bucket = "manual_excluded"
        fit_score_i = min(fit_score_i, 20)
        blockers.insert(0, f"Manually excluded{': ' + note if note else ''}")

    # Grade
    if final_fit == "not_potential":
        grade = "not_fit"
    elif not is_reachable and override != "potential":
        grade = "lookup"
    elif (tier == "HOT" and is_reachable) or (ws in ("none", "broken") and rev >= 20 and is_reachable) or (fit_score_i >= 78 and is_reachable):
        grade = "high"
    else:
        grade = "good"

    excl_label = EXCLUSION_LABELS.get(excl_bucket, "") if final_fit == "not_potential" else ""
    if final_fit == "potential":
        summary = " · ".join(reasons[:3]) if reasons else "Qualified local lead"
    else:
        summary = " · ".join(blockers[:2]) if blockers else (excl_label or "Low fit")

    offer = _recommended_offer(ws, needs_saas, needs_auto) if final_fit == "potential" else "Skip — low fit"

    return {
        "client_fit": final_fit,
        "client_fit_auto": auto_fit,
        "client_fit_source": source,
        "client_fit_grade": grade,
        "client_fit_score": fit_score_i,
        "work_intensity": intensity,
        "fit_summary": summary,
        "fit_reasons": reasons[:6],
        "fit_blockers": blockers[:5],
        "exclusion_bucket": excl_bucket,
        "exclusion_label": excl_label,
        "recommended_offer": offer,
        "is_reachable": is_reachable,
        "has_phone": has_phone,
        "has_email": has_email,
        "is_chain": chain,
    }


def enrich_lead_fit(lead: dict[str, Any]) -> dict[str, Any]:
    """Attach computed qualification fields onto a lead dict in place and return it."""
    lead.setdefault("client_fit_override", "")
    lead.setdefault("client_fit_note", "")
    lead.update(classify_client(lead))
    return lead


def summarize_fit(leads: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate Potential vs. Not Potential breakdown across leads."""
    total = len(leads)
    pot = [l for l in leads if l.get("client_fit") == "potential"]
    not_pot = [l for l in leads if l.get("client_fit") != "potential"]
    high = sum(1 for l in pot if l.get("client_fit_grade") == "high")
    good = sum(1 for l in pot if l.get("client_fit_grade") == "good")
    lookup = sum(1 for l in pot if l.get("client_fit_grade") == "lookup")
    reachable = sum(1 for l in pot if l.get("is_reachable"))
    with_phone = sum(1 for l in pot if l.get("has_phone"))
    with_email = sum(1 for l in pot if l.get("has_email"))
    pitch_ready = sum(
        1 for l in pot
        if l.get("is_reachable") and (l.get("tier") == "HOT" or l.get("website_status") in ("none", "broken"))
    )
    manual = sum(1 for l in leads if l.get("client_fit_source") == "manual")
    avg_pot_int = round(sum(int(l.get("work_intensity") or 0) for l in pot) / len(pot), 1) if pot else 0.0
    avg_not_int = round(sum(int(l.get("work_intensity") or 0) for l in not_pot) / len(not_pot), 1) if not_pot else 0.0

    excl_cnt = Counter((l.get("exclusion_bucket") or "other") for l in not_pot)
    exclusion_breakdown = [
        {"bucket": k, "label": EXCLUSION_LABELS.get(k, k.replace("_", " ").title()), "count": v}
        for k, v in excl_cnt.most_common()
    ]

    city_map: dict[str, dict[str, Any]] = {}
    for l in leads:
        c = (l.get("city") or "Unknown").strip() or "Unknown"
        ck = c.lower()
        if ck == "san franciso":
            ck = "san francisco"
            c = "San Francisco"
        elif c == c.lower():
            c = c.title()
        row = city_map.setdefault(ck, {"city": c, "potential": 0, "not_potential": 0, "total": 0})
        row["total"] += 1
        if l.get("client_fit") == "potential":
            row["potential"] += 1
        else:
            row["not_potential"] += 1
    by_city = sorted(city_map.values(), key=lambda x: (-x["potential"], -x["total"]))[:12]

    need_breakdown = {
        "no_website": sum(1 for l in pot if l.get("website_status") == "none"),
        "weak_website": sum(1 for l in pot if l.get("website_status") in ("none", "broken", "social_only", "outdated")),
        "needs_saas": sum(1 for l in pot if l.get("needs_saas")),
        "needs_automation": sum(1 for l in pot if l.get("needs_automation")),
    }

    return {
        "total": total,
        "potential": len(pot),
        "not_potential": len(not_pot),
        "potential_pct": round((len(pot) * 100.0) / total, 1) if total else 0.0,
        "not_potential_pct": round((len(not_pot) * 100.0) / total, 1) if total else 0.0,
        "high": high,
        "good": good,
        "lookup": lookup,
        "reachable": reachable,
        "with_phone": with_phone,
        "with_email": with_email,
        "pitch_ready": pitch_ready,
        "manual": manual,
        "avg_potential_intensity": avg_pot_int,
        "avg_not_potential_intensity": avg_not_int,
        "need_breakdown": need_breakdown,
        "exclusion_breakdown": exclusion_breakdown,
        "by_city": by_city,
    }


def _match_place(lead: dict[str, Any], place: str) -> bool:
    p = place.strip().lower()
    if not p:
        return True
    p = CITY_ALIASES.get(p, p)
    city = (lead.get("city") or "").lower()
    hood = (lead.get("neighborhood") or "").lower()
    addr = (lead.get("address") or "").lower()
    if p in ("san francisco", "san franciso"):
        return "san francis" in city or "san francis" in addr
    return p in city or p in hood or p in addr


def _format_text_list(title: str, items: list[dict[str, Any]], total_matched: int) -> str:
    if not items:
        return f"{title}\nNo companies matched this command."
    lines = [f"{title} — showing {len(items)} of {total_matched}", ""]
    for i, l in enumerate(items, 1):
        tag = "POTENTIAL" if l.get("client_fit") == "potential" else "NOT POTENTIAL"
        grade = ""
        if l.get("client_fit") == "potential":
            g = l.get("client_fit_grade")
            grade = " [TOP]" if g == "high" else (" [NEEDS CONTACT]" if g == "lookup" else "")
        place = ", ".join(x for x in [l.get("neighborhood"), l.get("city")] if x) or "—"
        rat = f"{l['rating']}★ ({l.get('review_count') or 0})" if l.get("rating") else "No rating"
        contact = " | ".join(x for x in [l.get("phone"), l.get("email")] if x) or "No contact"
        lines.append(
            f"{i:>2}. [#{l['id']}] {l['name']} — {tag}{grade} (Fit {l['client_fit_score']} · Need {l['work_intensity']})"
        )
        lines.append(f"    {l.get('category') or 'Business'} · {place} · {rat} · {contact}")
        why = l.get("fit_summary") or ""
        offer = l.get("recommended_offer") or ""
        lines.append(f"    Why: {why}" + (f" · Offer: {offer}" if l.get("client_fit") == "potential" else ""))
    if total_matched > len(items):
        lines.append("")
        lines.append(f"...and {total_matched - len(items)} more. Add `limit {total_matched}` or `all` to list every match.")
    return "\n".join(lines)


def _format_markdown_list(title: str, items: list[dict[str, Any]], total_matched: int) -> str:
    if not items:
        return f"### {title}\n_No companies matched._"
    lines = [
        f"### {title} ({len(items)} of {total_matched})",
        "",
        "| # | ID | Company | Status | Fit | Area / City | Contact | Offer / Reason |",
        "|---:|---:|---|---|---:|---|---|---|",
    ]
    for i, l in enumerate(items, 1):
        nm = str(l.get("name") or "").replace("|", "/")
        st = "Potential" if l.get("client_fit") == "potential" else "Not Potential"
        if l.get("client_fit_grade") == "high":
            st = "Potential (Top)"
        place = ", ".join(x for x in [l.get("neighborhood"), l.get("city")] if x).replace("|", "/") or "—"
        contact = " / ".join(x for x in [l.get("phone"), l.get("email")] if x).replace("|", "/") or "—"
        info = (l.get("recommended_offer") if l.get("client_fit") == "potential" else l.get("exclusion_label")) or l.get("fit_summary") or ""
        lines.append(f"| {i} | #{l['id']} | {nm} | {st} | {l['client_fit_score']} | {place} | {contact} | {info.replace('|', '/')} |")
    return "\n".join(lines)


def _format_whatsapp_list(title: str, items: list[dict[str, Any]], total_matched: int) -> str:
    if not items:
        return f"*{title}*\nNo companies matched."
    lines = [f"*{title}* ({len(items)} of {total_matched})", ""]
    for i, l in enumerate(items, 1):
        icon = "✅" if l.get("client_fit") == "potential" else "❌"
        place = l.get("neighborhood") or l.get("city") or ""
        phone = l.get("phone") or "No phone"
        offer = l.get("recommended_offer") if l.get("client_fit") == "potential" else (l.get("exclusion_label") or "Low fit")
        lines.append(f"{i}. {icon} *{l['name']}* ({place}) — {phone} · {offer} [Fit {l['client_fit_score']}]")
    return "\n".join(lines)


HELP_COMMANDS = [
    {"cmd": "/potential", "desc": "List all qualified potential clients sorted by buyer readiness"},
    {"cmd": "/potential high with-phone", "desc": "Top-priority potential clients ready to call right now"},
    {"cmd": "/potential in ahmedabad no-web", "desc": "Potential clients in Ahmedabad with no website"},
    {"cmd": "/potential saas top 15", "desc": "Top 15 potential clients needing SaaS / booking"},
    {"cmd": "/potential dental", "desc": "Potential clients in a niche (dental, salon, property, pg, ca, law, builder…)"},
    {"cmd": "/potential in dubai", "desc": "Filter by any city or neighborhood (e.g. maninagar, vasna, los angeles, dubai)"},
    {"cmd": "/potential all", "desc": "Return every matching potential client without truncation"},
    {"cmd": "/not-potential", "desc": "List companies filtered out as NOT potential with exact reasons"},
    {"cmd": "/not-potential chain", "desc": "Filter exclusions by reason (digital-ready, chain, building, ghost, low-urgency, manual)"},
    {"cmd": "/compare", "desc": "Show Potential vs. Not Potential summary counts & exclusion breakdown"},
    {"cmd": "/why #2", "desc": "Explain exactly why lead #2 is Potential or Not Potential"},
    {"cmd": "/mark #123 not Too small", "desc": "Manually mark a lead as `potential`, `not`, or `auto` (with optional note)"},
    {"cmd": "/export potential csv", "desc": "Download matching list as `csv`, `xlsx`, or `json`"},
    {"cmd": "/copy potential high", "desc": "Copy the matching potential client list to clipboard"},
    {"cmd": "/stage #70 contacted", "desc": "Move lead stage (new, qualified, contacted, replied, won, ignored)"},
    {"cmd": "/value #70 45000", "desc": "Set custom deal value on a lead"},
    {"cmd": "/tag #70 vip", "desc": "Add a custom tag to a lead"},
    {"cmd": "/task #70 Call owner", "desc": "Create a follow-up task due today for a lead"},
    {"cmd": "/organize", "desc": "Open Lead Organizer to group leads by niche & filters"},
    {"cmd": "/locations", "desc": "Browse all companies by Country → City → Area"},
    {"cmd": "/packs", "desc": "Edit Quick Packs & Packs-Only focus mode"},
    {"cmd": "/hands", "desc": "Toggle webcam hand-gesture control & Holo HUD (Alt+H)"},
    {"cmd": "/security", "desc": "Open Security Center, password lock & audit log"},
    {"cmd": "/reset", "desc": "Open the Delete All & Start New Scan dialog (requires DELETE confirmation)"},
    {"cmd": "/pipeline", "desc": "Jump to a workspace view (/radar, /clients, /pipeline, /companies, /tasks, /outreach, /analytics, /settings)"},
]


def run_command(
    raw_cmd: str,
    leads: list[dict[str, Any]],
    *,
    mutate_fn: Callable[[int, str, str | None], dict[str, Any] | None] | None = None,
    crm_fn: Callable[[str, int, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute a slash or plain-English client command against enriched leads."""
    cmd = (raw_cmd or "").strip()
    if not cmd:
        cmd = "/potential"

    low = re.sub(r"\s+", " ", cmd.lower()).strip()
    summary = summarize_fit(leads)

    # 0. Quick view navigation
    nav_map = {
        "/radar": ("radar", "Live Radar"),
        "/map": ("radar", "Live Radar"),
        "/potential-clients": ("clients", "Potential Clients"),
        "/pipeline": ("pipeline", "Sales Pipeline"),
        "/kanban": ("pipeline", "Sales Pipeline"),
        "/deals": ("pipeline", "Sales Pipeline"),
        "/companies": ("leads", "Companies"),
        "/leads": ("leads", "Companies"),
        "/organize": ("organizer", "Lead Organizer"),
        "/organizer": ("organizer", "Lead Organizer"),
        "/groups": ("organizer", "Lead Organizer"),
        "/tasks": ("tasks", "Follow-ups & Tasks"),
        "/followups": ("tasks", "Follow-ups & Tasks"),
        "/todo": ("tasks", "Follow-ups & Tasks"),
        "/outreach": ("outreach", "Outreach Hub"),
        "/templates": ("outreach", "Outreach Hub"),
        "/analytics": ("analytics", "Analytics & Intelligence"),
        "/dashboard": ("analytics", "Analytics & Intelligence"),
        "/reports": ("reports", "Daily Reports"),
        "/schedules": ("schedules", "Daily Schedule"),
        "/settings": ("settings", "Settings"),
    }
    if low in ("/locations", "/countries", "/areas", "/by-country", "/location"):
        return {
            "ok": True, "command": cmd, "action": "open_locations",
            "title": "Locations (Country → City → Area)",
            "message": "Opened Organizer in Country → City → Area mode.",
            "items": [], "total_matched": 0, "summary": summary,
            "text_list": "Opened Locations tree.", "markdown_list": "", "whatsapp_list": "",
        }
    if low in ("/packs", "/quick-packs", "/edit-packs"):
        return {
            "ok": True, "command": cmd, "action": "open_packs_modal",
            "title": "Quick Packs", "message": "Opened Quick Packs manager.",
            "items": [], "total_matched": 0, "summary": summary,
            "text_list": "Opened Quick Packs manager.", "markdown_list": "", "whatsapp_list": "",
        }
    if low in ("/hands", "/gestures", "/gesture", "/holo", "/holohands", "/jarvis"):
        return {
            "ok": True, "command": cmd, "action": "toggle_gestures",
            "title": "Holo Hands Gesture Control", "message": "Toggled webcam hand-gesture control HUD.",
            "items": [], "total_matched": 0, "summary": summary,
            "text_list": "Toggled webcam hand-gesture control HUD.", "markdown_list": "", "whatsapp_list": "",
        }
    if low in ("/security", "/sec", "/audit", "/cyber", "/lock"):
        return {
            "ok": True, "command": cmd, "action": "open_security",
            "title": "Security Center", "message": "Opened Security Center & audit log.",
            "items": [], "total_matched": 0, "summary": summary,
            "text_list": "Opened Security Center & audit log.", "markdown_list": "", "whatsapp_list": "",
        }
    if low in ("/reset", "/clear-all", "/delete-all", "/wipe"):
        return {
            "ok": True, "command": cmd, "action": "open_reset_modal",
            "title": "Reset Workspace", "message": "Opened Delete All & Start New Scan confirmation dialog.",
            "items": [], "total_matched": 0, "summary": summary,
            "text_list": "Opened reset confirmation dialog.", "markdown_list": "", "whatsapp_list": "",
        }
    if low in nav_map:
        vkey, vtitle = nav_map[low]
        return {
            "ok": True, "command": cmd, "action": "navigate", "view": vkey,
            "title": f"Opening {vtitle}", "message": f"Switched to {vtitle}.",
            "items": [], "total_matched": 0, "summary": summary,
            "text_list": f"Open view: {vtitle}", "markdown_list": "", "whatsapp_list": "",
        }

    # 0b. Quick CRM actions: /stage #id <stage>, /value #id <num>, /tag #id <tag>, /task #id <title>
    m_crm = re.match(r"^/?(stage|value|deal|tag|task|todo)\s+#?(\d+)\s+(.+)$", cmd, re.IGNORECASE)
    if m_crm and crm_fn is not None:
        kind = m_crm.group(1).lower()
        if kind == "deal":
            kind = "value"
        elif kind == "todo":
            kind = "task"
        lid = int(m_crm.group(2))
        arg = m_crm.group(3).strip()
        try:
            res_crm = crm_fn(kind, lid, arg)
            return {
                "ok": True, "command": cmd, "action": "updated",
                "title": "CRM Updated", "message": res_crm.get("message", "Updated"),
                "updated_lead": res_crm.get("lead"),
                "created_task": res_crm.get("task"),
                "items": [res_crm["lead"]] if res_crm.get("lead") else [],
                "total_matched": 1 if res_crm.get("lead") else 0,
                "summary": summary, "text_list": res_crm.get("message", "Updated"),
                "markdown_list": "", "whatsapp_list": "",
            }
        except Exception as exc:
            return {"ok": False, "command": cmd, "action": "error", "message": str(exc)}

    # 1. Help
    if low in ("/help", "help", "/commands", "commands", "?"):
        text = "MapScout Client Commands:\n\n" + "\n".join(
            f"  {c['cmd']:<34} {c['desc']}" for c in HELP_COMMANDS
        )
        return {
            "ok": True,
            "command": cmd,
            "action": "help",
            "title": "Available Client Commands",
            "message": "Type any slash command or plain-English request (e.g. \"give potential clients in ahmedabad without website\").",
            "commands": HELP_COMMANDS,
            "items": [],
            "total_matched": 0,
            "summary": summary,
            "text_list": text,
            "markdown_list": text,
            "whatsapp_list": text,
        }

    # 2. Mark / Override: /mark #123 potential|not|not-potential|auto [note]
    m_mark = re.match(
        r"^/?(?:mark|set|tag|flag)\s+#?(\d+)\s+(potential|pot|yes|not[-_ ]?potential|not|no|skip|reject|auto|reset)(?:\s+(.+))?$",
        cmd,
        re.IGNORECASE,
    )
    if m_mark:
        lead_id = int(m_mark.group(1))
        verdict_raw = m_mark.group(2).lower().replace("_", "-").replace(" ", "-")
        note = (m_mark.group(3) or "").strip()
        if verdict_raw in ("potential", "pot", "yes"):
            ov = "potential"
            label = "Potential Client"
        elif verdict_raw in ("auto", "reset"):
            ov = ""
            label = "Auto (rule-based)"
        else:
            ov = "not_potential"
            label = "Not Potential"
        if mutate_fn is None:
            return {"ok": False, "command": cmd, "action": "error", "message": "Mutation handler unavailable."}
        updated = mutate_fn(lead_id, ov, note if note else ("" if ov == "" else None))
        if not updated:
            return {"ok": False, "command": cmd, "action": "error", "message": f"Lead #{lead_id} not found."}
        msg = f"Updated #{lead_id} ({updated['name']}) → {label}" + (f" ({note})" if note else "")
        return {
            "ok": True,
            "command": cmd,
            "action": "updated",
            "title": "Client Status Updated",
            "message": msg,
            "updated_lead": updated,
            "items": [updated],
            "total_matched": 1,
            "summary": summary,
            "text_list": msg,
            "markdown_list": f"**{msg}**",
            "whatsapp_list": msg,
        }

    # 3. Why / Inspect single lead
    m_why = re.match(r"^/?(?:why|inspect|check|explain|show)\s+#?(\d+)$", cmd, re.IGNORECASE)
    if m_why:
        lead_id = int(m_why.group(1))
        found = next((l for l in leads if int(l.get("id") or 0) == lead_id), None)
        if not found:
            return {"ok": False, "command": cmd, "action": "error", "message": f"Lead #{lead_id} not found."}
        verdict = "POTENTIAL CLIENT" if found["client_fit"] == "potential" else "NOT A POTENTIAL CLIENT"
        lines = [
            f"[#{lead_id}] {found['name']} — {verdict} ({found['client_fit_source'].upper()})",
            f"Fit Score: {found['client_fit_score']}/100 · Work Intensity: {found['work_intensity']}/100 · Overall: {found['overall_score']}/100",
            f"Website: {found['website_status']} · SaaS: {found['saas_score']} · Auto: {found['automation_score']} · Reviews: {found.get('review_count') or 0}",
            f"Contact: {found.get('phone') or 'No phone'} | {found.get('email') or 'No email'}",
            f"Offer: {found['recommended_offer']}",
        ]
        if found["fit_reasons"]:
            lines.append("Why potential: " + "; ".join(found["fit_reasons"]))
        if found["fit_blockers"]:
            lines.append("Blockers / notes: " + "; ".join(found["fit_blockers"]))
        txt = "\n".join(lines)
        return {
            "ok": True,
            "command": cmd,
            "action": "inspect",
            "title": f"Qualification Check — #{lead_id}",
            "message": f"{found['name']} is classified as {verdict}.",
            "items": [found],
            "total_matched": 1,
            "summary": summary,
            "text_list": txt,
            "markdown_list": txt,
            "whatsapp_list": txt,
        }

    # 4. Summary / Compare
    if re.search(r"^/?(stats|summary|compare|report|count|counts|overview)\b", low) or "compare" in low:
        lines = [
            f"Potential vs. Not Potential Summary ({summary['total']} tracked companies)",
            f"  ✅ Potential Clients:     {summary['potential']} ({summary['potential_pct']}%) — {summary['high']} Top Priority, {summary['good']} Qualified, {summary['lookup']} Needs Contact",
            f"     Reachable (phone/email): {summary['reachable']} · Pitch-Ready Now: {summary['pitch_ready']}",
            f"     Needs: {summary['need_breakdown']['no_website']} No Website · {summary['need_breakdown']['needs_saas']} SaaS · {summary['need_breakdown']['needs_automation']} Automation",
            f"  ❌ Not Potential Clients: {summary['not_potential']} ({summary['not_potential_pct']}%)",
        ]
        for ex in summary["exclusion_breakdown"]:
            lines.append(f"     • {ex['label']}: {ex['count']}")
        if summary["manual"]:
            lines.append(f"  ✎ Manual overrides: {summary['manual']}")
        lines.append("")
        lines.append("Top Cities (Potential / Total):")
        for c in summary["by_city"][:8]:
            lines.append(f"  • {c['city']}: {c['potential']} / {c['total']}")
        txt = "\n".join(lines)
        return {
            "ok": True,
            "command": cmd,
            "action": "summary",
            "title": "Potential vs. Not Potential Summary",
            "message": f"{summary['potential']} potential ({summary['potential_pct']}%) vs {summary['not_potential']} not potential ({summary['not_potential_pct']}%).",
            "items": [],
            "total_matched": summary["total"],
            "summary": summary,
            "text_list": txt,
            "markdown_list": txt,
            "whatsapp_list": txt,
        }

    # 5. Query / List / Export / Copy parsing
    action = "list"
    export_fmt = "csv"
    if re.search(r"\bexport\b|\bdownload\b", low) or low.startswith("/export"):
        action = "download"
        if re.search(r"\b(xlsx|excel)\b", low):
            export_fmt = "xlsx"
        elif re.search(r"\bjson\b", low):
            export_fmt = "json"
        else:
            export_fmt = "csv"
    elif re.search(r"\bcopy\b", low) or low.startswith("/copy"):
        action = "copy"

    # Determine fit scope
    if re.search(r"not[-_ ]?potential|not[-_ ]?fit|non[-_ ]?potential|rejected|disqualified|excluded|skip|^/?not\b", low):
        fit = "not_potential"
    elif re.search(r"^/?all\b|\blist all\b|\bshow all\b|\bboth\b", low):
        fit = "all"
    else:
        fit = "potential"

    # Grade filter
    grade = ""
    if fit == "potential":
        if re.search(r"\b(high|top[-_ ]?priority|priority|hot|best|pitch[-_ ]?ready)\b", low):
            grade = "high"
        elif re.search(r"\b(lookup|needs[-_ ]?contact|no[-_ ]?contact)\b", low):
            grade = "lookup"
        elif re.search(r"\bgood\b", low):
            grade = "good"

    # Need filter
    need = ""
    if re.search(r"\b(no[-_ ]?web|noweb|no[-_ ]?website|without[-_ ]?website|missing[-_ ]?website)\b", low):
        need = "no_website"
    elif re.search(r"\b(weak[-_ ]?web|broken|social[-_ ]?only|outdated|--need\s+web|need:web|\bweb\b)\b", low):
        if "broken" in low:
            need = "broken"
        elif "social" in low:
            need = "social_only"
        elif "outdated" in low:
            need = "outdated"
        else:
            need = "weak_website"
    elif re.search(r"\bsaas\b", low):
        need = "saas"
    elif re.search(r"\b(auto|automation)\b", low) and not re.search(r"\bauto[-_ ]?rule\b", low):
        need = "automation"

    # Contact filter
    has_phone = bool(re.search(r"\b(with[-_ ]?phone|has[-_ ]?phone|phone|call)\b", low))
    has_email = bool(re.search(r"\b(with[-_ ]?email|has[-_ ]?email|email)\b", low))
    reachable_only = bool(re.search(r"\b(reachable|contactable|with[-_ ]?contact|pitch[-_ ]?ready)\b", low))

    # Stage / source filter
    uncontacted = bool(re.search(r"\b(uncontacted|fresh|new[-_ ]?only)\b", low))
    manual_only = bool(re.search(r"\b(manual|overridden)\b", low))

    # Exclusion reason filter (for not_potential)
    excl_filter = ""
    for bkey, pat in [
        ("enterprise_chain", r"\b(chain|chains|enterprise|franchise|brand)\b"),
        ("digital_ready", r"\b(digital[-_ ]?ready|ready|active[-_ ]?site)\b"),
        ("no_contact_building", r"\b(building|residential|apartment[-_ ]?pin)\b"),
        ("ghost_listing", r"\b(ghost|unverified|zero[-_ ]?review)\b"),
        ("no_contact_low_signal", r"\b(low[-_ ]?signal)\b"),
        ("low_urgency", r"\b(low[-_ ]?urgency|minor)\b"),
        ("closed", r"\b(closed)\b"),
        ("manual_excluded", r"\b(manual|reason:manual)\b"),
    ]:
        if re.search(pat, low):
            if fit == "not_potential" or f"reason:{bkey}" in low:
                excl_filter = bkey
                break

    # Numeric thresholds
    min_reviews = 0
    m_rev = re.search(r"reviews?\s*(?:>=|>|:)\s*(\d+)", low)
    if m_rev:
        min_reviews = int(m_rev.group(1))
    min_score = 0
    m_sc = re.search(r"score\s*(?:>=|>|:)\s*(\d+)", low)
    if m_sc:
        min_score = int(m_sc.group(1))

    # Limit
    limit = 500 if action == "download" else 50
    if re.search(r"\ball\b", low) and fit != "all":
        limit = 1000
    m_lim = re.search(r"\b(?:top|limit|first|max)\s*[:=]?\s*(\d+)\b", low)
    if m_lim:
        limit = max(1, min(1000, int(m_lim.group(1))))

    # Sort
    sort_by = "fit"
    m_sort = re.search(r"(?:sort|--sort)[:=\s]+(fit|intensity|score|reviews|newest|name)\b", low)
    if m_sort:
        sort_by = m_sort.group(1)

    # City / Area extraction
    place = ""
    m_city_flag = re.search(r"(?:--city|\bcity|\barea|\bin)[:=\s]+[\"']?([a-zA-Z\s-]{2,36})[\"']?", low)
    stop_words = {
        "no", "web", "noweb", "no-web", "no-website", "weak-web", "website", "without",
        "broken", "social", "social-only", "outdated", "saas", "auto", "automation",
        "hot", "high", "good", "lookup", "top", "top-priority", "priority", "best",
        "limit", "first", "max", "with", "with-phone", "has-phone", "phone", "call",
        "with-email", "has-email", "email", "reachable", "contact", "no-contact",
        "needs-contact", "pitch-ready", "uncontacted", "manual", "csv", "xlsx",
        "excel", "json", "all", "sort", "by", "dental", "salon", "property",
        "real", "estate", "pg", "cafe", "restaurant", "gym", "clinic", "ca", "law",
        "builder", "flat", "and", "only", "for", "that", "who", "are", "have",
        "need", "needing", "potential", "not", "not-potential", "clients", "client",
        "chain", "digital-ready", "building", "ghost", "low-urgency", "closed",
    }
    if m_city_flag:
        cand_words = []
        for w in m_city_flag.group(1).strip().split():
            if w in stop_words or any(w.startswith(px) for px in ("--", "reviews", "score", "sort:", "reason:", "need:", "city:", "niche:")):
                break
            cand_words.append(w)
        place = " ".join(cand_words).strip()
    if not place:
        # Match against known cities/neighborhoods present in DB (longest first)
        known_places: set[str] = set(CITY_ALIASES.keys())
        for l in leads:
            for field in ("city", "neighborhood"):
                v = (l.get(field) or "").strip().lower()
                if len(v) >= 4 and v not in stop_words:
                    known_places.add(v)
        for kp in sorted(known_places, key=len, reverse=True):
            if re.search(r"(?<![a-z])" + re.escape(kp) + r"(?![a-z])", low):
                place = kp
                break

    # Niche / Category extraction
    niche_label = ""
    niche_terms: tuple[str, ...] = ()
    m_niche = re.search(r"(?:--niche|niche|category)[:=\s]+[\"']?([a-zA-Z\s-]{2,28})[\"']?", low)
    if m_niche:
        nv = m_niche.group(1).strip()
        niche_label = nv
        niche_terms = (nv,)
    else:
        for nk, terms in NICHE_KEYWORDS.items():
            if re.search(r"(?<![a-z])" + re.escape(nk) + r"s?(?![a-z])", low):
                if nk == "auto" and need == "automation":
                    continue
                if nk == "la":
                    continue
                niche_label = nk
                niche_terms = terms
                break

    # Filter leads
    matched: list[dict[str, Any]] = []
    for l in leads:
        if fit != "all" and l.get("client_fit") != fit:
            continue
        if grade and l.get("client_fit_grade") != grade:
            continue
        if need == "no_website" and l.get("website_status") != "none":
            continue
        if need == "weak_website" and l.get("website_status") not in ("none", "broken", "social_only", "outdated"):
            continue
        if need in ("broken", "social_only", "outdated") and l.get("website_status") != need:
            continue
        if need == "saas" and not l.get("needs_saas"):
            continue
        if need == "automation" and not l.get("needs_automation"):
            continue
        if has_phone and not l.get("has_phone"):
            continue
        if has_email and not l.get("has_email"):
            continue
        if reachable_only and not l.get("is_reachable"):
            continue
        if uncontacted and (l.get("stage") or "new") not in ("new", "qualified"):
            continue
        if manual_only and l.get("client_fit_source") != "manual":
            continue
        if excl_filter and l.get("exclusion_bucket") != excl_filter:
            continue
        if min_reviews and int(l.get("review_count") or 0) < min_reviews:
            continue
        if min_score and int(l.get("overall_score") or 0) < min_score:
            continue
        if place and not _match_place(l, place):
            continue
        if niche_terms:
            hay = f"{l.get('category') or ''} {l.get('search_niche') or ''} {l.get('name') or ''}".lower()
            if not any(t in hay for t in niche_terms):
                continue
        matched.append(l)

    # Sort
    if sort_by == "intensity":
        matched.sort(key=lambda l: (-int(l.get("work_intensity") or 0), -int(l.get("client_fit_score") or 0), -int(l.get("review_count") or 0)))
    elif sort_by == "score":
        matched.sort(key=lambda l: (-int(l.get("overall_score") or 0), -int(l.get("review_count") or 0)))
    elif sort_by == "reviews":
        matched.sort(key=lambda l: (-int(l.get("review_count") or 0), -int(l.get("client_fit_score") or 0)))
    elif sort_by == "newest":
        matched.sort(key=lambda l: -int(l.get("id") or 0))
    elif sort_by == "name":
        matched.sort(key=lambda l: (l.get("name") or "").lower())
    else:
        grade_ord = {"high": 0, "good": 1, "lookup": 2, "not_fit": 3}
        matched.sort(key=lambda l: (
            grade_ord.get(l.get("client_fit_grade") or "not_fit", 3),
            -int(l.get("client_fit_score") or 0),
            -int(l.get("work_intensity") or 0),
            -int(l.get("review_count") or 0),
        ))

    total_matched = len(matched)
    items = matched[:limit]

    # Build human-readable title
    title_parts = [
        "Potential Clients" if fit == "potential" else ("Not Potential Clients" if fit == "not_potential" else "All Companies")
    ]
    if grade == "high":
        title_parts.append("Top Priority")
    elif grade == "lookup":
        title_parts.append("Needs Contact Lookup")
    if need:
        title_parts.append(need.replace("_", " ").title())
    if niche_label:
        title_parts.append(niche_label.title())
    if place:
        disp_place = "San Francisco" if place in ("sf", "san franciso", "san francisco") else ("Los Angeles" if place == "la" else place.title())
        title_parts.append(f"in {disp_place}")
    if has_phone:
        title_parts.append("With Phone")
    if has_email:
        title_parts.append("With Email")
    if excl_filter:
        title_parts.append(EXCLUSION_LABELS.get(excl_filter, excl_filter))
    title = " · ".join(title_parts)

    # Export URL
    q_params: dict[str, str] = {"format": export_fmt}
    if fit != "all":
        q_params["fit"] = fit
    if grade:
        q_params["grade"] = grade
    if need:
        q_params["need"] = need
    if place:
        q_params["city"] = "san francis" if place in ("sf", "san franciso", "san francisco") else ("los angeles" if place == "la" else place)
    if niche_label:
        q_params["q"] = niche_label
    if has_phone:
        q_params["has_phone"] = "1"
    if has_email:
        q_params["has_email"] = "1"
    if excl_filter:
        q_params["exclusion"] = excl_filter
    download_url = "/api/leads/export?" + urlencode(q_params)

    msg = f"Found {total_matched} matching {'company' if total_matched == 1 else 'companies'}"
    if total_matched > len(items):
        msg += f" (showing top {len(items)})"
    if action == "download":
        msg += f" — ready to download as {export_fmt.upper()}."
    elif action == "copy":
        msg += " — copied list to clipboard."

    return {
        "ok": True,
        "command": cmd,
        "action": action,
        "export_format": export_fmt,
        "download_url": download_url,
        "title": title,
        "message": msg,
        "filters": {
            "fit": fit, "grade": grade, "need": need, "place": place,
            "niche": niche_label, "has_phone": has_phone, "has_email": has_email,
            "exclusion": excl_filter, "limit": limit, "sort": sort_by,
        },
        "items": items,
        "total_matched": total_matched,
        "summary": summary,
        "text_list": _format_text_list(title, items, total_matched),
        "markdown_list": _format_markdown_list(title, items, total_matched),
        "whatsapp_list": _format_whatsapp_list(title, items, total_matched),
    }
