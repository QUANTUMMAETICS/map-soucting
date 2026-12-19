/* MapScout AI — Lead Organizer (Group & Filter by Niche, Quick Pack, and any facet) */

(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  const STORAGE_KEY = "mapscout_organizer_prefs_v1";
  const PALETTE = ["#06b6d4", "#10b981", "#6366f1", "#f59e0b", "#ec4899", "#8b5cf6", "#14b8a6", "#f97316", "#38bdf8", "#a855f7"];

  const VERTICAL_LABELS = {
    healthcare: "Healthcare & Clinics",
    realestate: "Property & Real Estate",
    beauty: "Beauty & Wellness",
    fitness: "Fitness & Sports",
    restaurant: "Food & Dining",
    automotive: "Automotive & Repair",
    professional: "Professional & B2B",
    retail: "Retail & Shopping",
    education: "Education & Training",
    hospitality: "Hospitality & Travel",
    home_services: "Home Services",
    industrial: "Industrial & Logistics",
    legal: "Legal & Finance",
    other: "Other",
  };

  const COUNTRY_FLAGS = {
    "India": "🇮🇳", "Thailand": "🇹🇭", "Finland": "🇫🇮", "United States": "🇺🇸",
    "United Kingdom": "🇬🇧", "Canada": "🇨🇦", "Australia": "🇦🇺", "New Zealand": "🇳🇿",
    "United Arab Emirates": "🇦🇪", "Saudi Arabia": "🇸🇦", "Qatar": "🇶🇦", "Kuwait": "🇰🇼",
    "Bahrain": "🇧🇭", "Oman": "🇴🇲", "Singapore": "🇸🇬", "Malaysia": "🇲🇾",
    "Indonesia": "🇮🇩", "Philippines": "🇵🇭", "Vietnam": "🇻🇳", "Japan": "🇯🇵",
    "South Korea": "🇰🇷", "China": "🇨🇳", "Hong Kong": "🇭🇰", "Taiwan": "🇹🇼",
    "Germany": "🇩🇪", "France": "🇫🇷", "Spain": "🇪🇸", "Italy": "🇮🇹",
    "Netherlands": "🇳🇱", "Belgium": "🇧🇪", "Switzerland": "🇨🇭", "Austria": "🇦🇹",
    "Poland": "🇵🇱", "Sweden": "🇸🇪", "Norway": "🇳🇴", "Denmark": "🇩🇰",
    "Ireland": "🇮🇪", "Portugal": "🇵🇹", "Greece": "🇬🇷", "Czechia": "🇨🇿",
    "Russia": "🇷🇺", "Turkey": "🇹🇷", "Ukraine": "🇺🇦", "Brazil": "🇧🇷",
    "Mexico": "🇲🇽", "Argentina": "🇦🇷", "Chile": "🇨🇱", "Colombia": "🇨🇴",
    "South Africa": "🇿🇦", "Nigeria": "🇳🇬", "Kenya": "🇰🇪", "Egypt": "🇪🇬",
    "Pakistan": "🇵🇰", "Bangladesh": "🇧🇩", "Sri Lanka": "🇱🇰", "Nepal": "🇳🇵",
    "Israel": "🇮🇱", "Romania": "🇷🇴", "Hungary": "🇭🇺", "Croatia": "🇭🇷",
    "Estonia": "🇪🇪", "Latvia": "🇱🇻", "Lithuania": "🇱🇹", "Iceland": "🇮🇸",
  };
  function countryFlag(name) { return COUNTRY_FLAGS[name] || "🌐"; }
  function fmtPlace(l) {
    const seen = new Set();
    return [l.neighborhood, l.city, l.country].filter((v) => {
      const s = (v || "").trim();
      if (!s) return false;
      const k = s.toLowerCase();
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    }).join(", ");
  }
  function axisDisplay(name, axis) {
    return axis === "country" ? `${countryFlag(name)} ${name}` : name;
  }

  const AXIS_LABELS = {
    niche: "Niche",
    country: "Country",
    pack: "Quick Pack",
    category: "Category",
    vertical: "Industry",
    area: "Area",
    city: "City",
    website: "Website Status",
    fit: "Client Fit",
    tier: "Priority Tier",
    stage: "Pipeline Stage",
    need: "Work Need",
    contact: "Contactability",
    run: "Scan Run",
    list: "Saved List",
  };

  const RECIPES = [
    { id: "loc_tree", label: "Country → City → Area", groupBy: "country", subGroupBy: "city", layout: "tree" },
    { id: "niche", label: "By Niche", groupBy: "niche", subGroupBy: "", layout: "folders" },
    { id: "country_niche", label: "Country → Niche", groupBy: "country", subGroupBy: "niche", layout: "folders" },
    { id: "city_area", label: "City → Area", groupBy: "city", subGroupBy: "area", layout: "folders" },
    { id: "niche_web", label: "Niche → Website", groupBy: "niche", subGroupBy: "website", layout: "folders" },
    { id: "pack_niche", label: "Quick Pack → Niche", groupBy: "pack", subGroupBy: "niche", layout: "folders" },
    { id: "area_niche", label: "Area → Niche", groupBy: "area", subGroupBy: "niche", layout: "folders" },
    { id: "niche_fit", label: "Niche → Client Fit", groupBy: "niche", subGroupBy: "fit", layout: "folders" },
    { id: "web_niche", label: "Website → Niche", groupBy: "website", subGroupBy: "niche", layout: "folders" },
  ];

  const SEMANTIC_COLORS = {
    "No Website": "#ef4444",
    "Broken Site": "#f97316",
    "Social Only": "#f59e0b",
    "Outdated Site": "#eab308",
    "Active Site": "#10b981",
    "Top Priority": "#10b981",
    "Good Fit": "#06b6d4",
    "Lookup Needed": "#f59e0b",
    "Not Potential": "#64748b",
    "HOT (76+)": "#ef4444",
    "WARM (54–75)": "#f59e0b",
    "WATCH (<54)": "#64748b",
    "New": "#38bdf8",
    "Qualified": "#06b6d4",
    "Contacted": "#6366f1",
    "Replied": "#a855f7",
    "Won": "#10b981",
    "Ignored": "#64748b",
    "Full Stack": "#ec4899",
    "Website Build": "#ef4444",
    "SaaS + Auto": "#8b5cf6",
    "Needs SaaS": "#6366f1",
    "Needs Automation": "#f59e0b",
    "Digital Ready": "#10b981",
  };

  function loadPrefs() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) return JSON.parse(raw);
    } catch {}
    return {};
  }

  const saved = loadPrefs();
  const oState = {
    groupBy: saved.groupBy || "niche",
    subGroupBy: saved.subGroupBy || "",
    groupSort: saved.groupSort || "count",
    leadSort: saved.leadSort || "score",
    layout: saved.layout || "folders", // "folders" | "board" | "tree"
    lastStdLayout: (saved.layout === "board" ? "board" : "folders"),
    focusedKey: "", // empty = show all groups
    expandedKeys: new Set(),
    collapsedKeys: new Set(),
    showAllKeys: new Set(),
    activeSubTab: {}, // groupKey -> "" (all) or subKey
    lastGroups: [],
    lastMatchedCount: 0,
    treeQuery: "",
    treeFocusCountry: "",
    treeFocusCity: "",
    treeOpenCountries: new Set(),
    treeClosedCountries: new Set(),
    treeOpenCities: new Set(),
    treeClosedCities: new Set(),
    treeSelectedArea: {}, // "country||city" -> areaName or "__ALL__"
    treeShowAll: new Set(),
    treeShowAllAreas: new Set(),
    lastTree: [],
    treeNodeMap: new Map(),
  };

  let app = null;

  function savePrefs() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify({
        groupBy: oState.groupBy,
        subGroupBy: oState.subGroupBy,
        groupSort: oState.groupSort,
        leadSort: oState.leadSort,
        layout: oState.layout,
      }));
    } catch {}
  }

  function estVal(l) {
    return window.MapScoutCRM ? window.MapScoutCRM.estimateDealValue(l) : Number(l.deal_value || 0);
  }

  function fmtVal(n) {
    if (window.MapScoutCRM) return window.MapScoutCRM.fmtMoney(n, true);
    return `₹${Math.round(n || 0).toLocaleString()}`;
  }

  function matchLeadPackName(l) {
    const mp = window.MapScoutPacks;
    if (!mp || !mp.state?.packs?.length) return "Other / Unmatched";
    const packs = mp.state.packs;
    const enabled = packs.filter((p) => p.enabled);
    for (const p of enabled) {
      if (mp.leadMatchesPack(l, p.id)) return p.name;
    }
    for (const p of packs) {
      if (!p.enabled && mp.leadMatchesPack(l, p.id)) return `${p.name} (paused)`;
    }
    return "Other / Unmatched";
  }

  function keyForAxis(l, axis) {
    if (axis === "niche") return (l.search_niche || l.category || "Uncategorized").trim() || "Uncategorized";
    if (axis === "country") return (l.country || "Other / Unlisted").trim() || "Other / Unlisted";
    if (axis === "pack") return matchLeadPackName(l);
    if (axis === "category") return (l.category || "Uncategorized").trim() || "Uncategorized";
    if (axis === "vertical") {
      const v = (l.vertical || "other").toLowerCase();
      return VERTICAL_LABELS[v] || v;
    }
    if (axis === "area") return (l.neighborhood || l.city || "Unknown Area").trim() || "Unknown Area";
    if (axis === "city") return (l.city || "Unknown City").trim() || "Unknown City";
    if (axis === "website") {
      const ws = l.website_status || "none";
      if (ws === "none") return "No Website";
      if (ws === "broken") return "Broken Site";
      if (ws === "social_only") return "Social Only";
      if (ws === "outdated") return "Outdated Site";
      return "Active Site";
    }
    if (axis === "fit") {
      if (l.client_fit !== "potential") return "Not Potential";
      if (l.client_fit_grade === "high") return "Top Priority";
      if (l.client_fit_grade === "good") return "Good Fit";
      return "Lookup Needed";
    }
    if (axis === "tier") {
      if (l.tier === "HOT") return "HOT (76+)";
      if (l.tier === "WARM") return "WARM (54–75)";
      return "WATCH (<54)";
    }
    if (axis === "stage") {
      const st = (l.stage || "new").toLowerCase();
      return st[0].toUpperCase() + st.slice(1);
    }
    if (axis === "need") {
      const weak = ["none", "broken", "social_only", "outdated"].includes(l.website_status || "none");
      if (weak && l.needs_saas && l.needs_automation) return "Full Stack";
      if (weak) return "Website Build";
      if (l.needs_saas && l.needs_automation) return "SaaS + Auto";
      if (l.needs_saas) return "Needs SaaS";
      if (l.needs_automation) return "Needs Automation";
      return "Digital Ready";
    }
    if (axis === "contact") {
      const hp = Boolean((l.phone || "").trim());
      const he = Boolean((l.email || "").trim());
      if (hp && he) return "Phone + Email";
      if (hp) return "Phone Only";
      if (he) return "Email Only";
      return "No Contact";
    }
    if (axis === "run") {
      const rid = l.last_run_id || l.first_run_id;
      if (!rid) return "Manual / Imported";
      const r = (app?.state?.runs || []).find((x) => Number(x.id) === Number(rid));
      return r ? `Run #${rid} · ${(r.location || "").split(",")[0]}` : `Run #${rid}`;
    }
    if (axis === "list") {
      const lists = (window.MapScoutCRM?.state?.lists || []).filter((lst) => (lst.lead_ids || []).includes(l.id));
      return lists.length ? lists[0].name : "Not in any list";
    }
    return "Other";
  }

  function sortLeadsInPlace(arr, sort) {
    arr.sort((a, b) => {
      if (sort === "newest") return b.id - a.id;
      if (sort === "fit") return ((b.client_fit_score || 0) - (a.client_fit_score || 0)) || (b.overall_score - a.overall_score);
      if (sort === "value") return estVal(b) - estVal(a) || (b.overall_score - a.overall_score);
      if (sort === "reviews") return (b.review_count || 0) - (a.review_count || 0);
      if (sort === "rating_high") return (b.rating ?? -1) - (a.rating ?? -1);
      if (sort === "rating_low") return (a.rating ?? 99) - (b.rating ?? 99);
      if (sort === "name_asc") return (a.name || "").localeCompare(b.name || "");
      return (b.overall_score - a.overall_score) || ((b.review_count || 0) - (a.review_count || 0));
    });
  }

  function buildGroups(leads) {
    const map = new Map();
    const subAxis = oState.subGroupBy && oState.subGroupBy !== oState.groupBy ? oState.subGroupBy : "";

    leads.forEach((l) => {
      const key = keyForAxis(l, oState.groupBy);
      let g = map.get(key);
      if (!g) {
        g = {
          key,
          name: key,
          leads: [],
          potential: 0,
          noWeb: 0,
          saas: 0,
          auto: 0,
          hot: 0,
          scoreSum: 0,
          valueSum: 0,
          subMap: new Map(),
        };
        map.set(key, g);
      }
      g.leads.push(l);
      if (l.client_fit === "potential") g.potential++;
      if ((l.website_status || "none") === "none") g.noWeb++;
      if (l.needs_saas) g.saas++;
      if (l.needs_automation) g.auto++;
      if (l.tier === "HOT") g.hot++;
      g.scoreSum += Number(l.overall_score || 0);
      g.valueSum += estVal(l);

      if (subAxis) {
        const sk = keyForAxis(l, subAxis);
        let sg = g.subMap.get(sk);
        if (!sg) { sg = { key: sk, name: sk, leads: [] }; g.subMap.set(sk, sg); }
        sg.leads.push(l);
      }
    });

    const groups = Array.from(map.values()).map((g) => {
      g.avgScore = g.leads.length ? Math.round(g.scoreSum / g.leads.length) : 0;
      sortLeadsInPlace(g.leads, oState.leadSort);
      g.subs = Array.from(g.subMap.values()).sort((a, b) => b.leads.length - a.leads.length || a.name.localeCompare(b.name));
      g.subs.forEach((sg) => sortLeadsInPlace(sg.leads, oState.leadSort));
      return g;
    });

    const gs = oState.groupSort;
    groups.sort((a, b) => {
      if (gs === "avg_score") return (b.avgScore - a.avgScore) || (b.leads.length - a.leads.length);
      if (gs === "potential") return (b.potential - a.potential) || (b.leads.length - a.leads.length);
      if (gs === "no_web") return (b.noWeb - a.noWeb) || (b.leads.length - a.leads.length);
      if (gs === "hot") return (b.hot - a.hot) || (b.leads.length - a.leads.length);
      if (gs === "value") return (b.valueSum - a.valueSum) || (b.leads.length - a.leads.length);
      if (gs === "name_asc") return a.name.localeCompare(b.name);
      return (b.leads.length - a.leads.length) || (b.avgScore - a.avgScore);
    });

    groups.forEach((g, idx) => {
      g.color = SEMANTIC_COLORS[g.name] || PALETTE[idx % PALETTE.length];
    });
    return groups;
  }

  function isExpanded(key, idx, totalGroups) {
    if (oState.focusedKey === key) return true;
    if (oState.collapsedKeys.has(key)) return false;
    if (oState.expandedKeys.has(key)) return true;
    return totalGroups <= 4 ? true : idx < 2;
  }

  function populateFilterSelects() {
    if (!app) return;
    const all = app.state.allLeads || [];
    const bf = app.state.leadFilters || {};
    const adv = window.MapScoutFilters?.state?.adv || {};

    const fill = (id, placeholder, opts, curVal) => {
      const el = $(id);
      if (!el) return;
      el.innerHTML = `<option value="">${placeholder}</option>` + opts.map((o) =>
        `<option value="${app.esc(o.v)}">${app.esc(o.l)}</option>`
      ).join("");
      el.value = curVal ?? "";
    };
    const countBy = (arr, fn) => {
      const m = new Map();
      arr.forEach((x) => { const k = (fn(x) || "").trim(); if (k) m.set(k, (m.get(k) || 0) + 1); });
      return Array.from(m.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    };

    // Quick Packs
    const packs = window.MapScoutPacks?.state?.packs || [];
    fill("#orgPack", "All quick packs", packs.map((p) => ({ v: String(p.id), l: `${p.name}${p.enabled ? "" : " (paused)"}` })), adv.quickPack || "");

    // Niches
    fill("#orgNiche", "All niches", countBy(all, (l) => l.search_niche || l.category).map(([v, c]) => ({ v, l: `${v} (${c})` })), adv.niche || "");

    // Countries -> Cities -> Areas (3-level cascading)
    fill("#orgCountry", "All countries", countBy(all, (l) => l.country).map(([v, c]) => ({ v, l: `${countryFlag(v)} ${v} (${c})` })), bf.country || "");
    const coPool = bf.country ? all.filter((l) => (l.country || "").trim().toLowerCase() === bf.country.trim().toLowerCase()) : all;
    fill("#orgCity", bf.country ? `All cities in ${bf.country}` : "All cities", countBy(coPool, (l) => l.city).map(([v, c]) => ({ v, l: `${v} (${c})` })), bf.city || "");
    const cPool = bf.city ? coPool.filter((l) => (l.city || "").toLowerCase().includes(bf.city.toLowerCase())) : coPool;
    fill("#orgArea", bf.city ? `All areas in ${bf.city}` : "All areas", countBy(cPool, (l) => l.neighborhood).map(([v, c]) => ({ v, l: `${v} (${c})` })), adv.neighborhood || "");

    // Saved filter views
    const sfs = window.MapScoutFilters?.state?.savedFilters || [];
    fill("#orgSavedFilter", "Saved filters…", sfs.map((sf) => ({ v: String(sf.id), l: sf.name })), "");

    // Sync scalar inputs from shared filter state
    if ($("#orgSearch") && document.activeElement !== $("#orgSearch")) $("#orgSearch").value = bf.q || "";
    if ($("#orgFit")) $("#orgFit").value = adv.fit || "";
    if ($("#orgWeb")) $("#orgWeb").value = adv.websiteStatus || "";
    if ($("#orgNeed")) $("#orgNeed").value = adv.workNeed || "";
    if ($("#orgTier")) $("#orgTier").value = adv.tier || "";
    if ($("#orgStage")) $("#orgStage").value = bf.stage || "";
    if ($("#orgContact")) {
      $("#orgContact").value = adv.contacted === "never" ? "uncontacted" : (adv.hasPhone === "yes" ? "phone" : (adv.hasEmail === "yes" ? "email" : (adv.reachable === "any" ? "any" : "")));
    }
    if ($("#orgMinRat")) $("#orgMinRat").value = adv.ratingMin || "";
    if ($("#orgMinRev")) $("#orgMinRev").value = adv.reviewsMin || "";

    // Sync organizer controls
    if ($("#orgGroupBy")) $("#orgGroupBy").value = oState.groupBy;
    if ($("#orgSubGroupBy")) $("#orgSubGroupBy").value = oState.subGroupBy;
    if ($("#orgGroupSort")) $("#orgGroupSort").value = oState.groupSort;
    if ($("#orgLeadSort")) $("#orgLeadSort").value = oState.leadSort;
    $$("[data-org-layout]").forEach((b) => b.classList.toggle("active", b.dataset.orgLayout === oState.layout));

    // Dim Group-by / Split-by dropdowns when viewing 3-level Location Tree
    const isTree = oState.layout === "tree";
    const h2 = $("#view-organizer .section-title");
    if (h2) h2.textContent = isTree ? "Locations (Country → City → Area)" : "Lead Organizer";
    $("#orgGroupByWrap")?.classList.toggle("is-dimmed", isTree);
    $("#orgSubGroupByWrap")?.classList.toggle("is-dimmed", isTree);

    // Sync recipe active pills
    $$("[data-org-recipe]").forEach((b) => {
      const r = RECIPES.find((x) => x.id === b.dataset.orgRecipe);
      const isAct = r && (r.layout === "tree"
        ? isTree
        : (!isTree && r.groupBy === oState.groupBy && r.subGroupBy === oState.subGroupBy));
      b.classList.toggle("active", Boolean(isAct));
    });
  }

  function renderActiveChips() {
    const bar = $("#orgActiveChips");
    if (!bar || !window.MapScoutFilters) return;
    const chips = window.MapScoutFilters.buildChips();
    bar.classList.toggle("hidden", chips.length === 0);
    if (!chips.length) { bar.innerHTML = ""; return; }
    bar.innerHTML = chips.map((c, i) =>
      `<span class="af-chip">${app.esc(c.label)} <button type="button" data-org-rm="${i}" aria-label="Remove">×</button></span>`
    ).join("") + `<div class="af-chip-actions"><button type="button" class="link-btn-xs txt-danger" id="orgClearAllFiltersBtn">Clear all filters</button></div>`;
    bar.querySelectorAll("[data-org-rm]").forEach((b) => b.addEventListener("click", () => {
      chips[Number(b.dataset.orgRm)].clear();
      oState.focusedKey = "";
      window.MapScoutFilters.syncPanelFromState?.();
      window.MapScoutFilters.renderChipsAndBadges?.();
      render();
    }));
    $("#orgClearAllFiltersBtn")?.addEventListener("click", () => {
      window.MapScoutFilters.resetAllFilters();
      oState.focusedKey = "";
      oState.treeFocusCountry = "";
      oState.treeFocusCity = "";
      oState.treeQuery = "";
      render();
    });
  }

  function renderTableRows(leads) {
    const crm = window.MapScoutCRM;
    const stages = ["new", "qualified", "contacted", "replied", "won", "ignored"];
    return leads.map((l) => {
      const rat = l.rating ? `<strong>${l.rating}★</strong> <span class="muted-sm">(${(l.review_count || 0).toLocaleString()})</span>` : `<span class="muted-sm">—</span>`;
      const stageOpts = stages.map((st) => `<option value="${st}"${l.stage === st ? " selected" : ""}>${st[0].toUpperCase() + st.slice(1)}</option>`).join("");
      const domHtml = l.website_domain
        ? `<a class="domain-link" href="${app.safeHref(l.website_url)}" target="_blank" rel="noopener noreferrer" data-stop-prop="1">${app.esc(l.website_domain)}</a>`
        : "";
      const checked = crm && crm.state.selectedIds.has(l.id);
      const val = estVal(l);
      return `
        <tr class="clickable${checked ? " row-selected" : ""}" data-id="${l.id}">
          <td class="col-check" data-stop-prop="1"><input type="checkbox" class="org-lead-chk" data-chk-id="${l.id}"${checked ? " checked" : ""} aria-label="Select ${app.esc(l.name)}" /></td>
          <td>
            <div class="co-name">${app.esc(l.name)}</div>
            <div class="co-sub">${app.fitBadgeHtml(l, true)} <span>${app.esc(l.category)} · ${app.esc(fmtPlace(l))}</span></div>
          </td>
          <td>${app.websitePill(l)}${domHtml}</td>
          <td style="white-space:nowrap;">${rat}</td>
          <td>
            <div class="mini-scores">
              <span class="mini-score saas ${l.needs_saas ? "on" : "off"}">SaaS ${l.saas_score}</span>
              <span class="mini-score auto ${l.needs_automation ? "on" : "off"}">Auto ${l.automation_score}</span>
            </div>
          </td>
          <td class="mono" style="font-weight:600;font-size:12px;">${val > 0 ? fmtVal(val) : `<span class="muted-sm">—</span>`}</td>
          <td class="contact-cell">
            ${l.phone ? `<div>${app.esc(l.phone)}</div>` : `<div class="muted-sm">No phone</div>`}
            ${l.email ? `<span class="contact-email">${app.esc(l.email)}</span>` : ""}
          </td>
          <td data-stop-prop="1">
            <select class="stage-select org-stage-sel" data-stage-id="${l.id}">${stageOpts}</select>
          </td>
          <td class="num"><span class="score-badge ${app.scoreClass(l.overall_score)}">${l.overall_score}</span></td>
        </tr>
      `;
    }).join("");
  }

  function renderFolders(visibleGroups, allGroupsCount) {
    const crm = window.MapScoutCRM;
    const subAxis = oState.subGroupBy && oState.subGroupBy !== oState.groupBy ? oState.subGroupBy : "";
    const stages = ["new", "qualified", "contacted", "replied", "won", "ignored"];

    return `<div class="org-folders">` + visibleGroups.map((g, idx) => {
      const open = isExpanded(g.key, idx, allGroupsCount);
      const selCount = crm ? g.leads.filter((l) => crm.state.selectedIds.has(l.id)).length : 0;
      const allSel = selCount > 0 && selCount === g.leads.length;
      const activeSub = oState.activeSubTab[g.key] || "";
      const stageOpts = stages.map((st) => `<option value="${st}">→ ${st[0].toUpperCase() + st.slice(1)}</option>`).join("");

      let bodyHtml = "";
      if (open) {
        let subBar = "";
        let sections = [{ title: "", leads: g.leads, color: g.color }];
        if (subAxis && g.subs.length) {
          subBar = `<div class="org-sub-bar">
            <span class="preset-label">${app.esc(AXIS_LABELS[subAxis] || subAxis)}:</span>
            <button type="button" class="chip${activeSub === "" ? " active" : ""}" data-org-sub="${app.esc(g.key)}" data-sub-val="">All (${g.leads.length})</button>
            ${g.subs.map((sg) => `<button type="button" class="chip${activeSub === sg.key ? " active" : ""}" data-org-sub="${app.esc(g.key)}" data-sub-val="${app.esc(sg.key)}">${app.esc(sg.name)} (${sg.leads.length})</button>`).join("")}
          </div>`;
          sections = activeSub
            ? g.subs.filter((sg) => sg.key === activeSub).map((sg) => ({ title: sg.name, leads: sg.leads, color: SEMANTIC_COLORS[sg.name] || g.color }))
            : g.subs.map((sg) => ({ title: sg.name, leads: sg.leads, color: SEMANTIC_COLORS[sg.name] || g.color }));
        }

        const showAll = oState.showAllKeys.has(g.key);
        const cap = showAll ? 99999 : 50;
        let rendered = 0;
        const inner = sections.map((sec) => {
          if (rendered >= cap) return "";
          const take = sec.leads.slice(0, cap - rendered);
          rendered += take.length;
          const head = sec.title
            ? `<div class="org-sub-head"><span class="org-dot" style="background:${app.safeColor(sec.color)}"></span><strong>${app.esc(sec.title)}</strong><span class="muted-sm mono">${sec.leads.length}</span></div>`
            : "";
          return `${head}
            <div class="table-wrap">
              <table class="data-table compact">
                <thead>
                  <tr>
                    <th class="col-check"></th>
                    <th>Company</th>
                    <th>Website</th>
                    <th>Rating</th>
                    <th>SaaS / Auto</th>
                    <th>Est. Value</th>
                    <th>Contact</th>
                    <th>Stage</th>
                    <th class="num">Score</th>
                  </tr>
                </thead>
                <tbody>${renderTableRows(take)}</tbody>
              </table>
            </div>`;
        }).join("");

        const totalShown = activeSub ? (g.subs.find((s) => s.key === activeSub)?.leads.length || 0) : g.leads.length;
        const moreBtn = (!showAll && totalShown > cap)
          ? `<div class="org-more-row"><button type="button" class="btn btn-secondary btn-xs" data-org-more="${app.esc(g.key)}">Show all ${totalShown} leads in "${app.esc(g.name)}"</button></div>`
          : "";
        bodyHtml = `<div class="org-folder-body">${subBar}${inner}${moreBtn}</div>`;
      }

      return `
        <div class="card org-folder${open ? " is-open" : ""}" style="--org-color:${app.safeColor(g.color)};" data-org-folder="${app.esc(g.key)}">
          <div class="org-folder-head" data-org-toggle="${app.esc(g.key)}">
            <div class="org-fh-left">
              <input type="checkbox" class="org-grp-chk" data-grp-chk="${app.esc(g.key)}"${allSel ? " checked" : ""} data-stop-prop="1" aria-label="Select all in ${app.esc(g.name)}" />
              <span class="org-chev">${open ? "▾" : "▸"}</span>
              <span class="org-dot" style="background:${app.safeColor(g.color)}"></span>
              <h3 class="org-folder-title">${app.esc(axisDisplay(g.name, oState.groupBy))}</h3>
              <span class="org-count-pill mono">${g.leads.length}</span>
              <div class="org-fh-stats">
                <span class="org-stat org-st-ok">${g.potential} potential</span>
                <span class="org-stat org-st-hot">${g.noWeb} no web</span>
                ${g.hot ? `<span class="org-stat org-st-warn">${g.hot} HOT</span>` : ""}
                <span class="org-stat">avg ${g.avgScore}</span>
                ${g.valueSum > 0 ? `<span class="org-stat mono">${fmtVal(g.valueSum)}</span>` : ""}
              </div>
            </div>
            <div class="org-fh-actions" data-stop-prop="1">
              <button type="button" class="btn btn-secondary btn-xs" data-grp-act="list" data-grp-key="${app.esc(g.key)}" title="Save this group as a Saved List">+ List</button>
              <button type="button" class="btn btn-secondary btn-xs" data-grp-act="outreach" data-grp-key="${app.esc(g.key)}" title="Save & open this group in Outreach Hub">Outreach</button>
              <button type="button" class="btn btn-secondary btn-xs" data-grp-act="radar" data-grp-key="${app.esc(g.key)}" title="Show only this group on Live Radar">Radar</button>
              <button type="button" class="btn btn-secondary btn-xs" data-grp-act="csv" data-grp-key="${app.esc(g.key)}">CSV</button>
              <button type="button" class="btn btn-secondary btn-xs" data-grp-act="xlsx" data-grp-key="${app.esc(g.key)}">Excel</button>
              <select class="select-sm org-grp-stage" data-grp-stage="${app.esc(g.key)}" title="Move all leads in this group to a stage">
                <option value="">Set stage…</option>${stageOpts}
              </select>
            </div>
          </div>
          ${bodyHtml}
        </div>`;
    }).join("") + `</div>`;
  }

  function renderBoard(visibleGroups) {
    const crm = window.MapScoutCRM;
    const subAxis = oState.subGroupBy && oState.subGroupBy !== oState.groupBy ? oState.subGroupBy : "";
    return `<div class="org-board">` + visibleGroups.map((g) => {
      const showAll = oState.showAllKeys.has(g.key);
      const cap = showAll ? 99999 : 40;
      const cards = g.leads.slice(0, cap).map((l) => {
        const checked = crm && crm.state.selectedIds.has(l.id);
        const subTag = subAxis ? `<span class="kb-tag">${app.esc(keyForAxis(l, subAxis))}</span>` : "";
        return `
          <div class="org-bcard${checked ? " row-selected" : ""}" data-id="${l.id}">
            <div class="org-bcard-top">
              <label data-stop-prop="1" style="display:flex;align-items:center;">
                <input type="checkbox" class="org-lead-chk" data-chk-id="${l.id}"${checked ? " checked" : ""} />
              </label>
              <div class="org-bcard-name">${app.esc(l.name)}</div>
              <span class="score-badge ${app.scoreClass(l.overall_score)}">${l.overall_score}</span>
            </div>
            <div class="org-bcard-meta muted-sm">${app.esc(l.category)} · ${app.esc(l.neighborhood || l.city || "")}</div>
            <div class="org-bcard-tags">
              ${app.websitePill(l)}
              ${l.rating ? `<span class="kb-tag">${l.rating}★ (${l.review_count || 0})</span>` : ""}
              ${subTag}
            </div>
            <div class="org-bcard-foot">
              <span class="muted-sm">${l.phone ? app.esc(l.phone) : (l.email ? app.esc(l.email) : "No contact")}</span>
              <span class="mono" style="font-size:11px;color:var(--accent-hover);">${estVal(l) > 0 ? fmtVal(estVal(l)) : ""}</span>
            </div>
          </div>`;
      }).join("");
      const more = (!showAll && g.leads.length > cap)
        ? `<button type="button" class="btn btn-secondary btn-xs" style="width:100%;" data-org-more="${app.esc(g.key)}">Show all ${g.leads.length}</button>`
        : "";
      return `
        <div class="org-bcol" style="--org-color:${app.safeColor(g.color)};">
          <div class="org-bcol-head">
            <div style="display:flex;align-items:center;gap:6px;min-width:0;">
              <span class="org-dot" style="background:${app.safeColor(g.color)}"></span>
              <strong class="org-bcol-title" title="${app.esc(g.name)}">${app.esc(axisDisplay(g.name, oState.groupBy))}</strong>
              <span class="org-count-pill mono">${g.leads.length}</span>
            </div>
            <div class="btn-row">
              <button type="button" class="link-btn-xs" data-grp-act="list" data-grp-key="${app.esc(g.key)}">+List</button>
              <button type="button" class="link-btn-xs" data-grp-act="xlsx" data-grp-key="${app.esc(g.key)}">XLS</button>
            </div>
          </div>
          <div class="org-bcol-sub muted-sm">${g.potential} potential · ${g.noWeb} no web · avg ${g.avgScore}</div>
          <div class="org-bcol-body">${cards}${more}</div>
        </div>`;
    }).join("") + `</div>`;
  }

  function refreshCrmLists(newLists) {
    if (!window.MapScoutCRM || !Array.isArray(newLists)) return;
    window.MapScoutCRM.state.lists = newLists;
    window.MapScoutCRM.onBootstrap({
      tasks: window.MapScoutCRM.state.tasks,
      task_counts: window.MapScoutCRM.state.taskCounts,
      templates: window.MapScoutCRM.state.templates,
      lists: newLists,
      auth: window.MapScoutCRM.state.auth,
    });
  }

  async function saveSingleGroupList(g, openInOutreach = false) {
    try {
      const res = await app.api("/api/lists/auto-organize", {
        method: "POST",
        body: JSON.stringify({
          prefix: "",
          overwrite: true,
          groups: [{ name: g.name, ids: g.leads.map((l) => l.id), color: g.color, description: `${AXIS_LABELS[oState.groupBy] || oState.groupBy}: ${g.name} (${g.leads.length} companies)` }],
        }),
      });
      refreshCrmLists(res.lists);
      const savedList = (res.lists || []).find((x) => x.name === g.name.slice(0, 80));
      app.toast(`Saved ${g.leads.length} companies to list "${g.name}"`, "success");
      if (openInOutreach && savedList) {
        if ($("#oqList")) $("#oqList").value = String(savedList.id);
        if ($("#oqPreset")) $("#oqPreset").value = "uncontacted";
        app.switchView("outreach");
      }
    } catch (err) { app.toast(err.message, "error"); }
  }


  // ---- 3-Level Location Tree (Country -> City -> Area) ----
  function summarizeNode(node) {
    node.potential = 0; node.noWeb = 0; node.hot = 0; node.scoreSum = 0; node.valueSum = 0;
    for (const l of node.leads) {
      if (l.client_fit === "potential") node.potential++;
      if ((l.website_status || "none") === "none") node.noWeb++;
      if (l.tier === "HOT") node.hot++;
      node.scoreSum += Number(l.overall_score || 0);
      node.valueSum += estVal(l);
    }
    node.avgScore = node.leads.length ? Math.round(node.scoreSum / node.leads.length) : 0;
    sortLeadsInPlace(node.leads, oState.leadSort);
  }

  function sortLocationNodes(arr) {
    const gs = oState.groupSort;
    arr.sort((a, b) => {
      if (gs === "avg_score") return (b.avgScore - a.avgScore) || (b.leads.length - a.leads.length);
      if (gs === "potential") return (b.potential - a.potential) || (b.leads.length - a.leads.length);
      if (gs === "no_web") return (b.noWeb - a.noWeb) || (b.leads.length - a.leads.length);
      if (gs === "hot") return (b.hot - a.hot) || (b.leads.length - a.leads.length);
      if (gs === "value") return (b.valueSum - a.valueSum) || (b.leads.length - a.leads.length);
      if (gs === "name_asc") return a.name.localeCompare(b.name);
      return (b.leads.length - a.leads.length) || (b.avgScore - a.avgScore) || a.name.localeCompare(b.name);
    });
  }

  function buildLocationTree(matched, rawQ = "") {
    const ql = (rawQ || "").trim().toLowerCase();
    const cmap = new Map();
    for (const l of matched) {
      const co = (l.country || "").trim() || "Other / Unlisted";
      const ci = (l.city || "").trim() || "Other City";
      const ar = (l.neighborhood || "").trim() || "General Area";
      if (ql && !`${co} ${ci} ${ar} ${l.name || ""} ${l.address || ""}`.toLowerCase().includes(ql)) continue;
      let cn = cmap.get(co);
      if (!cn) { cn = { name: co, key: co, leads: [], cityMap: new Map(), areaCount: 0 }; cmap.set(co, cn); }
      cn.leads.push(l);
      let cin = cn.cityMap.get(ci);
      if (!cin) { cin = { name: ci, country: co, key: `${co}||${ci}`, leads: [], areaMap: new Map() }; cn.cityMap.set(ci, cin); }
      cin.leads.push(l);
      let arn = cin.areaMap.get(ar);
      if (!arn) { arn = { name: ar, city: ci, country: co, key: `${co}||${ci}||${ar}`, leads: [] }; cin.areaMap.set(ar, arn); }
      arn.leads.push(l);
    }
    const countries = [];
    for (const cn of cmap.values()) {
      summarizeNode(cn);
      cn.cities = [];
      for (const cin of cn.cityMap.values()) {
        summarizeNode(cin);
        cin.areas = Array.from(cin.areaMap.values());
        cin.areas.forEach(summarizeNode);
        sortLocationNodes(cin.areas);
        cn.areaCount += cin.areas.length;
        cn.cities.push(cin);
      }
      sortLocationNodes(cn.cities);
      countries.push(cn);
    }
    sortLocationNodes(countries);
    countries.forEach((cn, i) => { cn.color = PALETTE[i % PALETTE.length]; });
    return countries;
  }

  function renderLeadTableHtml(leads) {
    return `<div class="table-wrap">
      <table class="data-table compact">
        <thead>
          <tr>
            <th class="col-check"></th>
            <th>Company</th>
            <th>Website</th>
            <th>Rating</th>
            <th>SaaS / Auto</th>
            <th>Est. Value</th>
            <th>Contact</th>
            <th>Stage</th>
            <th class="num">Score</th>
          </tr>
        </thead>
        <tbody>${renderTableRows(leads)}</tbody>
      </table>
    </div>`;
  }

  function renderLocationTree(tree, host) {
    const q = (oState.treeQuery || "").trim();
    const ql = q.toLowerCase();
    const nodeMap = new Map();
    oState.treeNodeMap = nodeMap;
    let nid = 1;
    const reg = (obj) => { const id = `n${nid++}`; nodeMap.set(id, obj); return id; };

    // Apply breadcrumb focus (country / city)
    let visibleCountries = tree;
    if (oState.treeFocusCountry) {
      const f = tree.find((c) => c.key === oState.treeFocusCountry);
      if (f) visibleCountries = [f];
      else { oState.treeFocusCountry = ""; oState.treeFocusCity = ""; }
    }

    // Build top finder + breadcrumb bar (kept at top of #orgContent)
    const totalCountries = tree.length;
    const totalLeads = tree.reduce((s, c) => s + c.leads.length, 0);
    const crumbs = [`<button type="button" class="loc-crumb${!oState.treeFocusCountry ? " active" : ""}" data-loc-crumb="all">All Countries (${totalCountries})</button>`];
    if (oState.treeFocusCountry) {
      const fc = tree.find((c) => c.key === oState.treeFocusCountry);
      crumbs.push(`<span class="loc-sep">›</span><button type="button" class="loc-crumb${!oState.treeFocusCity ? " active" : ""}" data-loc-crumb="country">${countryFlag(fc.name)} ${app.esc(fc.name)} (${fc.leads.length})</button>`);
      if (oState.treeFocusCity) {
        const fci = fc.cities.find((x) => x.key === oState.treeFocusCity);
        if (fci) crumbs.push(`<span class="loc-sep">›</span><span class="loc-crumb active">${app.esc(fci.name)} (${fci.leads.length})</span>`);
        else oState.treeFocusCity = "";
      }
    }

    const barHtml = `<div class="card loc-tree-bar">
      <input type="search" id="orgLocSearch" class="loc-search-input" value="${app.esc(q)}" placeholder="Find country, city, or area… (e.g. India, Surat, Maninagar, Thailand)" />
      ${oState.treeFocusCountry ? `<div class="loc-crumb-bar">${crumbs.join("")}</div>` : ""}
      ${q ? `<span class="muted-sm mono" style="margin-left:auto;">${totalLeads} matched</span>` : ""}
    </div>`;

    let treeHtml = "";
    if (!visibleCountries.length) {
      treeHtml = `<div class="card card-pad empty-cell" style="margin-top:10px;">No countries, cities, or areas match "${app.esc(q)}".</div>`;
    } else {
      treeHtml = `<div class="loc-tree">` + visibleCountries.map((cn, cIdx) => {
        const cOpen = Boolean(ql || oState.treeFocusCountry === cn.key)
          ? !oState.treeClosedCountries.has(cn.key)
          : (oState.treeOpenCountries.has(cn.key) || (!oState.treeClosedCountries.has(cn.key) && cIdx === 0));
        const cId = reg({ kind: "country", name: cn.name, leads: cn.leads, color: cn.color, cities: cn.cities, label: cn.name });

        let citiesHtml = "";
        if (cOpen) {
          let visCities = cn.cities;
          if (oState.treeFocusCity) {
            visCities = cn.cities.filter((x) => x.key === oState.treeFocusCity);
          }
          citiesHtml = `<div class="loc-cities">` + visCities.map((cin, ciIdx) => {
            const areaMatchesQ = ql && cin.areas.some((a) => a.name.toLowerCase().includes(ql));
            const cityMatchesQ = ql && cin.name.toLowerCase().includes(ql);
            const ciOpen = (oState.treeFocusCity === cin.key || areaMatchesQ || (cityMatchesQ && visCities.length <= 5) || (oState.treeFocusCountry === cn.key && ciIdx === 0))
              ? !oState.treeClosedCities.has(cin.key)
              : oState.treeOpenCities.has(cin.key);
            const ciId = reg({ kind: "city", name: `${cin.name} (${cn.name})`, shortName: cin.name, leads: cin.leads, color: cn.color, label: `${cin.name}, ${cn.name}` });

            let cityBody = "";
            if (ciOpen) {
              let selArea = oState.treeSelectedArea[cin.key];
              if (selArea === undefined) {
                if (ql && cin.areas.length === 1) selArea = cin.areas[0].name;
                else if (cin.areas.length === 1) selArea = cin.areas[0].name;
                else selArea = "";
              }
              if (selArea && selArea !== "__ALL__" && !cin.areas.some((a) => a.name === selArea)) selArea = "";

              const AREA_CAP = 16;
              const showAllA = Boolean(ql) || oState.treeShowAllAreas.has(cin.key) || cin.areas.length <= AREA_CAP + 4;
              let shownAreas = showAllA ? cin.areas : cin.areas.slice(0, AREA_CAP);
              if (!showAllA && selArea && selArea !== "__ALL__" && !shownAreas.some((a) => a.name === selArea)) {
                const picked = cin.areas.find((a) => a.name === selArea);
                if (picked) shownAreas = [...shownAreas, picked];
              }
              const hiddenAreaCnt = cin.areas.length - shownAreas.length;
              const moreAreasBtn = hiddenAreaCnt > 0
                ? `<button type="button" class="loc-area-pill" data-loc-more-areas="${app.esc(cin.key)}" style="border-style:dashed;color:var(--accent-hover);">+ ${hiddenAreaCnt} more areas</button>`
                : (cin.areas.length > AREA_CAP + 4 && !ql
                  ? `<button type="button" class="loc-area-pill" data-loc-more-areas="${app.esc(cin.key)}" style="border-style:dashed;color:var(--muted);">Show fewer</button>`
                  : "");
              const areaPills = `<button type="button" class="loc-area-pill${selArea === "__ALL__" ? " active" : ""}" data-loc-area="${app.esc(cin.key)}" data-area-val="__ALL__">All in ${app.esc(cin.name)} <span class="mono loc-cnt">${cin.leads.length}</span></button>` +
                shownAreas.map((a) =>
                  `<button type="button" class="loc-area-pill${selArea === a.name ? " active" : ""}" data-loc-area="${app.esc(cin.key)}" data-area-val="${app.esc(a.name)}">${app.esc(a.name)} <span class="mono loc-cnt">${a.leads.length}</span></button>`
                ).join("") + moreAreasBtn;

              let panelHtml = "";
              if (selArea) {
                const activeObj = selArea === "__ALL__"
                  ? { name: `All areas in ${cin.name}`, leads: cin.leads, saveName: cin.name, label: `${cin.name}, ${cn.name}` }
                  : (() => {
                      const found = cin.areas.find((a) => a.name === selArea);
                      return { name: found.name, leads: found.leads, saveName: `${found.name} (${cin.name})`, label: `${found.name}, ${cin.name}, ${cn.name}` };
                    })();
                const aKey = `${cin.key}::${selArea}`;
                const aId = reg({ kind: "area", name: activeObj.saveName, leads: activeObj.leads, color: cn.color, label: activeObj.label });
                const showAll = oState.treeShowAll.has(aKey);
                const cap = showAll ? 99999 : 50;
                const slice = activeObj.leads.slice(0, cap);
                const more = (!showAll && activeObj.leads.length > cap)
                  ? `<div class="org-more-row"><button type="button" class="btn btn-secondary btn-xs" data-loc-more="${app.esc(aKey)}">Show all ${activeObj.leads.length} companies</button></div>`
                  : "";
                panelHtml = `<div class="loc-area-box">
                  <div class="loc-area-head">
                    <div>
                      <strong>${app.esc(activeObj.name)}</strong>
                      <span class="muted-sm"> · ${app.esc(cin.name)}, ${countryFlag(cn.name)} ${app.esc(cn.name)}</span>
                      <span class="org-count-pill mono" style="margin-left:6px;">${activeObj.leads.length}</span>
                    </div>
                    <div class="org-fh-actions">
                      <button type="button" class="btn btn-secondary btn-xs" data-loc-act="list" data-loc-id="${aId}">+ List</button>
                      <button type="button" class="btn btn-secondary btn-xs" data-loc-act="outreach" data-loc-id="${aId}">Outreach</button>
                      <button type="button" class="btn btn-secondary btn-xs" data-loc-act="radar" data-loc-id="${aId}">Radar</button>
                      <button type="button" class="btn btn-secondary btn-xs" data-loc-act="csv" data-loc-id="${aId}">CSV</button>
                      <button type="button" class="btn btn-secondary btn-xs" data-loc-act="xlsx" data-loc-id="${aId}">Excel</button>
                    </div>
                  </div>
                  ${renderLeadTableHtml(slice)}
                  ${more}
                </div>`;
              } else {
                panelHtml = `<div class="muted-sm" style="margin-top:8px;">Click any area above to view its companies (or click <strong>All in ${app.esc(cin.name)}</strong>).</div>`;
              }
              cityBody = `<div class="loc-city-body"><div class="loc-area-grid">${areaPills}</div>${panelHtml}</div>`;
            }

            return `<div class="loc-city${ciOpen ? " is-open" : ""}">
              <div class="loc-city-head" data-loc-toggle-city="${app.esc(cin.key)}">
                <div class="org-fh-left">
                  <span class="org-chev">${ciOpen ? "▾" : "▸"}</span>
                  <span class="loc-city-title">${app.esc(cin.name)}</span>
                  <span class="org-count-pill mono">${cin.leads.length}</span>
                  <span class="loc-submeta">${cin.areas.length} area${cin.areas.length === 1 ? "" : "s"}</span>
                  <div class="org-fh-stats">
                    <span class="org-stat org-st-ok">${cin.potential} potential</span>
                    <span class="org-stat org-st-hot">${cin.noWeb} no web</span>
                    ${cin.hot ? `<span class="org-stat org-st-warn">${cin.hot} HOT</span>` : ""}
                  </div>
                </div>
                <div class="org-fh-actions" data-stop-prop="1">
                  <button type="button" class="btn btn-secondary btn-xs" data-loc-zoom-city="${app.esc(cin.key)}" data-loc-zoom-co="${app.esc(cn.key)}" title="Focus only this city">Focus</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-loc-act="list" data-loc-id="${ciId}">+ List</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-loc-act="radar" data-loc-id="${ciId}">Radar</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-loc-act="csv" data-loc-id="${ciId}">CSV</button>
                </div>
              </div>
              ${cityBody}
            </div>`;
          }).join("") + `</div>`;
        }

        return `<div class="card loc-country${cOpen ? " is-open" : ""}" style="--org-color:${app.safeColor(cn.color)};">
          <div class="loc-country-head" data-loc-toggle-co="${app.esc(cn.key)}">
            <div class="org-fh-left">
              <span class="org-chev">${cOpen ? "▾" : "▸"}</span>
              <span class="loc-flag">${countryFlag(cn.name)}</span>
              <h3 class="org-folder-title">${app.esc(cn.name)}</h3>
              <span class="org-count-pill mono">${cn.leads.length}</span>
              <span class="loc-submeta">${cn.cities.length} cit${cn.cities.length === 1 ? "y" : "ies"} · ${cn.areaCount} area${cn.areaCount === 1 ? "" : "s"}</span>
              <div class="org-fh-stats">
                <span class="org-stat org-st-ok">${cn.potential} potential</span>
                <span class="org-stat org-st-hot">${cn.noWeb} no web</span>
                ${cn.hot ? `<span class="org-stat org-st-warn">${cn.hot} HOT</span>` : ""}
                <span class="org-stat">avg ${cn.avgScore}</span>
                ${cn.valueSum > 0 ? `<span class="org-stat mono">${fmtVal(cn.valueSum)}</span>` : ""}
              </div>
            </div>
            <div class="org-fh-actions" data-stop-prop="1">
              <button type="button" class="btn btn-secondary btn-xs" data-loc-act="list" data-loc-id="${cId}">+ List</button>
              <button type="button" class="btn btn-secondary btn-xs" data-loc-act="radar" data-loc-id="${cId}">Radar</button>
              <button type="button" class="btn btn-secondary btn-xs" data-loc-act="csv" data-loc-id="${cId}">CSV</button>
              <button type="button" class="btn btn-secondary btn-xs" data-loc-act="xlsx_cities" data-loc-id="${cId}" title="Excel workbook: 1 tab per city in ${app.esc(cn.name)}">Excel (Cities)</button>
            </div>
          </div>
          ${citiesHtml}
        </div>`;
      }).join("") + `</div>`;
    }

    const hadFocus = document.activeElement && document.activeElement.id === "orgLocSearch";
    const selStart = hadFocus ? document.activeElement.selectionStart : null;
    host.innerHTML = barHtml + treeHtml;
    if (hadFocus) {
      const inp = $("#orgLocSearch", host);
      if (inp) { inp.focus(); if (selStart != null) inp.setSelectionRange(selStart, selStart); }
    }

    // Bind tree events
    $("#orgLocSearch", host)?.addEventListener("input", (e) => {
      oState.treeQuery = e.target.value;
      render();
    });
    host.querySelectorAll("[data-loc-crumb]").forEach((b) => b.addEventListener("click", () => {
      const kind = b.dataset.locCrumb;
      if (kind === "all") { oState.treeFocusCountry = ""; oState.treeFocusCity = ""; }
      else if (kind === "country") { oState.treeFocusCity = ""; }
      render();
    }));
    host.querySelectorAll("[data-loc-toggle-co]").forEach((el) => el.addEventListener("click", (e) => {
      if (e.target.closest("[data-stop-prop]")) return;
      const k = el.dataset.locToggleCo;
      const isOpen = el.closest(".loc-country").classList.contains("is-open");
      if (isOpen) { oState.treeOpenCountries.delete(k); oState.treeClosedCountries.add(k); }
      else { oState.treeClosedCountries.delete(k); oState.treeOpenCountries.add(k); }
      render();
    }));
    host.querySelectorAll("[data-loc-toggle-city]").forEach((el) => el.addEventListener("click", (e) => {
      if (e.target.closest("[data-stop-prop]")) return;
      const k = el.dataset.locToggleCity;
      const isOpen = el.closest(".loc-city").classList.contains("is-open");
      if (isOpen) { oState.treeOpenCities.delete(k); oState.treeClosedCities.add(k); }
      else { oState.treeClosedCities.delete(k); oState.treeOpenCities.add(k); }
      render();
    }));
    host.querySelectorAll("[data-loc-zoom-city]").forEach((b) => b.addEventListener("click", () => {
      const ck = b.dataset.locZoomCity;
      const cok = b.dataset.locZoomCo;
      if (oState.treeFocusCity === ck) { oState.treeFocusCity = ""; }
      else {
        oState.treeFocusCountry = cok;
        oState.treeFocusCity = ck;
        oState.treeClosedCountries.delete(cok);
        oState.treeOpenCountries.add(cok);
        oState.treeClosedCities.delete(ck);
        oState.treeOpenCities.add(ck);
      }
      render();
    }));
    host.querySelectorAll("[data-loc-area]").forEach((b) => b.addEventListener("click", () => {
      const ck = b.dataset.locArea;
      const av = b.dataset.areaVal;
      oState.treeSelectedArea[ck] = oState.treeSelectedArea[ck] === av ? "" : av;
      render();
    }));
    host.querySelectorAll("[data-loc-more]").forEach((b) => b.addEventListener("click", () => {
      oState.treeShowAll.add(b.dataset.locMore);
      render();
    }));
    host.querySelectorAll("[data-loc-more-areas]").forEach((b) => b.addEventListener("click", () => {
      const k = b.dataset.locMoreAreas;
      if (oState.treeShowAllAreas.has(k)) oState.treeShowAllAreas.delete(k);
      else oState.treeShowAllAreas.add(k);
      render();
    }));
    host.querySelectorAll("[data-loc-act]").forEach((b) => b.addEventListener("click", () => {
      const node = oState.treeNodeMap.get(b.dataset.locId);
      if (!node) return;
      const act = b.dataset.locAct;
      const slug = node.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "location";
      if (act === "list") saveSingleGroupList({ name: node.name, leads: node.leads, color: node.color }, false);
      else if (act === "outreach") saveSingleGroupList({ name: node.name, leads: node.leads, color: node.color }, true);
      else if (act === "radar") window.MapScoutFilters?.showLeadsOnRadar?.(node.leads, node.label);
      else if (act === "csv") window.MapScoutFilters?.exportIdsPost?.(node.leads.map((l) => l.id), "csv", slug);
      else if (act === "xlsx") window.MapScoutFilters?.exportIdsPost?.(node.leads.map((l) => l.id), "xlsx", slug);
      else if (act === "xlsx_cities" && node.cities) {
        const pg = node.cities.map((c) => ({ name: c.name, sub_group: "", color: node.color, ids: c.leads.map((l) => l.id) }));
        submitOrganizedExport("xlsx", "City", "", `MapScout Leads — ${node.name} by City`, pg);
      }
    }));

    bindContentEvents(host);
  }

  function submitOrganizedExport(fmt, gLbl, sLbl, title, payloadGroups) {
    const form = document.createElement("form");
    form.method = "POST";
    form.action = "/api/leads/organize-export";
    form.style.display = "none";
    const inp = document.createElement("input");
    inp.type = "hidden";
    inp.name = "payload";
    inp.value = JSON.stringify({ format: fmt, group_label: gLbl, sub_group_label: sLbl, title, groups: payloadGroups });
    form.appendChild(inp);
    const csrf = (app?.getCsrfToken?.() || window.__mapscoutGetCsrf?.() || "");
    if (csrf) {
      const ci = document.createElement("input");
      ci.type = "hidden";
      ci.name = "_csrf";
      ci.value = csrf;
      form.appendChild(ci);
    }
    document.body.appendChild(form);
    form.submit();
    setTimeout(() => form.remove(), 1200);
  }

  function renderLeadsCountryStrip() {
    const strip = $("#leadsCountryStrip");
    if (!strip || !app) return;
    const all = app.state.allLeads || [];
    const counts = new Map();
    for (const l of all) {
      const c = (l.country || "").trim();
      if (c) counts.set(c, (counts.get(c) || 0) + 1);
    }
    if (counts.size === 0) { strip.classList.add("hidden"); strip.innerHTML = ""; return; }
    strip.classList.remove("hidden");
    const cur = (app.state.leadFilters?.country || "").trim();
    const sorted = Array.from(counts.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    strip.innerHTML = `<span class="preset-label">Country:</span>` +
      `<button type="button" class="loc-pill${!cur ? " active" : ""}" data-strip-co="">All <span class="mono loc-cnt">${all.length}</span></button>` +
      sorted.map(([co, cnt]) =>
        `<button type="button" class="loc-pill${cur.toLowerCase() === co.toLowerCase() ? " active" : ""}" data-strip-co="${app.esc(co)}"><span>${countryFlag(co)}</span><span>${app.esc(co)}</span><span class="mono loc-cnt">${cnt}</span></button>`
      ).join("");
    strip.querySelectorAll("[data-strip-co]").forEach((b) => b.addEventListener("click", () => {
      const val = b.dataset.stripCo;
      app.state.leadFilters.country = (cur && cur.toLowerCase() === val.toLowerCase()) ? "" : val;
      app.state.leadFilters.city = "";
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.neighborhood = "";
      window.MapScoutFilters?.populateOptions();
      if (window.MapScoutCRM) window.MapScoutCRM.state.page = 1;
      app.renderLeadsTable?.();
    }));
  }

  function updateNavBadges() {
    if (!app) return;
    const all = app.state.allLeads || [];
    const navB = $("#navOrgCount");
    if (navB) {
      const niches = new Set(all.map((l) => (l.search_niche || l.category || "").trim().toLowerCase()).filter(Boolean));
      navB.textContent = niches.size;
      navB.classList.toggle("hidden", niches.size === 0);
    }
    const navL = $("#navLocCount");
    if (navL) {
      const countries = new Set(all.map((l) => (l.country || "").trim().toLowerCase()).filter(Boolean));
      navL.textContent = countries.size;
      navL.classList.toggle("hidden", countries.size === 0);
    }
  }

  function exportAllOrganized(fmt) {
    if (oState.layout === "tree") {
      const tree = oState.lastTree || [];
      if (!tree.length) { app.toast("No organized leads to export.", "info"); return; }
      const fc = oState.treeFocusCountry ? tree.find((c) => c.key === oState.treeFocusCountry) : null;
      if (fc) {
        const pg = fc.cities.map((ci) => ({ name: ci.name, sub_group: "", color: fc.color, ids: ci.leads.map((l) => l.id) }));
        submitOrganizedExport(fmt, "City", "", `MapScout Leads — ${fc.name} by City`, pg);
        return;
      }
      const pg = [];
      tree.forEach((cn) => cn.cities.forEach((ci) => pg.push({ name: cn.name, sub_group: ci.name, color: cn.color, ids: ci.leads.map((l) => l.id) })));
      submitOrganizedExport(fmt, "Country", "City", "MapScout Leads Organized by Country → City", pg);
      return;
    }
    const groups = oState.lastGroups || [];
    if (!groups.length) { app.toast("No organized leads to export.", "info"); return; }
    const subAxis = oState.subGroupBy && oState.subGroupBy !== oState.groupBy ? oState.subGroupBy : "";
    const payloadGroups = [];
    groups.forEach((g) => {
      if (subAxis && g.subs.length) {
        g.subs.forEach((sg) => payloadGroups.push({ name: g.name, sub_group: sg.name, color: g.color, ids: sg.leads.map((l) => l.id) }));
      } else {
        payloadGroups.push({ name: g.name, sub_group: "", color: g.color, ids: g.leads.map((l) => l.id) });
      }
    });
    const gLbl = AXIS_LABELS[oState.groupBy] || oState.groupBy;
    const sLbl = subAxis ? (AXIS_LABELS[subAxis] || subAxis) : "";
    submitOrganizedExport(fmt, gLbl, sLbl, `MapScout Leads Organized by ${gLbl}${sLbl ? " → " + sLbl : ""}`, payloadGroups);
  }

  function openAutoListsModal() {
    const groups = oState.lastGroups || [];
    if (!groups.length) { app.toast("No groups to save.", "info"); return; }
    const bd = $("#orgAutoListsModalBackdrop");
    if (!bd) return;
    const prefEl = $("#orgAutoListPrefix");
    if (prefEl) prefEl.value = oState.layout === "tree" ? (oState.treeFocusCountry ? "City" : "Country") : (AXIS_LABELS[oState.groupBy] || "");
    updateAutoListsPreview();
    bd.classList.remove("hidden");
    setTimeout(() => prefEl?.focus(), 30);
  }

  function updateAutoListsPreview() {
    const groups = (oState.lastGroups || []).slice(0, 60);
    const pref = ($("#orgAutoListPrefix")?.value || "").trim();
    const prev = $("#orgAutoListPreview");
    const cnt = $("#orgAutoListCount");
    if (cnt) cnt.textContent = `Creates / updates ${groups.length} saved list${groups.length === 1 ? "" : "s"}`;
    if (!prev) return;
    const sample = groups.slice(0, 8).map((g) => {
      const nm = pref ? `${pref}: ${g.name}` : g.name;
      return `<span class="sp-summary-pill"><span class="org-dot" style="background:${app.safeColor(g.color)}"></span><span>${app.esc(nm.slice(0, 42))}</span><span class="mono muted-sm">${g.leads.length}</span></span>`;
    }).join("");
    const extra = groups.length > 8 ? `<span class="muted-sm">+${groups.length - 8} more</span>` : "";
    prev.innerHTML = sample + extra;
  }

  async function submitAutoLists() {
    const groups = (oState.lastGroups || []).slice(0, 60);
    if (!groups.length) return;
    const pref = ($("#orgAutoListPrefix")?.value || "").trim();
    const overwrite = Boolean($("#orgAutoListOverwrite")?.checked);
    const btn = $("#orgAutoListConfirmBtn");
    if (btn) { btn.disabled = true; btn.textContent = "Saving…"; }
    try {
      const res = await app.api("/api/lists/auto-organize", {
        method: "POST",
        body: JSON.stringify({
          prefix: pref,
          overwrite,
          groups: groups.map((g) => ({ name: g.name, ids: g.leads.map((l) => l.id), color: g.color })),
        }),
      });
      refreshCrmLists(res.lists);
      $("#orgAutoListsModalBackdrop")?.classList.add("hidden");
      app.toast(`Organized ${res.total_assigned} companies into ${res.created} new & ${res.updated} updated lists!`, "success");
    } catch (err) {
      app.toast(err.message, "error");
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "Save All Lists"; }
    }
  }

  function render() {
    if (!app) return;
    populateFilterSelects();
    renderActiveChips();

    const matched = app.getFilteredLeads();
    const allTotal = (app.state.allLeads || []).length;
    const groups = buildGroups(matched);
    oState.lastGroups = groups;
    oState.lastMatchedCount = matched.length;

    if (oState.focusedKey && !groups.some((g) => g.key === oState.focusedKey)) {
      oState.focusedKey = "";
    }

    updateNavBadges();

    const isTree = oState.layout === "tree";
    const pot = matched.filter((l) => l.client_fit === "potential").length;
    const nw = matched.filter((l) => (l.website_status || "none") === "none").length;
    const hot = matched.filter((l) => l.tier === "HOT").length;
    const totVal = matched.reduce((s, l) => s + estVal(l), 0);

    if ($("#orgKpiLeads")) $("#orgKpiLeads").textContent = matched.length.toLocaleString();
    if ($("#orgKpiLeadsSub")) $("#orgKpiLeadsSub").textContent = `of ${allTotal.toLocaleString()} total tracked`;
    if ($("#orgKpiPot")) $("#orgKpiPot").textContent = pot.toLocaleString();
    if ($("#orgKpiPotSub")) $("#orgKpiPotSub").textContent = `${nw} no website · ${hot} HOT`;
    if ($("#orgKpiVal")) $("#orgKpiVal").textContent = fmtVal(totVal);

    const idxBar = $("#orgIndexBar");
    const host = $("#orgContent");
    if (!host) return;

    if (isTree) {
      const fullTree = buildLocationTree(matched, "");
      const tree = oState.treeQuery.trim() ? buildLocationTree(matched, oState.treeQuery) : fullTree;
      oState.lastTree = tree;
      const fc = oState.treeFocusCountry ? tree.find((c) => c.key === oState.treeFocusCountry) : null;
      oState.lastGroups = fc
        ? fc.cities.map((ci, i) => ({ key: ci.key, name: ci.name, leads: ci.leads, color: PALETTE[i % PALETTE.length], subs: [] }))
        : tree.map((cn) => ({ key: cn.key, name: cn.name, leads: cn.leads, color: cn.color, subs: [] }));

      const totCities = fullTree.reduce((s, c) => s + c.cities.length, 0);
      const totAreas = fullTree.reduce((s, c) => s + c.areaCount, 0);
      if ($("#orgKpiGroupsLabel")) $("#orgKpiGroupsLabel").textContent = "Countries";
      if ($("#orgKpiGroups")) $("#orgKpiGroups").textContent = fullTree.length.toLocaleString();
      if ($("#orgKpiGroupsSub")) $("#orgKpiGroupsSub").textContent = `${totCities} cities · ${totAreas} areas`;
      if ($("#orgKpiValSub")) $("#orgKpiValSub").textContent = fullTree.length ? `top: ${fullTree[0].name.slice(0, 18)} (${fullTree[0].leads.length})` : "no active countries";

      if (idxBar) {
        if (!fullTree.length) {
          idxBar.classList.add("hidden"); idxBar.innerHTML = "";
        } else {
          idxBar.classList.remove("hidden");
          idxBar.innerHTML = `<button type="button" class="org-idx-pill${!oState.treeFocusCountry ? " active" : ""}" data-loc-pill="">All Countries (${fullTree.length})</button>` +
            fullTree.map((cn) => `<button type="button" class="org-idx-pill${oState.treeFocusCountry === cn.key ? " active" : ""}" data-loc-pill="${app.esc(cn.key)}"><span>${countryFlag(cn.name)}</span><span>${app.esc(cn.name)}</span><span class="mono org-idx-cnt">${cn.leads.length}</span></button>`).join("");
          idxBar.querySelectorAll("[data-loc-pill]").forEach((b) => b.addEventListener("click", () => {
            const k = b.dataset.locPill;
            oState.treeFocusCountry = oState.treeFocusCountry === k ? "" : k;
            oState.treeFocusCity = "";
            if (oState.treeFocusCountry) {
              oState.treeClosedCountries.delete(oState.treeFocusCountry);
              oState.treeOpenCountries.add(oState.treeFocusCountry);
            }
            render();
          }));
        }
      }
      if (!matched.length) {
        host.innerHTML = `<div class="card card-pad empty-cell">No leads match the current filters. Try clearing a filter or launching a new scan.</div>`;
        return;
      }
      renderLocationTree(tree, host);
      return;
    }

    const subAxis = oState.subGroupBy && oState.subGroupBy !== oState.groupBy ? oState.subGroupBy : "";
    const subCnt = subAxis ? groups.reduce((s, g) => s + g.subs.length, 0) : 0;
    if ($("#orgKpiGroupsLabel")) $("#orgKpiGroupsLabel").textContent = "Groups / Folders";
    if ($("#orgKpiGroups")) $("#orgKpiGroups").textContent = groups.length.toLocaleString();
    if ($("#orgKpiGroupsSub")) $("#orgKpiGroupsSub").textContent = subAxis ? `${subCnt} ${AXIS_LABELS[subAxis] || subAxis} sub-groups` : `grouped by ${AXIS_LABELS[oState.groupBy] || oState.groupBy}`;
    if ($("#orgKpiValSub")) $("#orgKpiValSub").textContent = groups.length ? `top: ${groups[0].name.slice(0, 18)} (${groups[0].leads.length})` : "no active groups";

    if (idxBar) {
      if (!groups.length) {
        idxBar.classList.add("hidden");
        idxBar.innerHTML = "";
      } else {
        idxBar.classList.remove("hidden");
        idxBar.innerHTML = `<button type="button" class="org-idx-pill${!oState.focusedKey ? " active" : ""}" data-org-focus="">All (${groups.length})</button>` +
          groups.map((g) => `<button type="button" class="org-idx-pill${oState.focusedKey === g.key ? " active" : ""}" data-org-focus="${app.esc(g.key)}"><span class="org-dot" style="background:${app.safeColor(g.color)}"></span><span>${app.esc(axisDisplay(g.name, oState.groupBy))}</span><span class="mono org-idx-cnt">${g.leads.length}</span></button>`).join("");
        idxBar.querySelectorAll("[data-org-focus]").forEach((b) => b.addEventListener("click", () => {
          const k = b.dataset.orgFocus;
          oState.focusedKey = oState.focusedKey === k ? "" : k;
          render();
        }));
      }
    }

    if (!matched.length) {
      host.innerHTML = `<div class="card card-pad empty-cell">No leads match the current filters. Try clearing a filter or launching a new scan.</div>`;
      return;
    }

    const visible = oState.focusedKey ? groups.filter((g) => g.key === oState.focusedKey) : groups;
    host.innerHTML = oState.layout === "board" ? renderBoard(visible) : renderFolders(visible, groups.length);
    bindContentEvents(host);
  }

  function bindContentEvents(host) {
    const crm = window.MapScoutCRM;
    host.querySelectorAll("[data-org-toggle]").forEach((hdr) => hdr.addEventListener("click", (e) => {
      if (e.target.closest("[data-stop-prop]")) return;
      const k = hdr.dataset.orgToggle;
      const gIdx = oState.lastGroups.findIndex((g) => g.key === k);
      const currentlyOpen = isExpanded(k, gIdx, oState.lastGroups.length);
      if (currentlyOpen) {
        oState.expandedKeys.delete(k);
        oState.collapsedKeys.add(k);
      } else {
        oState.collapsedKeys.delete(k);
        oState.expandedKeys.add(k);
      }
      render();
    }));

    host.querySelectorAll("[data-org-sub]").forEach((b) => b.addEventListener("click", () => {
      oState.activeSubTab[b.dataset.orgSub] = b.dataset.subVal;
      render();
    }));

    host.querySelectorAll("[data-org-more]").forEach((b) => b.addEventListener("click", () => {
      oState.showAllKeys.add(b.dataset.orgMore);
      render();
    }));

    host.querySelectorAll("[data-grp-chk]").forEach((cb) => cb.addEventListener("change", () => {
      if (!crm) return;
      const g = oState.lastGroups.find((x) => x.key === cb.dataset.grpChk);
      if (!g) return;
      g.leads.forEach((l) => {
        if (cb.checked) crm.state.selectedIds.add(l.id);
        else crm.state.selectedIds.delete(l.id);
      });
      crm.updateBulkBar();
      render();
    }));

    host.querySelectorAll(".org-lead-chk").forEach((cb) => cb.addEventListener("change", () => {
      if (!crm) return;
      const id = Number(cb.dataset.chkId);
      if (cb.checked) crm.state.selectedIds.add(id);
      else crm.state.selectedIds.delete(id);
      cb.closest("tr, .org-bcard")?.classList.toggle("row-selected", cb.checked);
      crm.updateBulkBar();
    }));

    host.querySelectorAll("tr.clickable, .org-bcard").forEach((el) => el.addEventListener("click", (e) => {
      if (e.target.closest("[data-stop-prop]")) return;
      app.openLeadDrawer(Number(el.dataset.id));
    }));

    host.querySelectorAll(".org-stage-sel").forEach((sel) => sel.addEventListener("change", async (e) => {
      const id = Number(sel.dataset.stageId);
      const stage = e.target.value;
      try {
        const updated = await app.api(`/api/leads/${id}`, { method: "PATCH", body: JSON.stringify({ stage }) });
        app.syncLeadInState(updated);
        app.toast(`Stage updated to ${stage}`, "success");
        if (oState.groupBy === "stage" || oState.subGroupBy === "stage") render();
      } catch (err) { app.toast(err.message, "error"); }
    }));

    host.querySelectorAll("[data-grp-act]").forEach((b) => b.addEventListener("click", () => {
      const g = oState.lastGroups.find((x) => x.key === b.dataset.grpKey);
      if (!g) return;
      const act = b.dataset.grpAct;
      const slug = g.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "group";
      if (act === "list") saveSingleGroupList(g, false);
      else if (act === "outreach") saveSingleGroupList(g, true);
      else if (act === "radar") window.MapScoutFilters?.showLeadsOnRadar?.(g.leads, `${AXIS_LABELS[oState.groupBy] || oState.groupBy}: ${g.name}`);
      else if (act === "csv") window.MapScoutFilters?.exportIdsPost?.(g.leads.map((l) => l.id), "csv", slug);
      else if (act === "xlsx") window.MapScoutFilters?.exportIdsPost?.(g.leads.map((l) => l.id), "xlsx", slug);
    }));

    host.querySelectorAll("[data-grp-stage]").forEach((sel) => sel.addEventListener("change", async () => {
      const stage = sel.value;
      if (!stage) return;
      const g = oState.lastGroups.find((x) => x.key === sel.dataset.grpStage);
      sel.value = "";
      if (!g) return;
      if (g.leads.length > 5 && !confirm(`Move all ${g.leads.length} companies in "${g.name}" to stage "${stage}"?`)) return;
      try {
        await app.api("/api/leads/bulk", { method: "POST", body: JSON.stringify({ ids: g.leads.map((l) => l.id), action: "stage", value: stage }) });
        g.leads.forEach((l) => { l.stage = stage; });
        window.MapScoutCRM?.onLeadSynced?.();
        app.renderStats?.();
        app.toast(`Moved ${g.leads.length} companies to ${stage}`, "success");
        render();
      } catch (err) { app.toast(err.message, "error"); }
    }));
  }

  function applyFilterChange() {
    if (window.MapScoutCRM) window.MapScoutCRM.state.page = 1;
    oState.focusedKey = "";
    window.MapScoutFilters?.syncPanelFromState?.();
    window.MapScoutFilters?.renderChipsAndBadges?.();
    renderLeadsCountryStrip();
    render();
  }

  function bindEvents() {
    // Recipes
    const rRow = $("#orgRecipesRow");
    if (rRow) {
      rRow.innerHTML = `<span class="preset-label">Organize:</span>` + RECIPES.map((r) =>
        `<button type="button" class="chip" data-org-recipe="${r.id}">${app.esc(r.label)}</button>`
      ).join("");
      rRow.querySelectorAll("[data-org-recipe]").forEach((b) => b.addEventListener("click", () => {
        const r = RECIPES.find((x) => x.id === b.dataset.orgRecipe);
        if (!r) return;
        oState.groupBy = r.groupBy;
        oState.subGroupBy = r.subGroupBy;
        if (r.layout) {
          oState.layout = r.layout;
          if (r.layout !== "tree") oState.lastStdLayout = r.layout;
        }
        oState.focusedKey = "";
        oState.expandedKeys.clear();
        oState.collapsedKeys.clear();
        oState.activeSubTab = {};
        savePrefs();
        render();
      }));
    }

    $("#orgGroupBy")?.addEventListener("change", (e) => {
      oState.groupBy = e.target.value;
      oState.focusedKey = "";
      oState.expandedKeys.clear();
      oState.collapsedKeys.clear();
      savePrefs();
      render();
    });
    $("#orgSubGroupBy")?.addEventListener("change", (e) => {
      oState.subGroupBy = e.target.value;
      oState.activeSubTab = {};
      savePrefs();
      render();
    });
    $("#orgGroupSort")?.addEventListener("change", (e) => {
      oState.groupSort = e.target.value;
      savePrefs();
      render();
    });
    $("#orgLeadSort")?.addEventListener("change", (e) => {
      oState.leadSort = e.target.value;
      savePrefs();
      render();
    });
    $$("[data-org-layout]").forEach((b) => b.addEventListener("click", () => {
      oState.layout = b.dataset.orgLayout;
      if (oState.layout !== "tree") oState.lastStdLayout = oState.layout;
      savePrefs();
      render();
    }));

    $("#orgExpandAllBtn")?.addEventListener("click", () => {
      if (oState.layout === "tree") {
        oState.treeClosedCountries.clear();
        oState.treeClosedCities.clear();
        (oState.lastTree || []).forEach((cn) => {
          oState.treeOpenCountries.add(cn.key);
          cn.cities.forEach((ci) => oState.treeOpenCities.add(ci.key));
        });
      } else {
        oState.collapsedKeys.clear();
        oState.lastGroups.forEach((g) => oState.expandedKeys.add(g.key));
      }
      render();
    });
    $("#orgCollapseAllBtn")?.addEventListener("click", () => {
      if (oState.layout === "tree") {
        oState.treeOpenCountries.clear();
        oState.treeOpenCities.clear();
        (oState.lastTree || []).forEach((cn) => {
          oState.treeClosedCountries.add(cn.key);
          cn.cities.forEach((ci) => oState.treeClosedCities.add(ci.key));
        });
        oState.treeSelectedArea = {};
      } else {
        oState.expandedKeys.clear();
        oState.lastGroups.forEach((g) => oState.collapsedKeys.add(g.key));
        oState.focusedKey = "";
      }
      render();
    });

    $("#orgAutoListsBtn")?.addEventListener("click", openAutoListsModal);
    $("#orgAutoListPrefix")?.addEventListener("input", updateAutoListsPreview);
    $("#orgAutoListConfirmBtn")?.addEventListener("click", submitAutoLists);
    $("#orgAutoListsModalBackdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "orgAutoListsModalBackdrop") e.target.classList.add("hidden");
    });

    $("#orgExportXlsxBtn")?.addEventListener("click", () => exportAllOrganized("xlsx"));
    $("#orgExportCsvBtn")?.addEventListener("click", () => exportAllOrganized("csv"));
    $("#orgOpenAllFiltersBtn")?.addEventListener("click", () => {
      if (window.MapScoutFilters) {
        window.MapScoutFilters.state.open = true;
        $("#advFilterPanel")?.classList.remove("hidden");
      }
      app.switchView("leads");
    });
    $("#leadsOrganizeBtn")?.addEventListener("click", () => app.switchView("organizer"));
    $("#leadsByLocBtn")?.addEventListener("click", () => app.switchView("locations"));

    // Synced inline filters
    let searchT = null;
    $("#orgSearch")?.addEventListener("input", (e) => {
      clearTimeout(searchT);
      searchT = setTimeout(() => {
        app.state.leadFilters.q = e.target.value;
        if ($("#leadSearch")) $("#leadSearch").value = e.target.value;
        applyFilterChange();
      }, 140);
    });
    $("#orgPack")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.quickPack = e.target.value;
      applyFilterChange();
    });
    $("#orgNiche")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.niche = e.target.value;
      applyFilterChange();
    });
    $("#orgCountry")?.addEventListener("change", (e) => {
      app.state.leadFilters.country = e.target.value;
      app.state.leadFilters.city = "";
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.neighborhood = "";
      oState.treeFocusCountry = "";
      oState.treeFocusCity = "";
      window.MapScoutFilters?.populateOptions();
      applyFilterChange();
    });
        $("#orgCity")?.addEventListener("change", (e) => {
      app.state.leadFilters.city = e.target.value;
      if ($("#filterCity")) $("#filterCity").value = e.target.value;
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.neighborhood = "";
      oState.treeFocusCity = "";
      window.MapScoutFilters?.populateOptions();
      applyFilterChange();
    });
    $("#orgArea")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.neighborhood = e.target.value;
      applyFilterChange();
    });
    $("#orgFit")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.fit = e.target.value;
      applyFilterChange();
    });
    $("#orgWeb")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.websiteStatus = e.target.value;
      applyFilterChange();
    });
    $("#orgNeed")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.workNeed = e.target.value;
      applyFilterChange();
    });
    $("#orgTier")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.tier = e.target.value;
      applyFilterChange();
    });
    $("#orgStage")?.addEventListener("change", (e) => {
      app.state.leadFilters.stage = e.target.value;
      if ($("#filterStage")) $("#filterStage").value = e.target.value;
      applyFilterChange();
    });
    $("#orgContact")?.addEventListener("change", (e) => {
      const adv = window.MapScoutFilters?.state?.adv;
      if (!adv) return;
      adv.hasPhone = ""; adv.hasEmail = ""; adv.reachable = ""; adv.contacted = "";
      if (e.target.value === "phone") adv.hasPhone = "yes";
      else if (e.target.value === "email") adv.hasEmail = "yes";
      else if (e.target.value === "any") adv.reachable = "any";
      else if (e.target.value === "uncontacted") adv.contacted = "never";
      applyFilterChange();
    });
    $("#orgMinRat")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.ratingMin = e.target.value;
      applyFilterChange();
    });
    $("#orgMinRev")?.addEventListener("change", (e) => {
      if (window.MapScoutFilters) window.MapScoutFilters.state.adv.reviewsMin = e.target.value;
      applyFilterChange();
    });
    $("#orgSavedFilter")?.addEventListener("change", (e) => {
      const id = Number(e.target.value);
      if (!id || !window.MapScoutFilters) return;
      const sf = (window.MapScoutFilters.state.savedFilters || []).find((x) => x.id === id);
      if (sf) {
        window.MapScoutFilters.applyFilterSnapshot?.(sf.filters || {});
        app.toast(`Applied filter "${sf.name}"`, "success");
        oState.focusedKey = "";
        render();
      }
      e.target.value = "";
    });
  }

  window.MapScoutOrganizer = {
    state: oState,
    init(bridge) {
      app = bridge;
      bindEvents();
    },
    render,
    renderLeadsCountryStrip,
    openLocationTree() {
      oState.layout = "tree";
      savePrefs();
      render();
    },
    openStandardLayout() {
      oState.layout = oState.lastStdLayout || "folders";
      savePrefs();
      render();
    },
    onDataChanged() {
      updateNavBadges();
      if (app?.state?.view === "organizer") {
        clearTimeout(oState._refreshTimer);
        oState._refreshTimer = setTimeout(() => {
          if (app?.state?.view === "organizer") render();
        }, 120);
      }
    },
  };
})();
