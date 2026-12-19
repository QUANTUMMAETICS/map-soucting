/* MapScout AI — CRM, Pipeline, Follow-ups, Outreach Hub, Analytics & Security Module */

(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  const SYMBOLS = { INR: "₹", USD: "$", AED: "AED ", EUR: "€", GBP: "£" };
  const STAGES = [
    { key: "new", label: "New", color: "#64748b", weight: 0.08 },
    { key: "qualified", label: "Qualified", color: "#06b6d4", weight: 0.25 },
    { key: "contacted", label: "Contacted", color: "#60a5fa", weight: 0.40 },
    { key: "replied", label: "Replied", color: "#facc15", weight: 0.65 },
    { key: "won", label: "Won", color: "#22c55e", weight: 1.00 },
    { key: "ignored", label: "Ignored", color: "#475569", weight: 0.00 },
  ];

  const crmState = {
    selectedIds: new Set(),
    page: 1,
    pageSize: 50,
    tasks: [],
    taskCounts: { overdue: 0, today: 0, due: 0, upcoming: 0, open: 0, done: 0 },
    taskFilter: "due",
    templates: [],
    lists: [],
    auth: { enabled: false, via_env: false, has_password: false, authenticated: true },
    outreachTab: "queue",
    outreachHistory: [],
    oqQueue: [],
    oqActiveId: null,
    oqChannel: "whatsapp",
    oqTemplateId: "",
    oqSentIds: new Set(),
    pipeLimits: { new: 40, qualified: 60, contacted: 60, replied: 60, won: 60, ignored: 40 },
    listColor: "#06b6d4",
    analyticsCache: null,
  };

  let app = null;

  function currencyCode() {
    return (app?.state?.settings?.currency || "INR").toUpperCase();
  }

  function currencySymbol() {
    const c = currencyCode();
    return SYMBOLS[c] || c + " ";
  }

  function fmtMoney(val, compact = false) {
    const n = Number(val || 0);
    const sym = currencySymbol();
    if (!Number.isFinite(n)) return `${sym}0`;
    if (compact) {
      if (currencyCode() === "INR") {
        if (Math.abs(n) >= 1e7) return `${sym}${(n / 1e7).toFixed(2)}Cr`;
        if (Math.abs(n) >= 1e5) return `${sym}${(n / 1e5).toFixed(1)}L`;
        if (Math.abs(n) >= 1e3) return `${sym}${(n / 1e3).toFixed(0)}k`;
      } else {
        if (Math.abs(n) >= 1e6) return `${sym}${(n / 1e6).toFixed(2)}M`;
        if (Math.abs(n) >= 1e3) return `${sym}${(n / 1e3).toFixed(1)}k`;
      }
    }
    return `${sym}${Math.round(n).toLocaleString(currencyCode() === "INR" ? "en-IN" : "en-US")}`;
  }

  function estimateDealValue(lead) {
    const custom = Number(lead.deal_value || 0);
    if (custom > 0) return custom;
    if (lead.client_fit !== "potential") return 0;
    const st = app?.state?.settings || {};
    const num = (k, d) => { const v = Number(st[k]); return Number.isFinite(v) && v >= 0 && st[k] !== "" && st[k] != null ? v : d; };
    const ws = lead.website_status || "none";
    let total = 0;
    if (ws === "none" || ws === "social_only") total += num("price_website_new", 35000);
    else if (ws === "broken" || ws === "outdated") total += num("price_website_fix", 22000);
    if (lead.needs_saas) total += num("price_saas", 30000);
    if (lead.needs_automation) total += num("price_automation", 18000);
    if (total === 0) total = num("price_automation", 18000);
    return total;
  }

  function todayStr() {
    if (app?.state?.stats?.today) return app.state.stats.today;
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function fmtRelTime(iso) {
    if (!iso) return "";
    const dt = new Date(iso);
    if (Number.isNaN(dt.getTime())) return String(iso).slice(0, 16);
    const diff = Math.floor((Date.now() - dt.getTime()) / 1000);
    if (diff < 60) return "just now";
    if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
    if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
    if (diff < 86400 * 7) return `${Math.floor(diff / 86400)}d ago`;
    return dt.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function cleanDigits(phone) {
    return String(phone || "").replace(/\D+/g, "");
  }

  function allTagsSorted() {
    const map = new Map();
    (app?.state?.allLeads || []).forEach((l) => {
      (l.tags || []).forEach((t) => {
        const k = t.toLowerCase();
        map.set(k, { label: t, count: (map.get(k)?.count || 0) + 1 });
      });
    });
    return Array.from(map.values()).sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
  }

  function allCitiesSorted() {
    const map = new Map();
    (app?.state?.allLeads || []).forEach((l) => {
      const c = (l.city || "").trim();
      if (c) map.set(c, (map.get(c) || 0) + 1);
    });
    return Array.from(map.entries()).sort((a, b) => b[1] - a[1]).map(([c]) => c);
  }

  function populateDynamicSelects() {
    const lists = crmState.lists || [];
    const tags = allTagsSorted();
    const cities = allCitiesSorted();

    const fillSel = (id, placeholder, opts) => {
      const el = $(id);
      if (!el) return;
      const cur = el.value;
      el.innerHTML = `<option value="">${placeholder}</option>` + opts.map((o) =>
        `<option value="${app.esc(o.v)}">${app.esc(o.l)}</option>`
      ).join("");
      if (cur && opts.some((o) => String(o.v) === String(cur))) el.value = cur;
    };

    const listOpts = lists.map((x) => ({ v: String(x.id), l: `${x.name} (${x.lead_count || 0})` }));
    fillSel("#filterList", "All lists", listOpts);
    fillSel("#bulkListSel", "Add to list…", listOpts);
    fillSel("#oqList", "All lists", listOpts);
    fillSel("#filterTag", "All tags", tags.map((t) => ({ v: t.label, l: `#${t.label} (${t.count})` })));
    fillSel("#pipeCityFilter", "All cities", cities.map((c) => ({ v: c, l: c })));
    fillSel("#oqCity", "All cities", cities.map((c) => ({ v: c, l: c })));

    const dl = $("#qtLeadOptions");
    if (dl) {
      dl.innerHTML = (app?.state?.allLeads || []).slice(0, 600).map((l) =>
        `<option value="#${l.id} — ${app.esc(l.name)}${l.city ? ` (${app.esc(l.city)})` : ""}"></option>`
      ).join("");
    }
  }

  function updateBadges() {
    const tc = crmState.taskCounts || {};
    const due = Number(tc.due || 0);
    const navT = $("#navTaskCount");
    if (navT) {
      navT.textContent = due;
      navT.classList.toggle("hidden", due === 0);
      navT.classList.toggle("nav-badge-hot", Number(tc.overdue || 0) > 0);
    }
    const dot = $("#notifDot");
    if (dot) {
      dot.textContent = due > 9 ? "9+" : due;
      dot.classList.toggle("hidden", due === 0);
    }
    const working = (app?.state?.allLeads || []).filter((l) => ["qualified", "contacted", "replied"].includes(l.stage)).length;
    const navP = $("#navPipelineCount");
    if (navP) {
      navP.textContent = working;
      navP.classList.toggle("hidden", working === 0);
    }
  }

  // ---- Notification Bell Popover ----
  function renderNotifPopover() {
    const body = $("#notifBody");
    if (!body) return;
    const today = todayStr();
    const dueTasks = (crmState.tasks || []).filter((t) => t.status === "open" && (t.due_at || "").slice(0, 10) <= today).slice(0, 10);
    const lastRun = (app?.state?.runs || [])[0];
    let html = "";
    if (dueTasks.length) {
      html += dueTasks.map((t) => {
        const over = (t.due_at || "").slice(0, 10) < today;
        return `
          <button type="button" class="notif-item" data-notif-lead="${t.lead_id}">
            <span class="notif-pill ${over ? "hot" : "warn"}">${over ? "OVERDUE" : "TODAY"}</span>
            <div class="notif-text">
              <div class="notif-title">${app.esc(t.title)}</div>
              <div class="muted-sm">${app.esc(t.lead_name || `#${t.lead_id}`)} · ${app.esc((t.due_at || "").slice(0, 10))}</div>
            </div>
          </button>`;
      }).join("");
    } else {
      html += `<div class="notif-empty muted-sm">All caught up — no overdue or due-today follow-ups.</div>`;
    }
    if (lastRun) {
      html += `
        <div class="notif-foot-run">
          <span class="muted-sm">Last scan:</span> <strong>${app.esc(lastRun.location)}</strong>
          <span class="muted-sm">(${lastRun.total_found || 0} found · ${app.esc(lastRun.status)})</span>
        </div>`;
    }
    body.innerHTML = html;
    body.querySelectorAll("[data-notif-lead]").forEach((b) => {
      b.addEventListener("click", () => {
        $("#notifPopover").classList.add("hidden");
        app.openLeadDrawer(Number(b.dataset.notifLead));
      });
    });
  }

  // ---- Bulk Action Bar & Pagination (Companies View) ----
  function updateBulkBar() {
    const bar = $("#bulkActionBar");
    if (!bar) return;
    const n = crmState.selectedIds.size;
    bar.classList.toggle("hidden", n === 0);
    const num = $("#bulkCountNum");
    if (num) num.textContent = n;
  }

  function renderPagination(totalItems) {
    const el = $("#leadsPagination");
    if (!el) return;
    const ps = crmState.pageSize;
    const totalPages = ps >= 9999 ? 1 : Math.max(1, Math.ceil(totalItems / ps));
    if (crmState.page > totalPages) crmState.page = totalPages;
    const start = totalItems === 0 ? 0 : (crmState.page - 1) * ps + 1;
    const end = ps >= 9999 ? totalItems : Math.min(totalItems, crmState.page * ps);
    el.innerHTML = `
      <div class="muted-sm mono">Showing ${start}–${end} of ${totalItems}</div>
      <div class="pag-controls">
        <select id="leadsPageSizeSel" class="select-sm select-xs" aria-label="Rows per page">
          <option value="25"${ps === 25 ? " selected" : ""}>25 / page</option>
          <option value="50"${ps === 50 ? " selected" : ""}>50 / page</option>
          <option value="100"${ps === 100 ? " selected" : ""}>100 / page</option>
          <option value="9999"${ps >= 9999 ? " selected" : ""}>All</option>
        </select>
        <button type="button" class="btn btn-secondary btn-xs" id="pagPrevBtn"${crmState.page <= 1 ? " disabled" : ""}>← Prev</button>
        <span class="mono muted-sm" style="padding:0 6px;">${crmState.page} / ${totalPages}</span>
        <button type="button" class="btn btn-secondary btn-xs" id="pagNextBtn"${crmState.page >= totalPages ? " disabled" : ""}>Next →</button>
      </div>`;
    $("#leadsPageSizeSel")?.addEventListener("change", (e) => {
      crmState.pageSize = Number(e.target.value);
      crmState.page = 1;
      app.renderLeadsTable();
    });
    $("#pagPrevBtn")?.addEventListener("click", () => { crmState.page = Math.max(1, crmState.page - 1); app.renderLeadsTable(); });
    $("#pagNextBtn")?.addEventListener("click", () => { crmState.page = Math.min(totalPages, crmState.page + 1); app.renderLeadsTable(); });
  }

  async function runBulk(action, value, extra) {
    const ids = Array.from(crmState.selectedIds);
    if (!ids.length) return;
    try {
      const res = await app.api("/api/leads/bulk", {
        method: "POST",
        body: JSON.stringify({ ids, action, value, extra }),
      });
      app.toast(`Updated ${res.affected} compan${res.affected === 1 ? "y" : "ies"}`, "success");
      crmState.selectedIds.clear();
      updateBulkBar();
      await reloadAllData();
    } catch (err) {
      app.toast(err.message, "error");
    }
  }

  async function reloadAllData() {
    const data = await app.api("/api/bootstrap");
    app.state.stats = data.stats || {};
    app.state.allLeads = data.leads || [];
    app.state.runs = data.runs || [];
    app.state.settings = data.settings || {};
    crmState.tasks = data.tasks || [];
    crmState.taskCounts = data.task_counts || crmState.taskCounts;
    crmState.templates = data.templates || [];
    crmState.lists = data.lists || [];
    crmState.analyticsCache = null;
    app.renderStats();
    populateDynamicSelects();
    window.MapScoutFilters?.populateOptions();
    window.MapScoutOrganizer?.onDataChanged?.();
    updateBadges();
    if (!window.MapScoutFilters?.state?.radarFilterActive) window.MapScoutMap?.setLeads(app.state.allLeads);
    onViewRendered(app.state.view);
    if (app.state.view === "leads") app.renderLeadsTable();
    if (app.state.view === "clients") app.renderClientsView();
  }

  // ---- VIEW: PIPELINE KANBAN ----
  function renderPipelineView() {
    const board = $("#kanbanBoard");
    if (!board || !app) return;
    const leads = app.state.allLeads || [];
    const q = ($("#pipeSearch")?.value || "").trim().toLowerCase();
    const city = ($("#pipeCityFilter")?.value || "").trim().toLowerCase();
    const potOnly = $("#pipePotentialOnly")?.checked ?? true;
    const showIgn = $("#pipeShowIgnored")?.checked ?? false;

    const activeAll = leads.filter((l) => l.stage !== "ignored");
    const totalVal = activeAll.reduce((s, l) => s + estimateDealValue(l), 0);
    const weightMap = Object.fromEntries(STAGES.map((s) => [s.key, s.weight]));
    const weightedVal = activeAll.reduce((s, l) => s + estimateDealValue(l) * (weightMap[l.stage] || 0), 0);
    const wonLeads = leads.filter((l) => l.stage === "won");
    const wonVal = wonLeads.reduce((s, l) => s + estimateDealValue(l), 0);
    const qCnt = leads.filter((l) => l.stage === "qualified").length;
    const cCnt = leads.filter((l) => l.stage === "contacted").length;

    $("#pipeTotalVal").textContent = fmtMoney(totalVal, true);
    $("#pipeActiveCount").textContent = `${activeAll.filter((l) => l.client_fit === "potential" || l.stage !== "new").length} active potential/deals`;
    $("#pipeWeightedVal").textContent = fmtMoney(weightedVal, true);
    $("#pipeWorkingCnt").textContent = `${qCnt} / ${cCnt}`;
    $("#pipeWonVal").textContent = fmtMoney(wonVal, true);
    $("#pipeWonCnt").textContent = `${wonLeads.length} closed won`;
    $("#pipeDueCnt").textContent = crmState.taskCounts?.due || 0;
    $("#pipeOverdueSub").textContent = `${crmState.taskCounts?.overdue || 0} overdue · ${crmState.taskCounts?.today || 0} today`;

    const filtered = leads.filter((l) => {
      if (potOnly && l.client_fit !== "potential" && !["qualified", "contacted", "replied", "won"].includes(l.stage)) return false;
      if (city && !(l.city || "").toLowerCase().includes(city)) return false;
      if (q) {
        const hay = `${l.name} ${l.city} ${l.neighborhood} ${l.category} ${(l.tags || []).join(" ")} ${l.decision_maker || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    }).sort((a, b) => (b.client_fit_score || b.overall_score || 0) - (a.client_fit_score || a.overall_score || 0));

    const cols = showIgn ? STAGES : STAGES.filter((s) => s.key !== "ignored");
    const today = todayStr();

    board.innerHTML = cols.map((col) => {
      const items = filtered.filter((l) => l.stage === col.key);
      const colVal = items.reduce((s, l) => s + estimateDealValue(l), 0);
      const lim = crmState.pipeLimits[col.key] || 40;
      const visible = items.slice(0, lim);
      const cardsHtml = visible.length ? visible.map((l) => {
        const val = estimateDealValue(l);
        const nf = (l.next_followup_at || "").slice(0, 10);
        const nfCls = nf ? (nf < today ? "kb-due-hot" : nf === today ? "kb-due-warn" : "kb-due-ok") : "";
        const offer = l.recommended_offer || (l.website_status === "none" ? "Website Build" : l.needs_saas ? "SaaS / Booking" : "Automation");
        return `
          <article class="kb-card" draggable="true" data-kb-id="${l.id}">
            <div class="kb-card-top">
              <div class="kb-name" title="${app.esc(l.name)}">${app.esc(l.name)}</div>
              <span class="kb-fit ${l.client_fit === "potential" ? "ok" : "no"}">${l.client_fit_score ?? l.overall_score}</span>
            </div>
            <div class="kb-sub">${app.esc(l.category)} · ${app.esc(l.neighborhood || l.city || "—")}</div>
            <div class="kb-mid">
              <span class="kb-offer">${app.esc(offer.length > 26 ? offer.slice(0, 25) + "…" : offer)}</span>
              <span class="kb-val mono">${val > 0 ? fmtMoney(val, true) : "—"}</span>
            </div>
            <div class="kb-foot">
              <div class="kb-foot-left">
                ${nf ? `<span class="kb-due ${nfCls}">${nf < today ? "Overdue " : nf === today ? "Today" : nf.slice(5)}</span>` : ""}
                ${(l.tags || []).slice(0, 1).map((t) => `<span class="kb-tag">#${app.esc(t)}</span>`).join("")}
                ${!nf && !(l.tags || []).length && l.phone ? `<span class="muted-sm mono kb-phone">${app.esc(cleanDigits(l.phone).slice(-10))}</span>` : ""}
              </div>
              <select class="kb-move-sel" data-kb-move="${l.id}" data-stop-prop="1" aria-label="Move stage">
                ${STAGES.map((s) => `<option value="${s.key}"${s.key === col.key ? " selected" : ""}>${s.label}</option>`).join("")}
              </select>
            </div>
          </article>`;
      }).join("") : `<div class="kb-empty muted-sm">Drop companies here</div>`;

      return `
        <div class="kb-col" data-kb-stage="${col.key}">
          <div class="kb-col-head" style="border-top-color:${col.color};">
            <div class="kb-col-title">
              <span class="kb-dot" style="background:${col.color};"></span>
              <strong>${col.label}</strong>
              <span class="kb-cnt">${items.length}</span>
            </div>
            <div class="kb-col-val mono">${fmtMoney(colVal, true)}</div>
          </div>
          <div class="kb-col-body" data-kb-drop="${col.key}">
            ${cardsHtml}
            ${items.length > lim ? `<button type="button" class="btn btn-secondary btn-xs kb-more-btn" data-kb-more="${col.key}">Show more (${items.length - lim} left)</button>` : ""}
          </div>
        </div>`;
    }).join("");

    let dragId = null;
    board.querySelectorAll(".kb-card").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest("[data-stop-prop]")) return;
        app.openLeadDrawer(Number(card.dataset.kbId));
      });
      card.addEventListener("dragstart", (e) => {
        dragId = Number(card.dataset.kbId);
        card.classList.add("dragging");
        e.dataTransfer.effectAllowed = "move";
        try { e.dataTransfer.setData("text/plain", String(dragId)); } catch {}
      });
      card.addEventListener("dragend", () => {
        card.classList.remove("dragging");
        board.querySelectorAll(".kb-col-body.drag-over").forEach((z) => z.classList.remove("drag-over"));
      });
    });

    board.querySelectorAll(".kb-col-body").forEach((zone) => {
      zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("drag-over"); });
      zone.addEventListener("dragleave", () => zone.classList.remove("drag-over"));
      zone.addEventListener("drop", async (e) => {
        e.preventDefault();
        zone.classList.remove("drag-over");
        const id = dragId || Number(e.dataTransfer.getData("text/plain"));
        const stage = zone.dataset.kbDrop;
        if (id && stage) await moveLeadStage(id, stage);
      });
    });

    board.querySelectorAll(".kb-move-sel").forEach((sel) => {
      sel.addEventListener("change", () => moveLeadStage(Number(sel.dataset.kbMove), sel.value));
    });
    board.querySelectorAll(".kb-more-btn").forEach((b) => {
      b.addEventListener("click", () => { crmState.pipeLimits[b.dataset.kbMore] = (crmState.pipeLimits[b.dataset.kbMore] || 40) + 50; renderPipelineView(); });
    });
  }

  async function moveLeadStage(leadId, stage) {
    const existing = app.state.allLeads.find((x) => x.id === leadId);
    if (!existing || existing.stage === stage) return;
    try {
      const updated = await app.api(`/api/leads/${leadId}`, { method: "PATCH", body: JSON.stringify({ stage }) });
      app.syncLeadInState(updated);
      crmState.analyticsCache = null;
      updateBadges();
      renderPipelineView();
      app.toast(`Moved "${updated.name.slice(0, 28)}" → ${stage}`, "success");
    } catch (err) {
      app.toast(err.message, "error");
    }
  }

  // ---- VIEW: FOLLOW-UPS & TASKS ----
  function renderTasksView() {
    const tc = crmState.taskCounts || {};
    $("#taskKpiOverdue").textContent = tc.overdue || 0;
    $("#taskKpiToday").textContent = tc.today || 0;
    $("#taskKpiUpcoming").textContent = tc.upcoming || 0;
    $("#taskKpiDone").textContent = tc.done || 0;
    $("#tTabDue").textContent = tc.due || 0;
    $("#tTabOpen").textContent = tc.open || 0;
    $("#tTabUp").textContent = tc.upcoming || 0;
    $("#tTabDone").textContent = tc.done || 0;

    const dueInp = $("#qtDue");
    if (dueInp && !dueInp.value) dueInp.value = todayStr();

    const kindF = $("#taskKindFilter")?.value || "";
    const prioF = $("#taskPrioFilter")?.value || "";
    const today = todayStr();

    const items = (crmState.tasks || []).filter((t) => {
      const d = (t.due_at || "").slice(0, 10);
      if (crmState.taskFilter === "due" && !(t.status === "open" && d <= today)) return false;
      if (crmState.taskFilter === "open" && t.status !== "open") return false;
      if (crmState.taskFilter === "upcoming" && !(t.status === "open" && d > today)) return false;
      if (crmState.taskFilter === "done" && t.status !== "done") return false;
      if (kindF && t.kind !== kindF) return false;
      if (prioF && t.priority !== prioF) return false;
      return true;
    });

    const el = $("#taskListBody");
    if (!items.length) {
      el.innerHTML = `<div class="empty-cell">No tasks in this bucket. Add a follow-up above or log outreach in the Outreach Hub to auto-schedule follow-ups.</div>`;
      return;
    }

    el.innerHTML = items.map((t) => {
      const d = (t.due_at || "").slice(0, 10);
      const isDone = t.status === "done";
      const dueCls = isDone ? "kb-due-ok" : (d < today ? "kb-due-hot" : d === today ? "kb-due-warn" : "kb-due-ok");
      const dueLbl = isDone ? `Done · ${fmtRelTime(t.completed_at)}` : (d < today ? `Overdue (${d})` : d === today ? "Due Today" : d);
      return `
        <div class="task-row ${isDone ? "done" : ""}" data-tid="${t.id}">
          <input type="checkbox" class="task-chk" data-t-toggle="${t.id}"${isDone ? " checked" : ""} aria-label="Mark task complete" />
          <div class="task-main">
            <div class="task-title-line">
              <span class="prio-dot prio-${app.esc(t.priority)}" title="${app.esc(t.priority)} priority"></span>
              <span class="task-title">${app.esc(t.title)}</span>
              <span class="pill pill-sig">${app.esc(t.kind)}</span>
            </div>
            <div class="task-meta">
              <button type="button" class="link-btn-xs" data-t-lead="${t.lead_id}">${app.esc(t.lead_name || `Lead #${t.lead_id}`)}</button>
              <span class="muted-sm">${app.esc(t.lead_neighborhood || t.lead_city || "")}</span>
              ${t.lead_phone ? `<a class="mono muted-sm" href="tel:${app.esc(t.lead_phone)}">${app.esc(t.lead_phone)}</a>` : ""}
              ${t.notes ? `<span class="muted-sm">· ${app.esc(t.notes.slice(0, 80))}</span>` : ""}
            </div>
          </div>
          <span class="kb-due ${dueCls}">${app.esc(dueLbl)}</span>
          <div class="task-actions">
            ${!isDone ? `<button type="button" class="btn btn-secondary btn-xs" data-t-snooze="${t.id}" data-days="1">+1d</button>` : ""}
            ${!isDone ? `<button type="button" class="btn btn-secondary btn-xs" data-t-snooze="${t.id}" data-days="3">+3d</button>` : ""}
            <button type="button" class="icon-btn" data-t-del="${t.id}" title="Delete task">✕</button>
          </div>
        </div>`;
    }).join("");

    el.querySelectorAll("[data-t-toggle]").forEach((cb) => {
      cb.addEventListener("change", async () => {
        const res = await app.api(`/api/tasks/${cb.dataset.tToggle}/complete`, { method: "POST", body: JSON.stringify({ done: cb.checked }) });
        upsertTask(res.task, res.counts, res.lead);
      });
    });
    el.querySelectorAll("[data-t-snooze]").forEach((b) => {
      b.addEventListener("click", async () => {
        const res = await app.api(`/api/tasks/${b.dataset.tSnooze}/snooze`, { method: "POST", body: JSON.stringify({ days: Number(b.dataset.days) }) });
        upsertTask(res.task, res.counts, res.lead);
        app.toast(`Snoozed +${b.dataset.days}d`, "success");
      });
    });
    el.querySelectorAll("[data-t-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        const id = Number(b.dataset.tDel);
        const res = await app.api(`/api/tasks/${id}`, { method: "DELETE" });
        crmState.tasks = crmState.tasks.filter((x) => x.id !== id);
        crmState.taskCounts = res.counts;
        updateBadges();
        renderTasksView();
      });
    });
    el.querySelectorAll("[data-t-lead]").forEach((b) => {
      b.addEventListener("click", () => app.openLeadDrawer(Number(b.dataset.tLead)));
    });
  }

  function upsertTask(task, counts, lead) {
    if (task) {
      const i = crmState.tasks.findIndex((x) => x.id === task.id);
      if (i >= 0) crmState.tasks[i] = task;
      else crmState.tasks.unshift(task);
    }
    if (counts) crmState.taskCounts = counts;
    if (lead) app.syncLeadInState(lead);
    updateBadges();
    if (app.state.view === "tasks") renderTasksView();
    if (app.state.view === "pipeline") renderPipelineView();
  }

  // ---- VIEW: OUTREACH HUB ----
  function renderTokens(text, lead) {
    const st = app?.state?.settings || {};
    const map = {
      company: lead.name || "your business",
      category: lead.category || "business",
      area: lead.neighborhood || lead.city || "your area",
      city: lead.city || "",
      rating: lead.rating != null ? String(lead.rating) : "4.5+",
      reviews: String(lead.review_count || 0),
      offer: lead.recommended_offer || lead.primary_angle || "a modern website & automation setup",
      phone: lead.phone || "",
      email: lead.email || "",
      website_status: (lead.website_status || "none").replace("_", " "),
      fit_summary: lead.fit_summary || "there's a strong growth opportunity online",
      decision_maker: lead.decision_maker || `${lead.name} team`,
      sender_name: st.sender_name || "Alex",
      sender_company: st.sender_company || "GrowthLab",
    };
    return String(text || "").replace(/\{\{\s*([a-z_]+)\s*\}\}/gi, (_, k) => map[k.toLowerCase()] ?? "");
  }

  function computeOutreachQueue() {
    const preset = $("#oqPreset")?.value || "pitch_ready";
    const city = ($("#oqCity")?.value || "").toLowerCase();
    const listId = $("#oqList")?.value || "";
    const q = ($("#oqSearch")?.value || "").trim().toLowerCase();
    const listObj = listId ? crmState.lists.find((x) => String(x.id) === String(listId)) : null;
    const listSet = listObj ? new Set(listObj.lead_ids || []) : null;

    return (app?.state?.allLeads || []).filter((l) => {
      if (l.stage === "ignored" || l.stage === "won") return false;
      if (preset === "pitch_ready") {
        if (l.client_fit !== "potential") return false;
        if (!l.phone && !l.email) return false;
        if (l.tier !== "HOT" && !["none", "broken", "social_only", "outdated"].includes(l.website_status)) return false;
      } else if (preset === "no_website") {
        if (l.client_fit !== "potential" || l.website_status !== "none") return false;
      } else if (preset === "weak_website") {
        if (l.client_fit !== "potential" || !["broken", "social_only", "outdated"].includes(l.website_status)) return false;
      } else if (preset === "saas") {
        if (l.client_fit !== "potential" || !l.needs_saas) return false;
      } else if (preset === "automation") {
        if (l.client_fit !== "potential" || !l.needs_automation) return false;
      } else if (preset === "qualified") {
        if (l.stage !== "qualified") return false;
      } else if (preset === "uncontacted") {
        if (l.client_fit !== "potential" || !["new", "qualified"].includes(l.stage)) return false;
      }
      if (city && !(l.city || "").toLowerCase().includes(city)) return false;
      if (listSet && !listSet.has(l.id)) return false;
      if (q && !`${l.name} ${l.city} ${l.neighborhood} ${l.category} ${l.phone}`.toLowerCase().includes(q)) return false;
      return true;
    }).sort((a, b) => (b.client_fit_score || 0) - (a.client_fit_score || 0) || (b.overall_score || 0) - (a.overall_score || 0));
  }

  function renderOutreachView() {
    $("#outreachPaneQueue")?.classList.toggle("hidden", crmState.outreachTab !== "queue");
    $("#outreachPaneTemplates")?.classList.toggle("hidden", crmState.outreachTab !== "templates");
    $("#outreachPaneHistory")?.classList.toggle("hidden", crmState.outreachTab !== "history");
    $("#oTplCount").textContent = crmState.templates.length;

    if (crmState.outreachTab === "queue") renderOutreachQueue();
    if (crmState.outreachTab === "templates") renderTemplatesGrid();
    if (crmState.outreachTab === "history") loadOutreachHistory();
  }

  function renderOutreachQueue() {
    const q = computeOutreachQueue();
    crmState.oqQueue = q;
    $("#oQueueCount").textContent = q.length;
    if (!q.length) {
      crmState.oqActiveId = null;
      $("#oqProgress").textContent = "0 / 0";
      $("#oqListItems").innerHTML = `<div class="empty-cell">No prospects match this queue filter.</div>`;
      $("#oqComposer").innerHTML = `<div class="empty-cell">Adjust your queue filter on the left to load prospects.</div>`;
      return;
    }
    if (!crmState.oqActiveId || !q.some((x) => x.id === crmState.oqActiveId)) {
      crmState.oqActiveId = q[0].id;
    }
    const idx = q.findIndex((x) => x.id === crmState.oqActiveId);
    $("#oqProgress").textContent = `${idx + 1} / ${q.length}`;
    $("#oqSentSession").textContent = `${crmState.oqSentIds.size} sent this session`;

    const rail = $("#oqListItems");
    rail.innerHTML = q.slice(0, 150).map((l) => {
      const sent = crmState.oqSentIds.has(l.id) || (l.contact_count || 0) > 0;
      return `
        <button type="button" class="oq-item ${l.id === crmState.oqActiveId ? "active" : ""} ${sent ? "sent" : ""}" data-oq-id="${l.id}">
          <div class="oq-item-top">
            <span class="oq-item-name">${app.esc(l.name)}</span>
            <span class="kb-fit ok">${l.client_fit_score ?? l.overall_score}</span>
          </div>
          <div class="oq-item-sub">
            <span>${app.esc(l.neighborhood || l.city || "")}</span>
            <span>${sent ? "✓ Sent" : (l.website_status === "none" ? "No web" : app.esc(l.stage))}</span>
          </div>
        </button>`;
    }).join("");
    rail.querySelectorAll("[data-oq-id]").forEach((b) => {
      b.addEventListener("click", () => {
        crmState.oqActiveId = Number(b.dataset.oqId);
        renderOutreachQueue();
      });
    });

    const lead = q[idx];
    const chTpls = crmState.templates.filter((t) => t.channel === crmState.oqChannel);
    const chosenTpl = chTpls.find((t) => String(t.id) === String(crmState.oqTemplateId)) || chTpls[0] || crmState.templates[0];
    let subject = chosenTpl ? renderTokens(chosenTpl.subject || `Quick idea for {{company}}`, lead) : `Quick idea for ${lead.name}`;
    let body = chosenTpl ? renderTokens(chosenTpl.body, lead) : "";
    if (crmState.oqTemplateId === "__ai__") {
      subject = lead.outreach?.email_subject || subject;
      body = crmState.oqChannel === "email" ? (lead.outreach?.email_body || body)
        : crmState.oqChannel === "call" ? (lead.outreach?.call_opener || body)
        : (lead.outreach?.whatsapp || body);
    }
    const fDays = Number(app?.state?.settings?.default_followup_days || 3);
    const digits = cleanDigits(lead.phone);

    const comp = $("#oqComposer");
    comp.innerHTML = `
      <div class="oqc-head">
        <div>
          <div class="oqc-title-row">
            <h3>${app.esc(lead.name)}</h3>
            <span class="muted-sm mono">#${lead.id}</span>
            ${app.fitBadgeHtml(lead, true)}
            <span class="pill pill-${app.esc(lead.stage)}">${app.esc(lead.stage)}</span>
          </div>
          <div class="muted-sm">${app.esc(lead.category)} · ${app.esc(lead.neighborhood || "")}${lead.neighborhood && lead.city ? ", " : ""}${app.esc(lead.city || "")} · ${lead.rating ? `${lead.rating}★ (${lead.review_count || 0})` : "No rating"} · Est. <strong class="mono">${fmtMoney(estimateDealValue(lead), true)}</strong></div>
          <div class="oqc-contact-row">
            ${lead.phone ? `<span class="mono">📞 ${app.esc(lead.phone)}</span>` : `<span class="muted-sm">No phone</span>`}
            ${lead.email ? `<span class="mono">✉ ${app.esc(lead.email)}</span>` : `<span class="muted-sm">No email</span>`}
            <span class="pill pill-sig">${app.esc(lead.recommended_offer || lead.primary_angle || "")}</span>
          </div>
        </div>
        <button type="button" class="btn btn-secondary btn-xs" id="oqcOpenDrawer">Open Profile ↗</button>
      </div>

      <div class="oqc-controls">
        <div class="tab-bar">
          <button type="button" class="tab-btn ${crmState.oqChannel === "whatsapp" ? "active" : ""}" data-oqc-ch="whatsapp">WhatsApp</button>
          <button type="button" class="tab-btn ${crmState.oqChannel === "email" ? "active" : ""}" data-oqc-ch="email">Email</button>
          <button type="button" class="tab-btn ${crmState.oqChannel === "call" ? "active" : ""}" data-oqc-ch="call">Call Script</button>
        </div>
        <select id="oqcTplSel" class="select-sm" style="flex:1;min-width:190px;">
          <option value="__ai__"${crmState.oqTemplateId === "__ai__" ? " selected" : ""}>★ Auto-Generated Lead Pitch</option>
          ${crmState.templates.map((t) => `<option value="${t.id}"${chosenTpl && t.id === chosenTpl.id && crmState.oqTemplateId !== "__ai__" ? " selected" : ""}>[${t.channel.toUpperCase()}] ${app.esc(t.name)}</option>`).join("")}
        </select>
      </div>

      ${crmState.oqChannel === "email" ? `<div class="field"><label>Subject</label><input type="text" id="oqcSubject" value="${app.esc(subject)}" /></div>` : ""}
      <div class="field" style="flex:1;display:flex;flex-direction:column;">
        <label>Personalized Message <span class="muted-sm">(editable before sending)</span></label>
        <textarea id="oqcBody" rows="9" style="flex:1;">${app.esc(body)}</textarea>
      </div>

      <div class="oqc-footer">
        <label class="checkbox-inline compact-chk">
          <input type="checkbox" id="oqcAutoFollow" checked />
          <span>Schedule follow-up in</span>
          <input type="number" id="oqcFollowDays" value="${fDays}" min="1" max="30" class="mini-num-inp" />
          <span>days</span>
        </label>
        <div class="btn-row">
          ${crmState.oqChannel === "whatsapp" && digits ? `<a class="btn btn-secondary btn-sm" id="oqcLaunchWa" target="_blank" rel="noopener" href="https://wa.me/${digits}?text=${encodeURIComponent(body)}">Open WhatsApp ↗</a>` : ""}
          ${crmState.oqChannel === "email" && lead.email ? `<a class="btn btn-secondary btn-sm" id="oqcLaunchMail" href="mailto:${encodeURIComponent(lead.email)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}">Open Mail ↗</a>` : ""}
          ${crmState.oqChannel === "call" && lead.phone ? `<a class="btn btn-secondary btn-sm" href="tel:${app.esc(lead.phone)}">Call Now ↗</a>` : ""}
          <button type="button" class="btn btn-secondary btn-sm" id="oqcLogReplied">Log Replied</button>
          <button type="button" class="btn btn-primary btn-sm" id="oqcCopyLog">Copy &amp; Log Sent →</button>
          <button type="button" class="btn btn-secondary btn-sm" id="oqcSkip">Skip</button>
        </div>
      </div>`;

    $("#oqcBody")?.addEventListener("input", () => {
      const txt = $("#oqcBody").value;
      const wa = $("#oqcLaunchWa");
      if (wa && digits) wa.href = `https://wa.me/${digits}?text=${encodeURIComponent(txt)}`;
      const ml = $("#oqcLaunchMail");
      if (ml && lead.email) ml.href = `mailto:${encodeURIComponent(lead.email)}?subject=${encodeURIComponent($("#oqcSubject")?.value || "")}&body=${encodeURIComponent(txt)}`;
    });
    $("#oqcOpenDrawer")?.addEventListener("click", () => app.openLeadDrawer(lead.id));
    comp.querySelectorAll("[data-oqc-ch]").forEach((b) => {
      b.addEventListener("click", () => { crmState.oqChannel = b.dataset.oqcCh; crmState.oqTemplateId = ""; renderOutreachQueue(); });
    });
    $("#oqcTplSel")?.addEventListener("change", (e) => { crmState.oqTemplateId = e.target.value; renderOutreachQueue(); });

    const submitLog = async (outcome, copy) => {
      const msg = $("#oqcBody").value;
      if (copy) await navigator.clipboard?.writeText(msg).catch(() => {});
      const fOn = $("#oqcAutoFollow")?.checked;
      const fd = fOn ? Number($("#oqcFollowDays")?.value || 3) : 0;
      const tName = crmState.oqTemplateId === "__ai__" ? "Auto Pitch" : (chosenTpl?.name || "");
      try {
        const res = await app.api(`/api/leads/${lead.id}/outreach-log`, {
          method: "POST",
          body: JSON.stringify({ channel: crmState.oqChannel, template_name: tName, message: msg, outcome, advance_stage: true, followup_days: fd }),
        });
        crmState.oqSentIds.add(lead.id);
        upsertTask(res.task, res.task_counts, res.lead);
        app.toast(copy ? `Copied & logged ${crmState.oqChannel} for ${lead.name.slice(0, 24)}` : `Logged reply for ${lead.name.slice(0, 24)}`, "success");
        const next = q[idx + 1] || q[0];
        if (next) crmState.oqActiveId = next.id;
        renderOutreachQueue();
      } catch (err) { app.toast(err.message, "error"); }
    };
    $("#oqcCopyLog")?.addEventListener("click", () => submitLog("sent", true));
    $("#oqcLogReplied")?.addEventListener("click", () => submitLog("replied", false));
    $("#oqcSkip")?.addEventListener("click", () => {
      const next = q[(idx + 1) % q.length];
      crmState.oqActiveId = next.id;
      renderOutreachQueue();
    });
  }

  function renderTemplatesGrid() {
    const grid = $("#tplGrid");
    if (!grid) return;
    if (!crmState.templates.length) {
      grid.innerHTML = `<div class="empty-cell card">No templates yet. Click "+ New Template" to create one.</div>`;
      return;
    }
    grid.innerHTML = crmState.templates.map((t) => `
      <div class="card tpl-card">
        <div class="card-header">
          <div>
            <h4 class="card-title">${app.esc(t.name)}</h4>
            <div class="btn-row" style="margin-top:4px;">
              <span class="pill pill-sig">${app.esc(t.channel)}</span>
              ${t.category ? `<span class="pill pill-new">${app.esc(t.category)}</span>` : ""}
            </div>
          </div>
          <div class="btn-row">
            <button type="button" class="btn btn-secondary btn-xs" data-tpl-edit="${t.id}">Edit</button>
            <button type="button" class="btn btn-secondary btn-xs" data-tpl-del="${t.id}">✕</button>
          </div>
        </div>
        <div class="card-pad">
          ${t.subject ? `<div class="muted-sm" style="margin-bottom:6px;"><strong>Subject:</strong> ${app.esc(t.subject)}</div>` : ""}
          <pre class="tpl-preview">${app.esc(t.body)}</pre>
        </div>
      </div>`).join("");

    grid.querySelectorAll("[data-tpl-edit]").forEach((b) => {
      b.addEventListener("click", () => {
        const t = crmState.templates.find((x) => x.id === Number(b.dataset.tplEdit));
        if (t) openTemplateModal(t);
      });
    });
    grid.querySelectorAll("[data-tpl-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        if (!confirm("Delete this template?")) return;
        const id = Number(b.dataset.tplDel);
        await app.api(`/api/templates/${id}`, { method: "DELETE" });
        crmState.templates = crmState.templates.filter((x) => x.id !== id);
        renderOutreachView();
        app.toast("Template deleted", "success");
      });
    });
  }

  function openTemplateModal(tpl = null) {
    $("#tplModalTitle").textContent = tpl ? "Edit Outreach Template" : "New Outreach Template";
    $("#tplId").value = tpl ? tpl.id : "";
    $("#tplName").value = tpl ? tpl.name : "";
    $("#tplChannel").value = tpl ? tpl.channel : "whatsapp";
    $("#tplCategory").value = tpl ? (tpl.category || "") : "";
    $("#tplSubject").value = tpl ? (tpl.subject || "") : "";
    $("#tplBody").value = tpl ? tpl.body : "";
    $("#templateModalBackdrop").classList.remove("hidden");
  }

  async function loadOutreachHistory() {
    const tb = $("#outreachHistBody");
    if (!tb) return;
    try {
      const res = await app.api("/api/outreach/history?limit=150");
      const rows = res.history || [];
      $("#oHistCount").textContent = rows.length;
      if (!rows.length) {
        tb.innerHTML = `<tr><td colspan="5" class="empty-cell">No outreach logged yet. Send &amp; log your first message from the Power Queue or any company drawer.</td></tr>`;
        return;
      }
      tb.innerHTML = rows.map((r) => `
        <tr class="clickable" data-oh-lead="${r.lead_id}">
          <td class="mono muted-sm" style="white-space:nowrap;">${app.esc(fmtRelTime(r.created_at))}</td>
          <td><strong>${app.esc(r.lead_name || `#${r.lead_id}`)}</strong><div class="co-sub">${app.esc(r.lead_city || "")}</div></td>
          <td><span class="pill pill-sig">${app.esc((r.meta?.channel || r.kind || "").toUpperCase())}</span></td>
          <td><span class="pill pill-active">${app.esc(r.meta?.outcome || "sent")}</span></td>
          <td class="muted-sm">${app.esc((r.detail || r.title || "").slice(0, 120))}</td>
        </tr>`).join("");
      tb.querySelectorAll("[data-oh-lead]").forEach((tr) => tr.addEventListener("click", () => app.openLeadDrawer(Number(tr.dataset.ohLead))));
    } catch (err) {
      tb.innerHTML = `<tr><td colspan="5" class="empty-cell">${app.esc(err.message)}</td></tr>`;
    }
  }

  // ---- VIEW: EXECUTIVE ANALYTICS ----
  async function renderAnalyticsView() {
    try {
      const d = await app.api("/api/analytics");
      crmState.analyticsCache = d;
      $("#anPipeVal").textContent = fmtMoney(d.total_pipeline_value, true);
      $("#anAvgDeal").textContent = `Avg deal ${fmtMoney(d.avg_deal_value, true)} · ${d.fit.potential} potential`;
      $("#anQualRate").textContent = `${d.qualification_rate}%`;
      $("#anQualSub").textContent = `${d.fit.potential} potential of ${d.total_leads} tracked`;
      $("#anWeighted").textContent = fmtMoney(d.weighted_value, true);
      $("#anWonSub").textContent = `Won: ${fmtMoney(d.won_value, true)} (${d.won_count})`;
      $("#anOutreach").textContent = d.outreach_total;
      $("#anReachSub").textContent = `${d.reachable_rate}% reachable by phone`;

      // 1. Funnel chart
      const maxF = Math.max(1, ...d.funnel.map((x) => x.count));
      $("#anFunnelChart").innerHTML = d.funnel.map((f) => {
        const pct = Math.max(f.count > 0 ? 4 : 0, Math.round((f.count / maxF) * 100));
        return `
          <div class="an-bar-row">
            <div class="an-bar-lbl">${app.esc(f.label)}</div>
            <div class="an-bar-track"><div class="an-bar-fill" style="width:${pct}%;background:${f.color};"></div></div>
            <div class="an-bar-val mono"><strong>${f.count}</strong> <span class="muted-sm">· ${fmtMoney(f.value, true)}</span></div>
          </div>`;
      }).join("");

      // 2. Website Health Donut (pure offline SVG)
      const totalW = Math.max(1, d.website_health.reduce((s, x) => s + x.count, 0));
      const r = 64, cx = 84, cy = 84, circ = 2 * Math.PI * r;
      let offset = 0;
      const segs = d.website_health.filter((x) => x.count > 0).map((x) => {
        const dash = (x.count / totalW) * circ;
        const html = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${x.color}" stroke-width="20" stroke-dasharray="${dash.toFixed(2)} ${circ.toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})" />`;
        offset += dash;
        return html;
      }).join("");
      $("#anWebDonut").innerHTML = `
        <svg viewBox="0 0 168 168" width="168" height="168" class="an-donut-svg" aria-label="Website health breakdown">
          <circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="20" />
          ${segs}
          <text x="${cx}" y="${cy - 2}" text-anchor="middle" fill="#f1f5f9" font-size="22" font-weight="700">${d.total_leads}</text>
          <text x="${cx}" y="${cy + 16}" text-anchor="middle" fill="#94a3b8" font-size="11">companies</text>
        </svg>
        <div class="an-legend">
          ${d.website_health.map((x) => `
            <div class="an-leg-row">
              <span class="kb-dot" style="background:${x.color};"></span>
              <span>${app.esc(x.label)}</span>
              <span class="mono" style="margin-left:auto;"><strong>${x.count}</strong> <span class="muted-sm">(${Math.round((x.count * 100) / totalW)}%)</span></span>
            </div>`).join("")}
        </div>`;

      // 3. Top Cities Stacked Bar
      const maxC = Math.max(1, ...d.by_city.map((c) => c.total));
      $("#anCityChart").innerHTML = d.by_city.map((c) => {
        const pW = (c.potential / maxC) * 100;
        const nW = ((c.total - c.potential) / maxC) * 100;
        return `
          <button type="button" class="an-bar-row an-clickable-row" data-an-city="${app.esc(c.city)}">
            <div class="an-bar-lbl">${app.esc(c.city || "Other")}</div>
            <div class="an-bar-track an-stack">
              <div class="an-bar-fill" style="width:${pW.toFixed(1)}%;background:#22c55e;"></div>
              <div class="an-bar-fill" style="width:${nW.toFixed(1)}%;background:rgba(148,163,184,0.35);"></div>
            </div>
            <div class="an-bar-val mono"><strong style="color:#4ade80;">${c.potential}</strong><span class="muted-sm">/${c.total}</span></div>
          </button>`;
      }).join("");
      $("#anCityChart").querySelectorAll("[data-an-city]").forEach((b) => {
        b.addEventListener("click", () => {
          app.state.leadFilters.city = b.dataset.anCity;
          const sel = $("#filterCity");
          if (sel) sel.value = b.dataset.anCity;
          app.switchView("leads");
        });
      });

      // 4. 7–14 Day Discovery Velocity SVG (padded when fewer than 7 days)
      const rawTrend = (d.daily_trend || []).slice(-14);
      const tMap = new Map(rawTrend.map((x) => [String(x.day || x.date || ""), x]));
      const spanDays = Math.max(7, rawTrend.length);
      const anchor = new Date((rawTrend[rawTrend.length - 1]?.day || todayStr()) + "T00:00:00");
      const trend = [];
      for (let i = spanDays - 1; i >= 0; i--) {
        const dt = new Date(anchor.getTime() - i * 86400000);
        const key = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
        const hit = tMap.get(key);
        trend.push({ day: key, total: hit?.total || 0, no_website: hit?.no_website || 0, needs_saas: hit?.needs_saas || 0 });
      }
      const maxT = Math.max(10, ...trend.map((x) => x.total || 0));
      const W = 520, H = 190, padL = 34, padB = 26, padT = 16, gw = (W - padL - 12) / trend.length;
      const midY = padT + (H - padB - padT) / 2;
      const bars = trend.map((x, i) => {
        const cx = padL + i * gw + gw / 2;
        const bw = Math.min(34, Math.max(8, gw * 0.52));
        const x0 = cx - bw / 2;
        const th = ((x.total || 0) / maxT) * (H - padB - padT);
        const nw = ((x.no_website || 0) / maxT) * (H - padB - padT);
        const lbl = x.day.slice(5);
        return `
          <g>
            <title>${x.day}: ${x.total} total · ${x.no_website} no website · ${x.needs_saas} needs SaaS</title>
            <rect x="${x0.toFixed(1)}" y="${(H - padB - Math.max(th, x.total ? 2 : 0)).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(th, x.total ? 2 : 0).toFixed(1)}" rx="4" fill="rgba(6,182,212,0.55)" />
            <rect x="${x0.toFixed(1)}" y="${(H - padB - Math.max(nw, x.no_website ? 2 : 0)).toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(nw, x.no_website ? 2 : 0).toFixed(1)}" rx="3" fill="#ff3b6b" />
            ${x.total > 0 ? `<text x="${cx.toFixed(1)}" y="${Math.max(11, H - padB - th - 5).toFixed(1)}" text-anchor="middle" fill="#cbd5e1" font-size="10" font-weight="600">${x.total}</text>` : ""}
            <text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" fill="#64748b" font-size="10">${lbl}</text>
          </g>`;
      }).join("");
      $("#anTrendChart").innerHTML = `
        <svg viewBox="0 0 ${W} ${H}" class="an-trend-svg">
          <line x1="${padL}" y1="${padT}" x2="${W - 8}" y2="${padT}" stroke="rgba(255,255,255,0.05)" stroke-dasharray="3 3" />
          <line x1="${padL}" y1="${midY.toFixed(1)}" x2="${W - 8}" y2="${midY.toFixed(1)}" stroke="rgba(255,255,255,0.05)" stroke-dasharray="3 3" />
          <line x1="${padL}" y1="${H - padB}" x2="${W - 8}" y2="${H - padB}" stroke="rgba(255,255,255,0.12)" />
          <text x="${padL - 6}" y="${padT + 4}" text-anchor="end" fill="#64748b" font-size="10">${maxT}</text>
          <text x="${padL - 6}" y="${midY.toFixed(0)}" text-anchor="end" fill="#64748b" font-size="10">${Math.round(maxT / 2)}</text>
          <text x="${padL - 6}" y="${H - padB + 3}" text-anchor="end" fill="#64748b" font-size="10">0</text>
          ${bars}
        </svg>
        <div class="an-trend-leg muted-sm">
          <span><i class="kb-dot" style="background:rgba(6,182,212,0.75);display:inline-block;"></i> Total added</span>
          <span><i class="kb-dot" style="background:#ff3b6b;display:inline-block;"></i> No website</span>
        </div>`;

      // Stage breakdown card (balances bottom right column)
      const sb = $("#anStageBreakdown");
      if (sb) {
        const cMap = Object.fromEntries(STAGES.map((s) => [s.key, s.color]));
        sb.innerHTML = (d.by_stage || []).map((st) => `
          <div class="an-stage-row">
            <div class="an-stage-left">
              <span class="kb-dot" style="background:${cMap[st.stage] || "#64748b"};"></span>
              <strong style="text-transform:capitalize;">${app.esc(st.stage)}</strong>
              <span class="muted-sm">(${st.potential} potential)</span>
            </div>
            <div class="mono"><strong>${st.count}</strong> <span class="muted-sm">· ${fmtMoney(st.value, true)}</span></div>
          </div>`).join("");
      }

      // 5. Category Matrix
      $("#anCatMatrixBody").innerHTML = d.category_matrix.map((c) => `
        <tr>
          <td><strong>${app.esc(c.category)}</strong></td>
          <td class="num mono">${c.total}</td>
          <td class="num mono"><span style="color:#4ade80;">${c.potential}</span> <span class="muted-sm">(${c.potential_pct}%)</span></td>
          <td class="num mono">${c.no_web}</td>
          <td class="num mono">${c.avg_fit}</td>
          <td class="num mono">${fmtMoney(c.value, true)}</td>
        </tr>`).join("");

      // 6. Saved Lists & Tags
      crmState.lists = d.lists || [];
      renderAnalyticsListsAndTags(d.top_tags || []);
    } catch (err) {
      app.toast(`Analytics error: ${err.message}`, "error");
    }
  }

  function renderAnalyticsListsAndTags(topTags) {
    const lb = $("#anListsBody");
    if (lb) {
      if (!crmState.lists.length) {
        lb.innerHTML = `<div class="muted-sm">No saved lists yet. Create a list to organize outreach campaigns (e.g. "Ahmedabad Dental VIPs").</div>`;
      } else {
        lb.innerHTML = crmState.lists.map((l) => `
          <div class="list-pill-row">
            <span class="kb-dot" style="background:${app.esc(l.color)};"></span>
            <button type="button" class="link-btn-xs" style="font-size:13px;color:var(--ink);" data-open-list="${l.id}">${app.esc(l.name)}</button>
            <span class="muted-sm">${app.esc(l.description || "")}</span>
            <span class="nav-badge" style="margin-left:auto;">${l.lead_count || 0}</span>
            <button type="button" class="icon-btn" data-del-list="${l.id}" title="Delete list">✕</button>
          </div>`).join("");
        lb.querySelectorAll("[data-open-list]").forEach((b) => b.addEventListener("click", () => {
          const sel = $("#filterList");
          if (sel) sel.value = b.dataset.openList;
          app.state.leadFilters.listId = b.dataset.openList;
          app.switchView("leads");
        }));
        lb.querySelectorAll("[data-del-list]").forEach((b) => b.addEventListener("click", async () => {
          if (!confirm("Delete this saved list? Companies remain intact.")) return;
          const id = Number(b.dataset.delList);
          await app.api(`/api/lists/${id}`, { method: "DELETE" });
          crmState.lists = crmState.lists.filter((x) => x.id !== id);
          populateDynamicSelects();
          renderAnalyticsListsAndTags(topTags);
        }));
      }
    }
    const tc = $("#anTagsCloud");
    if (tc) {
      tc.innerHTML = topTags.length ? topTags.map((t) =>
        `<button type="button" class="tag-chip" data-open-tag="${app.esc(t.tag)}">#${app.esc(t.tag)} <span>${t.count}</span></button>`
      ).join("") : `<span class="muted-sm">No tags yet. Add tags inside any company drawer or with <code>/tag #70 vip</code>.</span>`;
      tc.querySelectorAll("[data-open-tag]").forEach((b) => b.addEventListener("click", () => {
        const sel = $("#filterTag");
        if (sel) sel.value = b.dataset.openTag;
        app.state.leadFilters.tag = b.dataset.openTag;
        app.switchView("leads");
      }));
    }
  }

  // ---- Lead Drawer CRM Enhancements & Activity Timeline ----
  function enhanceDrawer(lead, container) {
    if (!lead || !container || !app) return;
    const est = estimateDealValue(lead);
    const notesField = container.querySelector("#drawerNotes")?.closest(".field");
    if (!notesField) return;

    const crmBlock = document.createElement("div");
    crmBlock.className = "drawer-crm-block";
    crmBlock.innerHTML = `
      <div class="form-row-3">
        <div class="field">
          <label>Deal Value (${currencySymbol().trim()})</label>
          <input type="number" id="drawerDealVal" min="0" value="${lead.deal_value > 0 ? lead.deal_value : ""}" placeholder="Auto: ${Math.round(est)}" />
        </div>
        <div class="field">
          <label>Decision Maker</label>
          <input type="text" id="drawerDM" value="${app.esc(lead.decision_maker || "")}" placeholder="Owner / Manager" />
        </div>
        <div class="field">
          <label>Next Follow-up</label>
          <input type="date" id="drawerNextFollow" value="${app.esc((lead.next_followup_at || "").slice(0, 10))}" />
        </div>
      </div>

      <div class="drawer-tags-wrap">
        <span class="muted-sm">Tags:</span>
        <div class="drawer-tags-list" id="drawerTagsList"></div>
        <input type="text" id="drawerAddTagInp" class="tag-inline-inp" placeholder="+ tag & Enter" />
      </div>

      ${crmState.lists.length ? `
        <div class="drawer-tags-wrap">
          <span class="muted-sm">Lists:</span>
          <div class="drawer-tags-list">
            ${crmState.lists.map((lst) => {
              const inList = (lst.lead_ids || []).includes(lead.id);
              return `<button type="button" class="list-toggle-chip ${inList ? "on" : ""}" data-dl-list="${lst.id}" style="--lc:${app.safeColor ? app.safeColor(lst.color) : app.esc(lst.color)};">${inList ? "✓ " : "+ "}${app.esc(lst.name)}</button>`;
            }).join("")}
          </div>
        </div>` : ""}

      <div class="drawer-touch-bar">
        <span class="muted-sm">Quick log:</span>
        <button type="button" class="btn btn-secondary btn-xs" data-qlog="call">📞 Call</button>
        <button type="button" class="btn btn-secondary btn-xs" data-qlog="whatsapp">💬 WhatsApp</button>
        <button type="button" class="btn btn-secondary btn-xs" data-qlog="email">✉ Email</button>
        <button type="button" class="btn btn-secondary btn-xs" data-qlog="meeting">🤝 Meeting</button>
        <button type="button" class="btn btn-primary btn-xs" id="drawerAddTaskBtn" style="margin-left:auto;">+ Add Task</button>
      </div>`;
    notesField.parentNode.insertBefore(crmBlock, notesField);

    const renderTags = (tags) => {
      const box = crmBlock.querySelector("#drawerTagsList");
      box.innerHTML = (tags || []).map((t) =>
        `<span class="tag-chip">#${app.esc(t)} <button type="button" data-rm-tag="${app.esc(t)}">×</button></span>`
      ).join("");
      box.querySelectorAll("[data-rm-tag]").forEach((b) => b.addEventListener("click", async () => {
        const next = (lead.tags || []).filter((x) => x !== b.dataset.rmTag);
        const u = await app.api(`/api/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ tags: next }) });
        lead.tags = u.tags;
        app.syncLeadInState(u);
        populateDynamicSelects();
        renderTags(u.tags);
      }));
    };
    renderTags(lead.tags || []);

    crmBlock.querySelector("#drawerAddTagInp")?.addEventListener("keydown", async (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      const val = e.target.value.trim().replace(/^#/, "");
      if (!val) return;
      const next = Array.from(new Set([...(lead.tags || []), val]));
      const u = await app.api(`/api/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ tags: next }) });
      lead.tags = u.tags;
      e.target.value = "";
      app.syncLeadInState(u);
      populateDynamicSelects();
      renderTags(u.tags);
    });

    crmBlock.querySelector("#drawerDealVal")?.addEventListener("change", async (e) => {
      const u = await app.api(`/api/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ deal_value: Number(e.target.value || 0) }) });
      app.syncLeadInState(u);
      app.toast("Deal value updated", "success");
      loadDrawerTimeline(lead.id, tlBox);
    });
    crmBlock.querySelector("#drawerDM")?.addEventListener("change", async (e) => {
      const u = await app.api(`/api/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ decision_maker: e.target.value }) });
      app.syncLeadInState(u);
    });
    crmBlock.querySelector("#drawerNextFollow")?.addEventListener("change", async (e) => {
      const d = e.target.value;
      const u = await app.api(`/api/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ next_followup_at: d }) });
      app.syncLeadInState(u);
      if (d) {
        const res = await app.api("/api/tasks", { method: "POST", body: JSON.stringify({ lead_id: lead.id, title: `Follow up with ${lead.name}`, due_at: d, kind: "followup" }) });
        upsertTask(res.task, res.counts, res.lead);
        app.toast(`Follow-up task added for ${d}`, "success");
      }
    });

    crmBlock.querySelectorAll("[data-dl-list]").forEach((b) => b.addEventListener("click", async () => {
      const lid = Number(b.dataset.dlList);
      const isOn = b.classList.contains("on");
      const res = isOn
        ? await app.api(`/api/lists/${lid}/members/${lead.id}`, { method: "DELETE" })
        : await app.api(`/api/lists/${lid}/members`, { method: "POST", body: JSON.stringify({ lead_ids: [lead.id] }) });
      crmState.lists = res.lists || crmState.lists;
      populateDynamicSelects();
      b.classList.toggle("on", !isOn);
      const lst = crmState.lists.find((x) => x.id === lid);
      if (lst) b.textContent = `${!isOn ? "✓ " : "+ "}${lst.name}`;
    }));

    crmBlock.querySelectorAll("[data-qlog]").forEach((b) => b.addEventListener("click", async () => {
      const ch = b.dataset.qlog;
      const note = prompt(`Log ${ch} note for ${lead.name} (optional):`, "") ?? null;
      if (note === null) return;
      const res = await app.api(`/api/leads/${lead.id}/outreach-log`, {
        method: "POST",
        body: JSON.stringify({ channel: ch, message: note, outcome: "sent", advance_stage: true, followup_days: 0 }),
      });
      upsertTask(res.task, res.task_counts, res.lead);
      const stSel = container.querySelector("#drawerStageSelect");
      if (stSel && res.lead) stSel.value = res.lead.stage;
      app.toast(`Logged ${ch}`, "success");
      loadDrawerTimeline(lead.id, tlBox);
    }));

    crmBlock.querySelector("#drawerAddTaskBtn")?.addEventListener("click", async () => {
      const title = prompt(`New task for ${lead.name}:`, "Follow up with proposal");
      if (!title || !title.trim()) return;
      const res = await app.api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({ lead_id: lead.id, title: title.trim(), due_at: todayStr(), kind: "followup" }),
      });
      upsertTask(res.task, res.counts, res.lead);
      app.toast("Task added to Follow-ups", "success");
    });

    // Activity Timeline at bottom of drawer
    const tlWrap = document.createElement("div");
    tlWrap.className = "drawer-timeline-wrap";
    tlWrap.innerHTML = `<div class="section-mini-title">Activity Timeline</div><div id="drawerTimelineBody" class="timeline-list"><div class="muted-sm">Loading history…</div></div>`;
    container.appendChild(tlWrap);
    const tlBox = tlWrap.querySelector("#drawerTimelineBody");
    loadDrawerTimeline(lead.id, tlBox);
  }

  async function loadDrawerTimeline(leadId, box) {
    if (!box) return;
    try {
      const res = await app.api(`/api/leads/${leadId}/activities`);
      const acts = res.activities || [];
      if (!acts.length) {
        box.innerHTML = `<div class="muted-sm">No CRM activity logged yet. Stage changes, outreach, tags, and completed tasks appear here automatically.</div>`;
        return;
      }
      box.innerHTML = acts.map((a) => `
        <div class="tl-item">
          <span class="tl-dot tl-${app.esc(a.kind)}"></span>
          <div class="tl-body">
            <div class="tl-head"><strong>${app.esc(a.title)}</strong><span class="muted-sm mono">${app.esc(fmtRelTime(a.created_at))}</span></div>
            ${a.detail ? `<div class="tl-detail muted-sm">${app.esc(a.detail)}</div>` : ""}
          </div>
        </div>`).join("");
    } catch {
      box.innerHTML = `<div class="muted-sm">Could not load timeline.</div>`;
    }
  }

  // ---- Auth Lock, Security Center & Duplicates ----
  function renderAuthStatus() {
    const a = crmState.auth || {};
    const pill = $("#authStatusPill");
    const lockBtn = $("#btnLockApp");
    const curWrap = $("#secCurrentPwWrap");
    const revokeBtn = $("#btnRevokeSessions");
    if (pill) {
      pill.textContent = a.enabled ? (a.via_env ? "Locked (via ENV)" : "Locked (Protected)") : "Unlocked (Open)";
      pill.className = `pill ${a.enabled ? "pill-active" : "pill-warm"}`;
    }
    if (lockBtn) lockBtn.classList.toggle("hidden", !a.enabled);
    if (curWrap) curWrap.classList.toggle("hidden", !(a.enabled && !a.via_env));
    if (revokeBtn) revokeBtn.classList.toggle("hidden", !a.enabled);
  }

  function updatePasswordStrengthMeter(pw) {
    const fill = $("#secPwMeterFill");
    const lbl = $("#secPwMeterLabel");
    if (!fill || !lbl) return;
    if (!pw) {
      fill.style.width = "0%";
      fill.style.background = "transparent";
      lbl.textContent = "Min 10 chars · mix at least 2 types (letters, numbers, symbols)";
      return;
    }
    const classes = [/[a-z]/.test(pw), /[A-Z]/.test(pw), /\d/.test(pw), /[^A-Za-z0-9]/.test(pw)].filter(Boolean).length;
    let score = 0;
    if (pw.length >= 6) score += 20;
    if (pw.length >= 10) score += 30;
    if (pw.length >= 14) score += 15;
    score += classes * 10;
    score = Math.min(100, score);
    const ok = pw.length >= 10 && classes >= 2;
    const [color, text] = !ok
      ? ["#f87171", pw.length < 10 ? `Too short (${pw.length}/10 chars)` : "Add a number, uppercase, or symbol"]
      : (score >= 85 ? ["#4ade80", "Strong passphrase"] : (score >= 65 ? ["#38bdf8", "Good strength"] : ["#fbbf24", "Fair — make it longer for best protection"]));
    fill.style.width = `${score}%`;
    fill.style.background = color;
    lbl.textContent = text;
  }

  async function loadSecurityCenter() {
    const listEl = $("#secChecksList");
    const scorePill = $("#secScorePill");
    const auditEl = $("#secAuditList");
    const metaEl = $("#secMetaLine");
    if (!listEl) return;
    try {
      const data = await app.api("/api/security/status");
      if (data.auth) {
        crmState.auth = data.auth;
        renderAuthStatus();
      }
      if (scorePill) {
        scorePill.textContent = `${data.passed}/${data.total} Checks · ${data.score}%`;
        scorePill.className = `pill ${data.score === 100 ? "pill-active" : (data.score >= 85 ? "pill-new" : "pill-warm")}`;
      }
      if (metaEl) {
        const parts = [
          `Body cap ${data.client_max_mb || 4} MB`,
          `Live SSE ${data.active_sse || 0}`,
          `Active lockouts ${data.active_lockouts || 0}`,
          data.strict_framing ? "Framing DENY" : "Framing preview-scoped",
          data.https ? "HTTPS / HSTS active" : "HTTP local/proxy",
        ];
        metaEl.textContent = parts.join(" · ");
      }
      listEl.innerHTML = (data.checks || []).map((c) => `
        <div class="sec-check-item ${c.ok ? "is-ok" : "is-warn"}" title="${app.esc(c.detail)}">
          <span class="sec-check-ic" aria-hidden="true">${c.ok ? "✓" : "!"}</span>
          <div class="sec-check-txt">
            <div class="sec-check-lbl">${app.esc(c.label)}</div>
            <div class="sec-check-det muted-sm">${app.esc(c.detail)}</div>
          </div>
        </div>
      `).join("");
      if (auditEl) {
        const evs = data.events || [];
        if (!evs.length) {
          auditEl.innerHTML = `<div class="muted-sm">No security events recorded yet. Logins, lockouts, CSRF blocks, SSRF blocks, backups, and resets appear here.</div>`;
        } else {
          auditEl.innerHTML = evs.slice(0, 15).map((ev) => `
            <div class="sec-audit-row">
              <span class="sec-sev sec-sev-${app.esc(ev.severity)}">${app.esc(ev.severity.toUpperCase())}</span>
              <span class="mono sec-ev-type">${app.esc(ev.event_type)}</span>
              <span class="muted-sm sec-ev-det">${app.esc(ev.detail || "")}</span>
              <span class="mono muted-sm sec-ev-ip">${app.esc(ev.client_ip || "")}</span>
              <span class="mono muted-sm sec-ev-ts">${app.esc(fmtRelTime(ev.created_at))}</span>
            </div>
          `).join("");
        }
      }
    } catch {
      if (listEl && !listEl.children.length) {
        listEl.innerHTML = `<div class="muted-sm">Could not load security posture.</div>`;
      }
    }
  }

  function showAuthGate(show) {
    $("#authOverlay")?.classList.toggle("hidden", !show);
    if (show) setTimeout(() => $("#authPasswordInput")?.focus(), 40);
  }

  async function scanDuplicates() {
    const box = $("#duplicatesResult");
    if (!box) return;
    box.innerHTML = `<div class="muted-sm" style="margin-top:10px;">Scanning all companies…</div>`;
    try {
      const res = await app.api("/api/maintenance/duplicates");
      const groups = res.groups || [];
      if (!groups.length) {
        box.innerHTML = `<div class="muted-sm" style="margin-top:10px;color:#4ade80;">✓ No duplicate phone numbers or company names detected.</div>`;
        return;
      }
      box.innerHTML = `<div class="muted-sm" style="margin:10px 0 6px;">Found <strong>${groups.length}</strong> duplicate group(s). Merging keeps the highest-scored record and moves all notes, tags, tasks &amp; activity onto it.</div>` +
        groups.map((g, idx) => `
          <div class="dup-group">
            <div class="dup-head">
              <span class="pill pill-outdated">${app.esc(g.reason)}</span>
              <button type="button" class="btn btn-primary btn-xs" data-merge-idx="${idx}">Merge → Keep #${g.keep_id}</button>
            </div>
            <div class="dup-items">
              ${g.leads.map((l) => `
                <div class="dup-item ${l.id === g.keep_id ? "keep" : ""}">
                  <span class="mono">#${l.id}</span>
                  <strong>${app.esc(l.name)}</strong>
                  <span class="muted-sm">${app.esc(l.neighborhood || l.city || "")}</span>
                  <span class="mono muted-sm">${app.esc(l.phone || "no phone")}</span>
                  <span class="muted-sm">Score ${l.overall_score} · ${l.review_count || 0} rev</span>
                  ${l.id === g.keep_id ? `<span class="pill pill-active" style="margin-left:auto;">KEEP</span>` : ""}
                </div>`).join("")}
            </div>
          </div>`).join("");
      box.querySelectorAll("[data-merge-idx]").forEach((b) => b.addEventListener("click", async () => {
        const g = groups[Number(b.dataset.mergeIdx)];
        const rem = g.leads.filter((x) => x.id !== g.keep_id).map((x) => x.id);
        await app.api("/api/maintenance/merge", { method: "POST", body: JSON.stringify({ keep_id: g.keep_id, remove_ids: rem }) });
        app.toast(`Merged ${rem.length} duplicate(s) into #${g.keep_id}`, "success");
        await reloadAllData();
        scanDuplicates();
      }));
    } catch (err) {
      box.innerHTML = `<div class="muted-sm" style="margin-top:10px;color:#fb7185;">${app.esc(err.message)}</div>`;
    }
  }

  // ---- Modals & Global Event Binding ----
  function openAddLeadModal() {
    $("#addLeadForm")?.reset();
    $("#addLeadModalBackdrop")?.classList.remove("hidden");
    setTimeout(() => $("#alName")?.focus(), 20);
  }

  function bindEvents() {
    // Generic modal close
    $$("[data-close-modal]").forEach((b) => b.addEventListener("click", () => {
      $(`#${b.dataset.closeModal}`)?.classList.add("hidden");
    }));
    ["addLeadModalBackdrop", "importCsvModalBackdrop", "templateModalBackdrop", "listModalBackdrop"].forEach((id) => {
      $(`#${id}`)?.addEventListener("click", (e) => { if (e.target.id === id) e.target.classList.add("hidden"); });
    });

    // Topbar & quick-add buttons
    $("#btnQuickAddLeadTop")?.addEventListener("click", openAddLeadModal);
    $("#pipeAddLeadBtn")?.addEventListener("click", openAddLeadModal);
    $("#leadsAddBtn")?.addEventListener("click", openAddLeadModal);
    $("#leadsImportBtn")?.addEventListener("click", () => {
      $("#csvImportStatus").textContent = "";
      $("#importCsvModalBackdrop")?.classList.remove("hidden");
    });

    // Notification popover
    $("#notifBellBtn")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const pop = $("#notifPopover");
      const open = pop.classList.contains("hidden");
      if (open) renderNotifPopover();
      pop.classList.toggle("hidden", !open);
    });
    $("#notifOpenTasks")?.addEventListener("click", () => {
      $("#notifPopover").classList.add("hidden");
      app.switchView("tasks");
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".notif-wrap")) $("#notifPopover")?.classList.add("hidden");
    });

    // Pipeline filters
    $("#pipeSearch")?.addEventListener("input", renderPipelineView);
    $("#pipeCityFilter")?.addEventListener("change", renderPipelineView);
    $("#pipePotentialOnly")?.addEventListener("change", renderPipelineView);
    $("#pipeShowIgnored")?.addEventListener("change", renderPipelineView);
    $("#pipePromoteTopBtn")?.addEventListener("click", async () => {
      const city = $("#pipeCityFilter")?.value || "";
      const res = await app.api("/api/leads/promote-top", { method: "POST", body: JSON.stringify({ count: 10, city }) });
      if (res.promoted > 0) {
        (res.leads || []).forEach((l) => app.syncLeadInState(l));
        updateBadges();
        renderPipelineView();
        app.toast(`Promoted ${res.promoted} top potential clients to Qualified!`, "success");
      } else {
        app.toast("No new potential clients left to promote for this filter.", "info");
      }
    });

    // Companies list/tag filter & bulk actions
    $("#filterList")?.addEventListener("change", (e) => {
      app.state.leadFilters.listId = e.target.value;
      crmState.page = 1;
      app.renderLeadsTable();
    });
    $("#filterTag")?.addEventListener("change", (e) => {
      app.state.leadFilters.tag = e.target.value;
      crmState.page = 1;
      app.renderLeadsTable();
    });
    $("#leadsSelectAll")?.addEventListener("change", (e) => {
      const checked = e.target.checked;
      $$("#leadsTableBody .lead-row-chk").forEach((cb) => {
        cb.checked = checked;
        const id = Number(cb.dataset.chkId);
        if (checked) crmState.selectedIds.add(id);
        else crmState.selectedIds.delete(id);
      });
      updateBulkBar();
    });
    $("#bulkStageSel")?.addEventListener("change", async (e) => {
      if (!e.target.value) return;
      const v = e.target.value; e.target.value = "";
      await runBulk("stage", v);
    });
    $("#bulkFitSel")?.addEventListener("change", async (e) => {
      if (!e.target.value) return;
      const v = e.target.value; e.target.value = "";
      await runBulk("fit", v);
    });
    $("#bulkListSel")?.addEventListener("change", async (e) => {
      if (!e.target.value) return;
      const v = e.target.value; e.target.value = "";
      await runBulk("add_list", v);
    });
    $("#bulkTagBtn")?.addEventListener("click", () => {
      const tag = prompt("Add tag to selected companies (e.g. vip, Q1):");
      if (tag && tag.trim()) runBulk("add_tag", tag.trim());
    });
    $("#bulkTaskBtn")?.addEventListener("click", () => {
      const title = prompt("Create follow-up task for selected companies:", "Send intro message");
      if (title && title.trim()) runBulk("create_task", title.trim(), { due_at: todayStr(), kind: "followup" });
    });
    $("#bulkExportBtn")?.addEventListener("click", () => {
      const ids = Array.from(crmState.selectedIds).join(",");
      if (ids) window.location.href = `/api/leads/export?format=csv&ids=${encodeURIComponent(ids)}`;
    });
    $("#bulkDeleteBtn")?.addEventListener("click", () => {
      if (confirm(`Permanently delete ${crmState.selectedIds.size} selected company record(s)?`)) runBulk("delete");
    });
    $("#bulkClearBtn")?.addEventListener("click", () => {
      crmState.selectedIds.clear();
      $$("#leadsTableBody .lead-row-chk, #leadsSelectAll, #view-organizer .org-lead-chk, #view-organizer .org-grp-chk").forEach((c) => (c.checked = false));
      $$("#view-organizer .row-selected").forEach((el) => el.classList.remove("row-selected"));
      updateBulkBar();
    });

    // Quick-add Task
    $("#quickTaskForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const raw = $("#qtLeadInput").value.trim();
      let leadId = 0;
      const m = raw.match(/^#(\d+)/);
      if (m) leadId = Number(m[1]);
      else {
        const hit = (app.state.allLeads || []).find((l) => l.name.toLowerCase() === raw.toLowerCase())
          || (app.state.allLeads || []).find((l) => l.name.toLowerCase().includes(raw.toLowerCase()));
        if (hit) leadId = hit.id;
      }
      if (!leadId) { app.toast("Pick a matching company from the dropdown or enter #ID", "error"); return; }
      try {
        const res = await app.api("/api/tasks", {
          method: "POST",
          body: JSON.stringify({
            lead_id: leadId,
            title: $("#qtTitle").value.trim(),
            kind: $("#qtKind").value,
            priority: $("#qtPriority").value,
            due_at: $("#qtDue").value,
          }),
        });
        $("#qtTitle").value = "";
        upsertTask(res.task, res.counts, res.lead);
        app.toast("Follow-up task added", "success");
      } catch (err) { app.toast(err.message, "error"); }
    });
    $("#taskFilterTabs")?.querySelectorAll("[data-tfilter]").forEach((b) => b.addEventListener("click", () => {
      crmState.taskFilter = b.dataset.tfilter;
      $("#taskFilterTabs").querySelectorAll(".tab-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderTasksView();
    }));
    $("#taskKindFilter")?.addEventListener("change", renderTasksView);
    $("#taskPrioFilter")?.addEventListener("change", renderTasksView);

    // Outreach Hub
    $("#outreachSubTabs")?.querySelectorAll("[data-otab]").forEach((b) => b.addEventListener("click", () => {
      crmState.outreachTab = b.dataset.otab;
      $("#outreachSubTabs").querySelectorAll(".tab-btn").forEach((x) => x.classList.toggle("active", x === b));
      renderOutreachView();
    }));
    ["#oqPreset", "#oqCity", "#oqList"].forEach((id) => $(id)?.addEventListener("change", renderOutreachQueue));
    $("#oqSearch")?.addEventListener("input", renderOutreachQueue);
    $("#btnNewTemplate")?.addEventListener("click", () => openTemplateModal(null));
    $("#refreshOutreachHistBtn")?.addEventListener("click", loadOutreachHistory);
    $("#templateForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = $("#tplId").value;
      const payload = {
        name: $("#tplName").value.trim(),
        channel: $("#tplChannel").value,
        category: $("#tplCategory").value.trim(),
        subject: $("#tplSubject").value.trim(),
        body: $("#tplBody").value.trim(),
      };
      try {
        const saved = id
          ? await app.api(`/api/templates/${id}`, { method: "PUT", body: JSON.stringify(payload) })
          : await app.api("/api/templates", { method: "POST", body: JSON.stringify(payload) });
        const i = crmState.templates.findIndex((x) => x.id === saved.id);
        if (i >= 0) crmState.templates[i] = saved; else crmState.templates.push(saved);
        $("#templateModalBackdrop").classList.add("hidden");
        renderOutreachView();
        app.toast("Template saved", "success");
      } catch (err) { app.toast(err.message, "error"); }
    });

    // Add Company modal
    $("#addLeadForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        name: $("#alName").value.trim(),
        category: $("#alCategory").value.trim() || "Business",
        city: $("#alCity").value.trim(),
        neighborhood: $("#alHood").value.trim(),
        phone: $("#alPhone").value.trim(),
        email: $("#alEmail").value.trim(),
        website_url: $("#alWebsite").value.trim(),
        website_status: $("#alWebStatus").value,
        deal_value: Number($("#alValue").value || 0),
        stage: $("#alStage").value,
        decision_maker: $("#alDM").value.trim(),
        tags: $("#alTags").value.trim(),
        notes: $("#alNotes").value.trim(),
      };
      try {
        const saved = await app.api("/api/leads", { method: "POST", body: JSON.stringify(payload) });
        $("#addLeadModalBackdrop").classList.add("hidden");
        app.syncLeadInState(saved);
        populateDynamicSelects();
        updateBadges();
        onViewRendered(app.state.view);
        if (app.state.view === "leads") app.renderLeadsTable();
        app.toast(`Added "${saved.name}" (Fit ${saved.client_fit_score ?? saved.overall_score})`, "success");
      } catch (err) { app.toast(err.message, "error"); }
    });

    // CSV Import modal
    $("#csvFileInput")?.addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => { $("#csvPasteArea").value = String(reader.result || ""); };
      reader.readAsText(f);
    });
    $("#btnDownloadSampleCsv")?.addEventListener("click", () => {
      const sample = "name,category,city,neighborhood,phone,email,website,deal_value,stage,tags,notes\nBright Smile Dental,Dental clinic,Ahmedabad,Satellite,+91 98250 11223,info@brightsmile.in,,45000,qualified,\"vip,inbound\",Referral from Dr Patel\n";
      const blob = new Blob([sample], { type: "text/csv" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "mapscout-import-sample.csv";
      a.click();
    });
    $("#btnRunCsvImport")?.addEventListener("click", async () => {
      const csv = $("#csvPasteArea").value.trim();
      if (!csv) { app.toast("Paste CSV rows or pick a .csv file first", "error"); return; }
      $("#csvImportStatus").textContent = "Importing & scoring companies…";
      try {
        const res = await app.api("/api/leads/import", { method: "POST", body: JSON.stringify({ csv }) });
        $("#csvImportStatus").textContent = `Imported ${res.imported} · Skipped ${res.skipped}${res.errors?.length ? ` · ${res.errors[0]}` : ""}`;
        if (res.imported > 0) {
          await reloadAllData();
          app.toast(`Imported ${res.imported} companies`, "success");
        }
      } catch (err) {
        $("#csvImportStatus").textContent = err.message;
        app.toast(err.message, "error");
      }
    });

    // Saved Lists modal
    $("#anNewListBtn")?.addEventListener("click", () => {
      $("#listForm")?.reset();
      $("#listModalBackdrop")?.classList.remove("hidden");
      setTimeout(() => $("#listName")?.focus(), 20);
    });
    $("#listColorSwatches")?.querySelectorAll(".swatch").forEach((s) => s.addEventListener("click", () => {
      crmState.listColor = s.dataset.color;
      $("#listColorSwatches").querySelectorAll(".swatch").forEach((x) => x.classList.toggle("active", x === s));
    }));
    $("#listForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const lst = await app.api("/api/lists", {
          method: "POST",
          body: JSON.stringify({ name: $("#listName").value.trim(), description: $("#listDesc").value.trim(), color: crmState.listColor }),
        });
        crmState.lists.unshift(lst);
        $("#listModalBackdrop").classList.add("hidden");
        populateDynamicSelects();
        if (app.state.view === "analytics") renderAnalyticsListsAndTags(allTagsSorted().map((t) => ({ tag: t.label, count: t.count })));
        app.toast(`Created list "${lst.name}"`, "success");
      } catch (err) { app.toast(err.message, "error"); }
    });

    // Duplicates & Security Lock
    $("#btnScanDuplicates")?.addEventListener("click", scanDuplicates);
    $("#secPasswordInput")?.addEventListener("input", (e) => updatePasswordStrengthMeter(e.target.value));
    $("#btnRefreshSecurity")?.addEventListener("click", loadSecurityCenter);
    $("#btnEnableAuth")?.addEventListener("click", async () => {
      const pw = $("#secPasswordInput")?.value || "";
      const cur = $("#secCurrentPasswordInput")?.value || "";
      try {
        const res = await app.api("/api/auth/configure", {
          method: "POST",
          body: JSON.stringify({ enabled: true, password: pw, current_password: cur }),
        });
        crmState.auth = res.auth;
        if ($("#secPasswordInput")) $("#secPasswordInput").value = "";
        if ($("#secCurrentPasswordInput")) $("#secCurrentPasswordInput").value = "";
        updatePasswordStrengthMeter("");
        renderAuthStatus();
        loadSecurityCenter();
        app.toast("Dashboard password lock saved & enabled", "success");
      } catch (err) { app.toast(err.message, "error"); }
    });
    $("#btnDisableAuth")?.addEventListener("click", async () => {
      const cur = $("#secCurrentPasswordInput")?.value || "";
      try {
        const res = await app.api("/api/auth/configure", {
          method: "POST",
          body: JSON.stringify({ enabled: false, current_password: cur }),
        });
        crmState.auth = res.auth;
        if ($("#secCurrentPasswordInput")) $("#secCurrentPasswordInput").value = "";
        renderAuthStatus();
        loadSecurityCenter();
        app.toast("Dashboard password lock disabled", "success");
      } catch (err) { app.toast(err.message, "error"); }
    });
    $("#btnRevokeSessions")?.addEventListener("click", async () => {
      try {
        await app.api("/api/auth/revoke-all", { method: "POST", body: JSON.stringify({ include_self: false }) });
        loadSecurityCenter();
        app.toast("Signed out all other active sessions", "success");
      } catch (err) { app.toast(err.message, "error"); }
    });
    $("#btnLockApp")?.addEventListener("click", async () => {
      await app.api("/api/auth/logout", { method: "POST" }).catch(() => {});
      showAuthGate(true);
    });
    $("#authLoginForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const errEl = $("#authErrorMsg");
      errEl.classList.add("hidden");
      try {
        const headers = { "Content-Type": "application/json", "X-Requested-With": "fetch" };
        const csrf = app?.getCsrfToken?.() || window.__mapscoutGetCsrf?.() || "";
        if (csrf) headers["X-CSRF-Token"] = csrf;
        await fetch("/api/auth/login", {
          method: "POST",
          credentials: "same-origin",
          headers,
          body: JSON.stringify({ password: $("#authPasswordInput").value }),
        }).then(async (r) => {
          const j = await r.json().catch(() => ({}));
          if (j.csrf_token && app?.setCsrfToken) app.setCsrfToken(j.csrf_token);
          if (!r.ok) throw new Error(j.error || "Login failed");
        });
        $("#authPasswordInput").value = "";
        showAuthGate(false);
        window.location.reload();
      } catch (err) {
        errEl.textContent = err.message;
        errEl.classList.remove("hidden");
      }
    });
  }

  function onViewRendered(view) {
    if (view === "pipeline") renderPipelineView();
    if (view === "tasks") renderTasksView();
    if (view === "outreach") renderOutreachView();
    if (view === "analytics") renderAnalyticsView();
    if (view === "settings") { renderAuthStatus(); loadSecurityCenter(); }
  }

  window.MapScoutCRM = {
    state: crmState,
    loadSecurityCenter,
    init(appBridge) {
      app = appBridge;
      bindEvents();
    },
    onBootstrap(data) {
      crmState.tasks = data.tasks || [];
      crmState.taskCounts = data.task_counts || crmState.taskCounts;
      crmState.templates = data.templates || [];
      crmState.lists = data.lists || [];
      crmState.auth = data.auth || crmState.auth;
      populateDynamicSelects();
      updateBadges();
      renderAuthStatus();
      onViewRendered(app.state.view);
    },
    onViewSwitch: onViewRendered,
    onLeadSynced() {
      crmState.analyticsCache = null;
      updateBadges();
      if (app?.state?.view === "pipeline") renderPipelineView();
    },
    onTaskCreated(task, counts, lead) { upsertTask(task, counts, lead); },
    enhanceDrawer,
    estimateDealValue,
    fmtMoney,
    renderPagination,
    updateBulkBar,
    showAuthGate,
    reloadAllData,
  };
})();
