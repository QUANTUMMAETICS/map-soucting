/* MapScout AI — Advanced Multi-Facet Filter Engine, Saved Filters & Reset/New-Scan Controller */

(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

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

  function emptyAdv() {
    return {
      fit: "", grade: "", tier: "", exclusion: "", fitSource: "",
      vertical: "", neighborhood: "", quickPack: "", niche: "", runId: "", source: "", excludeQ: "",
      websiteStatus: "", workNeed: "", techGap: "", cms: "",
      hasPhone: "", hasEmail: "", reachable: "", social: "", hasDM: "",
      scoreMin: "", scoreMax: "", fitMin: "", fitMax: "",
      saasMin: "", saasMax: "", autoMin: "", autoMax: "",
      ratingMin: "", ratingMax: "", reviewsMin: "", reviewsMax: "",
      valMin: "", valMax: "",
      followup: "", contacted: "", hasNotes: "", dateFrom: "", dateTo: "",
    };
  }

  const SMART_PRESETS = [
    { id: "thriving_noweb", label: "🔥 Thriving · No Website", base: {}, adv: { fit: "potential", websiteStatus: "none", ratingMin: "4", reviewsMin: "25", hasPhone: "yes" } },
    { id: "high_fit_call", label: "📞 High-Fit · Uncontacted", base: {}, adv: { fit: "potential", grade: "high", hasPhone: "yes", contacted: "never" } },
    { id: "broken_old", label: "💥 Broken / Outdated Site", base: {}, adv: { websiteStatus: "broken_outdated", fit: "potential" } },
    { id: "social_only", label: "📱 Social-Only (No Site)", base: {}, adv: { websiteStatus: "social_only" } },
    { id: "no_booking", label: "📅 Busy · No Booking", base: {}, adv: { techGap: "no_booking", reviewsMin: "20", fit: "potential" } },
    { id: "no_chat", label: "🤖 No Chat / Auto-Reply", base: {}, adv: { techGap: "no_chat", reviewsMin: "15", fit: "potential" } },
    { id: "low_rating", label: "⭐ Low Rating (≤3.8★)", base: {}, adv: { ratingMax: "3.8", reviewsMin: "10" } },
    { id: "direct_email", label: "📧 Has Direct Email", base: {}, adv: { hasEmail: "yes" } },
    { id: "health_noweb", label: "🏥 Healthcare · No Web", base: {}, adv: { vertical: "healthcare", websiteStatus: "none" } },
    { id: "re_pot", label: "🏠 Real Estate · Potential", base: {}, adv: { vertical: "realestate", fit: "potential" } },
  ];

  const fState = {
    open: false,
    adv: emptyAdv(),
    savedFilters: [],
    activePresetId: "",
    radarFilterActive: false,
  };

  let app = null;

  function todayStr() {
    if (app?.state?.stats?.today) return app.state.stats.today;
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function numOrNull(v) {
    if (v === "" || v == null) return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function hasSocial(lead, kind) {
    const sl = lead.social_links || {};
    const keys = Object.keys(sl).filter((k) => sl[k]);
    const raw = (lead.website_raw || lead.website_url || "").toLowerCase();
    if (kind === "any") return keys.length > 0 || /instagram|facebook|linkedin|youtube|twitter|x\.com/.test(raw);
    return keys.some((k) => k.toLowerCase().includes(kind)) || raw.includes(kind);
  }

  function matchesAdvFilters(l) {
    const a = fState.adv;
    if (a.fit && l.client_fit !== a.fit) return false;
    if (a.grade && l.client_fit_grade !== a.grade) return false;
    if (a.tier && l.tier !== a.tier) return false;
    if (a.exclusion && l.exclusion_bucket !== a.exclusion) return false;
    if (a.fitSource && l.client_fit_source !== a.fitSource) return false;

    if (a.vertical && (l.vertical || "other").toLowerCase() !== a.vertical.toLowerCase()) return false;
    if (a.quickPack && window.MapScoutPacks && !window.MapScoutPacks.leadMatchesPack(l, a.quickPack)) return false;
    if (a.niche && ((l.search_niche || l.category || "").trim().toLowerCase() !== a.niche.trim().toLowerCase())) return false;
    if (a.neighborhood && (l.neighborhood || "").toLowerCase() !== a.neighborhood.toLowerCase()) return false;
    if (a.runId) {
      const rid = Number(a.runId);
      if (Number(l.first_run_id) !== rid && Number(l.last_run_id) !== rid) return false;
    }
    if (a.source && (l.source || "").toLowerCase() !== a.source.toLowerCase()) return false;
    if (a.excludeQ.trim()) {
      const terms = a.excludeQ.toLowerCase().split(",").map((x) => x.trim()).filter(Boolean);
      const hay = `${l.name} ${l.category} ${l.neighborhood} ${l.city} ${l.address} ${l.website_domain} ${(l.tags || []).join(" ")}`.toLowerCase();
      if (terms.some((t) => hay.includes(t))) return false;
    }

    const ws = l.website_status || "none";
    if (a.websiteStatus) {
      if (a.websiteStatus === "any_weak") {
        if (!["none", "broken", "social_only", "outdated"].includes(ws)) return false;
      } else if (a.websiteStatus === "broken_outdated") {
        if (!["broken", "outdated"].includes(ws)) return false;
      } else if (a.websiteStatus === "has_site") {
        if (ws === "none") return false;
      } else if (ws !== a.websiteStatus) return false;
    }

    if (a.workNeed) {
      if (a.workNeed === "website" && !l.needs_website && !["none", "broken", "social_only", "outdated"].includes(ws)) return false;
      if (a.workNeed === "saas" && !l.needs_saas) return false;
      if (a.workNeed === "automation" && !l.needs_automation) return false;
      if (a.workNeed === "both_sa" && !(l.needs_saas && l.needs_automation)) return false;
      if (a.workNeed === "all_three" && !(l.needs_saas && l.needs_automation && ["none", "broken", "social_only", "outdated"].includes(ws))) return false;
    }

    if (a.techGap) {
      if (a.techGap === "no_ssl" && (ws === "none" || l.has_ssl)) return false;
      if (a.techGap === "not_mobile" && (ws === "none" || l.is_mobile_friendly)) return false;
      if (a.techGap === "no_form" && l.has_contact_form) return false;
      if (a.techGap === "no_chat" && l.has_chat_widget) return false;
      if (a.techGap === "no_whatsapp" && l.has_whatsapp_link) return false;
      if (a.techGap === "no_booking" && (l.has_online_booking || l.has_maps_booking)) return false;
      if (a.techGap === "no_analytics" && (ws === "none" || l.has_analytics)) return false;
      if (a.techGap === "no_crm" && l.has_crm_marketing) return false;
      if (a.techGap === "slow_site" && !(Number(l.load_time_ms || 0) >= 3000)) return false;
      if (a.techGap === "unclaimed" && l.is_claimed !== 0 && l.is_claimed !== false) return false;
      if (a.techGap === "review_pain" && !(l.pain_keywords || []).length) return false;
    }

    if (a.cms) {
      const cms = (l.cms_detected || "").toLowerCase();
      if (a.cms === "none" && cms) return false;
      if (a.cms !== "none" && !cms.includes(a.cms.toLowerCase())) return false;
    }

    const hp = Boolean((l.phone || "").trim());
    const he = Boolean((l.email || "").trim());
    if (a.hasPhone === "yes" && !hp) return false;
    if (a.hasPhone === "no" && hp) return false;
    if (a.hasEmail === "yes" && !he) return false;
    if (a.hasEmail === "no" && he) return false;
    if (a.reachable === "any" && !(hp || he)) return false;
    if (a.reachable === "both" && !(hp && he)) return false;
    if (a.reachable === "none" && (hp || he)) return false;
    if (a.social && !hasSocial(l, a.social)) return false;
    if (a.hasDM === "yes" && !(l.decision_maker || "").trim()) return false;
    if (a.hasDM === "no" && (l.decision_maker || "").trim()) return false;

    const inRange = (val, minS, maxS, allowNull = false) => {
      const mn = numOrNull(minS), mx = numOrNull(maxS);
      if (mn === null && mx === null) return true;
      if (val == null || Number.isNaN(Number(val))) return allowNull;
      const n = Number(val);
      if (mn !== null && n < mn) return false;
      if (mx !== null && n > mx) return false;
      return true;
    };
    if (!inRange(l.overall_score, a.scoreMin, a.scoreMax)) return false;
    if (!inRange(l.client_fit_score, a.fitMin, a.fitMax)) return false;
    if (!inRange(l.saas_score, a.saasMin, a.saasMax)) return false;
    if (!inRange(l.automation_score, a.autoMin, a.autoMax)) return false;
    if (!inRange(l.rating, a.ratingMin, a.ratingMax)) return false;
    if (!inRange(l.review_count || 0, a.reviewsMin, a.reviewsMax)) return false;
    if (a.valMin !== "" || a.valMax !== "") {
      const dv = window.MapScoutCRM ? window.MapScoutCRM.estimateDealValue(l) : Number(l.deal_value || 0);
      if (!inRange(dv, a.valMin, a.valMax)) return false;
    }

    const today = todayStr();
    const nf = (l.next_followup_at || "").slice(0, 10);
    if (a.followup === "has" && !nf) return false;
    if (a.followup === "none" && nf) return false;
    if (a.followup === "overdue" && !(nf && nf < today)) return false;
    if (a.followup === "today" && nf !== today) return false;
    if (a.followup === "due" && !(nf && nf <= today)) return false;

    const cc = Number(l.contact_count || 0);
    if (a.contacted === "never" && cc > 0) return false;
    if (a.contacted === "yes" && cc === 0) return false;
    const hn = Boolean((l.notes || "").trim());
    if (a.hasNotes === "yes" && !hn) return false;
    if (a.hasNotes === "no" && hn) return false;

    const fsd = (l.first_seen_date || "").slice(0, 10);
    if (a.dateFrom && (!fsd || fsd < a.dateFrom)) return false;
    if (a.dateTo && (!fsd || fsd > a.dateTo)) return false;

    return true;
  }

  function countActiveAdv() {
    return Object.values(fState.adv).filter((v) => String(v ?? "").trim() !== "").length;
  }

  function hasAnyFilter() {
    const bf = app?.state?.leadFilters || {};
    return countActiveAdv() > 0 || (bf.segment && bf.segment !== "all") || bf.q?.trim() || bf.category || bf.country || bf.city || bf.stage || bf.listId || bf.tag;
  }

  function buildChips() {
    const chips = [];
    const bf = app?.state?.leadFilters || {};
    const a = fState.adv;
    const push = (label, fn) => chips.push({ label, clear: fn });

    if (bf.segment && bf.segment !== "all") push(`Segment: ${bf.segment.replace("_", " ")}`, () => {
      bf.segment = "all";
      $$("#leadSegments .seg-pill").forEach((b) => b.classList.toggle("active", b.dataset.seg === "all"));
    });
    if (bf.q?.trim()) push(`Search: "${bf.q.trim()}"`, () => { bf.q = ""; const el = $("#leadSearch"); if (el) el.value = ""; });
    if (bf.category) push(`Category: ${bf.category}`, () => { bf.category = ""; const el = $("#filterCategory"); if (el) el.value = ""; });
    if (bf.country) push(`Country: ${bf.country}`, () => { bf.country = ""; bf.city = ""; fState.adv.neighborhood = ""; const el = $("#filterCountry"); if (el) el.value = ""; populateOptions(); });
    if (bf.city) push(`City: ${bf.city}`, () => { bf.city = ""; const el = $("#filterCity"); if (el) el.value = ""; populateOptions(); });
    if (bf.stage) push(`Stage: ${bf.stage}`, () => { bf.stage = ""; const el = $("#filterStage"); if (el) el.value = ""; });
    if (bf.listId) {
      const lst = (window.MapScoutCRM?.state?.lists || []).find((x) => String(x.id) === String(bf.listId));
      push(`List: ${lst ? lst.name : bf.listId}`, () => { bf.listId = ""; const el = $("#filterList"); if (el) el.value = ""; });
    }
    if (bf.tag) push(`Tag: #${bf.tag}`, () => { bf.tag = ""; const el = $("#filterTag"); if (el) el.value = ""; });

    const prettyMap = {
      fit: "Fit", grade: "Grade", tier: "Tier", exclusion: "Excluded", fitSource: "Fit Source",
      vertical: "Industry", neighborhood: "Area", niche: "Niche", runId: "Scan #", source: "Source", excludeQ: "Exclude",
      websiteStatus: "Website", workNeed: "Need", techGap: "Gap", cms: "CMS",
      hasPhone: "Phone", hasEmail: "Email", reachable: "Reachable", social: "Social", hasDM: "Decision Maker",
      followup: "Follow-up", contacted: "Contacted", hasNotes: "Notes", dateFrom: "From", dateTo: "To",
    };
    if (a.quickPack) {
      const pk = window.MapScoutPacks?.packById?.(a.quickPack);
      push(`Pack: ${pk ? pk.name : a.quickPack}`, () => { a.quickPack = ""; syncPanelFromState(); });
    }
    Object.entries(prettyMap).forEach(([k, lbl]) => {
      if (a[k]) push(`${lbl}: ${String(a[k]).replace(/_/g, " ")}`, () => { a[k] = ""; syncPanelFromState(); });
    });
    const rangePairs = [
      ["scoreMin", "scoreMax", "Score"], ["fitMin", "fitMax", "Fit Score"],
      ["saasMin", "saasMax", "SaaS"], ["autoMin", "autoMax", "Auto"],
      ["ratingMin", "ratingMax", "Rating"], ["reviewsMin", "reviewsMax", "Reviews"],
      ["valMin", "valMax", "Value"],
    ];
    rangePairs.forEach(([k1, k2, lbl]) => {
      if (a[k1] !== "" || a[k2] !== "") {
        const txt = a[k1] !== "" && a[k2] !== "" ? `${a[k1]}–${a[k2]}` : (a[k1] !== "" ? `≥ ${a[k1]}` : `≤ ${a[k2]}`);
        push(`${lbl}: ${txt}`, () => { a[k1] = ""; a[k2] = ""; syncPanelFromState(); });
      }
    });
    return chips;
  }

  function renderChipsAndBadges(matchCount) {
    const cnt = countActiveAdv();
    const badge = $("#advFilterCount");
    const btn = $("#toggleAdvFiltersBtn");
    if (badge) {
      badge.textContent = cnt;
      badge.classList.toggle("hidden", cnt === 0);
    }
    if (btn) btn.classList.toggle("btn-filter-active", fState.open || cnt > 0);
    const total = (app?.state?.allLeads || []).length;
    const lbl = $("#advMatchSummary");
    if (lbl) lbl.innerHTML = `Matches <strong>${matchCount}</strong> of ${total} companies`;

    const bar = $("#activeFilterChips");
    if (!bar) return;
    const chips = buildChips();
    bar.classList.toggle("hidden", chips.length === 0);
    if (!chips.length) { bar.innerHTML = ""; return; }
    bar.innerHTML = chips.map((c, i) =>
      `<span class="af-chip">${app.esc(c.label)} <button type="button" data-rm-chip="${i}" aria-label="Remove">×</button></span>`
    ).join("") + `
      <div class="af-chip-actions">
        <button type="button" class="link-btn-xs" id="chipSaveFilterBtn">Save filter</button>
        <button type="button" class="link-btn-xs" id="chipSaveListBtn">Save as list</button>
        <button type="button" class="link-btn-xs txt-danger" id="chipClearAllBtn">Clear all</button>
      </div>`;
    bar.querySelectorAll("[data-rm-chip]").forEach((b) => b.addEventListener("click", () => {
      chips[Number(b.dataset.rmChip)].clear();
      fState.activePresetId = "";
      triggerRefilter();
    }));
    $("#chipSaveFilterBtn")?.addEventListener("click", saveCurrentFilter);
    $("#chipSaveListBtn")?.addEventListener("click", saveFilteredToList);
    $("#chipClearAllBtn")?.addEventListener("click", resetAllFilters);
  }

  function syncPanelFromState() {
    Object.entries(fState.adv).forEach(([k, v]) => {
      const el = $(`[data-af="${k}"]`);
      if (el) el.value = v ?? "";
    });
    if ($("#filterArea")) $("#filterArea").value = fState.adv.neighborhood || "";
    if ($("#filterCountry") && app?.state?.leadFilters) $("#filterCountry").value = app.state.leadFilters.country || "";
    const exEl = $('[data-af="exclusion"]');
    if (exEl) exEl.disabled = fState.adv.fit === "potential";
    $$("[data-af-preset]").forEach((b) => b.classList.toggle("active", b.dataset.afPreset === fState.activePresetId));
  }

  function triggerRefilter() {
    if (window.MapScoutCRM) window.MapScoutCRM.state.page = 1;
    app.renderLeadsTable();
    syncPanelFromState();
  }

  function resetAllFilters() {
    fState.adv = emptyAdv();
    fState.activePresetId = "";
    const bf = app.state.leadFilters;
    bf.segment = "all"; bf.q = ""; bf.category = ""; bf.country = ""; bf.city = ""; bf.stage = ""; bf.listId = ""; bf.tag = "";
    $$("#leadSegments .seg-pill").forEach((b) => b.classList.toggle("active", b.dataset.seg === "all"));
    ["#leadSearch", "#filterCategory", "#filterCountry", "#filterCity", "#filterArea", "#filterStage", "#filterList", "#filterTag"].forEach((id) => {
      const el = $(id); if (el) el.value = "";
    });
    populateOptions();
    triggerRefilter();
  }

  function populateOptions() {
    if (!app) return;
    const leads = app.state.allLeads || [];
    const fill = (sel, placeholder, opts) => {
      const el = typeof sel === "string" ? $(sel) : sel;
      if (!el) return;
      const cur = el.value;
      el.innerHTML = `<option value="">${placeholder}</option>` + opts.map((o) =>
        `<option value="${app.esc(o.v)}">${app.esc(o.l)}</option>`
      ).join("");
      if (cur && opts.some((o) => String(o.v) === String(cur))) el.value = cur;
    };

    const countBy = (arr, fn) => {
      const m = new Map();
      arr.forEach((x) => { const k = (fn(x) || "").trim(); if (k) m.set(k, (m.get(k) || 0) + 1); });
      return Array.from(m.entries()).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    };

    // Verticals
    const verts = countBy(leads, (l) => l.vertical || "other");
    fill('[data-af="vertical"]', "All industries", verts.map(([v, c]) => ({ v, l: `${VERTICAL_LABELS[v] || v} (${c})` })));

    // Countries -> Cities -> Areas (3-level cascade on Companies)
    const bf = app.state.leadFilters || {};
    const countries = countBy(leads, (l) => l.country);
    fill("#filterCountry", "All countries", countries.map(([v, c]) => ({ v, l: `${v} (${c})` })));
    if ($("#filterCountry")) $("#filterCountry").value = bf.country || "";

    const coF = (bf.country || "").trim().toLowerCase();
    const coPool = coF ? leads.filter((l) => (l.country || "").trim().toLowerCase() === coF) : leads;
    const cities = countBy(coPool, (l) => l.city);
    fill("#filterCity", coF ? `All cities in ${bf.country}` : "All cities", cities.map(([v, c]) => ({ v, l: `${v} (${c})` })));
    if (bf.city && !cities.some(([v]) => v.toLowerCase() === bf.city.toLowerCase())) bf.city = "";
    if ($("#filterCity")) $("#filterCity").value = bf.city || "";

    const cityF = (bf.city || "").trim().toLowerCase();
    const areaPool = cityF ? coPool.filter((l) => (l.city || "").toLowerCase().includes(cityF)) : coPool;
    const areas = countBy(areaPool, (l) => l.neighborhood);
    const areaPh = cityF ? `All areas in ${bf.city}` : (coF ? `All areas in ${bf.country}` : "All areas");
    const areaOpts = areas.map(([v, c]) => ({ v, l: `${v} (${c})` }));
    fill("#filterArea", areaPh, areaOpts);
    fill('[data-af="neighborhood"]', cityF ? "All areas in city" : "All areas / neighborhoods", areaOpts);
    if (fState.adv.neighborhood && !areas.some(([v]) => v === fState.adv.neighborhood)) fState.adv.neighborhood = "";
    if ($("#filterArea")) $("#filterArea").value = fState.adv.neighborhood || "";

    // Sources
    const srcs = countBy(leads, (l) => l.source);
    fill('[data-af="source"]', "All sources", srcs.map(([v, c]) => ({ v, l: `${v.replace(/_/g, " ")} (${c})` })));

    // CMS
    const cmss = countBy(leads, (l) => l.cms_detected);
    fill('[data-af="cms"]', "Any CMS / tech", [{ v: "none", l: "None / Unknown" }, ...cmss.map(([v, c]) => ({ v, l: `${v} (${c})` }))]);

    window.MapScoutPacks?.renderFilterDropdown?.();

    // Scan runs
    const runs = app.state.runs || [];
    fill('[data-af="runId"]', "All scan runs", runs.map((r) => ({ v: String(r.id), l: `#${r.id} · ${(r.location || "").slice(0, 22)} (${r.total_found || 0})` })));

    // Potential Clients 3-level location cascade (Country -> City -> Area) & Category
    const cf = app.state.clientFilters || {};
    fill("#clientFilterCountry", "All countries", countries.map(([v, c]) => ({ v, l: `${v} (${c})` })));
    if ($("#clientFilterCountry")) $("#clientFilterCountry").value = cf.country || "";
    const cCo = (cf.country || "").trim().toLowerCase();
    const cCoPool = cCo ? leads.filter((l) => (l.country || "").trim().toLowerCase() === cCo) : leads;
    const cCities = countBy(cCoPool, (l) => l.city);
    fill("#clientFilterCity", cCo ? `All cities in ${cf.country}` : "All cities", cCities.map(([v, c]) => ({ v, l: `${v} (${c})` })));
    if (cf.city && !cCities.some(([v]) => v.toLowerCase() === cf.city.toLowerCase())) cf.city = "";
    if ($("#clientFilterCity")) $("#clientFilterCity").value = cf.city || "";
    const cCity = (cf.city || "").trim().toLowerCase();
    const cAreaPool = cCity ? cCoPool.filter((l) => (l.city || "").toLowerCase().includes(cCity)) : cCoPool;
    const cAreas = countBy(cAreaPool, (l) => l.neighborhood);
    fill("#clientFilterArea", cCity ? `All areas in ${cf.city}` : "All areas", cAreas.map(([v, c]) => ({ v, l: `${v} (${c})` })));
    if (cf.area && !cAreas.some(([v]) => v === cf.area)) cf.area = "";
    if ($("#clientFilterArea")) $("#clientFilterArea").value = cf.area || "";
    fill("#clientFilterCategory", "All categories", countBy(leads, (l) => l.category).map(([v, c]) => ({ v, l: `${v} (${c})` })));

    syncPanelFromState();
  }

  function renderSavedFiltersRow() {
    const wrap = $("#savedFiltersRow");
    if (!wrap) return;
    const list = fState.savedFilters || [];
    wrap.classList.toggle("hidden", list.length === 0);
    if (!list.length) { wrap.innerHTML = ""; return; }
    wrap.innerHTML = `<span class="preset-label">Saved:</span>` + list.map((sf) => `
      <span class="saved-f-pill">
        <button type="button" data-apply-sf="${sf.id}">${app.esc(sf.name)}</button>
        <button type="button" class="sf-del" data-del-sf="${sf.id}" aria-label="Delete">×</button>
      </span>`).join("");
    wrap.querySelectorAll("[data-apply-sf]").forEach((b) => b.addEventListener("click", () => {
      const sf = list.find((x) => x.id === Number(b.dataset.applySf));
      if (!sf) return;
      applyFilterSnapshot(sf.filters || {});
      app.toast(`Applied filter "${sf.name}"`, "success");
    }));
    wrap.querySelectorAll("[data-del-sf]").forEach((b) => b.addEventListener("click", async () => {
      const id = Number(b.dataset.delSf);
      await app.api(`/api/filters/${id}`, { method: "DELETE" });
      fState.savedFilters = fState.savedFilters.filter((x) => x.id !== id);
      renderSavedFiltersRow();
    }));
  }

  function applyFilterSnapshot(snap) {
    fState.adv = { ...emptyAdv(), ...(snap.adv || {}) };
    fState.activePresetId = "";
    const bf = app.state.leadFilters;
    const base = snap.base || {};
    bf.segment = base.segment || "all";
    bf.q = base.q || "";
    bf.category = base.category || "";
    bf.country = base.country || "";
    bf.city = base.city || "";
    bf.stage = base.stage || "";
    bf.listId = base.listId || "";
    bf.tag = base.tag || "";
    if ($("#leadSearch")) $("#leadSearch").value = bf.q;
    if ($("#filterCategory")) $("#filterCategory").value = bf.category;
    if ($("#filterCountry")) $("#filterCountry").value = bf.country;
    if ($("#filterCity")) $("#filterCity").value = bf.city;
    if ($("#filterStage")) $("#filterStage").value = bf.stage;
    if ($("#filterList")) $("#filterList").value = bf.listId;
    if ($("#filterTag")) $("#filterTag").value = bf.tag;
    $$("#leadSegments .seg-pill").forEach((b) => b.classList.toggle("active", b.dataset.seg === bf.segment));
    populateOptions();
    triggerRefilter();
  }

  async function saveCurrentFilter() {
    if (!hasAnyFilter()) { app.toast("Apply at least one filter before saving.", "info"); return; }
    const name = prompt("Name this saved filter view (e.g. Ahmedabad Clinics No Web):");
    if (!name || !name.trim()) return;
    try {
      const saved = await app.api("/api/filters", {
        method: "POST",
        body: JSON.stringify({ name: name.trim(), filters: { base: { ...app.state.leadFilters }, adv: { ...fState.adv } } }),
      });
      fState.savedFilters.unshift(saved);
      renderSavedFiltersRow();
      app.toast(`Saved filter "${saved.name}"`, "success");
    } catch (err) { app.toast(err.message, "error"); }
  }

  async function saveFilteredToList(openInOutreach = false) {
    const matched = app.state.filteredLeads || [];
    if (!matched.length) { app.toast("No matching companies to save.", "info"); return; }
    const name = prompt(`Save ${matched.length} matching companies as a new list:`, `Filtered (${matched.length})`);
    if (!name || !name.trim()) return;
    try {
      const lst = await app.api("/api/lists", {
        method: "POST",
        body: JSON.stringify({ name: name.trim(), color: "#06b6d4", description: `Saved from filter (${matched.length} companies)` }),
      });
      const res = await app.api(`/api/lists/${lst.id}/members`, {
        method: "POST",
        body: JSON.stringify({ lead_ids: matched.map((l) => l.id) }),
      });
      if (window.MapScoutCRM) {
        window.MapScoutCRM.state.lists = res.lists || window.MapScoutCRM.state.lists;
        window.MapScoutCRM.onBootstrap({
          tasks: window.MapScoutCRM.state.tasks,
          task_counts: window.MapScoutCRM.state.taskCounts,
          templates: window.MapScoutCRM.state.templates,
          lists: res.lists,
          auth: window.MapScoutCRM.state.auth,
        });
      }
      app.toast(`Saved ${res.added} companies to "${lst.name}"`, "success");
      if (openInOutreach) {
        const sel = $("#oqList");
        if (sel) sel.value = String(lst.id);
        const pre = $("#oqPreset");
        if (pre) pre.value = "uncontacted";
        app.switchView("outreach");
      }
    } catch (err) { app.toast(err.message, "error"); }
  }

  function exportIdsPost(ids, fmt, label = "filtered") {
    if (!ids.length) { app.toast("No matching companies to export.", "info"); return; }
    const form = document.createElement("form");
    form.method = "POST";
    form.action = "/api/leads/export";
    form.style.display = "none";
    const add = (n, v) => { const i = document.createElement("input"); i.type = "hidden"; i.name = n; i.value = v; form.appendChild(i); };
    add("format", fmt);
    add("label", label);
    add("ids", ids.join(","));
    const csrf = (window.__mapscoutGetCsrf?.() || "");
    if (csrf) add("_csrf", csrf);
    document.body.appendChild(form);
    form.submit();
    setTimeout(() => form.remove(), 1000);
  }

  function showLeadsOnRadar(leads, label = "") {
    const matched = leads || [];
    if (!matched.length) { app.toast("No matching companies to show on radar.", "info"); return; }
    fState.radarFilterActive = true;
    const banner = $("#radarFilteredBanner");
    const txt = $("#radarFilteredText");
    if (txt) txt.textContent = label
      ? `Showing ${matched.length} companies on radar · ${label}`
      : `Showing ${matched.length} filtered companies on radar`;
    if (banner) banner.classList.remove("hidden");
    app.switchView("radar");
    setTimeout(() => {
      window.MapScoutMap?.setLeads(matched);
      window.MapScoutMap?.fitAll(matched);
    }, 60);
  }

  function showFilteredOnRadar() {
    showLeadsOnRadar(app.state.filteredLeads || []);
  }

  function clearRadarFilter() {
    fState.radarFilterActive = false;
    $("#radarFilteredBanner")?.classList.add("hidden");
    window.MapScoutMap?.setLeads(app.state.allLeads || []);
    window.MapScoutMap?.fitAll();
  }

  // ---- Delete All & Start New Scan Modal ----
  function openResetModal(preferStartScan = false) {
    const bd = $("#resetWorkspaceModalBackdrop");
    if (!bd || !app) return;
    const leadsCnt = (app.state.allLeads || []).length;
    const runsCnt = (app.state.runs || []).length;
    const tasksCnt = (window.MapScoutCRM?.state?.tasks || []).length;
    const repCnt = (app.state.reports || []).length;
    const summary = $("#resetSummaryCounts");
    if (summary) summary.textContent = `${leadsCnt.toLocaleString()} companies · ${runsCnt} scan runs · ${tasksCnt} tasks · ${repCnt} daily reports`;
    const activeWarn = $("#resetRunningWarn");
    if (activeWarn) activeWarn.classList.toggle("hidden", !app.state.agent?.running);

    const chkScan = $("#resetStartScanChk");
    if (chkScan) {
      chkScan.checked = Boolean(preferStartScan);
      $("#resetNewScanFields")?.classList.toggle("hidden", !preferStartScan);
    }
    const rLoc = $("#resetScanLocation");
    const rNic = $("#resetScanNiches");
    if (rLoc) rLoc.value = $("#roamLocation")?.value || app.state.settings?.default_location || "Ahmedabad, Gujarat";
    if (window.MapScoutPacks) window.MapScoutPacks.syncResetModalFromRadar();
    else if (rNic) rNic.value = $("#roamNiches")?.value || "Dental clinic, Salon";

    const inp = $("#resetConfirmInput");
    if (inp) inp.value = "";
    updateResetButtons();
    bd.classList.remove("hidden");
    setTimeout(() => (preferStartScan ? rLoc : inp)?.focus(), 30);
  }

  function updateResetButtons() {
    const ok = ($("#resetConfirmInput")?.value || "") === "DELETE";
    const b1 = $("#btnResetDeleteOnly");
    const b2 = $("#btnResetDeleteAndScan");
    if (b1) b1.disabled = !ok;
    if (b2) b2.disabled = !ok;
  }

  let _resettingLocal = false;
  async function applyLocalWorkspaceReset() {
    if (!app || _resettingLocal) return;
    _resettingLocal = true;
    setTimeout(() => { _resettingLocal = false; }, 1200);
    app.state.allLeads = [];
    app.state.filteredLeads = [];
    app.state.allSectors = [];
    app.state.runs = [];
    app.state.logs = [];
    app.state.focusedArea = null;
    app.state.focusedSectorKey = null;
    app.state.expandedAreas?.clear();
    fState.radarFilterActive = false;
    $("#radarFilteredBanner")?.classList.add("hidden");
    if (window.MapScoutCRM) {
      window.MapScoutCRM.state.selectedIds.clear();
      window.MapScoutCRM.updateBulkBar();
      window.MapScoutCRM.state.analyticsCache = null;
    }
    window.MapScoutMap?.clearAll?.();
    const data = await app.api("/api/bootstrap");
    app.state.stats = data.stats || {};
    app.state.agent = data.agent || { running: false };
    app.state.allLeads = data.leads || [];
    app.state.allSectors = data.all_sectors || [];
    app.state.runs = data.runs || [];
    app.state.schedules = data.schedules || [];
    app.state.reports = data.reports || [];
    app.state.logs = data.logs || [];
    app.state.settings = data.settings || {};
    fState.savedFilters = data.saved_filters || [];
    if (window.MapScoutCRM) window.MapScoutCRM.onBootstrap(data);
    if (window.MapScoutPacks) window.MapScoutPacks.onBootstrap(data);
    app.renderStats();
    app.renderAgentStatus?.();
    app.renderAllTrackedViews?.();
    app.renderDiscoveries?.();
    app.renderLogs?.();
    app.renderTopOpportunities?.();
    populateOptions();
    renderSavedFiltersRow();
    app.renderLeadsTable();
    app.renderClientsView();
    if (app.state.view === "reports") app.renderReportsView?.();
    if (app.state.view === "schedules") app.renderSchedulesView?.();
    window.MapScoutOrganizer?.onDataChanged?.();
  }

  async function executeReset(startScan) {
    const confirmVal = $("#resetConfirmInput")?.value || "";
    if (confirmVal !== "DELETE") { app.toast("Type exact uppercase DELETE to confirm.", "error"); return; }

    let scanCfg = null;
    if (startScan) {
      const loc = ($("#resetScanLocation")?.value || "").trim();
      const pkSel = window.MapScoutPacks ? window.MapScoutPacks.getResetScanSelection() : { niches: ($("#resetScanNiches")?.value || "").trim(), pack_mode: "custom", pack_ids: [] };
      const nic = pkSel.niches;
      if (!loc || (!nic && !pkSel.pack_ids.length && pkSel.pack_mode !== "all_enabled")) {
        app.toast("Enter target location and select a Quick Pack to start a new scan.", "error");
        $("#resetStartScanChk").checked = true;
        $("#resetNewScanFields")?.classList.remove("hidden");
        return;
      }
      scanCfg = {
        location: loc,
        niches: nic,
        pack_mode: pkSel.pack_mode,
        pack_ids: pkSel.pack_ids,
        grid_size: Number($("#resetScanGrid")?.value || 2),
        radius_km: Number($("#resetScanRadius")?.value || 6),
        max_per_sector: Number($("#resetScanMax")?.value || 10),
        deep_scan: Boolean($("#resetScanDeep")?.checked),
      };
      if ($("#roamLocation")) $("#roamLocation").value = loc;
      if ($("#roamNiches")) $("#roamNiches").value = nic;
    }

    const b1 = $("#btnResetDeleteOnly");
    const b2 = $("#btnResetDeleteAndScan");
    const orig2 = b2?.textContent;
    if (b1) b1.disabled = true;
    if (b2) { b2.disabled = true; b2.textContent = startScan ? "Resetting & starting…" : "Deleting…"; }

    try {
      const res = await app.api("/api/workspace/reset", {
        method: "POST",
        body: JSON.stringify({
          confirm: "DELETE",
          clear_reports: Boolean($("#resetChkReports")?.checked),
          clear_lists: Boolean($("#resetChkLists")?.checked),
          clear_saved_filters: Boolean($("#resetChkFilters")?.checked),
          clear_templates: Boolean($("#resetChkTemplates")?.checked),
          clear_schedules: Boolean($("#resetChkSchedules")?.checked),
          start_scan: scanCfg,
        }),
      });
      $("#resetWorkspaceModalBackdrop")?.classList.add("hidden");
      resetAllFilters();
      await applyLocalWorkspaceReset();
      app.switchView("radar");
      const nDel = res.deleted?.leads || 0;
      const bkNote = res.backup_file ? ` Auto-backup saved (${res.backup_file}).` : "";
      if (res.started_run) {
        app.toast(`Deleted ${nDel} companies and started new scan in ${scanCfg.location}!${bkNote}`, "success");
      } else if (res.scan_error) {
        app.toast(`Cleared ${nDel} companies, but new scan failed to start: ${res.scan_error}${bkNote}`, "error");
      } else {
        app.toast(`Workspace cleared (${nDel} companies removed).${bkNote} Ready for a new scan!`, "success");
        setTimeout(() => $("#roamLocation")?.focus(), 100);
      }
    } catch (err) {
      app.toast(err.message, "error");
      updateResetButtons();
    } finally {
      if (b2 && orig2) b2.textContent = orig2;
    }
  }

  function renderSmartPresets() {
    const row = $("#smartPresetsRow");
    if (!row) return;
    row.innerHTML = `<span class="preset-label">Quick find:</span>` + SMART_PRESETS.map((p) =>
      `<button type="button" class="chip" data-af-preset="${p.id}">${app.esc(p.label)}</button>`
    ).join("");
    row.querySelectorAll("[data-af-preset]").forEach((b) => b.addEventListener("click", () => {
      const p = SMART_PRESETS.find((x) => x.id === b.dataset.afPreset);
      if (!p) return;
      if (fState.activePresetId === p.id) {
        resetAllFilters();
        return;
      }
      applyFilterSnapshot({ base: p.base, adv: p.adv });
      fState.activePresetId = p.id;
      syncPanelFromState();
    }));
  }

  function bindEvents() {
    renderSmartPresets();

    $("#toggleAdvFiltersBtn")?.addEventListener("click", () => {
      fState.open = !fState.open;
      $("#advFilterPanel")?.classList.toggle("hidden", !fState.open);
      $("#toggleAdvFiltersBtn")?.classList.toggle("btn-filter-active", fState.open || countActiveAdv() > 0);
      if (fState.open) populateOptions();
    });

    $$("[data-af]").forEach((el) => {
      const key = el.dataset.af;
      const evName = el.tagName === "SELECT" || el.type === "date" ? "change" : "input";
      let timer = null;
      el.addEventListener(evName, () => {
        const apply = () => {
          fState.adv[key] = el.value;
          fState.activePresetId = "";
          if (key === "fit" && el.value === "potential") fState.adv.exclusion = "";
          triggerRefilter();
        };
        if (evName === "input") { clearTimeout(timer); timer = setTimeout(apply, 140); }
        else apply();
      });
    });

    $("#filterCountry")?.addEventListener("change", (e) => {
      app.state.leadFilters.country = e.target.value;
      app.state.leadFilters.city = "";
      fState.adv.neighborhood = "";
      populateOptions();
      triggerRefilter();
    });
    $("#filterArea")?.addEventListener("change", (e) => {
      fState.adv.neighborhood = e.target.value;
      fState.activePresetId = "";
      triggerRefilter();
    });
    $("#clientFilterCountry")?.addEventListener("change", (e) => {
      app.state.clientFilters.country = e.target.value;
      app.state.clientFilters.city = "";
      app.state.clientFilters.area = "";
      populateOptions();
      app.renderClientsView?.();
    });
    $("#clientFilterCity")?.addEventListener("change", (e) => {
      app.state.clientFilters.city = e.target.value;
      app.state.clientFilters.area = "";
      populateOptions();
      app.renderClientsView?.();
    });
    $("#afResetBtn")?.addEventListener("click", resetAllFilters);
    $("#afSaveFilterBtn")?.addEventListener("click", saveCurrentFilter);
    $("#afSaveListBtn")?.addEventListener("click", () => saveFilteredToList(false));
    $("#afSendOutreachBtn")?.addEventListener("click", () => saveFilteredToList(true));
    $("#afShowRadarBtn")?.addEventListener("click", showFilteredOnRadar);
    $("#afExportCsvBtn")?.addEventListener("click", () => exportIdsPost((app.state.filteredLeads || []).map((l) => l.id), "csv", "filtered"));
    $("#afExportXlsxBtn")?.addEventListener("click", () => exportIdsPost((app.state.filteredLeads || []).map((l) => l.id), "xlsx", "filtered"));
    $("#radarClearFilterBtn")?.addEventListener("click", clearRadarFilter);
    $("#clientsOpenAdvBtn")?.addEventListener("click", () => {
      const tab = app.state.clientFilters?.tab;
      if (tab === "potential" || tab === "not_potential") fState.adv.fit = tab;
      else fState.adv.fit = "";
      if (app.state.clientFilters?.country) { app.state.leadFilters.country = app.state.clientFilters.country; }
      if (app.state.clientFilters?.city) {
        app.state.leadFilters.city = app.state.clientFilters.city;
        if ($("#filterCity")) $("#filterCity").value = app.state.clientFilters.city;
      }
      fState.open = true;
      $("#advFilterPanel")?.classList.remove("hidden");
      app.switchView("leads");
      populateOptions();
      triggerRefilter();
    });

    // Potential Clients extra filter listeners
    ["#clientFilterArea", "#clientFilterCategory", "#clientFilterWeb", "#clientFilterMinRev"].forEach((id) => {
      const el = $(id);
      if (!el) return;
      el.addEventListener("change", () => {
        app.state.clientFilters.area = $("#clientFilterArea")?.value || "";
        app.state.clientFilters.category = $("#clientFilterCategory")?.value || "";
        app.state.clientFilters.web = $("#clientFilterWeb")?.value || "";
        app.state.clientFilters.minRev = $("#clientFilterMinRev")?.value || "";
        app.renderClientsView();
      });
    });

    // Reset modal triggers
    $("#radarResetBtn")?.addEventListener("click", () => openResetModal(true));
    $("#leadsResetBtn")?.addEventListener("click", () => openResetModal(false));
    $("#settingsResetBtn")?.addEventListener("click", () => openResetModal(false));
    $("#resetWorkspaceModalBackdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "resetWorkspaceModalBackdrop") e.target.classList.add("hidden");
    });
    $("#resetStartScanChk")?.addEventListener("change", (e) => {
      $("#resetNewScanFields")?.classList.toggle("hidden", !e.target.checked);
    });
    $("#resetConfirmInput")?.addEventListener("input", updateResetButtons);
    $("#btnResetDeleteOnly")?.addEventListener("click", () => executeReset(false));
    $("#btnResetDeleteAndScan")?.addEventListener("click", () => executeReset(true));

  }

  window.MapScoutFilters = {
    state: fState,
    init(bridge) {
      app = bridge;
      bindEvents();
    },
    onBootstrap(data) {
      fState.savedFilters = data.saved_filters || [];
      populateOptions();
      renderSavedFiltersRow();
    },
    matchesAdvFilters,
    hasAnyFilter,
    countActiveAdv,
    renderChipsAndBadges,
    populateOptions,
    resetAllFilters,
    exportIdsPost,
    openResetModal,
    applyLocalWorkspaceReset,
    clearRadarFilter,
    showLeadsOnRadar,
    buildChips,
    syncPanelFromState,
    applyFilterSnapshot,
  };
})();
