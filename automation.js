/* MapScout AI — Automation Hub (v30): email campaigns, drip sequences, auto-pilot rules */

(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

  let app = null;

  const st = {
    tab: "campaigns",
    loaded: false,
    overview: null,
    templates: [],
    campaigns: [],
    sequences: [],
    rules: [],
    rulesMeta: { kinds: {}, presets: {} },
    outbox: [],
    outboxCounts: {},
    outboxFilter: "",
    enrollments: [],
    seqStepN: 0,
  };

  const STAGES = ["new", "qualified", "contacted", "replied", "won", "ignored"];
  const CHANNELS = ["smtp", "telegram", "slack", "discord", "custom_webhook"];

  function esc(s) {
    return app ? app.esc(s) : String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function toast(msg, type) {
    if (app && app.toast) app.toast(msg, type);
    else alert(msg);
  }

  function fmtDT(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      if (isNaN(d.getTime())) return String(iso).slice(0, 16).replace("T", " ");
      return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    } catch {
      return String(iso).slice(0, 16).replace("T", " ");
    }
  }

  function statusBadge(status) {
    const map = {
      draft: ["#64748b", "Draft"],
      queued: ["#f59e0b", "Queued"],
      sent: ["#22c55e", "Sent"],
      failed: ["#ef4444", "Failed"],
      cancelled: ["#475569", "Cancelled"],
      running: ["#06b6d4", "Running"],
    };
    const [color, label] = map[status] || ["#64748b", status || "?"];
    return `<span class="pill pill-sm" style="color:${color};border-color:${color}55;background:${color}14">${esc(label)}</span>`;
  }

  async function api(path, opts = {}) {
    return app.api(path, opts);
  }

  // ---------------------------------------------------------------------------
  // Data loading

  async function loadOverview() {
    try {
      const d = await api("/api/automation/overview");
      st.overview = d;
      st.outboxCounts = d.outbox || {};
      const send = d.send || {};
      const smtpPill = $("#autoSmtpPill");
      const sendPill = $("#autoSendPill");
      if (smtpPill) {
        smtpPill.textContent = send.smtp_configured ? "SMTP: ✓ configured" : "SMTP: not configured";
        smtpPill.style.color = send.smtp_configured ? "#22c55e" : "#f59e0b";
      }
      if (sendPill) {
        sendPill.textContent = `Auto-send: ${send.auto_send ? "ON" : "OFF (manual)"}`;
        sendPill.style.color = send.auto_send ? "#22c55e" : "#94a3b8";
      }
      const pending = (d.outbox.draft || 0) + (d.outbox.queued || 0);
      const navBadge = $("#navAutoCount");
      if (navBadge) {
        navBadge.textContent = String(pending);
        navBadge.classList.toggle("hidden", pending === 0);
      }
      const oc = $("#autoOutboxCount");
      if (oc) oc.textContent = String(pending);
      const kd = $("#autoKpiDrafts"), kq = $("#autoKpiQueued"), ks = $("#autoKpiSent"), kr = $("#autoKpiRate");
      if (kd) kd.textContent = String(d.outbox.draft || 0);
      if (kq) kq.textContent = String(d.outbox.queued || 0);
      if (ks) ks.textContent = String(d.outbox.sent || 0);
      if (kr) kr.textContent = String(d.outbox.sent_last_hour || 0);
      renderLog(d.log || []);
    } catch (err) {
      toast(`Automation overview failed: ${err.message}`, "error");
    }
  }

  function renderLog(log) {
    const box = $("#autoLogList");
    if (!box) return;
    if (!log.length) {
      box.innerHTML = '<div class="empty-cell">No automation activity yet.</div>';
      return;
    }
    box.innerHTML = log
      .map(
        (e) =>
          `<div class="log-row"><span class="pill pill-sm">${esc(e.kind)}</span> <span class="muted-sm mono">${esc(fmtDT(e.created_at))}</span> — ${esc(e.message)}</div>`
      )
      .join("");
  }

  async function loadTemplates() {
    const d = await api("/api/automation/templates");
    st.templates = d.templates || [];
    fillTemplateSelects();
  }

  function fillTemplateSelects() {
    const opts = st.templates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("");
    const sel = $("#acTemplate");
    if (sel) sel.innerHTML = opts || '<option value="">No templates yet</option>';
    $$(".as-step-template").forEach((s) => {
      const cur = s.value;
      s.innerHTML = opts;
      if (cur) s.value = cur;
    });
    const en = $("#enrollSeq");
    if (en) {
      const cur = en.value;
      en.innerHTML = st.sequences.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
      if (cur) en.value = cur;
    }
  }

  async function loadCampaigns() {
    const d = await api("/api/automation/campaigns");
    st.campaigns = d.campaigns || [];
    renderCampaigns();
  }

  async function loadSequences() {
    const d = await api("/api/automation/sequences");
    st.sequences = d.sequences || [];
    if (d.templates && d.templates.length) st.templates = d.templates;
    renderSequences();
    fillTemplateSelects();
  }

  async function loadRules() {
    const d = await api("/api/automation/rules");
    st.rules = d.rules || [];
    st.rulesMeta = { kinds: d.kinds || {}, presets: d.presets || {} };
    fillRuleKindSelect();
    renderRules();
  }

  async function loadOutbox() {
    const q = st.outboxFilter ? `?status=${encodeURIComponent(st.outboxFilter)}&limit=100` : "?limit=100";
    const d = await api(`/api/automation/outbox${q}`);
    st.outbox = d.items || [];
    st.outboxCounts = d.counts || st.outboxCounts;
    renderOutbox();
  }

  async function loadEnrollments() {
    const d = await api("/api/automation/enrollments?limit=100");
    st.enrollments = d.enrollments || [];
    renderEnrollments();
  }

  // ---------------------------------------------------------------------------
  // Preset / select helpers

  function presetOptions(selected) {
    const presets = (st.overview && st.overview.audience_presets) || (st.rulesMeta && st.rulesMeta.presets) || {};
    const keys = Object.keys(presets).length ? Object.keys(presets) : ["all", "no_website", "weak_website", "saas", "automation", "hot", "pitch_ready", "qualified", "uncontacted", "contacted", "high_score"];
    return keys.map((k) => `<option value="${esc(k)}"${k === selected ? " selected" : ""}>${esc(presets[k] || k)}</option>`).join("");
  }

  function fillPresetSelects() {
    const a = $("#acPreset");
    if (a) a.innerHTML = presetOptions("pitch_ready");
    const e = $("#enrollPreset");
    if (e) e.innerHTML = presetOptions("uncontacted");
  }

  // ---------------------------------------------------------------------------
  // Campaigns

  function renderCampaigns() {
    const body = $("#campaignsBody");
    if (!body) return;
    if (!st.campaigns.length) {
      body.innerHTML = '<tr><td colspan="8"><div class="empty-cell">No campaigns yet — create one above.</div></td></tr>';
      return;
    }
    body.innerHTML = st.campaigns
      .map((c) => {
        const counts = c.outbox_counts || {};
        const aud = c.audience || {};
        const audLabel = aud.lead_ids && aud.lead_ids.length ? `${aud.lead_ids.length} picked leads` : (aud.preset || "all");
        return `<tr>
          <td><strong>${esc(c.name)}</strong></td>
          <td class="muted-sm">${esc(audLabel)}</td>
          <td>${c.send_mode === "auto" ? '<span class="pill pill-sm" style="color:#22c55e;border-color:#22c55e55;background:#22c55e14">auto</span>' : '<span class="pill pill-sm">draft</span>'}</td>
          <td>${statusBadge(c.status)}</td>
          <td class="mono">${counts.draft || 0}</td>
          <td class="mono">${counts.queued || 0}</td>
          <td class="mono">${counts.sent || 0}</td>
          <td class="row-actions">
            <button type="button" class="btn-ghost-xs accent" data-auto-gen="${c.id}">Generate drafts</button>
            <button type="button" class="btn-ghost-xs" data-auto-rel="${c.id}">Queue all</button>
            <button type="button" class="btn-ghost-xs" data-auto-del-camp="${c.id}">Delete</button>
          </td>
        </tr>`;
      })
      .join("");

    body.onclick = async (e) => {
      const gen = e.target.closest("[data-auto-gen]");
      const rel = e.target.closest("[data-auto-rel]");
      const del = e.target.closest("[data-auto-del-camp]");
      try {
        if (gen) {
          gen.disabled = true;
          const r = await api(`/api/automation/campaigns/${gen.dataset.autoGen}/generate`, { method: "POST", body: JSON.stringify({}) });
          toast(`Generated ${r.created} personalized email(s) · ${r.skipped} skipped (no valid email).`, r.created ? "success" : "info");
          await Promise.all([loadCampaigns(), loadOutbox(), loadOverview()]);
        } else if (rel) {
          const r = await api(`/api/automation/campaigns/${rel.dataset.autoRel}/release`, { method: "POST", body: JSON.stringify({}) });
          toast(`Queued ${r.queued} email(s) for sending.`, "success");
          await Promise.all([loadCampaigns(), loadOutbox(), loadOverview()]);
        } else if (del) {
          if (!confirm("Delete this campaign? Pending drafts/queued mail will be cancelled.")) return;
          await api(`/api/automation/campaigns/${del.dataset.autoDelCamp}`, { method: "DELETE" });
          toast("Campaign deleted", "success");
          await Promise.all([loadCampaigns(), loadOutbox(), loadOverview()]);
        }
      } catch (err) {
        toast(err.message, "error");
        if (gen) gen.disabled = false;
      }
    };
  }

  // ---------------------------------------------------------------------------
  // Sequences

  function stepRowHtml(step) {
    const i = st.seqStepN++;
    return `<div class="form-row-2 as-step-row" data-step-row="${i}" style="align-items:end;">
      <label class="form-field"><span>Delay (days${i === 0 ? " — first step, use 0" : ""})</span>
        <input type="number" class="as-step-delay" value="${i === 0 ? 0 : 3}" min="0" max="365" />
      </label>
      <label class="form-field"><span>Template</span>
        <select class="as-step-template">${st.templates.map((t) => `<option value="${t.id}">${esc(t.name)}</option>`).join("")}</select>
      </label>
      <button type="button" class="btn-ghost-xs" data-remove-step="${i}">✕</button>
    </div>`;
  }

  function renderSequences() {
    const stepsBox = $("#asSteps");
    if (stepsBox && !stepsBox.children.length) {
      stepsBox.innerHTML = stepRowHtml({}) + stepRowHtml({});
    }
    const grid = $("#seqGrid");
    if (!grid) return;
    if (!st.sequences.length) {
      grid.innerHTML = '<div class="empty-cell">No sequences yet.</div>';
      return;
    }
    grid.innerHTML = st.sequences
      .map((s) => {
        const steps = (s.steps || [])
          .map((x) => `<span class="pill pill-sm">day ${Number(x.delay_days) || 0}</span>`)
          .join(" ");
        return `<div class="tpl-card">
          <div class="tpl-card-head">
            <strong>${esc(s.name)}</strong>
            <span class="pill pill-sm" style="color:${s.active ? "#22c55e" : "#94a3b8"};border-color:${s.active ? "#22c55e55" : "#94a3b855"}">${s.active ? "active" : "paused"}</span>
          </div>
          <div class="muted-sm">${esc(s.description || "")}</div>
          <div class="tpl-card-body">${steps}</div>
          <div class="muted-sm">Enrolled: <strong>${s.enrolled || 0}</strong> active · ${s.completed || 0} done</div>
          <div class="tpl-card-actions">
            <button type="button" class="btn-ghost-xs accent" data-seq-toggle="${s.id}" data-active="${s.active ? 1 : 0}">${s.active ? "Pause" : "Activate"}</button>
            <button type="button" class="btn-ghost-xs" data-seq-del="${s.id}">Delete</button>
          </div>
        </div>`;
      })
      .join("");

    grid.onclick = async (e) => {
      const tg = e.target.closest("[data-seq-toggle]");
      const del = e.target.closest("[data-seq-del]");
      try {
        if (tg) {
          const active = tg.dataset.active === "1" ? false : true;
          await api(`/api/automation/sequences/${tg.dataset.seqToggle}`, { method: "PUT", body: JSON.stringify({ active }) });
          toast(active ? "Sequence activated" : "Sequence paused", "success");
          await loadSequences();
        } else if (del) {
          if (!confirm("Delete this sequence and all its enrollments?")) return;
          await api(`/api/automation/sequences/${del.dataset.seqDel}`, { method: "DELETE" });
          toast("Sequence deleted", "success");
          await loadSequences();
        }
      } catch (err) {
        toast(err.message, "error");
      }
    };
  }

  function renderEnrollments() {
    const body = $("#enrollBody");
    if (!body) return;
    if (!st.enrollments.length) {
      body.innerHTML = '<tr><td colspan="5"><div class="empty-cell">No enrollments yet.</div></td></tr>';
      return;
    }
    body.innerHTML = st.enrollments
      .map(
        (e) => `<tr>
          <td>${esc(e.sequence_name || `#${e.sequence_id}`)}</td>
          <td>${esc(e.lead_name || `#${e.lead_id}`)}</td>
          <td class="mono">${Number(e.current_step || 0) + 1}</td>
          <td class="muted-sm mono">${esc(fmtDT(e.next_due_at))}</td>
          <td>${statusBadge(e.status === "done" ? "sent" : e.status === "active" ? "queued" : "draft").replace("Sent", "done").replace("Queued", "active").replace("Draft", "paused")}</td>
        </tr>`
      )
      .join("");
  }

  // ---------------------------------------------------------------------------
  // Rules

  function fillRuleKindSelect() {
    const sel = $("#arKind");
    if (!sel) return;
    const kinds = st.rulesMeta.kinds || {};
    sel.innerHTML = Object.entries(kinds)
      .map(([k, label]) => `<option value="${esc(k)}">${esc(k)} — ${esc(label)}</option>`)
      .join("");
    renderRuleConfigForm();
  }

  function renderRuleConfigForm() {
    const kind = $("#arKind")?.value || "auto_stage";
    const box = $("#arConfig");
    if (!box) return;
    const presetSel = (id, val) =>
      `<label class="form-field"><span>Audience preset</span><select id="${id}">${presetOptions(val)}</select></label>`;
    const stageChecks = (name, selected) =>
      `<div class="form-field"><span>${name}</span><div class="auto-check-row">${STAGES.map(
        (s) => `<label class="auto-check"><input type="checkbox" data-stage-check="${s}" ${selected.includes(s) ? "checked" : ""}/> ${s}</label>`
      ).join("")}</div></div>`;
    const chanChecks = (selected) =>
      `<div class="form-field"><span>Alert channels</span><div class="auto-check-row">${CHANNELS.map(
        (c) => `<label class="auto-check"><input type="checkbox" data-chan-check="${c}" ${selected.includes(c) ? "checked" : ""}/> ${c}</label>`
      ).join("")}</div></div>`;

    if (kind === "auto_stage") {
      box.innerHTML = `<div class="form-row-2">
        <label class="form-field"><span>Min score</span><input type="number" id="arMinScore" value="75" min="0" max="100"/></label>
        <label class="form-field"><span>Move to stage</span><select id="arToStage">${STAGES.map((s) => `<option value="${s}"${s === "qualified" ? " selected" : ""}>${s}</option>`).join("")}</select></label>
      </div>${stageChecks("Only from stages", ["new"])}`;
    } else if (kind === "auto_tag") {
      box.innerHTML = `<div class="form-row-2">${presetSel("arPreset", "no_website")}
        <label class="form-field"><span>Tag to add</span><input type="text" id="arTag" value="needs-website"/></label></div>`;
    } else if (kind === "stale_reminder") {
      box.innerHTML = `<div class="form-row-2">
        <label class="form-field"><span>Stage</span><select id="arStage">${STAGES.map((s) => `<option value="${s}"${s === "contacted" ? " selected" : ""}>${s}</option>`).join("")}</select></label>
        <label class="form-field"><span>Quiet days</span><input type="number" id="arIdleDays" value="7" min="1" max="365"/></label>
      </div>`;
    } else if (kind === "hot_alert") {
      box.innerHTML = `<div class="form-row-2">
        <label class="form-field"><span>Min score</span><input type="number" id="arMinScore" value="75" min="0" max="100"/></label>
      </div>${chanChecks(["smtp"])}`;
    } else if (kind === "auto_enroll") {
      box.innerHTML = `<div class="form-row-2">${presetSel("arPreset", "uncontacted")}
        <label class="form-field"><span>Sequence</span><select id="arSeq">${st.sequences.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("")}</select></label>
      </div>`;
    } else if (kind === "auto_export") {
      box.innerHTML = `<div class="form-row-2">${presetSel("arPreset", "all")}
        <label class="form-field"><span>Format</span><select id="arFormat"><option value="csv">CSV</option><option value="xlsx">Excel</option></select></label>
      </div>`;
    } else {
      box.innerHTML = "";
    }
  }

  function collectRuleConfig() {
    const kind = $("#arKind")?.value || "auto_stage";
    const cfg = {};
    if (kind === "auto_stage") {
      cfg.min_score = Number($("#arMinScore")?.value || 75);
      cfg.to_stage = $("#arToStage")?.value || "qualified";
      cfg.from_stages = $$("[data-stage-check]").filter((c) => c.checked).map((c) => c.dataset.stageCheck);
    } else if (kind === "auto_tag") {
      cfg.preset = $("#arPreset")?.value || "no_website";
      cfg.tag = ($("#arTag")?.value || "auto-tag").trim();
    } else if (kind === "stale_reminder") {
      cfg.stage = $("#arStage")?.value || "contacted";
      cfg.idle_days = Number($("#arIdleDays")?.value || 7);
    } else if (kind === "hot_alert") {
      cfg.min_score = Number($("#arMinScore")?.value || 75);
      cfg.channels = $$("[data-chan-check]").filter((c) => c.checked).map((c) => c.dataset.chanCheck);
    } else if (kind === "auto_enroll") {
      cfg.preset = $("#arPreset")?.value || "uncontacted";
      cfg.sequence_id = Number($("#arSeq")?.value || 0);
    } else if (kind === "auto_export") {
      cfg.preset = $("#arPreset")?.value || "all";
      cfg.format = $("#arFormat")?.value || "csv";
    }
    return cfg;
  }

  function renderRules() {
    const body = $("#rulesBody");
    if (!body) return;
    if (!st.rules.length) {
      body.innerHTML = '<tr><td colspan="7"><div class="empty-cell">No rules yet.</div></td></tr>';
      return;
    }
    body.innerHTML = st.rules
      .map(
        (r) => `<tr>
          <td><strong>${esc(r.name)}</strong></td>
          <td><span class="pill pill-sm">${esc(r.kind)}</span></td>
          <td class="mono">${Number(r.interval_minutes || 60)}m</td>
          <td class="muted-sm mono">${esc(fmtDT(r.last_run_at))}</td>
          <td class="muted-sm">${esc(r.last_summary || "—")}</td>
          <td><input type="checkbox" data-rule-toggle="${r.id}" ${r.enabled ? "checked" : ""}/></td>
          <td class="row-actions">
            <button type="button" class="btn-ghost-xs accent" data-rule-run="${r.id}">Run now</button>
            <button type="button" class="btn-ghost-xs" data-rule-del="${r.id}">Delete</button>
          </td>
        </tr>`
      )
      .join("");

    body.onchange = async (e) => {
      const tg = e.target.closest("[data-rule-toggle]");
      if (!tg) return;
      try {
        await api(`/api/automation/rules/${tg.dataset.ruleToggle}`, { method: "PUT", body: JSON.stringify({ enabled: tg.checked }) });
        toast(tg.checked ? "Rule enabled" : "Rule disabled", "success");
        await loadRules();
      } catch (err) {
        toast(err.message, "error");
      }
    };

    body.onclick = async (e) => {
      const run = e.target.closest("[data-rule-run]");
      const del = e.target.closest("[data-rule-del]");
      try {
        if (run) {
          run.disabled = true;
          const r = await api(`/api/automation/rules/${run.dataset.ruleRun}/run`, { method: "POST", body: JSON.stringify({}) });
          toast(r.summary || "Rule ran", "success");
          await Promise.all([loadRules(), loadOutbox(), loadOverview()]);
        } else if (del) {
          if (!confirm("Delete this rule?")) return;
          await api(`/api/automation/rules/${del.dataset.ruleDel}`, { method: "DELETE" });
          toast("Rule deleted", "success");
          await loadRules();
        }
      } catch (err) {
        toast(err.message, "error");
        if (run) run.disabled = false;
      }
    };
  }

  // ---------------------------------------------------------------------------
  // Outbox

  function renderOutbox() {
    const body = $("#outboxBody");
    if (!body) return;
    if (!st.outbox.length) {
      body.innerHTML = '<tr><td colspan="7"><div class="empty-cell">Outbox is empty. Generate campaign drafts or enroll leads in a sequence.</div></td></tr>';
      return;
    }
    body.innerHTML = st.outbox
      .map(
        (o) => `<tr>
          <td class="mono">${o.id}</td>
          <td class="mono" style="font-size:11.5px;">${esc(o.to_email)}</td>
          <td title="${esc(o.subject)}">${esc(String(o.subject || "").slice(0, 60))}${(o.subject || "").length > 60 ? "…" : ""}${o.error ? ` <span style="color:#ef4444;" title="${esc(o.error)}">⚠</span>` : ""}</td>
          <td>${statusBadge(o.status)}</td>
          <td class="muted-sm mono">${esc(fmtDT(o.scheduled_at))}</td>
          <td class="muted-sm mono">${esc(fmtDT(o.sent_at))}</td>
          <td class="row-actions">
            ${o.status !== "sent" && o.status !== "cancelled" ? `<button type="button" class="btn-ghost-xs accent" data-ob-send="${o.id}">Send now</button>` : ""}
            ${o.status === "draft" || o.status === "queued" || o.status === "failed" ? `<button type="button" class="btn-ghost-xs" data-ob-cancel="${o.id}">Cancel</button>` : ""}
          </td>
        </tr>`
      )
      .join("");

    body.onclick = async (e) => {
      const send = e.target.closest("[data-ob-send]");
      const cancel = e.target.closest("[data-ob-cancel]");
      try {
        if (send) {
          send.disabled = true;
          const r = await api(`/api/automation/outbox/${send.dataset.obSend}/send`, { method: "POST", body: JSON.stringify({}) });
          if (r.sent) toast("Email sent ✓", "success");
          else toast(`Send failed: ${r.error || "unknown error"}`, "error");
          await Promise.all([loadOutbox(), loadOverview()]);
        } else if (cancel) {
          await api(`/api/automation/outbox/${cancel.dataset.obCancel}/cancel`, { method: "POST", body: JSON.stringify({}) });
          toast("Item cancelled", "success");
          await loadOutbox();
          await loadOverview();
        }
      } catch (err) {
        toast(err.message, "error");
        if (send) send.disabled = false;
      }
    };
  }

  // ---------------------------------------------------------------------------
  // Tabs & wiring

  function showTab(tab) {
    st.tab = tab;
    $$("#autoSubTabs .tab-btn").forEach((b) => b.classList.toggle("active", b.dataset.atab === tab));
    $("#autoPaneCampaigns")?.classList.toggle("hidden", tab !== "campaigns");
    $("#autoPaneSequences")?.classList.toggle("hidden", tab !== "sequences");
    $("#autoPaneRules")?.classList.toggle("hidden", tab !== "rules");
    $("#autoPaneOutbox")?.classList.toggle("hidden", tab !== "outbox");
  }

  function bindEvents() {
    $("#autoSubTabs")?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-atab]");
      if (b) showTab(b.dataset.atab);
    });

    $("#btnAutoTick")?.addEventListener("click", async () => {
      const b = $("#btnAutoTick");
      b.disabled = true;
      try {
        const r = await api("/api/automation/engine/tick", { method: "POST", body: JSON.stringify({}) });
        toast(`Engine ran: ${r.sent || 0} sent, ${r.steps || 0} step(s), ${r.rules || 0} rule(s).`, "success");
        await Promise.all([loadOutbox(), loadOverview(), loadCampaigns()]);
      } catch (err) {
        toast(err.message, "error");
      }
      b.disabled = false;
    });

    // ---- Campaign form
    $("#btnToggleCampaignForm")?.addEventListener("click", () => $("#campaignForm")?.classList.toggle("hidden"));
    $("#btnRefreshCampaigns")?.addEventListener("click", loadCampaigns);
    $("#btnCreateCampaign")?.addEventListener("click", async () => {
      try {
        const name = $("#acName").value.trim();
        if (!name) return toast("Campaign name is required", "error");
        const body = {
          name,
          template_id: Number($("#acTemplate").value || 0),
          audience: {
            preset: $("#acPreset").value || "all",
            city: $("#acCity").value.trim(),
          },
          subject_override: $("#acSubject").value,
          body_override: $("#acBody").value,
          send_mode: $("#acMode").value === "auto" ? "auto" : "draft",
        };
        await api("/api/automation/campaigns", { method: "POST", body: JSON.stringify(body) });
        toast("Campaign created — use “Generate drafts” to fill the outbox.", "success");
        $("#acName").value = "";
        await loadCampaigns();
        showTab("campaigns");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // ---- Sequence form
    $("#btnToggleSeqForm")?.addEventListener("click", () => $("#seqForm")?.classList.toggle("hidden"));
    $("#btnRefreshSeqs")?.addEventListener("click", loadSequences);
    $("#btnAddStep")?.addEventListener("click", () => {
      $("#asSteps")?.insertAdjacentHTML("beforeend", stepRowHtml({}));
    });
    $("#asSteps")?.addEventListener("click", (e) => {
      const rm = e.target.closest("[data-remove-step]");
      if (rm) {
        const row = rm.closest(".as-step-row");
        if ($$(".as-step-row").length > 1) row.remove();
        else toast("A sequence needs at least one step", "info");
      }
    });
    $("#btnCreateSequence")?.addEventListener("click", async () => {
      try {
        const name = $("#asName").value.trim();
        if (!name) return toast("Sequence name is required", "error");
        const steps = $$(".as-step-row").map((row) => ({
          delay_days: Number(row.querySelector(".as-step-delay").value || 0),
          template_id: Number(row.querySelector(".as-step-template").value || 0),
        }));
        if (!steps.length) return toast("Add at least one step", "error");
        await api("/api/automation/sequences", {
          method: "POST",
          body: JSON.stringify({ name, description: $("#asDesc").value.trim(), steps, active: true }),
        });
        toast("Sequence created", "success");
        $("#asName").value = "";
        $("#asDesc").value = "";
        await loadSequences();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // ---- Enroll
    $("#btnRefreshEnroll")?.addEventListener("click", loadEnrollments);
    $("#btnEnroll")?.addEventListener("click", async () => {
      try {
        const seqId = Number($("#enrollSeq").value || 0);
        if (!seqId) return toast("Pick a sequence first", "error");
        const idsRaw = ($("#enrollIds").value || "").trim();
        let body;
        if (idsRaw) {
          const lead_ids = idsRaw.split(/[\s,]+/).map((x) => parseInt(x, 10)).filter((x) => Number.isFinite(x));
          if (!lead_ids.length) return toast("No valid lead IDs found", "error");
          body = { lead_ids };
        } else {
          body = { audience: { preset: $("#enrollPreset").value || "uncontacted" } };
        }
        const r = await api(`/api/automation/sequences/${seqId}/enroll`, { method: "POST", body: JSON.stringify(body) });
        toast(`Enrolled ${r.enrolled} lead(s).`, r.enrolled ? "success" : "info");
        $("#enrollIds").value = "";
        await Promise.all([loadEnrollments(), loadSequences()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // ---- Rules
    $("#btnToggleRuleForm")?.addEventListener("click", () => $("#ruleForm")?.classList.toggle("hidden"));
    $("#btnRefreshRules")?.addEventListener("click", loadRules);
    $("#arKind")?.addEventListener("change", renderRuleConfigForm);
    $("#btnCreateRule")?.addEventListener("click", async () => {
      try {
        const kind = $("#arKind").value;
        const name = $("#arName").value.trim();
        if (!name) return toast("Rule name is required", "error");
        const body = {
          kind,
          name,
          config: collectRuleConfig(),
          interval_minutes: Number($("#arInterval").value || 60),
          enabled: $("#arEnabled").value === "1",
        };
        await api("/api/automation/rules", { method: "POST", body: JSON.stringify(body) });
        toast("Rule created", "success");
        $("#arName").value = "";
        await loadRules();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // ---- Outbox
    $("#outboxStatusFilter")?.addEventListener("change", (e) => {
      st.outboxFilter = e.target.value;
      loadOutbox();
    });
    $("#btnRefreshOutbox")?.addEventListener("click", loadOutbox);
    $("#btnReleaseAll")?.addEventListener("click", async () => {
      try {
        const r = await api("/api/automation/outbox/release", { method: "POST", body: JSON.stringify({ status: "draft" }) });
        toast(`Queued ${r.queued} draft(s) for sending.`, r.queued ? "success" : "info");
        await Promise.all([loadOutbox(), loadOverview()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("#btnSendTest")?.addEventListener("click", async () => {
      const b = $("#btnSendTest");
      b.disabled = true;
      try {
        const r = await api("/api/automation/outbox/test", {
          method: "POST",
          body: JSON.stringify({
            to: $("#testEmailTo").value.trim(),
            subject: $("#testEmailSubject").value,
            body: $("#testEmailBody").value,
          }),
        });
        if (r.ok) toast("Test email sent ✓", "success");
        else toast(`Test failed: ${r.error || "unknown error"}`, "error");
      } catch (err) {
        toast(err.message, "error");
      }
      b.disabled = false;
    });
  }

  async function refreshAll() {
    await loadOverview();
    await Promise.all([loadTemplates(), loadCampaigns(), loadSequences(), loadRules(), loadOutbox(), loadEnrollments()]);
    fillPresetSelects();
    renderRuleConfigForm();
    st.loaded = true;
  }

  // ---------------------------------------------------------------------------
  // Module API

  window.MapScoutAutomation = {
    init(appBridge) {
      app = appBridge;
      bindEvents();
    },
    onBootstrap() {
      loadOverview().then(fillPresetSelects);
    },
    onViewSwitch(view) {
      if (view === "automations") {
        showTab(st.tab);
        if (!st.loaded) refreshAll().catch((err) => toast(err.message, "error"));
        else {
          loadOverview();
          if (st.tab === "outbox") loadOutbox();
          if (st.tab === "campaigns") loadCampaigns();
          if (st.tab === "rules") loadRules();
          if (st.tab === "sequences") { loadSequences(); loadEnrollments(); }
        }
      }
    },
  };
})();
