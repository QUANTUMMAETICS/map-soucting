/* Interactive Satellite Doppler Radar Map for MapScout AI */

window.MapScoutMap = (function () {
  let map = null;
  let containerEl = null;
  let satLayer = null;
  let labelLayer = null;
  let streetLayer = null;
  let pinLayer = null;
  let sectorLayer = null;
  let zoneLabelLayer = null;
  let areaFocusLayer = null;
  let targetMarker = null;

  let heatCanvas = null;
  let heatCtx = null;
  let sweepCanvas = null;
  let sweepCtx = null;
  let hudCoordEl = null;
  let hudSweepEl = null;
  let hudFocusEl = null;
  let hudFocusTextEl = null;
  let scaleTitleEl = null;
  let probeEl = null;
  let probeDotEl = null;
  let probeTextEl = null;
  let lastIntensityBuf = null;
  let lastBufW = 0;
  let lastBufH = 0;

  let markersById = new Map();
  let sectorShapesByKey = new Map();
  let sectorDataByKey = new Map();
  let allLeads = [];
  let visibleLeads = [];
  let areaSummaries = [];
  let focusedLeadIds = null;
  let currentFilter = "all";
  let onSelectLead = () => {};
  let onTargetPicked = null;
  let onSweepHit = null;
  let onAreaPicked = null;
  let onFocusCleared = null;

  let showHeat = true;
  let showSweep = true;
  let showZones = true;
  let heatMode = "need"; // need | web | saas | auto | urgent | volume

  const HEAT_MODES = {
    need:   { title: "NEED",  label: "Work Need" },
    web:    { title: "WEB",   label: "Web Build" },
    saas:   { title: "SAAS",  label: "SaaS Need" },
    auto:   { title: "AUTO",  label: "Automation" },
    urgent: { title: "URGNT", label: "Urgency" },
    volume: { title: "VOL",   label: "Work Volume" },
  };

  function computeWorkIntensity(lead, mode = heatMode) {
    if (!lead) return 0;
    const ws = lead.website_status || "none";
    const rawWeb = Number(lead.web_score || 0);
    // Calibrated so low-review No Web lands ~74-80 (High/Red) and high-demand HOT No Web lands ~90-98 (Critical/Magenta)
    const webBase = ws === "none" ? 76 : (ws === "broken" ? 68 : (ws === "social_only" ? 54 : (ws === "outdated" ? 40 : 10)));
    const webS = ws === "active" ? Math.min(24, Math.max(6, rawWeb * 0.32)) : Math.max(webBase, Math.min(88, rawWeb * 0.88));
    const saasS = Number(lead.saas_score || 0);
    const autoS = Number(lead.automation_score || 0);
    const rev = Number(lead.review_count || 0);
    const demandBoost = Math.min(13, Math.log10(Math.max(1, rev)) * 4.0); // 10->4, 100->8, 500->10.8, 1800->13
    const unclaimedBoost = lead.is_claimed === false || lead.is_claimed === 0 ? 3.5 : 0;
    const replyBoost = (Number(lead.reviews_checked || 0) >= 3 && Number(lead.owner_reply_rate ?? 1) < 0.25) ? 4.5 : 0;

    if (mode === "web") {
      if (ws === "active") return Math.max(4, Math.min(18, Math.round(rawWeb * 0.20)));
      return Math.min(99, Math.round(webS + demandBoost * 0.95 + unclaimedBoost * 0.5));
    }
    if (mode === "saas") {
      if (saasS < 20) return Math.round(saasS * 0.6);
      return Math.min(99, Math.round(saasS * 0.92 + (saasS >= 55 ? demandBoost * 0.72 : 0)));
    }
    if (mode === "auto") {
      if (autoS < 20) return Math.round(autoS * 0.6);
      return Math.min(99, Math.round(autoS * 0.92 + (autoS >= 55 ? demandBoost * 0.62 : 0) + replyBoost));
    }
    if (mode === "urgent") {
      let u = 0.36 * webS + 0.28 * saasS + 0.28 * autoS + demandBoost * 1.45 + replyBoost * 1.2 + unclaimedBoost;
      if (lead.tier === "HOT") u += 5;
      if ((ws === "none" || ws === "broken") && rev >= 80) u += 6;
      if (rev < 15 && ws !== "none") u -= 8;
      if (ws === "active" && saasS < 60 && autoS < 60) u *= 0.55;
      return Math.min(100, Math.max(4, Math.round(u)));
    }
    // Default 'need' (and 'volume' per-lead weight): balanced work-need intensity (0..100)
    const core = 0.35 * webS + 0.29 * saasS + 0.29 * autoS + demandBoost * 1.05 + unclaimedBoost * 0.6 + replyBoost * 0.7 + (lead.tier === "HOT" ? 3 : 0);
    return Math.min(99, Math.max(8, Math.round(core)));
  }

  function intensityMeta(val) {
    const v = Math.round(Number(val || 0));
    if (v >= 88) return { label: "Critical", short: "CRIT", color: "#ff1f8e", text: "#ffd6ec", bg: "rgba(255, 31, 142, 0.22)", border: "rgba(255, 31, 142, 0.58)" };
    if (v >= 74) return { label: "High",     short: "HIGH", color: "#f43f5e", text: "#fecdd3", bg: "rgba(244, 63, 94, 0.22)",  border: "rgba(244, 63, 94, 0.55)" };
    if (v >= 60) return { label: "Strong",   short: "STR",  color: "#ff7b00", text: "#fed7aa", bg: "rgba(255, 123, 0, 0.20)",  border: "rgba(255, 123, 0, 0.50)" };
    if (v >= 46) return { label: "Moderate", short: "MOD",  color: "#eab308", text: "#fef08a", bg: "rgba(234, 179, 8, 0.18)",  border: "rgba(234, 179, 8, 0.46)" };
    if (v >= 32) return { label: "Light",    short: "LOW",  color: "#22c55e", text: "#bbf7d0", bg: "rgba(34, 197, 94, 0.18)",  border: "rgba(34, 197, 94, 0.44)" };
    return              { label: "Minimal",  short: "MIN",  color: "#3b82f6", text: "#bfdbfe", bg: "rgba(59, 130, 246, 0.18)", border: "rgba(59, 130, 246, 0.44)" };
  }
  let basemapMode = "satellite"; // satellite | street
  let isRoaming = false;
  let lastSweepNotifyMs = 0;

  // Radar geographic hub (defaults to Ahmedabad, updates to lead centroid / active zone / pinned target)
  let hubLat = 23.0255;
  let hubLng = 72.5665;
  let sweepAngle = 2.55; // radians (0 = East, Math.PI/2 = South; starts near SW like reference)
  let lastFrameTs = 0;
  let rafId = null;
  let heatDirty = true;
  let pingMap = new Map(); // lead.id -> timestamp ms of last sweep ping

  // Precompute 256-entry NEXRAD-style Doppler RGBA LUT matching reference spectrum:
  // deep purple/indigo -> electric blue -> vivid green -> bright yellow -> orange -> red -> hot magenta
  const LUT = new Uint8ClampedArray(256 * 4);
  (function buildDopplerLUT() {
    // Balanced NEXRAD Doppler spectrum matching the reference:
    // wide vivid blue & lime-green body, crisp yellow/orange mid-band, fiery red core, tiny magenta peak
    // Calibrated 0..100 work-need intensity spectrum (rich blue->green->yellow->orange->red, rare magenta cores at 88+)
    const stops = [
      [0.00, [18, 12, 90, 0]],
      [0.09, [48, 20, 180, 0]],
      [0.16, [40, 34, 228, 155]],
      [0.25, [0, 62, 255, 204]],
      [0.34, [0, 170, 188, 218]],
      [0.43, [12, 214, 54, 228]],
      [0.52, [132, 244, 0, 234]],
      [0.61, [244, 236, 0, 240]],
      [0.70, [255, 152, 0, 245]],
      [0.78, [255, 62, 0, 249]],
      [0.85, [230, 0, 24, 252]],
      [0.92, [255, 0, 116, 254]],
      [1.00, [255, 92, 210, 255]],
    ];
    for (let i = 0; i < 256; i++) {
      const rawT = i / 255;
      const t = rawT < 0.08 ? rawT : Math.round(rawT * 26) / 26;
      let s0 = stops[0], s1 = stops[stops.length - 1];
      for (let k = 0; k < stops.length - 1; k++) {
        if (t >= stops[k][0] && t <= stops[k + 1][0]) {
          s0 = stops[k];
          s1 = stops[k + 1];
          break;
        }
      }
      const span = Math.max(0.0001, s1[0] - s0[0]);
      const f = (t - s0[0]) / span;
      LUT[i * 4 + 0] = Math.round(s0[1][0] + (s1[1][0] - s0[1][0]) * f);
      LUT[i * 4 + 1] = Math.round(s0[1][1] + (s1[1][1] - s0[1][1]) * f);
      LUT[i * 4 + 2] = Math.round(s0[1][2] + (s1[1][2] - s0[1][2]) * f);
      LUT[i * 4 + 3] = Math.round(s0[1][3] + (s1[1][3] - s0[1][3]) * f);
    }
  })();

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  function hash2(x, y) {
    const s = Math.sin(x * 127.1 + y * 311.7) * 43758.5453123;
    return s - Math.floor(s);
  }

  function pinColor(lead) {
    if (lead.website_status === "none") return "#ff2e63";
    if (lead.website_status === "social_only" || lead.website_status === "broken") return "#ff7b00";
    if (lead.needs_saas && (!lead.needs_automation || lead.saas_score >= lead.automation_score)) return "#38bdf8";
    if (lead.needs_automation) return "#facc15";
    return "#22c55e";
  }

  function matchesFilter(lead) {
    if (currentFilter === "all") return true;
    if (currentFilter === "potential") return lead.client_fit === "potential";
    if (currentFilter === "not_potential") return lead.client_fit !== "potential";
    if (currentFilter === "no_website") return lead.website_status === "none";
    if (currentFilter === "needs_saas") return !!lead.needs_saas;
    if (currentFilter === "needs_automation") return !!lead.needs_automation;
    if (currentFilter === "hot") return lead.tier === "HOT";
    return true;
  }

  function makeTargetPinIcon() {
    // Crisp white teardrop with genuine transparent hollow center + oval target ring (reference style)
    return L.divIcon({
      className: "radar-target-pin",
      iconSize: [52, 62],
      iconAnchor: [26, 51],
      html: `
        <div class="rtp-wrap">
          <div class="rtp-ring"></div>
          <div class="rtp-ring rtp-ring-pulse"></div>
          <svg class="rtp-svg" viewBox="0 0 44 54" width="40" height="49" fill="none" aria-hidden="true">
            <path fill-rule="evenodd" clip-rule="evenodd"
              d="M22 2C11.507 2 3 10.507 3 21c0 12.6 15.65 26.85 17.9 28.84a1.65 1.65 0 0 0 2.2 0C25.35 47.85 41 33.6 41 21 41 10.507 32.493 2 22 2Zm0 27.5a8.5 8.5 0 1 1 0-17 8.5 8.5 0 0 1 0 17Z"
              fill="#FFFFFF"/>
          </svg>
        </div>
      `,
    });
  }

  function init(containerId, selectCallback, targetCallback, opts = {}) {
    onSelectLead = selectCallback || onSelectLead;
    onTargetPicked = targetCallback || null;
    onSweepHit = opts.onSweepHit || null;
    onAreaPicked = opts.onAreaPicked || null;
    onFocusCleared = opts.onFocusCleared || null;
    containerEl = document.getElementById(containerId);
    if (!containerEl || typeof L === "undefined") return;

    if (!containerEl.dataset.secDelegated) {
      containerEl.dataset.secDelegated = "1";
      containerEl.addEventListener("click", (e) => {
        const btn = e.target.closest("[data-open-lead-id]");
        if (btn && window.__openLeadFromMap) {
          e.preventDefault();
          e.stopPropagation();
          window.__openLeadFromMap(Number(btn.dataset.openLeadId));
        }
      });
    }

    map = L.map(containerId, {
      center: [hubLat, hubLng],
      zoom: 12,
      zoomControl: true,
      preferCanvas: true,
      attributionControl: true,
    });

    // Satellite Earth basemap (Esri World Imagery + crisp translucent labels)
    satLayer = L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
      { attribution: "&copy; Esri, Maxar, Earthstar", maxZoom: 18, className: "sat-tiles" }
    );
    labelLayer = L.tileLayer(
      "https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}",
      { attribution: "", maxZoom: 18, opacity: 0.78, className: "label-tiles", pane: "overlayPane" }
    );
    streetLayer = L.tileLayer(
      "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      { attribution: "&copy; OpenStreetMap", maxZoom: 19, className: "street-dark-tiles" }
    );

    satLayer.addTo(map);
    labelLayer.addTo(map);

    // Insert canvases directly inside Leaflet's mapPane (same stacking context as tilePane/overlayPane/markerPane):
    // tilePane (200) < heatCanvas (260) < label/overlayPane (400) < sweepCanvas (430) < markerPane (600) < popupPane (700)
    const mapContainer = map.getContainer();
    const mapPane = map.getPanes().mapPane;
    heatCanvas = document.createElement("canvas");
    heatCanvas.className = "radar-canvas radar-heat-canvas";
    heatCanvas.style.zIndex = "260";
    sweepCanvas = document.createElement("canvas");
    sweepCanvas.className = "radar-canvas radar-sweep-canvas";
    sweepCanvas.style.zIndex = "430";
    mapPane.appendChild(heatCanvas);
    mapPane.appendChild(sweepCanvas);

    // Elevate circle markers slightly above sweep (430) so pins stay crisp & clickable, while labels stay legible at 400
    map.getPanes().overlayPane.style.zIndex = "460";

    // Tactical HUD overlays (coords + vertical Doppler color bar) live on mapContainer
    const hud = document.createElement("div");
    hud.className = "radar-hud-top";
    hud.innerHTML = `
      <span class="rhud-dot"></span>
      <span id="rhudCoords">${fmtCoord(hubLat, hubLng)}</span>
      <span class="rhud-sep">|</span>
      <span id="rhudSweep">HDG 236°</span>
    `;
    mapContainer.appendChild(hud);
    hudCoordEl = hud.querySelector("#rhudCoords");
    hudSweepEl = hud.querySelector("#rhudSweep");

    const focusPill = document.createElement("div");
    focusPill.className = "radar-focus-pill hidden";
    focusPill.id = "rhudFocusPill";
    focusPill.innerHTML = `
      <span class="rfp-dot"></span>
      <span id="rhudFocusText">Area</span>
      <button type="button" class="rfp-close" id="rhudFocusClose" title="Show all tracked areas">&times;</button>
    `;
    mapContainer.appendChild(focusPill);
    L.DomEvent.disableClickPropagation(focusPill);
    hudFocusEl = focusPill;
    hudFocusTextEl = focusPill.querySelector("#rhudFocusText");
    focusPill.querySelector("#rhudFocusClose").addEventListener("click", (e) => {
      e.stopPropagation();
      clearFocus(true);
    });

    const scale = document.createElement("div");
    scale.className = "radar-scale";
    scale.setAttribute("aria-label", "Opportunity intensity scale");
    scale.innerHTML = `
      <div class="rs-title" id="rsTitle">NEED</div>
      <div class="rs-body">
        <div class="rs-bar"></div>
        <div class="rs-ticks">
          <span>100</span>
          <span>85</span>
          <span>70</span>
          <span>55</span>
          <span>40</span>
          <span>25</span>
          <span>10</span>
        </div>
      </div>
    `;
    mapContainer.appendChild(scale);
    scaleTitleEl = scale.querySelector("#rsTitle");

    const probe = document.createElement("div");
    probe.className = "radar-probe-pill hidden";
    probe.innerHTML = `<span class="rpp-dot"></span><span class="rpp-text"></span>`;
    mapContainer.appendChild(probe);
    probeEl = probe;
    probeDotEl = probe.querySelector(".rpp-dot");
    probeTextEl = probe.querySelector(".rpp-text");

    // Move zoom control to bottom-left so top-left HUD breathes cleanly
    map.zoomControl.setPosition("bottomleft");

    sectorLayer = L.layerGroup().addTo(map);
    areaFocusLayer = L.layerGroup().addTo(map);
    zoneLabelLayer = L.layerGroup().addTo(map);
    pinLayer = L.layerGroup().addTo(map);

    // Clicking empty map drops the iconic white target pin for 1-click roaming
    map.on("click", (e) => {
      setTargetPin(e.latlng.lat, e.latlng.lng, "Pinned Roam Target", false);
      if (onTargetPicked) onTargetPicked(e.latlng.lat, e.latlng.lng);
    });

    // Live cursor intensity readout sampled from rendered Doppler field in O(1)
    map.on("mousemove", (e) => {
      if (!probeEl || !showHeat || !lastIntensityBuf || !lastBufW || !lastBufH) {
        if (probeEl) probeEl.classList.add("hidden");
        return;
      }
      const sz = map.getSize();
      const bx = Math.floor((e.containerPoint.x / Math.max(1, sz.x)) * lastBufW);
      const by = Math.floor((e.containerPoint.y / Math.max(1, sz.y)) * lastBufH);
      if (bx < 0 || bx >= lastBufW || by < 0 || by >= lastBufH) {
        probeEl.classList.add("hidden");
        return;
      }
      const val = lastIntensityBuf[by * lastBufW + bx];
      if (val < 10) {
        probeEl.classList.add("hidden");
        return;
      }
      const meta = intensityMeta(val);
      const modeTitle = (HEAT_MODES[heatMode] && HEAT_MODES[heatMode].title) || "NEED";
      probeDotEl.style.background = meta.color;
      probeDotEl.style.boxShadow = `0 0 8px ${meta.color}`;
      probeTextEl.textContent = `${modeTitle} ${val} · ${meta.label.toUpperCase()}`;
      probeEl.classList.remove("hidden");
    });
    map.on("mouseout dragstart", () => {
      if (probeEl) probeEl.classList.add("hidden");
    });

    const onMapChange = () => {
      syncCanvasPosition();
      heatDirty = true;
      updateHudCoords();
    };
    map.on("move zoom viewreset resize", onMapChange);
    map.on("zoomend moveend", () => {
      onMapChange();
      renderZoneLabels();
    });

    resizeCanvases();
    syncCanvasPosition();
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(() => { resizeCanvases(); syncCanvasPosition(); }).observe(mapContainer);
    }
    startLoop();
  }

  let lastTopLeftX = NaN;
  let lastTopLeftY = NaN;
  function syncCanvasPosition() {
    if (!map || !heatCanvas || !sweepCanvas) return;
    const topLeft = map.containerPointToLayerPoint([0, 0]);
    if (topLeft.x !== lastTopLeftX || topLeft.y !== lastTopLeftY) {
      lastTopLeftX = topLeft.x;
      lastTopLeftY = topLeft.y;
      L.DomUtil.setPosition(heatCanvas, topLeft);
      L.DomUtil.setPosition(sweepCanvas, topLeft);
      heatDirty = true;
    }
  }

  function fmtCoord(lat, lng) {
    const ns = lat >= 0 ? "N" : "S";
    const ew = lng >= 0 ? "E" : "W";
    return `${Math.abs(lat).toFixed(4)}°${ns} ${Math.abs(lng).toFixed(4)}°${ew}`;
  }

  function haversineKm(lat1, lng1, lat2, lng2) {
    const R = 6371;
    const dLat = ((lat2 - lat1) * Math.PI) / 180;
    const dLng = ((lng2 - lng1) * Math.PI) / 180;
    const a = Math.sin(dLat / 2) ** 2 +
      Math.cos((lat1 * Math.PI) / 180) * Math.cos((lat2 * Math.PI) / 180) * Math.sin(dLng / 2) ** 2;
    return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  }

  function updateHudCoords() {
    if (!hudCoordEl) return;
    const areaPart = areaSummaries.length ? ` · ${areaSummaries.length} AREAS` : "";
    hudCoordEl.textContent = `${fmtCoord(hubLat, hubLng)} · ${visibleLeads.length} SIG${areaPart}`;
  }

  function resizeCanvases() {
    if (!map || !heatCanvas || !sweepCanvas) return;
    const size = map.getSize();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.max(1, size.x);
    const h = Math.max(1, size.y);

    // Heat buffer at 0.35x CSS pixels for authentic crisp NEXRAD radar cell blocks + instant Float32 rendering
    const hw = Math.max(1, Math.round(w * 0.35));
    const hh = Math.max(1, Math.round(h * 0.35));
    if (heatCanvas.width !== hw || heatCanvas.height !== hh) {
      heatCanvas.width = hw;
      heatCanvas.height = hh;
      heatCanvas.style.width = w + "px";
      heatCanvas.style.height = h + "px";
      heatCtx = heatCanvas.getContext("2d", { willReadFrequently: true });
      heatDirty = true;
    }

    const sw = Math.max(1, Math.round(w * dpr));
    const sh = Math.max(1, Math.round(h * dpr));
    if (sweepCanvas.width !== sw || sweepCanvas.height !== sh) {
      sweepCanvas.width = sw;
      sweepCanvas.height = sh;
      sweepCanvas.style.width = w + "px";
      sweepCanvas.style.height = h + "px";
      sweepCtx = sweepCanvas.getContext("2d");
      sweepCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    heatDirty = true;
  }

  function valueNoise(x, y) {
    const xi = Math.floor(x);
    const yi = Math.floor(y);
    const xf = x - xi;
    const yf = y - yi;
    const u = xf * xf * (3 - 2 * xf);
    const v = yf * yf * (3 - 2 * yf);
    const a = hash2(xi, yi);
    const b = hash2(xi + 1, yi);
    const c = hash2(xi, yi + 1);
    const d = hash2(xi + 1, yi + 1);
    return a + (b - a) * u + (c - a) * v + (a - b - c + d) * u * v;
  }

  function fbm(x, y) {
    return (
      valueNoise(x, y) * 0.52 +
      valueNoise(x * 2.13 + 11.7, y * 2.13 - 4.3) * 0.28 +
      valueNoise(x * 4.27 - 7.1, y * 4.27 + 9.4) * 0.14 +
      valueNoise(x * 8.5 + 3.2, y * 8.5 + 1.8) * 0.06
    );
  }

  function renderHeatmap() {
    if (!map || !heatCtx || !heatCanvas) return;
    const w = heatCanvas.width;
    const h = heatCanvas.height;
    heatCtx.clearRect(0, 0, w, h);
    if (!showHeat || !visibleLeads.length) { if (lastIntensityBuf) lastIntensityBuf.fill(0); if (probeEl) probeEl.classList.add("hidden"); return; }

    const size = map.getSize();
    const sx = w / Math.max(1, size.x);
    const sy = h / Math.max(1, size.y);
    const zoom = map.getZoom();
    // Geo-projected world pixel origin so fractal Doppler texture stays anchored to Earth when panning!
    const origin = map.getPixelOrigin();
    const panePos = map.containerPointToLayerPoint([0, 0]);
    const worldX0 = origin.x + panePos.x;
    const worldY0 = origin.y + panePos.y;
    const noiseFreq = 0.018 * Math.pow(2, 12 - Math.min(16, Math.max(7, zoom)));

    const totalPx = w * h;
    const isVolume = heatMode === "volume";
    const numField = new Float32Array(totalPx);
    const denField = isVolume ? null : new Float32Array(totalPx);
    const peakField = isVolume ? null : new Float32Array(totalPx);
    if (!lastIntensityBuf || lastIntensityBuf.length !== totalPx) {
      lastIntensityBuf = new Uint8Array(totalPx);
    } else {
      lastIntensityBuf.fill(0);
    }
    lastBufW = w;
    lastBufH = h;

    // Sharp Gaussian kernel (radius = 2.6*sigma) so high-need pockets stay contoured like NEXRAD radar cells
    // instead of saturating into a flat pink sheet. Low-need active sites STAY in denField as cool anchors!
    const baseR = Math.max(24, Math.min(82, (isVolume ? 34 : 24) + (zoom - 9) * (isVolume ? 13 : 9.5))) * sx;
    const pad = baseR * 1.4;

    for (let i = 0; i < visibleLeads.length; i++) {
      const lead = visibleLeads[i];
      if (lead.lat == null || lead.lng == null) continue;
      const pt = map.latLngToContainerPoint([lead.lat, lead.lng]);
      const px = pt.x * sx;
      const py = pt.y * sy;
      if (px < -pad || px > w + pad || py < -pad || py > h + pad) continue;

      const score100 = computeWorkIntensity(lead, isVolume ? "need" : heatMode);
      const inten = score100 / 100;
      const r = baseR * (isVolume ? (0.85 + inten * 0.42) : (0.74 + inten * 0.44));
      const sigma = r * 0.36;
      const inv2Sig2 = 1 / (2 * sigma * sigma);
      const r2 = r * r;
      const x0 = Math.max(0, Math.floor(px - r));
      const x1 = Math.min(w - 1, Math.ceil(px + r));
      const y0 = Math.max(0, Math.floor(py - r));
      const y1 = Math.min(h - 1, Math.ceil(py + r));
      const volWeight = isVolume ? (0.28 + Math.pow(inten, 1.35) * 1.85) : 0;

      for (let y = y0; y <= y1; y++) {
        const dy = y - py;
        const dy2 = dy * dy;
        const row = y * w;
        for (let x = x0; x <= x1; x++) {
          const dx = x - px;
          const d2 = dx * dx + dy2;
          if (d2 >= r2) continue;
          const k = Math.exp(-d2 * inv2Sig2);
          const idx = row + x;
          if (isVolume) {
            numField[idx] += volWeight * k;
          } else {
            numField[idx] += inten * k;
            denField[idx] += k;
            const pk = inten * k;
            if (pk > peakField[idx]) peakField[idx] = pk;
          }
        }
      }
    }

    let normCap = 1;
    if (isVolume) {
      let maxVal = 0;
      for (let i = 0; i < totalPx; i++) if (numField[i] > maxVal) maxVal = numField[i];
      if (maxVal <= 0.01) return;
      normCap = Math.max(2.6, maxVal * 0.94);
    }

    const img = heatCtx.createImageData(w, h);
    const data = img.data;
    // Slightly higher-frequency fractal Doppler texture for authentic storm-cell breakup over satellite map
    const texFreq = noiseFreq * (isVolume ? 1.0 : 1.35);
    for (let y = 0; y < h; y++) {
      const wy = (worldY0 + y / sy) * texFreq;
      const row = y * w;
      for (let x = 0; x < w; x++) {
        const idx = row + x;
        let norm = 0;
        let probeVal = 0;
        if (isVolume) {
          const raw = numField[idx];
          if (raw <= 0.025) continue;
          const wx = (worldX0 + x / sx) * texFreq;
          const n = fbm(wx, wy);
          norm = Math.pow(raw / normCap, 0.78) * (0.74 + n * 0.52) + (n - 0.5) * 0.13;
          probeVal = norm;
        } else {
          const den = denField[idx];
          if (den <= 0.03) continue;
          const avgInt = numField[idx] / den; // true local mean work-need intensity (0..1)
          const localInt = avgInt * 0.78 + peakField[idx] * 0.22;
          // Smooth Michaelis-Menten support envelope (no hard clamp plateau!):
          //  - 1 isolated lead peak (den=1.0) -> 0.58 support (shows orange-red dot, lush green/blue skirt)
          //  - 3 overlapping leads  (den=2.2) -> 0.75 support (reaches crimson if high-need)
          //  - 6+ overlapping leads (den=4.5) -> 0.86 support (reaches rare magenta core ONLY if avgInt is high!)
          //  - 15 low-need active sites (avgInt=0.25, support=0.92) -> stays cool blue/green!
          const support = den / (den + 0.72);
          const wx = (worldX0 + x / sx) * texFreq;
          const n = fbm(wx, wy); // ~0.18..0.82
          const baseEnergy = localInt * Math.pow(support, 0.68);
          norm = baseEnergy * (0.78 + n * 0.50) + (n - 0.5) * 0.10 * support;
          probeVal = localInt; // Hover probe reports true local work-need intensity (0..100)!
        }
        if (norm < 0.105) continue;
        const clamped = Math.max(0, Math.min(1, norm));
        lastIntensityBuf[idx] = Math.round(Math.max(0, Math.min(1, probeVal)) * 100);
        const idxLut = Math.round(clamped * 255) * 4;
        const pi = idx * 4;
        data[pi + 0] = LUT[idxLut + 0];
        data[pi + 1] = LUT[idxLut + 1];
        data[pi + 2] = LUT[idxLut + 2];
        data[pi + 3] = Math.round(LUT[idxLut + 3] * 0.86);
      }
    }
    heatCtx.putImageData(img, 0, 0);
  }

  function renderRadarOverlay(nowMs) {
    if (!map || !sweepCtx) return;
    const size = map.getSize();
    const w = size.x;
    const h = size.y;
    const ctx = sweepCtx;
    ctx.clearRect(0, 0, w, h);

    const center = map.latLngToContainerPoint([hubLat, hubLng]);
    const cx = center.x;
    const cy = center.y;
    const maxR = Math.min(w, h) * 0.44;

    // 1. Silky-smooth luminous white radar sweep wedge (zero banding via createConicGradient)
    if (showSweep) {
      const wedgeSpan = 1.02; // ~58 deg cone matching reference
      const startAng = sweepAngle - wedgeSpan;
      ctx.save();
      if (typeof ctx.createConicGradient === "function") {
        const cg = ctx.createConicGradient(startAng, cx, cy);
        const frac = wedgeSpan / (Math.PI * 2);
        const peak = isRoaming ? 0.82 : 0.72;
        cg.addColorStop(0, "rgba(255, 255, 255, 0)");
        cg.addColorStop(frac * 0.35, `rgba(255, 255, 255, ${(peak * 0.22).toFixed(3)})`);
        cg.addColorStop(frac * 0.75, `rgba(255, 255, 255, ${(peak * 0.62).toFixed(3)})`);
        cg.addColorStop(frac, `rgba(255, 255, 255, ${peak.toFixed(3)})`);
        cg.addColorStop(Math.min(1, frac + 0.001), "rgba(255, 255, 255, 0)");
        ctx.fillStyle = cg;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.arc(cx, cy, maxR, startAng, sweepAngle);
        ctx.closePath();
        ctx.fill();
      } else {
        const steps = 90;
        for (let i = 0; i < steps; i++) {
          const t = i / steps;
          const a0 = startAng + wedgeSpan * t;
          const a1 = startAng + wedgeSpan * ((i + 1.6) / steps);
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          ctx.arc(cx, cy, maxR, a0, a1);
          ctx.closePath();
          ctx.fillStyle = `rgba(255,255,255,${(Math.pow(t, 2.2) * 0.14).toFixed(3)})`;
          ctx.fill();
        }
      }
      // Bright crisp leading sweep beam line with subtle glow
      const lx = cx + Math.cos(sweepAngle) * maxR;
      const ly = cy + Math.sin(sweepAngle) * maxR;
      ctx.shadowColor = "rgba(255,255,255,0.9)";
      ctx.shadowBlur = 10;
      ctx.strokeStyle = "rgba(255,255,255,0.96)";
      ctx.lineWidth = 2.2;
      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.lineTo(lx, ly);
      ctx.stroke();
      ctx.restore();
    }

    // 2. Crisp white concentric radar range rings (5 rings matching reference)
    ctx.save();
    const ringCount = 5;
    for (let i = 1; i <= ringCount; i++) {
      const r = (maxR * i) / ringCount;
      ctx.beginPath();
      ctx.arc(cx, cy, r, 0, Math.PI * 2);
      ctx.strokeStyle = i === ringCount ? "rgba(255,255,255,0.88)" : "rgba(255,255,255,0.68)";
      ctx.lineWidth = i === ringCount ? 1.5 : 1.15;
      ctx.stroke();
    }

    // 3. Full-span vertical & horizontal crisp white crosshair axes
    ctx.strokeStyle = "rgba(255,255,255,0.82)";
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(0, cy);
    ctx.lineTo(w, cy);
    ctx.moveTo(cx, 0);
    ctx.lineTo(cx, h);
    ctx.stroke();

    // Small crisp center hub dot
    ctx.beginPath();
    ctx.arc(cx, cy, 3, 0, Math.PI * 2);
    ctx.fillStyle = "#ffffff";
    ctx.fill();

    // 4. Subtle blip echo rings when sweep crosses a discovered company
    if (showSweep && visibleLeads.length) {
      for (let i = 0; i < visibleLeads.length; i++) {
        const lead = visibleLeads[i];
        if (lead.lat == null || lead.lng == null) continue;
        const pt = map.latLngToContainerPoint([lead.lat, lead.lng]);
        const dx = pt.x - cx;
        const dy = pt.y - cy;
        const dist = Math.hypot(dx, dy);
        if (dist > maxR || dist < 6) continue;
        let ang = Math.atan2(dy, dx);
        let diff = sweepAngle - ang;
        while (diff < -Math.PI) diff += Math.PI * 2;
        while (diff > Math.PI) diff -= Math.PI * 2;
        if (diff >= 0 && diff < 0.085) {
          const prevPing = pingMap.get(lead.id) || 0;
          pingMap.set(lead.id, nowMs);
          if (onSweepHit && nowMs - prevPing > 2600 && nowMs - lastSweepNotifyMs > 230) {
            lastSweepNotifyMs = nowMs;
            const headingDeg = Math.round((((sweepAngle * 180) / Math.PI) + 90 + 360) % 360);
            const areaName = (lead.neighborhood || lead.city || "Tracked Area").trim();
            onSweepHit({
              lead,
              headingDeg,
              areaName,
              distanceKm: haversineKm(hubLat, hubLng, lead.lat, lead.lng),
            });
          }
        }
        const lastPing = pingMap.get(lead.id);
        if (lastPing) {
          const age = (nowMs - lastPing) / 950;
          if (age >= 0 && age < 1) {
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, 4 + age * 14, 0, Math.PI * 2);
            ctx.strokeStyle = `rgba(255,255,255,${((1 - age) * 0.72).toFixed(3)})`;
            ctx.lineWidth = 1.3;
            ctx.stroke();
          }
        }
      }
    }
    // 5. Expanding sonar pulse at any actively scanning radar sector
    if (isRoaming) {
      sectorDataByKey.forEach((sec) => {
        if (sec.status !== "scanning") return;
        const pt = map.latLngToContainerPoint([sec.lat, sec.lng]);
        for (let k = 0; k < 2; k++) {
          const phase = ((nowMs / 1600) + k * 0.5) % 1;
          ctx.beginPath();
          ctx.arc(pt.x, pt.y, 12 + phase * 68, 0, Math.PI * 2);
          ctx.strokeStyle = `rgba(34, 211, 238, ${((1 - phase) * 0.78).toFixed(3)})`;
          ctx.lineWidth = 2;
          ctx.stroke();
        }
      });
    }
    ctx.restore();
  }

  function startLoop() {
    if (rafId) cancelAnimationFrame(rafId);
    const tick = (ts) => {
      if (!lastFrameTs) lastFrameTs = ts;
      const dt = Math.min(0.1, (ts - lastFrameTs) / 1000);
      lastFrameTs = ts;

      if (showSweep) {
        const speed = isRoaming ? 1.25 : 0.42; // rad/sec
        sweepAngle = (sweepAngle + speed * dt) % (Math.PI * 2);
        if (hudSweepEl) {
          const deg = Math.round((((sweepAngle * 180) / Math.PI) + 90 + 360) % 360);
          hudSweepEl.textContent = isRoaming ? `SCAN ${String(deg).padStart(3, "0")}°` : `HDG ${String(deg).padStart(3, "0")}°`;
        }
      }
      syncCanvasPosition();
      if (heatDirty) {
        heatDirty = false;
        renderHeatmap();
      }
      renderRadarOverlay(ts);
      rafId = requestAnimationFrame(tick);
    };
    rafId = requestAnimationFrame(tick);
  }

  function invalidate() {
    if (!map) return;
    setTimeout(() => {
      map.invalidateSize();
      resizeCanvases();
      heatDirty = true;
    }, 80);
  }

  function popupHtml(lead) {
    const wsLabel = lead.website_status === "none"
      ? "<span class='pill pill-none'>NO WEBSITE</span>"
      : `<span class='pill pill-${lead.website_status === "social_only" ? "social" : esc(lead.website_status)}'>${esc(lead.website_status.replace("_", " ").toUpperCase())}</span>`;
    const rat = lead.rating ? `${lead.rating}★ (${(lead.review_count || 0).toLocaleString()})` : "No rating";
    const isPot = lead.client_fit === "potential";
    const fitPill = isPot
      ? `<span class="pill pill-active">✓ POTENTIAL${lead.client_fit_grade === "high" ? " · TOP" : ""}</span>`
      : `<span class="pill" style="background:rgba(148,163,184,0.14);border-color:rgba(148,163,184,0.35);color:#cbd5e1;">✕ NOT POTENTIAL</span>`;
    return `
      <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap;margin-bottom:4px;">${fitPill}${lead.client_fit_source === "manual" ? `<span class="pill" style="background:rgba(167,139,250,0.16);border-color:rgba(167,139,250,0.42);color:#ddd6fe;">Manual</span>` : ""}</div>
      <div style="font-weight:700;font-size:13px;color:#f1f5f9;margin-bottom:2px;">${esc(lead.name)}</div>
      <div style="font-size:11.5px;color:#94a3b8;margin-bottom:7px;">${esc(lead.category)} · ${rat}</div>
      <div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:7px;">
        ${wsLabel}
        <span class="pill" style="background:${intensityMeta(computeWorkIntensity(lead)).bg};border-color:${intensityMeta(computeWorkIntensity(lead)).border};color:${intensityMeta(computeWorkIntensity(lead)).text};">${(HEAT_MODES[heatMode]?.title || "NEED")} ${computeWorkIntensity(lead)}</span>
        <span class="pill pill-saas">S ${lead.saas_score}</span>
        <span class="pill pill-auto">A ${lead.automation_score}</span>
      </div>
      <div style="font-size:11px;color:${isPot ? "#86efac" : "#fda4af"};margin-bottom:4px;">${esc(lead.fit_summary || "")}</div>
      <div style="font-size:11.5px;color:#cbd5e1;margin-bottom:8px;">${esc(lead.primary_angle || "")}</div>
      <button type="button" class="btn btn-primary btn-xs" data-open-lead-id="${Number(lead.id)}">Inspect &amp; Pitch →</button>
    `;
  }

  function makeMarker(lead) {
    const color = pinColor(lead);
    const isHot = lead.tier === "HOT" || lead.website_status === "none";
    const m = L.circleMarker([lead.lat, lead.lng], {
      radius: isHot ? 5.2 : 4.0,
      fillColor: color,
      color: "#ffffff",
      weight: isHot ? 1.8 : 1.1,
      opacity: 0.96,
      fillOpacity: 0.95,
    });
    m.bindPopup(popupHtml(lead), { maxWidth: 270 });
    m.bindTooltip(`${lead.name} · ${lead.overall_score}`, { direction: "top", offset: [0, -6] });
    m.on("click", (e) => {
      L.DomEvent.stopPropagation(e);
      m.setPopupContent(popupHtml(lead));
      setTargetPin(lead.lat, lead.lng, lead.name, false);
    });
    m.on("dblclick", () => onSelectLead(lead.id));
    return m;
  }

  function setTargetPin(lat, lng, label = "", recenterHub = false) {
    if (!map || lat == null || lng == null) return;
    if (recenterHub) {
      hubLat = lat;
      hubLng = lng;
      updateHudCoords();
    }
    if (!targetMarker) {
      targetMarker = L.marker([lat, lng], {
        icon: makeTargetPinIcon(),
        zIndexOffset: 900,
        interactive: true,
      }).addTo(map);
    } else {
      targetMarker.setLatLng([lat, lng]);
    }
    if (label) {
      targetMarker.bindTooltip(esc(label), { direction: "top", offset: [0, -48] });
    }
  }

  function setHub(lat, lng) {
    if (lat == null || lng == null) return;
    hubLat = lat;
    hubLng = lng;
    updateHudCoords();
    heatDirty = true;
  }

  function computeCentroid(leads) {
    const valid = leads.filter((l) => l.lat != null && l.lng != null);
    if (!valid.length) return null;
    // Median-like trimmed centroid avoids outliers skewing the radar reticle
    const lats = valid.map((l) => l.lat).sort((a, b) => a - b);
    const lngs = valid.map((l) => l.lng).sort((a, b) => a - b);
    const mid = Math.floor(valid.length / 2);
    return [lats[mid], lngs[mid]];
  }

  function clearAll() {
    if (targetMarker && map) {
      map.removeLayer(targetMarker);
      targetMarker = null;
    }
    try { clearFocus(); } catch {}
    try { clearRadarPulse(); } catch {}
    setRoaming(false);
    setSectors([], false);
    setAreaSummaries([]);
    allLeads = [];
    renderPins();
    heatDirty = true;
    try { drawHeat(); } catch {}
  }

  function setLeads(leads) {
    allLeads = leads || [];
    if (!allLeads.length && targetMarker && map) {
      map.removeLayer(targetMarker);
      targetMarker = null;
    }
    renderPins();
    const c = computeCentroid(allLeads);
    if (c) setHub(c[0], c[1]);
    // Place the iconic white target pin on a prominent upper-left HOT lead so it frames cleanly off the crosshair center
    const hot = [...visibleLeads]
      .filter((l) => l.lat != null && l.lng != null && (l.tier === "HOT" || l.website_status === "none"))
      .sort((a, b) => b.overall_score - a.overall_score);
    if (hot.length && !targetMarker) {
      const nwHot = hot.find((l) => l.lat > hubLat + 0.015 && l.lng < hubLng + 0.005) || hot[0];
      setTargetPin(nwHot.lat, nwHot.lng, `Top Target: ${nwHot.name} (${nwHot.overall_score})`, false);
    }
  }

  function upsertLead(lead, panIfEmpty = false) {
    const idx = allLeads.findIndex((x) => x.id === lead.id);
    if (idx >= 0) allLeads[idx] = lead;
    else allLeads.unshift(lead);
    if (!map || lead.lat == null || lead.lng == null) return;

    const existing = markersById.get(lead.id);
    if (existing) {
      pinLayer.removeLayer(existing);
      markersById.delete(lead.id);
    }
    visibleLeads = allLeads.filter(matchesFilter);
    if (matchesFilter(lead)) {
      const m = makeMarker(lead).addTo(pinLayer);
      markersById.set(lead.id, m);
      pingMap.set(lead.id, performance.now());
      if (panIfEmpty && markersById.size === 1) {
        map.setView([lead.lat, lead.lng], 13);
      }
    }
    heatDirty = true;
    updateCountLabel();
    updateHudCoords();
  }

  function renderPins() {
    if (!map || !pinLayer) return 0;
    pinLayer.clearLayers();
    markersById.clear();
    visibleLeads = [];
    for (const lead of allLeads) {
      if (lead.lat == null || lead.lng == null) continue;
      if (!matchesFilter(lead)) continue;
      visibleLeads.push(lead);
      const m = makeMarker(lead).addTo(pinLayer);
      markersById.set(lead.id, m);
    }
    applyMarkerFocus();
    heatDirty = true;
    updateCountLabel();
    updateHudCoords();
    return visibleLeads.length;
  }

  function applyMarkerFocus() {
    markersById.forEach((m, id) => {
      const lead = visibleLeads.find((x) => x.id === id);
      const isHot = lead && (lead.tier === "HOT" || lead.website_status === "none");
      if (!focusedLeadIds) {
        m.setStyle({ radius: isHot ? 5.2 : 4.0, opacity: 0.96, fillOpacity: 0.95, weight: isHot ? 1.8 : 1.1 });
      } else if (focusedLeadIds.has(id)) {
        m.setStyle({ radius: isHot ? 6.6 : 5.4, opacity: 1, fillOpacity: 1, weight: 2.2 });
        if (m.bringToFront) m.bringToFront();
      } else {
        m.setStyle({ radius: 3.0, opacity: 0.28, fillOpacity: 0.22, weight: 0.8 });
      }
    });
  }

  function updateCountLabel() {
    const el = document.getElementById("mapCountLabel");
    if (el) el.textContent = `${markersById.size} pin${markersById.size === 1 ? "" : "s"}`;
  }

  function setFilter(filter) {
    currentFilter = filter || "all";
    renderPins();
  }

  function setHeatVisible(v) {
    showHeat = !!v;
    if (!showHeat && probeEl) probeEl.classList.add("hidden");
    heatDirty = true;
  }

  function setHeatMode(mode) {
    if (!HEAT_MODES[mode]) return;
    heatMode = mode;
    if (scaleTitleEl) scaleTitleEl.textContent = HEAT_MODES[mode].title;
    // Refresh open popup text and redraw heat + area tags
    markersById.forEach((m, id) => {
      const lead = visibleLeads.find((x) => x.id === id);
      if (lead && m.isPopupOpen && m.isPopupOpen()) m.setPopupContent(popupHtml(lead));
    });
    heatDirty = true;
    renderZoneLabels();
  }

  function getHeatMode() {
    return heatMode;
  }

  function setSweepVisible(v) {
    showSweep = !!v;
  }

  function setZonesVisible(v) {
    showZones = !!v;
    if (!map) return;
    if (showZones) {
      if (sectorLayer && !map.hasLayer(sectorLayer)) sectorLayer.addTo(map);
      if (zoneLabelLayer && !map.hasLayer(zoneLabelLayer)) zoneLabelLayer.addTo(map);
      renderZoneLabels();
    } else {
      if (sectorLayer && map.hasLayer(sectorLayer)) map.removeLayer(sectorLayer);
      if (zoneLabelLayer && map.hasLayer(zoneLabelLayer)) map.removeLayer(zoneLabelLayer);
    }
  }

  function setAreaSummaries(areas) {
    areaSummaries = Array.isArray(areas) ? areas : [];
    renderZoneLabels();
    updateHudCoords();
  }

  function renderZoneLabels() {
    if (!map || !zoneLabelLayer) return;
    zoneLabelLayer.clearLayers();
    if (!showZones || !areaSummaries.length) return;
    const size = map.getSize();
    const hubPt = map.latLngToContainerPoint([hubLat, hubLng]);
    const placed = [];
    const sorted = [...areaSummaries]
      .filter((a) => a.lat != null && a.lng != null && a.count > 0)
      .sort((a, b) => (b.count - a.count) || (b.hot - a.hot) || (b.topScore - a.topScore));

    for (const area of sorted) {
      const pt = map.latLngToContainerPoint([area.lat, area.lng]);
      // Skip offscreen & HUD/scale/zoom corners
      if (pt.x < 56 || pt.x > size.x - 74 || pt.y < 52 || pt.y > size.y - 36) continue;
      if (pt.x < 420 && pt.y < 62) continue; // top-left telemetry HUD
      if (pt.x > size.x - 190 && pt.y < 62 && focusedLeadIds) continue; // top-right focus pill
      if (pt.x > size.x - 96 && pt.y > size.y - 165) continue; // bottom-right HEAT scale
      if (pt.x < 68 && pt.y > size.y - 104) continue; // bottom-left zoom controls
      if (Math.hypot(pt.x - hubPt.x, pt.y - hubPt.y) < 30 && area.count < 3) continue;

      let collides = false;
      for (const q of placed) {
        if (Math.abs(pt.x - q.x) < 92 && Math.abs(pt.y - q.y) < 26) {
          collides = true;
          break;
        }
      }
      if (collides) continue;
      placed.push({ x: pt.x, y: pt.y });

      const meta = intensityMeta(area.workIntensity ?? area.topScore ?? 50);
      const isFocused = area.focused;
      const modeLbl = (HEAT_MODES[heatMode] && HEAT_MODES[heatMode].label) || "Work Need";
      const borderStyle = isFocused ? "" : `border-color:${meta.border};`;
      const cntStyle = isFocused ? "" : `background:${meta.color};color:${(area.workIntensity >= 46 && area.workIntensity < 74) ? "#0b1120" : "#ffffff"};`;
      const icon = L.divIcon({
        className: "radar-area-tag-wrap",
        iconSize: null,
        iconAnchor: [0, 12],
        html: `<button type="button" class="radar-area-tag${isFocused ? " is-focused" : ""}" style="${borderStyle}" title="${esc(area.name)} · ${area.count} companies · ${modeLbl}: ${Math.round(area.workIntensity || 0)} (${meta.label})"><span class="rat-name">${esc(area.name)}</span><span class="rat-cnt" style="${cntStyle}">${area.count}</span></button>`,
      });
      const marker = L.marker([area.lat, area.lng], { icon, zIndexOffset: isFocused ? 500 : 120 });
      marker.on("click", (e) => {
        L.DomEvent.stopPropagation(e);
        if (onAreaPicked) onAreaPicked(area.name);
      });
      marker.addTo(zoneLabelLayer);
    }
  }

  function showFocusPill(text) {
    if (!hudFocusEl || !hudFocusTextEl) return;
    hudFocusTextEl.textContent = text;
    hudFocusEl.classList.remove("hidden");
  }

  function focusArea(areaName, leadsInArea, fallbackLatLng = null) {
    if (!map) return;
    const valid = (leadsInArea || []).filter((l) => l.lat != null && l.lng != null);
    areaFocusLayer.clearLayers();
    focusedLeadIds = new Set((leadsInArea || []).map((l) => l.id));

    let lat = fallbackLatLng ? fallbackLatLng[0] : hubLat;
    let lng = fallbackLatLng ? fallbackLatLng[1] : hubLng;
    let radiusM = 950;
    if (valid.length) {
      lat = valid.reduce((s, l) => s + l.lat, 0) / valid.length;
      lng = valid.reduce((s, l) => s + l.lng, 0) / valid.length;
      let maxKm = 0;
      for (const l of valid) maxKm = Math.max(maxKm, haversineKm(lat, lng, l.lat, l.lng));
      radiusM = Math.max(700, Math.min(5000, Math.round(maxKm * 1000 + 500)));
      const top = [...valid].sort((a, b) => (b.overall_score || 0) - (a.overall_score || 0))[0];
      setTargetPin(top.lat, top.lng, `${areaName} · Top: ${top.name} (${top.overall_score})`, false);
    } else {
      setTargetPin(lat, lng, `Tracked Area: ${areaName}`, false);
    }

    const ring = L.circle([lat, lng], {
      radius: radiusM,
      color: "#22d3ee",
      weight: 2.2,
      dashArray: "6 5",
      fillColor: "#06b6d4",
      fillOpacity: 0.11,
      interactive: false,
    }).addTo(areaFocusLayer);

    applyMarkerFocus();
    showFocusPill(`${areaName} · ${(leadsInArea || []).length}`);
    const b = ring.getBounds();
    const z = Math.max(12, Math.min(14, map.getBoundsZoom(b, false, L.point(68, 68))));
    map.setView([lat, lng], z, { animate: true });
    heatDirty = true;
    renderZoneLabels();
  }

  function focusSector(sector, leadsInSector) {
    if (!map || !sector) return;
    areaFocusLayer.clearLayers();
    focusedLeadIds = new Set((leadsInSector || []).map((l) => l.id));
    const rad = Math.max(500, Number(sector.radius_m || 2500));
    const ring = L.circle([sector.lat, sector.lng], {
      radius: rad,
      color: "#38bdf8",
      weight: 2.4,
      dashArray: "7 5",
      fillColor: "#0ea5e9",
      fillOpacity: 0.10,
      interactive: false,
    }).addTo(areaFocusLayer);
    setHub(sector.lat, sector.lng);
    setTargetPin(sector.lat, sector.lng, `Radar Zone ${sector.label} (${(leadsInSector || []).length} companies)`, false);
    applyMarkerFocus();
    showFocusPill(`Zone ${sector.label} · ${(leadsInSector || []).length}`);
    map.fitBounds(ring.getBounds(), { padding: [46, 46], maxZoom: 13 });
    heatDirty = true;
    renderZoneLabels();
  }

  function clearFocus(notify = false) {
    if (areaFocusLayer) areaFocusLayer.clearLayers();
    focusedLeadIds = null;
    if (hudFocusEl) hudFocusEl.classList.add("hidden");
    applyMarkerFocus();
    renderZoneLabels();
    if (notify && onFocusCleared) onFocusCleared();
  }

  function getHub() {
    return { lat: hubLat, lng: hubLng };
  }

  function setBasemap(mode) {
    if (!map || mode === basemapMode) return;
    basemapMode = mode;
    if (mode === "street") {
      map.removeLayer(satLayer);
      map.removeLayer(labelLayer);
      streetLayer.addTo(map);
    } else {
      map.removeLayer(streetLayer);
      satLayer.addTo(map);
      labelLayer.addTo(map);
    }
  }

  function setRoaming(active) {
    isRoaming = !!active;
    if (containerEl) containerEl.classList.toggle("is-roaming", isRoaming);
  }

  function setSectors(sectors, fit = false) {
    if (!map || !sectorLayer) return;
    sectorLayer.clearLayers();
    sectorShapesByKey.clear();
    sectorDataByKey.clear();
    const seen = new Map();
    for (const s of sectors || []) {
      const key = s.key || `${(s.label || "Zone").trim()}|${Number(s.lat).toFixed(2)},${Number(s.lng).toFixed(2)}`;
      const prev = seen.get(key);
      if (!prev || s.status === "scanning" || (prev.status === "queued" && s.status === "done")) {
        seen.set(key, s);
      }
    }
    const bounds = [];
    for (const [key, s] of seen.entries()) {
      const circle = L.circle([s.lat, s.lng], {
        radius: Math.max(400, Number(s.radius_m || 1800)),
        ...sectorStyle(s.status),
        interactive: false,
      }).addTo(sectorLayer);
      sectorShapesByKey.set(key, circle);
      sectorDataByKey.set(key, s);
      bounds.push(circle.getBounds());
      if (s.status === "scanning") {
        setTargetPin(s.lat, s.lng, `Scanning ${s.label}: ${s.niche}`, true);
      }
    }
    if (fit && bounds.length) {
      let combined = bounds[0];
      for (let i = 1; i < bounds.length; i++) combined = combined.extend(bounds[i]);
      const ctr = combined.getCenter();
      setHub(ctr.lat, ctr.lng);
      map.fitBounds(combined, { padding: [36, 36], maxZoom: 13 });
    }
  }

  function sectorStyle(status) {
    if (status === "scanning") {
      return { color: "#22d3ee", weight: 2.2, dashArray: "6 5", fillColor: "#22d3ee", fillOpacity: 0.11 };
    }
    if (status === "done") {
      return { color: "rgba(56, 189, 248, 0.34)", weight: 1.15, dashArray: "4 5", fillOpacity: 0.015, fillColor: "#38bdf8" };
    }
    return { color: "rgba(148,163,184,0.28)", weight: 1, dashArray: "4 6", fillOpacity: 0 };
  }

  function updateSector(sector) {
    if (!map || !sector) return;
    const key = sector.key || `${(sector.label || "Zone").trim()}|${Number(sector.lat).toFixed(2)},${Number(sector.lng).toFixed(2)}`;
    sectorDataByKey.set(key, sector);
    let shape = sectorShapesByKey.get(key);
    if (!shape) {
      shape = L.circle([sector.lat, sector.lng], {
        radius: Math.max(400, Number(sector.radius_m || 1800)),
        ...sectorStyle(sector.status),
        interactive: false,
      }).addTo(sectorLayer);
      sectorShapesByKey.set(key, shape);
    } else {
      shape.setStyle(sectorStyle(sector.status));
    }
    if (sector.status === "scanning") {
      setRoaming(true);
      setTargetPin(sector.lat, sector.lng, `Scanning ${sector.label}: ${sector.niche}`, true);
      map.panTo([sector.lat, sector.lng], { animate: true, duration: 0.7 });
    }
  }

  function clearRadarPulse() {
    setRoaming(false);
    const c = computeCentroid(allLeads);
    if (c) setHub(c[0], c[1]);
  }

  function fitAll(subset = null) {
    if (!map) return;
    const pool = (Array.isArray(subset) && subset.length) ? subset : (visibleLeads.length ? visibleLeads : allLeads);
    const valid = pool.filter((l) => l.lat != null && l.lng != null);
    const c = computeCentroid(valid);
    if (c) {
      setHub(c[0], c[1]);
      // Keep points within 120km of hub so multi-city databases stay focused on the active metro
      const local = valid.filter((l) => haversineKm(c[0], c[1], l.lat, l.lng) < 120);
      const pts = (local.length ? local : valid).map((l) => L.latLng(l.lat, l.lng));
      if (pts.length > 1) {
        const b = L.latLngBounds(pts);
        const z = Math.max(10, Math.min(13, map.getBoundsZoom(b, false, L.point(64, 64))));
        map.setView(c, z, { animate: false });
      } else {
        map.setView(c, 12, { animate: false });
      }
      heatDirty = true;
      return;
    }
    map.setView([hubLat, hubLng], 12);
    heatDirty = true;
  }

  function flyToHub(lat, lng, radiusKm = 10) {
    if (!map || lat == null || lng == null) return;
    const z = radiusKm >= 16 ? 10 : (radiusKm >= 8 ? 11 : 12);
    map.setView([lat, lng], z, { animate: true });
    heatDirty = true;
  }

  function focusLead(lead) {
    if (!map || !lead || lead.lat == null || lead.lng == null) return;
    setTargetPin(lead.lat, lead.lng, `${lead.name} (${lead.overall_score})`, false);
    map.setView([lead.lat, lead.lng], Math.max(map.getZoom(), 14), { animate: true });
    const m = markersById.get(lead.id);
    if (m) m.openPopup();
    heatDirty = true;
  }

  function panBy(dx, dy) {
    if (!map) return;
    map.panBy([dx, dy], { animate: false });
    heatDirty = true;
  }

  function getZoom() {
    return map ? map.getZoom() : 12;
  }

  function getContainer() {
    return containerEl;
  }

  function zoomAroundPoint(clientX, clientY, targetZoom, animate = false) {
    if (!map || !containerEl) return null;
    const minZ = typeof map.getMinZoom === "function" ? map.getMinZoom() : 2;
    const maxZ = Math.min(typeof map.getMaxZoom === "function" ? map.getMaxZoom() : 18, 18);
    const next = Math.max(minZ, Math.min(maxZ, targetZoom));
    const rect = containerEl.getBoundingClientRect();
    const px = Math.max(0, Math.min(rect.width, clientX - rect.left));
    const py = Math.max(0, Math.min(rect.height, clientY - rect.top));
    map.setZoomAround(L.point(px, py), next, { animate: !!animate });
    heatDirty = true;
    return map.getZoom();
  }

  window.__openLeadFromMap = (id) => onSelectLead(id);

  return {
    init,
    invalidate,
    panBy,
    getZoom,
    getContainer,
    zoomAroundPoint,
    setLeads,
    upsertLead,
    setFilter,
    setHeatVisible,
    setHeatMode,
    getHeatMode,
    computeWorkIntensity,
    intensityMeta,
    setSweepVisible,
    setZonesVisible,
    setAreaSummaries,
    focusArea,
    focusSector,
    clearFocus,
    getHub,
    setBasemap,
    setRoaming,
    setTargetPin,
    setHub,
    setSectors,
    updateSector,
    clearRadarPulse,
    clearAll,
    fitAll,
    flyToHub,
    focusLead,
  };
})();
