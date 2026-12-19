/* MapScout AI — Editable Quick Packs & Packs-Only Focus Controller */

(function () {
  const $ = (s, r = document) => r.querySelector(s);

  const pState = {
    packs: [],
    packOnlyMode: true,
    strictPackMatch: true,
    radarMode: "selected", // "all_enabled" | "selected" | "custom"
    radarIds: new Set(),
    resetMode: "selected",
    resetIds: new Set(),
    schedMode: "all_enabled",
    schedIds: new Set(),
    editingId: null,
  };

  let app = null;
  let saveActiveTimer = null;

  function enabledPacks() {
    return pState.packs.filter((p) => p.enabled);
  }

  function packById(id) {
    return pState.packs.find((p) => p.id === Number(id));
  }

  function dedupeNiches(packs) {
    const out = [];
    const seen = new Set();
    packs.forEach((p) => {
      (p.niches || []).forEach((n) => {
        const t = String(n || "").trim();
        const k = t.toLowerCase();
        if (t && !seen.has(k)) { seen.add(k); out.push(t); }
      });
    });
    return out;
  }

  function resolveSelection(mode, idSet) {
    const en = enabledPacks();
    if (!en.length) return { mode: "custom", ids: [], niches: [] };
    if (mode === "all_enabled") {
      return { mode: "all_enabled", ids: en.map((p) => p.id), niches: dedupeNiches(en) };
    }
    const valid = Array.from(idSet).map(Number).filter((id) => en.some((p) => p.id === id));
    if (valid.length) {
      return { mode: "selected", ids: valid, niches: dedupeNiches(valid.map(packById).filter(Boolean)) };
    }
    if (pState.packOnlyMode) {
      const first = en[0];
      return { mode: "selected", ids: [first.id], niches: [...first.niches] };
    }
    return { mode: "custom", ids: [], niches: [] };
  }

  function sanitizeRadarAndReset() {
    const en = enabledPacks();
    const enIds = new Set(en.map((p) => p.id));
    pState.radarIds = new Set(Array.from(pState.radarIds).filter((id) => enIds.has(id)));
    pState.resetIds = new Set(Array.from(pState.resetIds).filter((id) => enIds.has(id)));
    pState.schedIds = new Set(Array.from(pState.schedIds).filter((id) => enIds.has(id)));
    if (pState.packOnlyMode && en.length) {
      if (pState.radarMode !== "all_enabled" && pState.radarIds.size === 0) {
        pState.radarMode = "selected";
        pState.radarIds.add(en[0].id);
      }
      if (pState.resetMode !== "all_enabled" && pState.resetIds.size === 0) {
        pState.resetMode = pState.radarMode;
        pState.resetIds = new Set(pState.radarIds);
      }
      if (pState.schedMode === "custom") {
        pState.schedMode = "all_enabled";
      }
    }
  }

  function hydrateActiveFromSetting(raw) {
    const s = String(raw || "").trim();
    const en = enabledPacks();
    pState.radarIds.clear();
    if (s === "all") {
      pState.radarMode = "all_enabled";
    } else if (s) {
      s.split(",").map((x) => Number(x.trim())).filter((n) => Number.isFinite(n) && en.some((p) => p.id === n))
        .forEach((n) => pState.radarIds.add(n));
      pState.radarMode = pState.radarIds.size ? "selected" : "selected";
    } else {
      // Default to first enabled pack (or keep matching current input if any)
      if (en.length) pState.radarIds.add(en[0].id);
      pState.radarMode = "selected";
    }
    pState.resetMode = pState.radarMode;
    pState.resetIds = new Set(pState.radarIds);
    sanitizeRadarAndReset();
  }

  function persistRadarSelection() {
    if (!app) return;
    clearTimeout(saveActiveTimer);
    saveActiveTimer = setTimeout(() => {
      const val = pState.radarMode === "all_enabled" ? "all" : Array.from(pState.radarIds).join(",");
      app.api("/api/packs/settings", {
        method: "PUT",
        body: JSON.stringify({ active_pack_ids: val }),
      }).catch(() => {});
    }, 250);
  }

  function togglePackChip(which, packId) {
    const en = enabledPacks();
    if (!en.length) return;
    const isAll = packId === "all";
    let mode = which === "radar" ? pState.radarMode : (which === "reset" ? pState.resetMode : pState.schedMode);
    let ids = which === "radar" ? pState.radarIds : (which === "reset" ? pState.resetIds : pState.schedIds);

    if (isAll) {
      mode = "all_enabled";
      ids = new Set(en.map((p) => p.id));
    } else {
      const pid = Number(packId);
      if (mode === "all_enabled") {
        // Clicking a specific pack from All Active switches directly to that single pack
        mode = "selected";
        ids = new Set([pid]);
      } else {
        mode = "selected";
        if (ids.has(pid)) {
          ids.delete(pid);
          if (ids.size === 0) {
            if (pState.packOnlyMode || which === "sched") {
              // Switch to All Active instead of leaving empty
              mode = "all_enabled";
              ids = new Set(en.map((p) => p.id));
            } else {
              mode = "custom";
            }
          }
        } else {
          ids.add(pid);
          if (ids.size === en.length && en.length > 1) {
            mode = "all_enabled";
          }
        }
      }
    }

    if (which === "radar") {
      pState.radarMode = mode;
      pState.radarIds = ids;
      renderRadarBar();
      persistRadarSelection();
    } else if (which === "reset") {
      pState.resetMode = mode;
      pState.resetIds = ids;
      renderResetBar();
    } else if (which === "sched") {
      pState.schedMode = mode;
      pState.schedIds = ids;
      renderSchedBar();
    }
  }

  function chipsHtml(mode, idSet, targetKey) {
    const en = enabledPacks();
    if (!en.length) {
      return `<span class="muted-sm">No active packs — click Edit Packs</span>`;
    }
    const allActive = mode === "all_enabled";
    let html = `<button type="button" class="chip pack-chip pack-chip-all${allActive ? " active" : ""}" data-pack-target="${targetKey}" data-pack-id="all" title="Scan all ${en.length} enabled Quick Packs">${allActive ? "✓ " : ""}All Packs (${en.length})</button>`;
    en.forEach((p) => {
      const isSel = allActive || (mode === "selected" && idSet.has(p.id));
      const tip = `${p.name}: ${(p.niches || []).join(", ")}`;
      html += `<button type="button" class="chip pack-chip${isSel ? " active" : ""}" data-pack-target="${targetKey}" data-pack-id="${p.id}" title="${app.esc(tip)}">${isSel && !allActive ? "✓ " : ""}${app.esc(p.name)}</button>`;
    });
    return html;
  }

  function bindChipClicks(container) {
    if (!container) return;
    container.querySelectorAll("[data-pack-target]").forEach((btn) => {
      btn.addEventListener("click", () => togglePackChip(btn.dataset.packTarget, btn.dataset.packId));
    });
  }

  function renderRadarBar() {
    if (!app) return;
    const bar = $("#radarPacksBar");
    if (bar) {
      bar.innerHTML = chipsHtml(pState.radarMode, pState.radarIds, "radar");
      bindChipClicks(bar);
    }
    const badge = $("#packFocusBadge");
    if (badge) {
      badge.textContent = pState.packOnlyMode ? "Packs Only · ON" : "Custom Niches Allowed";
      badge.classList.toggle("pfb-on", pState.packOnlyMode);
      badge.title = pState.packOnlyMode
        ? "All scans only focus on your enabled Quick Packs. Click to manage packs or change mode."
        : "You can scan Quick Packs or type custom niches. Click to manage packs.";
    }
    const inp = $("#roamNiches");
    const hint = $("#roamNichesHint");
    if (inp) {
      const res = resolveSelection(pState.radarMode, pState.radarIds);
      if (res.mode !== "custom") {
        inp.value = res.niches.join(", ");
      }
      inp.readOnly = pState.packOnlyMode;
      inp.classList.toggle("input-pack-locked", pState.packOnlyMode);
      inp.title = pState.packOnlyMode ? "Locked to selected Quick Pack(s). Click Edit Packs to change." : "";
    }
    if (hint) {
      hint.textContent = pState.packOnlyMode ? "(locked to Quick Packs)" : "(comma-separated)";
    }
  }

  function renderResetBar() {
    if (!app) return;
    const bar = $("#resetPacksBar");
    if (bar) {
      bar.innerHTML = chipsHtml(pState.resetMode, pState.resetIds, "reset");
      bindChipClicks(bar);
    }
    const inp = $("#resetScanNiches");
    if (inp) {
      const res = resolveSelection(pState.resetMode, pState.resetIds);
      if (res.mode !== "custom") {
        inp.value = res.niches.join(", ");
      }
      inp.readOnly = pState.packOnlyMode;
      inp.classList.toggle("input-pack-locked", pState.packOnlyMode);
    }
  }

  function renderSchedBar() {
    if (!app) return;
    const modeRow = $("#schedPackModeRow");
    const bar = $("#schedPacksBar");
    const inp = $('#scheduleForm input[name="niches"]');
    if (modeRow) {
      const m = pState.schedMode;
      modeRow.innerHTML = `
        <button type="button" class="chip pack-chip${m === "all_enabled" ? " active" : ""}" data-spm="all_enabled">${m === "all_enabled" ? "✓ " : ""}All Active Packs</button>
        <button type="button" class="chip pack-chip${m === "selected" ? " active" : ""}" data-spm="selected">${m === "selected" ? "✓ " : ""}Pick Specific Packs</button>
        ${!pState.packOnlyMode ? `<button type="button" class="chip pack-chip${m === "custom" ? " active" : ""}" data-spm="custom">${m === "custom" ? "✓ " : ""}Custom Niches</button>` : ""}
      `;
      modeRow.querySelectorAll("[data-spm]").forEach((b) => b.addEventListener("click", () => {
        pState.schedMode = b.dataset.spm;
        if (pState.schedMode === "selected" && pState.schedIds.size === 0 && enabledPacks().length) {
          pState.schedIds.add(enabledPacks()[0].id);
        }
        renderSchedBar();
      }));
    }
    if (bar) {
      const showPicker = pState.schedMode === "selected";
      bar.classList.toggle("hidden", !showPicker);
      if (showPicker) {
        const en = enabledPacks();
        bar.innerHTML = en.map((p) => {
          const isSel = pState.schedIds.has(p.id);
          return `<button type="button" class="chip pack-chip${isSel ? " active" : ""}" data-sp-id="${p.id}">${isSel ? "✓ " : ""}${app.esc(p.name)}</button>`;
        }).join("") || `<span class="muted-sm">No active packs</span>`;
        bar.querySelectorAll("[data-sp-id]").forEach((b) => b.addEventListener("click", () => {
          const pid = Number(b.dataset.spId);
          if (pState.schedIds.has(pid)) {
            if (pState.schedIds.size > 1) pState.schedIds.delete(pid);
          } else {
            pState.schedIds.add(pid);
          }
          renderSchedBar();
        }));
      }
    }
    if (inp) {
      if (pState.schedMode === "all_enabled") {
        inp.value = dedupeNiches(enabledPacks()).join(", ");
        inp.readOnly = true;
        inp.classList.add("input-pack-locked");
      } else if (pState.schedMode === "selected") {
        const res = resolveSelection("selected", pState.schedIds);
        inp.value = res.niches.join(", ");
        inp.readOnly = true;
        inp.classList.add("input-pack-locked");
      } else {
        inp.readOnly = false;
        inp.classList.remove("input-pack-locked");
      }
    }
  }

  function renderSettingsSummary() {
    if (!app) return;
    const listEl = $("#settingsPacksList");
    const statusPill = $("#settingsPackModePill");
    if (statusPill) {
      statusPill.textContent = pState.packOnlyMode ? "Packs-Only ON" : "Custom Allowed";
      statusPill.className = `pill ${pState.packOnlyMode ? "pill-active" : "pill-sig"}`;
    }
    if (!listEl) return;
    listEl.innerHTML = pState.packs.map((p) => `
      <span class="sp-summary-pill${p.enabled ? "" : " is-off"}" title="${app.esc((p.niches || []).join(", "))}">
        <span>${app.esc(p.name)}</span>
        <span class="mono muted-sm">${(p.niches || []).length}</span>
      </span>
    `).join("") || `<span class="muted-sm">No Quick Packs configured.</span>`;
  }

  function renderFilterDropdown() {
    if (!app) return;
    const sel = $('[data-af="quickPack"]');
    if (!sel) return;
    const cur = sel.value;
    sel.innerHTML = `<option value="">All quick packs</option>` + pState.packs.map((p) =>
      `<option value="${p.id}">${app.esc(p.name)}${p.enabled ? "" : " (paused)"} (${(p.niches || []).length})</option>`
    ).join("");
    if (cur && pState.packs.some((p) => String(p.id) === String(cur))) sel.value = cur;
  }

  function renderModalList() {
    if (!app) return;
    const chkOnly = $("#packsModalOnlyChk");
    const chkStrict = $("#packsModalStrictChk");
    if (chkOnly) chkOnly.checked = pState.packOnlyMode;
    if (chkStrict) chkStrict.checked = pState.strictPackMatch;

    const listEl = $("#packsModalList");
    if (!listEl) return;
    const enCount = enabledPacks().length;
    const lbl = $("#packsModalCount");
    if (lbl) lbl.textContent = `${enCount} active of ${pState.packs.length} packs`;

    listEl.innerHTML = pState.packs.map((p) => `
      <div class="pk-item${p.enabled ? "" : " is-disabled"}${pState.editingId === p.id ? " is-editing" : ""}">
        <div class="pk-item-head">
          <label class="checkbox-inline pk-item-title">
            <input type="checkbox" class="pk-toggle" data-pk-toggle="${p.id}" ${p.enabled ? "checked" : ""} />
            <span>${app.esc(p.name)}</span>
            <span class="pill ${p.enabled ? "pill-active" : "pill-muted"}">${p.enabled ? "Active" : "Paused"}</span>
            <span class="muted-sm mono">${(p.niches || []).length} niche${(p.niches || []).length === 1 ? "" : "s"}</span>
          </label>
          <div class="btn-row">
            <button type="button" class="btn btn-secondary btn-xs" data-pk-edit="${p.id}">Edit</button>
            <button type="button" class="btn btn-ghost btn-xs" data-pk-del="${p.id}" style="color:var(--danger);">Delete</button>
          </div>
        </div>
        <div class="pk-item-niches">
          ${(p.niches || []).map((n) => `<span class="pk-niche-tag">${app.esc(n)}</span>`).join("")}
        </div>
      </div>
    `).join("") || `<div class="empty-inline muted-sm">No Quick Packs yet. Add one above.</div>`;

    listEl.querySelectorAll("[data-pk-toggle]").forEach((cb) => cb.addEventListener("change", async () => {
      const pid = Number(cb.dataset.pkToggle);
      try {
        const res = await app.api(`/api/packs/${pid}`, { method: "PUT", body: JSON.stringify({ enabled: cb.checked }) });
        applyPayload(res);
      } catch (err) {
        cb.checked = !cb.checked;
        app.toast(err.message, "error");
      }
    }));

    listEl.querySelectorAll("[data-pk-edit]").forEach((b) => b.addEventListener("click", () => {
      const pk = packById(b.dataset.pkEdit);
      if (!pk) return;
      pState.editingId = pk.id;
      $("#packEditName").value = pk.name;
      $("#packEditNiches").value = (pk.niches || []).join(", ");
      $("#packEditEnabled").checked = !!pk.enabled;
      $("#packEditTitle").textContent = `Editing "${pk.name}"`;
      $("#packEditSubmitBtn").textContent = "Save Changes";
      $("#packEditCancelBtn")?.classList.remove("hidden");
      renderModalList();
      $("#packEditName")?.focus();
    }));

    listEl.querySelectorAll("[data-pk-del]").forEach((b) => b.addEventListener("click", async () => {
      const pk = packById(b.dataset.pkDel);
      if (!pk) return;
      if (!confirm(`Delete Quick Pack "${pk.name}"?`)) return;
      try {
        const res = await app.api(`/api/packs/${pk.id}`, { method: "DELETE" });
        if (pState.editingId === pk.id) clearEditor();
        applyPayload(res);
        app.toast(`Deleted "${pk.name}"`, "success");
      } catch (err) {
        app.toast(err.message, "error");
      }
    }));
  }

  function clearEditor() {
    pState.editingId = null;
    if ($("#packEditName")) $("#packEditName").value = "";
    if ($("#packEditNiches")) $("#packEditNiches").value = "";
    if ($("#packEditEnabled")) $("#packEditEnabled").checked = true;
    if ($("#packEditTitle")) $("#packEditTitle").textContent = "Add New Quick Pack";
    if ($("#packEditSubmitBtn")) $("#packEditSubmitBtn").textContent = "+ Add Pack";
    $("#packEditCancelBtn")?.classList.add("hidden");
  }

  function renderAll() {
    sanitizeRadarAndReset();
    renderRadarBar();
    renderResetBar();
    renderSchedBar();
    renderSettingsSummary();
    renderFilterDropdown();
    if (!$("#packsModalBackdrop")?.classList.contains("hidden")) renderModalList();
    if (app?.state?.view === "schedules") app.renderSchedulesView?.();
  }

  function applyPayload(data) {
    if (!data) return;
    if (Array.isArray(data.packs)) pState.packs = data.packs;
    if (typeof data.pack_only_mode === "boolean") {
      pState.packOnlyMode = data.pack_only_mode;
      if (app?.state?.settings) app.state.settings.pack_only_mode = data.pack_only_mode ? "true" : "false";
    }
    if (typeof data.strict_pack_match === "boolean") {
      pState.strictPackMatch = data.strict_pack_match;
      if (app?.state?.settings) app.state.settings.strict_pack_match = data.strict_pack_match ? "true" : "false";
    }
    if (Array.isArray(data.schedules) && app?.state) {
      app.state.schedules = data.schedules;
    }
    renderAll();
  }

  function openModal() {
    clearEditor();
    renderModalList();
    $("#packsModalBackdrop")?.classList.remove("hidden");
    setTimeout(() => $("#packEditName")?.focus(), 40);
  }

  function schedulePackBadgeHtml(sched) {
    if (!app || !sched) return "";
    const pm = sched.pack_mode || "custom";
    if (pm === "all_enabled") {
      return `<span class="pill pill-active" title="Automatically scans all enabled Quick Packs">🎯 All Active Packs</span>`;
    }
    if (pm === "selected") {
      const names = (sched.pack_ids || []).map((id) => packById(id)).filter((p) => p && p.enabled).map((p) => p.name);
      if (names.length) {
        return `<span class="pill pill-active" title="Linked to Quick Pack(s)">🎯 ${app.esc(names.join(", "))}</span>`;
      }
      return `<span class="pill pill-warn" title="Linked pack paused/removed — will run All Active Packs">🎯 Pack → All Active</span>`;
    }
    if (pState.packOnlyMode) {
      return `<span class="pill pill-warn" title="Packs-Only Mode is ON: scan focuses only on enabled Quick Packs">🎯 Enforced → Quick Packs</span>`;
    }
    return `<span class="pill pill-muted">Custom niches</span>`;
  }

  function leadMatchesPack(lead, packId) {
    const pk = packById(packId);
    if (!pk) return true;
    const sn = String(lead.search_niche || "").trim().toLowerCase();
    const cat = String(lead.category || "").trim().toLowerCase();
    const nm = String(lead.name || "").trim().toLowerCase();
    return (pk.niches || []).some((n) => {
      const nl = String(n || "").trim().toLowerCase();
      if (!nl) return false;
      if (sn === nl || sn.includes(nl) || nl.includes(sn)) return true;
      if (cat.includes(nl)) return true;
      const keyWord = nl.split(/\s+/).find((w) => w.length >= 4 && !["clinic", "center", "centre", "shop", "store", "service", "services", "company", "agency", "firm", "repair", "dealer", "house", "space"].includes(w));
      return keyWord ? (cat.includes(keyWord) || nm.includes(keyWord)) : false;
    });
  }

  function bindEvents() {
    $("#openPacksModalBtn")?.addEventListener("click", openModal);
    $("#packFocusBadge")?.addEventListener("click", openModal);
    $("#resetEditPacksBtn")?.addEventListener("click", openModal);
    $("#schedEditPacksBtn")?.addEventListener("click", openModal);
    $("#settingsEditPacksBtn")?.addEventListener("click", openModal);
    $("#schedulesEditPacksBtn")?.addEventListener("click", openModal);

    $("#packsModalBackdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "packsModalBackdrop") e.target.classList.add("hidden");
    });

    $("#packsModalOnlyChk")?.addEventListener("change", async (e) => {
      try {
        const res = await app.api("/api/packs/settings", { method: "PUT", body: JSON.stringify({ pack_only_mode: e.target.checked }) });
        applyPayload(res);
        app.toast(e.target.checked ? "Packs-Only Mode ON — all scans focus strictly on Quick Packs" : "Custom niches allowed", "success");
      } catch (err) {
        e.target.checked = !e.target.checked;
        app.toast(err.message, "error");
      }
    });

    $("#packsModalStrictChk")?.addEventListener("change", async (e) => {
      try {
        const res = await app.api("/api/packs/settings", { method: "PUT", body: JSON.stringify({ strict_pack_match: e.target.checked }) });
        applyPayload(res);
        app.toast(e.target.checked ? "Strict off-pack & distance filter enabled" : "Strict match filter paused", "success");
      } catch (err) {
        e.target.checked = !e.target.checked;
        app.toast(err.message, "error");
      }
    });

    $("#packEditorForm")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = ($("#packEditName")?.value || "").trim();
      const niches = ($("#packEditNiches")?.value || "").trim();
      const enabled = Boolean($("#packEditEnabled")?.checked);
      if (!name || !niches) { app.toast("Enter a pack name and at least one niche.", "error"); return; }
      try {
        let res;
        if (pState.editingId) {
          res = await app.api(`/api/packs/${pState.editingId}`, { method: "PUT", body: JSON.stringify({ name, niches, enabled }) });
          app.toast(`Updated Quick Pack "${name}"`, "success");
        } else {
          res = await app.api("/api/packs", { method: "POST", body: JSON.stringify({ name, niches, enabled }) });
          // Auto-select newly added enabled pack on radar so it's immediately ready
          if (res.pack?.enabled) {
            pState.radarMode = "selected";
            pState.radarIds = new Set([res.pack.id]);
            persistRadarSelection();
          }
          app.toast(`Added Quick Pack "${name}"`, "success");
        }
        clearEditor();
        applyPayload(res);
      } catch (err) {
        app.toast(err.message, "error");
      }
    });

    $("#packEditCancelBtn")?.addEventListener("click", () => { clearEditor(); renderModalList(); });

    const doSyncSchedules = async () => {
      try {
        const res = await app.api("/api/packs/sync-schedules", { method: "POST", body: JSON.stringify({ pack_mode: "all_enabled" }) });
        applyPayload(res);
        app.toast("All daily schedules now use All Active Quick Packs!", "success");
      } catch (err) { app.toast(err.message, "error"); }
    };
    $("#packsSyncSchedulesBtn")?.addEventListener("click", doSyncSchedules);
    $("#settingsSyncSchedPacksBtn")?.addEventListener("click", doSyncSchedules);

    $("#packsResetDefaultsBtn")?.addEventListener("click", async () => {
      if (!confirm("Reset Quick Packs back to the 7 default packs? Your custom packs will be replaced.")) return;
      try {
        const res = await app.api("/api/packs/reset", { method: "POST" });
        clearEditor();
        applyPayload(res);
        hydrateActiveFromSetting("");
        renderAll();
        app.toast("Restored 7 default Quick Packs", "success");
      } catch (err) { app.toast(err.message, "error"); }
    });

    // If user manually types in #roamNiches while Packs-Only Mode is OFF, clear active pack highlight
    $("#roamNiches")?.addEventListener("input", () => {
      if (!pState.packOnlyMode && pState.radarMode !== "custom") {
        pState.radarMode = "custom";
        pState.radarIds.clear();
        const bar = $("#radarPacksBar");
        if (bar) { bar.innerHTML = chipsHtml("custom", new Set(), "radar"); bindChipClicks(bar); }
      }
    });
  }

  window.MapScoutPacks = {
    state: pState,
    init(bridge) {
      app = bridge;
      bindEvents();
    },
    onBootstrap(data) {
      if (Array.isArray(data.quick_packs)) {
        pState.packs = data.quick_packs;
        const s = data.settings || {};
        pState.packOnlyMode = s.pack_only_mode !== "false";
        pState.strictPackMatch = s.strict_pack_match !== "false";
        hydrateActiveFromSetting(s.active_pack_ids || "");
      } else {
        // Graceful fallback if the page reloads while a prior scan keeps the old server process alive
        pState.packs = [
          { id: 1, name: "Healthcare", niches: ["Dental clinic", "Physiotherapy clinic", "Diagnostic center"], enabled: true },
          { id: 2, name: "Salons & Gyms", niches: ["Beauty salon", "Gym", "Spa"], enabled: true },
          { id: 3, name: "Restaurants", niches: ["Restaurant", "Cafe", "Bakery"], enabled: true },
          { id: 4, name: "Property & Living", niches: ["Property dealer", "Real estate builder", "Flats for rent", "PG accommodation", "Co-living space", "House construction"], enabled: true },
          { id: 5, name: "B2B & Property", niches: ["Real estate agency", "Chartered accountant", "Law firm"], enabled: true },
          { id: 6, name: "Industrial", niches: ["Logistics company", "Packaging manufacturer", "Printing press"], enabled: true },
          { id: 7, name: "Home & Auto", niches: ["Car repair garage", "AC repair", "Interior designer"], enabled: true },
        ];
        pState.packOnlyMode = false;
        pState.strictPackMatch = false;
        hydrateActiveFromSetting("");
      }
      renderAll();
    },
    onSSEUpdate(data) {
      applyPayload(data);
    },
    openModal,
    syncResetModalFromRadar() {
      pState.resetMode = pState.radarMode;
      pState.resetIds = new Set(pState.radarIds);
      renderResetBar();
    },
    getRadarScanSelection() {
      const res = resolveSelection(pState.radarMode, pState.radarIds);
      return {
        niches: ($("#roamNiches")?.value || "").trim(),
        pack_mode: res.mode,
        pack_ids: res.mode === "selected" ? res.ids : [],
      };
    },
    getResetScanSelection() {
      const res = resolveSelection(pState.resetMode, pState.resetIds);
      return {
        niches: ($("#resetScanNiches")?.value || "").trim(),
        pack_mode: res.mode,
        pack_ids: res.mode === "selected" ? res.ids : [],
      };
    },
    loadScheduleIntoModal(sched) {
      if (sched) {
        pState.schedMode = sched.pack_mode || (pState.packOnlyMode ? "all_enabled" : "custom");
        pState.schedIds = new Set((sched.pack_ids || []).map(Number));
        if (pState.schedMode === "selected" && pState.schedIds.size === 0) pState.schedMode = "all_enabled";
      } else {
        pState.schedMode = "all_enabled";
        pState.schedIds = new Set();
      }
      renderSchedBar();
    },
    getScheduleSelection() {
      return {
        pack_mode: pState.schedMode,
        pack_ids: pState.schedMode === "selected" ? Array.from(pState.schedIds) : [],
      };
    },
    schedulePackBadgeHtml,
    leadMatchesPack,
    packById,
    renderFilterDropdown,
  };
})();
