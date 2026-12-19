/* Holo Hands — Self-Hosted MediaPipe Webcam Hand-Gesture Control & HUD for MapScout AI */

window.MapScoutGestures = (function () {
  "use strict";

  const STORAGE_KEY = "mapscout_gestures_prefs_v1";
  const MEDIAPIPE_BUNDLE = "/static/vendor/mediapipe/vision_bundle.mjs";
  const MEDIAPIPE_WASM = "/static/vendor/mediapipe/wasm";
  const MEDIAPIPE_MODEL = "/static/vendor/mediapipe/hand_landmarker.task";

  const VIEW_ORDER = [
    { id: "radar", label: "Live Radar" },
    { id: "clients", label: "Potential Clients" },
    { id: "pipeline", label: "Sales Pipeline" },
    { id: "leads", label: "Companies" },
    { id: "organizer", label: "Lead Organizer" },
    { id: "locations", label: "Locations" },
    { id: "tasks", label: "Follow-ups" },
    { id: "outreach", label: "Outreach Hub" },
    { id: "analytics", label: "Analytics" },
    { id: "reports", label: "Daily Reports" },
    { id: "schedules", label: "Schedule" },
    { id: "settings", label: "Settings" },
  ];

  // MediaPipe 21-point hand skeleton connections
  const HAND_CONNECTIONS = [
    [0, 1], [1, 2], [2, 3], [3, 4],       // Thumb
    [0, 5], [5, 6], [6, 7], [7, 8],       // Index
    [5, 9], [9, 10], [10, 11], [11, 12],  // Middle
    [9, 13], [13, 14], [14, 15], [15, 16],// Ring
    [13, 17], [0, 17], [17, 18], [18, 19], [19, 20], // Pinky & palm
  ];

  const RADIAL_SLICES = [
    { id: "radar",    label: "Radar",    sub: "Live map",     icon: "M12 3a9 9 0 1 0 9 9h-9V3Zm0 0a9 9 0 0 1 9 9" },
    { id: "leads",    label: "Companies",sub: "All leads",    icon: "M4 6h16M4 12h16M4 18h10" },
    { id: "locations",label: "Locations",sub: "Country tree", icon: "M12 21s-6-5.2-6-10a6 6 0 1 1 12 0c0 4.8-6 10-6 10Zm0-7a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z" },
    { id: "command",  label: "Command",  sub: "Open ⌘K",      icon: "M5 7l5 5-5 5M12 17h7" },
    { id: "keyboard", label: "Keyboard", sub: "Holo deck",    icon: "M3 7a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm4 3h2m3 0h2m3 0h1M6 14h12" },
    { id: "reset",    label: "Fit / Top",sub: "Center view",  icon: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" },
  ];

  const KB_LAYERS = {
    alpha: [
      ["q", "w", "e", "r", "t", "y", "u", "i", "o", "p"],
      ["a", "s", "d", "f", "g", "h", "j", "k", "l"],
      ["SHIFT", "z", "x", "c", "v", "b", "n", "m", "BACK"],
      ["NUM", "/", "SPACE", ".", "-", "ENTER"],
    ],
    num: [
      ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"],
      ["-", "/", ":", ";", "(", ")", "₹", "&", "@", "#"],
      ["SYM", ".", ",", "?", "!", "'", "_", "+", "BACK"],
      ["ABC", "@", "SPACE", ".com", ",", "ENTER"],
    ],
    sym: [
      ["[", "]", "{", "}", "#", "%", "^", "*", "+", "="],
      ["_", "\\", "|", "~", "<", ">", "$", "€", "£", "¥"],
      ["NUM", ".", ",", "?", "!", "\"", "`", ":", "BACK"],
      ["ABC", "/", "SPACE", "-", "_", "ENTER"],
    ],
  };

  const DEFAULT_PREFS = {
    sensitivity: 1.15,
    pinchEngage: 0.34,
    margin: 0.14,
    brightness: 112,
    mirror: true,
    fullSkeleton: true,
    autoKeyboard: false,
    soundFx: false,
    forceCpu: false,
    minCutoff: 1.35,
    beta: 0.012,
  };

  const INTERACTIVE_SEL = [
    "button", "a[href]", "input", "select", "textarea", "summary", "label[for]",
    "[role='button']", "[role='tab']", ".nav-item", ".leaflet-interactive",
    ".loc-area-pill", ".loc-city-head", ".loc-country-head", ".org-recipe",
    ".kb-card", ".lead-row", ".cmd-chip", ".holo-key", ".gesture-radial-slice",
    ".area-chip", ".pack-chip", ".preset-pill",
  ].join(",");

  // ---- Utilities ----
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }

  function dist2(a, b) {
    const dx = a.x - b.x;
    const dy = a.y - b.y;
    return Math.hypot(dx, dy);
  }

  function loadPrefs() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return { ...DEFAULT_PREFS };
      const parsed = JSON.parse(raw);
      return { ...DEFAULT_PREFS, ...(parsed && typeof parsed === "object" ? parsed : {}) };
    } catch {
      return { ...DEFAULT_PREFS };
    }
  }

  function savePrefs() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
    } catch { /* ignore quota */ }
  }

  // ---- One Euro Filter (jitter-free cursor with low latency) ----
  class LowPass {
    constructor() { this.y = null; }
    filter(x, alpha) {
      if (this.y === null) { this.y = x; return x; }
      this.y = alpha * x + (1 - alpha) * this.y;
      return this.y;
    }
    reset() { this.y = null; }
  }

  class OneEuro2D {
    constructor() {
      this.xF = new LowPass();
      this.dxF = new LowPass();
      this.yF = new LowPass();
      this.dyF = new LowPass();
      this.prevX = null;
      this.prevY = null;
      this.prevT = null;
    }
    _alpha(cutoff, dt) {
      const tau = 1 / (2 * Math.PI * cutoff);
      return 1 / (1 + tau / dt);
    }
    filter(x, y, tMs, minCutoff, beta) {
      if (this.prevT === null) {
        this.prevT = tMs;
        this.prevX = x;
        this.prevY = y;
        return { x: this.xF.filter(x, 1), y: this.yF.filter(y, 1) };
      }
      const dt = Math.max(0.004, Math.min(0.25, (tMs - this.prevT) / 1000));
      this.prevT = tMs;
      const dx = (x - this.prevX) / dt;
      const dy = (y - this.prevY) / dt;
      this.prevX = x;
      this.prevY = y;
      const aD = this._alpha(1.0, dt);
      const edx = this.dxF.filter(dx, aD);
      const edy = this.dyF.filter(dy, aD);
      const speed = Math.hypot(edx, edy);
      const cutoff = minCutoff + beta * speed;
      const a = this._alpha(cutoff, dt);
      return { x: this.xF.filter(x, a), y: this.yF.filter(y, a) };
    }
    reset() {
      this.xF.reset(); this.dxF.reset();
      this.yF.reset(); this.dyF.reset();
      this.prevX = this.prevY = this.prevT = null;
    }
  }

  // ---- Subtle Web Audio Sci-Fi FX (opt-in, default OFF) ----
  let audioCtx = null;
  function playTone(kind) {
    if (!prefs.soundFx) return;
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
      const now = audioCtx.currentTime;
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      if (kind === "click") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(920, now);
        osc.frequency.exponentialRampToValueAtTime(420, now + 0.055);
        gain.gain.setValueAtTime(0.055, now);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.06);
        osc.start(now); osc.stop(now + 0.065);
      } else if (kind === "radial") {
        osc.type = "triangle";
        osc.frequency.setValueAtTime(480, now);
        osc.frequency.exponentialRampToValueAtTime(860, now + 0.11);
        gain.gain.setValueAtTime(0.06, now);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.13);
        osc.start(now); osc.stop(now + 0.14);
      } else if (kind === "swipe") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(320, now);
        osc.frequency.exponentialRampToValueAtTime(740, now + 0.12);
        gain.gain.setValueAtTime(0.05, now);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.14);
        osc.start(now); osc.stop(now + 0.15);
      } else if (kind === "key") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(1180, now);
        osc.frequency.exponentialRampToValueAtTime(680, now + 0.03);
        gain.gain.setValueAtTime(0.035, now);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.035);
        osc.start(now); osc.stop(now + 0.04);
      } else if (kind === "clutch") {
        osc.type = "sine";
        osc.frequency.setValueAtTime(380, now);
        osc.frequency.exponentialRampToValueAtTime(240, now + 0.08);
        gain.gain.setValueAtTime(0.04, now);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.09);
        osc.start(now); osc.stop(now + 0.095);
      }
    } catch { /* ignore audio errors */ }
  }

  // ---- Module State ----
  let ctx = {};
  let prefs = loadPrefs();
  let dom = null;
  let initialized = false;

  let isOpen = false;
  let mode = "idle"; // idle | loading | live | demo | error
  let delegateName = "—";
  let paused = false;
  let minimized = false;
  let activeSubpanel = null; // null | "guide" | "settings"
  let errorInfo = null;

  // MediaPipe & webcam
  let stream = null;
  let landmarker = null;
  let landmarkerPromise = null;
  let lastVideoTime = -1;
  let rafId = 0;
  let camSessionSeq = 0;
  let lastInferTs = 0;
  let nextInferAt = 0;
  let slowGpuStreak = 0;
  let inferErrStreak = 0;
  let switchingDelegate = false;
  let cachedModelBytes = null;
  let permWatchBound = false;

  // FPS telemetry
  let fpsFrames = 0;
  let inferFrames = 0;
  let fpsLastT = 0;
  let fpsValue = 0;

  // Tracking & gesture state
  const cursorFilter = new OneEuro2D();
  let hasHand = false;
  let handCount = 0;
  let latestHands = []; // normalized landmarks arrays (display coordinates, mirrored if prefs.mirror)
  let cursorX = window.innerWidth * 0.5;
  let cursorY = window.innerHeight * 0.5;
  let gestureState = "IDLE"; // IDLE | POINT | PINCH | DRAG | RADIAL | SCROLL | CLUTCH | ZOOM | SWIPE | ESC_HOLD
  let hoveredEl = null;

  // Pinch state machine
  let isPinching = false;
  let pinchStartT = 0;
  let pinchStartX = 0;
  let pinchStartY = 0;
  let pinchLastX = 0;
  let pinchLastY = 0;
  let pinchDragging = false;
  let pinchDragTarget = null; // "map" | Element | "window"
  let pinchHoldProgress = 0;
  let pinchRatio = 1;
  let pinchSuppressReleaseClick = false;

  // Two-finger scroll
  let scrollLastY = null;

  // Open-palm swipe history
  let palmHistory = [];
  let swipeCooldownUntil = 0;

  // 3-finger escape hold
  let escHoldStart = 0;
  let escCooldownUntil = 0;

  // Two-hand zoom
  let zoomActive = false;
  let zoomBaseDist = 0;
  let zoomBaseMapZoom = 12;
  let zoomLastApplied = 12;
  let zoomMidX = 0;
  let zoomMidY = 0;
  let zoomP1 = null;
  let zoomP2 = null;
  let zoomFactor = 1;

  // Visual FX queues
  const trail = [];
  const ripples = [];
  let swipeFx = null; // { dir: -1|1, startT, label }
  let bannerTimer = 0;
  let scrollVelFx = 0;

  // Radial menu
  let radialOpen = false;
  let radialCX = 0;
  let radialCY = 0;
  let radialActiveIdx = -1;

  // Holographic virtual keyboard
  let kbOpen = false;
  let kbLayer = "alpha";
  let kbShift = false;
  let lastFocusedInput = null;
  let kbBuffer = "";

  // Demo simulation state (never hijacks normal mouse clicks!)
  const sim = {
    x: window.innerWidth * 0.45,
    y: window.innerHeight * 0.48,
    pointerSeen: false,
    pinch: false,
    fist: false,
    scroll: false,
    scrollDir: 0,
    twoHandZoom: null, // { startT, dur, dir: 1|-1, baseZoom }
    swipeAnim: null,   // { startT, dur, dir: 1|-1 }
    pulsePinchUntil: 0,
  };

  // ---- Auth gate guard ----
  function isAuthLocked() {
    const el = document.getElementById("authOverlay");
    return !!(el && !el.classList.contains("hidden"));
  }

  // ---- Build DOM lazily on first open (keeps idle DOM clean) ----
  function ensureDom() {
    if (dom) return dom;

    // 1. Full-viewport transparent holographic HUD canvas
    const hudCanvas = document.createElement("canvas");
    hudCanvas.id = "gestureHudCanvas";
    hudCanvas.className = "gesture-hud-canvas hidden";
    hudCanvas.setAttribute("aria-hidden", "true");
    document.body.appendChild(hudCanvas);

    // 2. Brief discrete-event banner (top-center)
    const banner = document.createElement("div");
    banner.id = "gestureBanner";
    banner.className = "gesture-banner hidden";
    banner.setAttribute("role", "status");
    banner.setAttribute("aria-live", "polite");
    document.body.appendChild(banner);

    // 3. 6-Slice Radial Command Wheel
    const radial = document.createElement("div");
    radial.id = "gestureRadial";
    radial.className = "gesture-radial hidden";
    radial.setAttribute("role", "menu");
    radial.setAttribute("aria-label", "Gesture quick command wheel");
    radial.innerHTML = buildRadialHtml();
    document.body.appendChild(radial);

    // 4. Draggable compact PiP Dock
    const dock = document.createElement("aside");
    dock.id = "gestureDock";
    dock.className = "gesture-dock hidden";
    dock.setAttribute("aria-label", "Holo Hands gesture control panel");
    dock.innerHTML = `
      <div class="gd-head" id="gdDragHandle" title="Drag to reposition">
        <div class="gd-head-left">
          <span class="gd-dot" id="gdDot"></span>
          <span class="gd-title">HOLO HANDS</span>
          <span class="gd-mode-pill" id="gdModePill">IDLE</span>
        </div>
        <div class="gd-head-actions">
          <button type="button" class="gd-icon-btn" id="gdMinBtn" title="Minimize dock" aria-label="Minimize">
            <svg viewBox="0 0 16 16" fill="none"><path d="M3.5 8.5h9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
          </button>
          <button type="button" class="gd-icon-btn" id="gdCloseBtn" title="Turn off &amp; stop camera (Alt+H)" aria-label="Close">
            <svg viewBox="0 0 16 16" fill="none"><path d="M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
          </button>
        </div>
      </div>

      <div class="gd-body" id="gdBody">
        <div class="gd-viewport" id="gdViewport">
          <video id="gdVideo" class="gd-video" playsinline muted autoplay></video>
          <canvas id="gdCanvas" class="gd-canvas" width="260" height="162"></canvas>
          <div class="gd-brackets" aria-hidden="true">
            <span class="gd-b tl"></span><span class="gd-b tr"></span>
            <span class="gd-b bl"></span><span class="gd-b br"></span>
          </div>
          <div class="gd-scanline" aria-hidden="true"></div>
          <div class="gd-telem mono" id="gdTelem">0 FPS · 0 HANDS</div>
          <div class="gd-delegate mono" id="gdDelegate">—</div>
          <div class="gd-state-tag mono" id="gdStateTag">STANDBY</div>

          <div class="gd-overlay hidden" id="gdLoadingOverlay">
            <div class="gd-load-card">
              <div class="gd-spinner" aria-hidden="true"></div>
              <div class="gd-overlay-title" id="gdLoadingTitle">Starting camera…</div>
              <div class="gd-overlay-sub" id="gdLoadingSub">Allow webcam access when prompted</div>
              <div class="gd-prog-track hidden" id="gdProgTrack"><div class="gd-prog-fill" id="gdProgFill"></div></div>
            </div>
          </div>

          <div class="gd-overlay gd-overlay-err hidden" id="gdErrorOverlay">
            <svg class="gd-err-ico" viewBox="0 0 24 24" fill="none"><path d="M12 9v4m0 3.5h.01M10.3 4.3 2.9 17.1A2 2 0 0 0 4.6 20h14.8a2 2 0 0 0 1.7-2.9L13.7 4.3a2 2 0 0 0-3.4 0Z" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
            <div class="gd-overlay-title" id="gdErrTitle">Camera unavailable</div>
            <div class="gd-overlay-sub" id="gdErrMsg"></div>
            <div class="gd-err-code mono hidden" id="gdErrCode"></div>
            <div class="gd-err-actions">
              <button type="button" class="btn btn-primary btn-xs" id="gdRetryBtn">Retry Camera</button>
              <button type="button" class="btn btn-secondary btn-xs" id="gdStartDemoBtn">Try Demo Sim</button>
            </div>
          </div>
        </div>

        <div class="gd-sim-bar hidden" id="gdSimBar">
          <div class="gd-sim-note">
            <span class="gd-sim-badge">SIM</span>
            <span>Move mouse to aim · <kbd>Shift</kbd> pinch/radial · <kbd>[</kbd><kbd>]</kbd> swipe · <kbd>F</kbd> clutch</span>
          </div>
          <div class="gd-sim-chips">
            <button type="button" class="gd-chip" data-sim="pinch">Pinch</button>
            <button type="button" class="gd-chip" data-sim="radial">Radial</button>
            <button type="button" class="gd-chip" data-sim="swipe_prev">‹ View</button>
            <button type="button" class="gd-chip" data-sim="swipe_next">View ›</button>
            <button type="button" class="gd-chip" data-sim="zoom_in">Zoom +</button>
            <button type="button" class="gd-chip" data-sim="zoom_out">Zoom −</button>
            <button type="button" class="gd-chip" data-sim="clutch" id="gdSimClutchChip">Clutch</button>
          </div>
        </div>

        <div class="gd-controls">
          <button type="button" class="gd-ctl-btn" id="gdPauseBtn" title="Pause / resume gesture tracking">
            <svg viewBox="0 0 16 16" fill="none"><path d="M5.5 3.5v9M10.5 3.5v9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
            <span>Pause</span>
          </button>
          <button type="button" class="gd-ctl-btn" id="gdModeBtn" title="Switch between live webcam and interactive demo simulator">
            <svg viewBox="0 0 16 16" fill="none"><rect x="2.2" y="4" width="8.6" height="8" rx="1.6" stroke="currentColor" stroke-width="1.4"/><path d="M10.8 6.8l3-1.8v6l-3-1.8" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>
            <span id="gdModeBtnLabel">Demo Sim</span>
          </button>
          <button type="button" class="gd-ctl-btn" id="gdKbBtn" title="Toggle curved holographic keyboard (Alt+K)">
            <svg viewBox="0 0 16 16" fill="none"><rect x="1.8" y="3.8" width="12.4" height="8.4" rx="1.6" stroke="currentColor" stroke-width="1.35"/><path d="M4.2 6.8h1.2m1.9 0h1.4m1.9 0h1.2M4.5 9.6h7" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/></svg>
            <span>Keys</span>
          </button>
          <button type="button" class="gd-ctl-btn" id="gdGuideBtn" title="Gesture guide &amp; shortcuts">
            <svg viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="5.8" stroke="currentColor" stroke-width="1.35"/><path d="M6.6 6.3a1.5 1.5 0 1 1 2.2 1.3c-.5.3-.8.6-.8 1.2m0 2h.01" stroke="currentColor" stroke-width="1.35" stroke-linecap="round"/></svg>
            <span>Guide</span>
          </button>
          <button type="button" class="gd-ctl-btn" id="gdSettingsBtn" title="Tracking sensitivity &amp; HUD settings">
            <svg viewBox="0 0 16 16" fill="none"><circle cx="8" cy="8" r="2.2" stroke="currentColor" stroke-width="1.35"/><path d="M8 2.2v1.6m0 8.4v1.6M2.2 8h1.6m8.4 0h1.6M3.9 3.9l1.1 1.1m6 6 1.1 1.1m0-8.2-1.1 1.1m-6 6-1.1 1.1" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>
            <span>Tune</span>
          </button>
        </div>

        <div class="gd-subpanel hidden" id="gdGuidePanel">
          <div class="gd-sub-head">
            <strong>Hand Gestures</strong>
            <span class="mono gd-sub-hint">Alt+H · Alt+K · Esc</span>
          </div>
          <ul class="gd-guide-list">
            <li><span class="gd-g-key">Index point</span><span>Move holographic reticle &amp; highlight</span></li>
            <li><span class="gd-g-key">Quick pinch</span><span>Click button, pin, link, or focus field</span></li>
            <li><span class="gd-g-key">Pinch + drag</span><span>Pan Radar map or drag-scroll list</span></li>
            <li><span class="gd-g-key">Hold pinch 0.6s</span><span>Open 6-slice Radial Command Wheel</span></li>
            <li><span class="gd-g-key">Two fingers ↕</span><span>Index + middle up to scroll smoothly</span></li>
            <li><span class="gd-g-key">Palm swipe ↔</span><span>Open hand flick to switch views</span></li>
            <li><span class="gd-g-key">2-hand pinch</span><span>Spread / close both hands to zoom map</span></li>
            <li><span class="gd-g-key">Closed fist</span><span>Clutch &amp; freeze cursor to rest hand</span></li>
            <li><span class="gd-g-key">3-finger hold</span><span>Dismiss open modal, drawer, or wheel</span></li>
          </ul>
          <div class="gd-privacy-note">Runs 100% locally in your browser (self-hosted MediaPipe). No video ever leaves your device.</div>
        </div>

        <div class="gd-subpanel hidden" id="gdSettingsPanel">
          <div class="gd-sub-head">
            <strong>Tracking &amp; HUD</strong>
            <button type="button" class="link-btn-xs" id="gdResetPrefsBtn">Reset</button>
          </div>
          <div class="gd-pref-row">
            <label for="gpSens">Cursor speed</label>
            <input type="range" id="gpSens" min="0.7" max="1.9" step="0.05" />
            <span class="mono gd-pref-val" id="gpSensVal">1.15×</span>
          </div>
          <div class="gd-pref-row">
            <label for="gpPinch">Pinch threshold</label>
            <input type="range" id="gpPinch" min="0.22" max="0.48" step="0.02" />
            <span class="mono gd-pref-val" id="gpPinchVal">0.34</span>
          </div>
          <div class="gd-pref-row">
            <label for="gpMargin">Edge reach pad</label>
            <input type="range" id="gpMargin" min="0.06" max="0.26" step="0.02" />
            <span class="mono gd-pref-val" id="gpMarginVal">14%</span>
          </div>
          <div class="gd-pref-row">
            <label for="gpBright">Cam brightness</label>
            <input type="range" id="gpBright" min="70" max="170" step="5" />
            <span class="mono gd-pref-val" id="gpBrightVal">112%</span>
          </div>
          <div class="gd-checks">
            <label class="gd-check"><input type="checkbox" id="gpMirror" /> <span>Mirror webcam</span></label>
            <label class="gd-check"><input type="checkbox" id="gpSkel" /> <span>Full-screen skeleton</span></label>
            <label class="gd-check"><input type="checkbox" id="gpAutoKb" /> <span>Auto-open keys on input</span></label>
            <label class="gd-check"><input type="checkbox" id="gpSound" /> <span>HUD audio ticks</span></label>
            <label class="gd-check gd-check-span"><input type="checkbox" id="gpForceCpu" /> <span>Force CPU tracker (compatibility mode)</span></label>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(dock);

    // 5. Floating Curved Holographic Virtual Keyboard
    const kb = document.createElement("section");
    kb.id = "holoKeyboard";
    kb.className = "holo-kb hidden";
    kb.setAttribute("aria-label", "Holographic virtual keyboard");
    kb.innerHTML = `
      <div class="hkb-head" id="hkbDragHandle" title="Drag keyboard">
        <div class="hkb-head-left">
          <span class="hkb-badge mono">HOLO DECK</span>
          <span class="hkb-target" id="hkbTarget">Target: Inline buffer</span>
        </div>
        <div class="hkb-head-right">
          <button type="button" class="hkb-mini-btn" id="hkbClearBtn" title="Clear input">Clear</button>
          <button type="button" class="hkb-mini-btn hkb-mini-accent" id="hkbRunCmdBtn" title="Run typed text in ⌘K">Run ⌘K</button>
          <button type="button" class="gd-icon-btn" id="hkbCloseBtn" title="Close keyboard (Alt+K)" aria-label="Close keyboard">
            <svg viewBox="0 0 16 16" fill="none"><path d="M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
          </button>
        </div>
      </div>
      <div class="hkb-buffer-row" id="hkbBufferRow">
        <span class="mono hkb-prompt">&gt;_</span>
        <span class="hkb-buffer-text mono" id="hkbBufferText"></span>
        <span class="hkb-caret" aria-hidden="true"></span>
      </div>
      <div class="hkb-rows" id="hkbRows"></div>
    `;
    document.body.appendChild(kb);

    dom = {
      hudCanvas,
      hudCtx: hudCanvas.getContext("2d"),
      banner,
      radial,
      dock,
      dragHandle: dock.querySelector("#gdDragHandle"),
      dot: dock.querySelector("#gdDot"),
      modePill: dock.querySelector("#gdModePill"),
      body: dock.querySelector("#gdBody"),
      minBtn: dock.querySelector("#gdMinBtn"),
      closeBtn: dock.querySelector("#gdCloseBtn"),
      viewport: dock.querySelector("#gdViewport"),
      video: dock.querySelector("#gdVideo"),
      pipCanvas: dock.querySelector("#gdCanvas"),
      pipCtx: dock.querySelector("#gdCanvas").getContext("2d"),
      telem: dock.querySelector("#gdTelem"),
      delegate: dock.querySelector("#gdDelegate"),
      stateTag: dock.querySelector("#gdStateTag"),
      loadingOverlay: dock.querySelector("#gdLoadingOverlay"),
      loadingTitle: dock.querySelector("#gdLoadingTitle"),
      loadingSub: dock.querySelector("#gdLoadingSub"),
      progTrack: dock.querySelector("#gdProgTrack"),
      progFill: dock.querySelector("#gdProgFill"),
      errorOverlay: dock.querySelector("#gdErrorOverlay"),
      errTitle: dock.querySelector("#gdErrTitle"),
      errMsg: dock.querySelector("#gdErrMsg"),
      errCode: dock.querySelector("#gdErrCode"),
      retryBtn: dock.querySelector("#gdRetryBtn"),
      startDemoBtn: dock.querySelector("#gdStartDemoBtn"),
      simBar: dock.querySelector("#gdSimBar"),
      simClutchChip: dock.querySelector("#gdSimClutchChip"),
      pauseBtn: dock.querySelector("#gdPauseBtn"),
      modeBtn: dock.querySelector("#gdModeBtn"),
      modeBtnLabel: dock.querySelector("#gdModeBtnLabel"),
      kbBtn: dock.querySelector("#gdKbBtn"),
      guideBtn: dock.querySelector("#gdGuideBtn"),
      settingsBtn: dock.querySelector("#gdSettingsBtn"),
      guidePanel: dock.querySelector("#gdGuidePanel"),
      settingsPanel: dock.querySelector("#gdSettingsPanel"),
      resetPrefsBtn: dock.querySelector("#gdResetPrefsBtn"),
      gpSens: dock.querySelector("#gpSens"),
      gpSensVal: dock.querySelector("#gpSensVal"),
      gpPinch: dock.querySelector("#gpPinch"),
      gpPinchVal: dock.querySelector("#gpPinchVal"),
      gpMargin: dock.querySelector("#gpMargin"),
      gpMarginVal: dock.querySelector("#gpMarginVal"),
      gpBright: dock.querySelector("#gpBright"),
      gpBrightVal: dock.querySelector("#gpBrightVal"),
      gpMirror: dock.querySelector("#gpMirror"),
      gpSkel: dock.querySelector("#gpSkel"),
      gpAutoKb: dock.querySelector("#gpAutoKb"),
      gpSound: dock.querySelector("#gpSound"),
      gpForceCpu: dock.querySelector("#gpForceCpu"),
      kb,
      kbDragHandle: kb.querySelector("#hkbDragHandle"),
      kbTarget: kb.querySelector("#hkbTarget"),
      kbBufferRow: kb.querySelector("#hkbBufferRow"),
      kbBufferText: kb.querySelector("#hkbBufferText"),
      kbRows: kb.querySelector("#hkbRows"),
      kbClearBtn: kb.querySelector("#hkbClearBtn"),
      kbRunCmdBtn: kb.querySelector("#hkbRunCmdBtn"),
      kbCloseBtn: kb.querySelector("#hkbCloseBtn"),
    };

    bindDomEvents();
    syncPrefsUi();
    renderKeyboard();
    resizeHud();
    return dom;
  }

  function buildRadialHtml() {
    const r = 98;
    let html = `<div class="gesture-radial-core" aria-hidden="true"><span class="mono">HUD</span></div>`;
    RADIAL_SLICES.forEach((s, i) => {
      const ang = (-90 + i * (360 / RADIAL_SLICES.length)) * (Math.PI / 180);
      const x = Math.round(Math.cos(ang) * r);
      const y = Math.round(Math.sin(ang) * r);
      html += `
        <button type="button" class="gesture-radial-slice" data-radial-idx="${i}" data-radial-id="${esc(s.id)}"
          style="transform: translate(calc(-50% + ${x}px), calc(-50% + ${y}px));" role="menuitem">
          <svg viewBox="0 0 24 24" fill="none"><path d="${s.icon}" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>
          <span class="grs-label">${esc(s.label)}</span>
          <span class="grs-sub">${esc(s.sub)}</span>
        </button>`;
    });
    return html;
  }

  function makeDraggable(panelEl, handleEl) {
    let dragging = false;
    let startX = 0, startY = 0, origLeft = 0, origTop = 0;

    handleEl.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button")) return;
      dragging = true;
      const rect = panelEl.getBoundingClientRect();
      origLeft = rect.left;
      origTop = rect.top;
      startX = e.clientX;
      startY = e.clientY;
      panelEl.style.left = `${origLeft}px`;
      panelEl.style.top = `${origTop}px`;
      panelEl.style.right = "auto";
      panelEl.style.bottom = "auto";
      panelEl.style.transform = "none";
      handleEl.setPointerCapture?.(e.pointerId);
      e.preventDefault();
    });

    window.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const rect = panelEl.getBoundingClientRect();
      const nx = clamp(origLeft + (e.clientX - startX), 8, Math.max(8, window.innerWidth - rect.width - 8));
      const ny = clamp(origTop + (e.clientY - startY), 8, Math.max(8, window.innerHeight - rect.height - 8));
      panelEl.style.left = `${nx}px`;
      panelEl.style.top = `${ny}px`;
    });

    window.addEventListener("pointerup", () => { dragging = false; });
  }

  function bindDomEvents() {
    makeDraggable(dom.dock, dom.dragHandle);
    makeDraggable(dom.kb, dom.kbDragHandle);

    dom.closeBtn.addEventListener("click", () => close());
    dom.minBtn.addEventListener("click", () => {
      minimized = !minimized;
      dom.dock.classList.toggle("is-minimized", minimized);
      dom.minBtn.title = minimized ? "Expand dock" : "Minimize dock";
    });
    dom.pauseBtn.addEventListener("click", () => setPaused(!paused));
    dom.retryBtn.addEventListener("click", () => startCamera());
    dom.startDemoBtn.addEventListener("click", () => startDemo());
    dom.modeBtn.addEventListener("click", () => {
      if (mode === "demo") startCamera();
      else startDemo();
    });
    dom.kbBtn.addEventListener("click", () => toggleKeyboard());
    dom.guideBtn.addEventListener("click", () => setSubpanel(activeSubpanel === "guide" ? null : "guide"));
    dom.settingsBtn.addEventListener("click", () => setSubpanel(activeSubpanel === "settings" ? null : "settings"));

    dom.simBar.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-sim]");
      if (!btn) return;
      triggerSimGesture(btn.dataset.sim);
    });

    // Settings bindings
    const onRange = () => {
      prefs.sensitivity = parseFloat(dom.gpSens.value);
      prefs.pinchEngage = parseFloat(dom.gpPinch.value);
      prefs.margin = parseFloat(dom.gpMargin.value);
      prefs.brightness = parseInt(dom.gpBright.value, 10);
      savePrefs();
      syncPrefsUi();
    };
    [dom.gpSens, dom.gpPinch, dom.gpMargin, dom.gpBright].forEach((el) => el.addEventListener("input", onRange));

    const onCheck = () => {
      const prevCpu = !!prefs.forceCpu;
      prefs.mirror = !!dom.gpMirror.checked;
      prefs.fullSkeleton = !!dom.gpSkel.checked;
      prefs.autoKeyboard = !!dom.gpAutoKb.checked;
      prefs.soundFx = !!dom.gpSound.checked;
      prefs.forceCpu = !!dom.gpForceCpu.checked;
      savePrefs();
      syncPrefsUi();
      if (prevCpu !== prefs.forceCpu && isOpen && mode === "live" && !switchingDelegate) {
        switchingDelegate = true;
        showBanner(prefs.forceCpu ? "Switching to CPU tracker…" : "Switching to auto GPU/CPU…");
        if (!prefs.forceCpu && landmarker) { try { landmarker.close?.(); } catch { /* ignore */ } landmarker = null; }
        ensureLandmarker(prefs.forceCpu)
          .then(() => { if (dom) dom.delegate.textContent = delegateName; showBanner(`Tracker ready · ${delegateName}`); })
          .catch(() => {})
          .finally(() => { switchingDelegate = false; });
      }
    };
    [dom.gpMirror, dom.gpSkel, dom.gpAutoKb, dom.gpSound, dom.gpForceCpu].forEach((el) => el.addEventListener("change", onCheck));

    dom.resetPrefsBtn.addEventListener("click", () => {
      prefs = { ...DEFAULT_PREFS };
      savePrefs();
      syncPrefsUi();
      showBanner("Settings reset to defaults");
    });

    // Radial slice direct mouse/pinch click
    dom.radial.addEventListener("click", (e) => {
      const btn = e.target.closest(".gesture-radial-slice");
      if (!btn) return;
      const idx = parseInt(btn.dataset.radialIdx, 10);
      if (!Number.isNaN(idx)) executeRadialSlice(idx);
    });
    dom.radial.addEventListener("pointermove", (e) => {
      const btn = e.target.closest(".gesture-radial-slice");
      if (btn) setRadialActive(parseInt(btn.dataset.radialIdx, 10));
    });

    // Keyboard interactions (mousedown preventDefault keeps focus in target input!)
    dom.kb.addEventListener("mousedown", (e) => {
      if (e.target.closest("button")) e.preventDefault();
    });
    dom.kbRows.addEventListener("click", (e) => {
      const keyBtn = e.target.closest(".holo-key");
      if (!keyBtn) return;
      pressHoloKey(keyBtn.dataset.key);
    });
    dom.kbClearBtn.addEventListener("click", clearHoloTarget);
    dom.kbRunCmdBtn.addEventListener("click", () => {
      const val = getHoloText().trim();
      toggleKeyboard(false);
      if (ctx.runCommand) ctx.runCommand(val || "/potential");
      else ctx.openCmdModal?.(val || "/potential");
    });
    dom.kbCloseBtn.addEventListener("click", () => toggleKeyboard(false));
  }

  function syncPrefsUi() {
    if (!dom) return;
    dom.gpSens.value = String(prefs.sensitivity);
    dom.gpSensVal.textContent = `${prefs.sensitivity.toFixed(2)}×`;
    dom.gpPinch.value = String(prefs.pinchEngage);
    dom.gpPinchVal.textContent = prefs.pinchEngage.toFixed(2);
    dom.gpMargin.value = String(prefs.margin);
    dom.gpMarginVal.textContent = `${Math.round(prefs.margin * 100)}%`;
    dom.gpBright.value = String(prefs.brightness);
    dom.gpBrightVal.textContent = `${prefs.brightness}%`;
    dom.gpMirror.checked = !!prefs.mirror;
    dom.gpSkel.checked = !!prefs.fullSkeleton;
    dom.gpAutoKb.checked = !!prefs.autoKeyboard;
    dom.gpSound.checked = !!prefs.soundFx;
    dom.gpForceCpu.checked = !!prefs.forceCpu;

    dom.video.style.filter = `brightness(${prefs.brightness}%) contrast(1.08) saturate(0.72)`;
    dom.video.classList.toggle("is-mirrored", !!prefs.mirror);
  }

  function setSubpanel(which) {
    activeSubpanel = which;
    if (!dom) return;
    dom.guidePanel.classList.toggle("hidden", which !== "guide");
    dom.settingsPanel.classList.toggle("hidden", which !== "settings");
    dom.guideBtn.classList.toggle("is-active", which === "guide");
    dom.settingsBtn.classList.toggle("is-active", which === "settings");
    keepDockInBounds();
  }

  function keepDockInBounds() {
    if (!dom || !dom.dock || dom.dock.classList.contains("hidden")) return;
    const rect = dom.dock.getBoundingClientRect();
    if (dom.dock.style.left && dom.dock.style.left !== "auto") {
      const nx = clamp(rect.left, 8, Math.max(8, window.innerWidth - rect.width - 8));
      const ny = clamp(rect.top, 8, Math.max(8, window.innerHeight - rect.height - 8));
      dom.dock.style.left = `${nx}px`;
      dom.dock.style.top = `${ny}px`;
    }
  }

  function resizeHud() {
    if (!dom) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = window.innerWidth;
    const h = window.innerHeight;
    if (dom.hudCanvas.width !== Math.round(w * dpr) || dom.hudCanvas.height !== Math.round(h * dpr)) {
      dom.hudCanvas.width = Math.round(w * dpr);
      dom.hudCanvas.height = Math.round(h * dpr);
      dom.hudCanvas.style.width = `${w}px`;
      dom.hudCanvas.style.height = `${h}px`;
    }
    dom.hudCtx.setTransform(dpr, 0, 0, dpr, 0, 0);
    keepDockInBounds();
  }

  function updateTriggerButton() {
    const btn = document.getElementById("toggleGesturesBtn");
    if (!btn) return;
    btn.setAttribute("aria-pressed", String(isOpen));
    btn.classList.toggle("is-live", isOpen && mode === "live" && !paused);
    btn.classList.toggle("is-demo", isOpen && mode === "demo" && !paused);
    btn.classList.toggle("is-paused", isOpen && paused);
    btn.classList.toggle("is-loading", isOpen && mode === "loading");
    btn.classList.toggle("is-err", isOpen && mode === "error");
    const lbl = btn.querySelector(".gesture-btn-label");
    if (lbl) {
      if (!isOpen) lbl.textContent = "Hands";
      else if (paused) lbl.textContent = "Hands Paused";
      else if (mode === "live") lbl.textContent = "Hands Live";
      else if (mode === "demo") lbl.textContent = "Hands Sim";
      else if (mode === "loading") lbl.textContent = "Loading…";
      else lbl.textContent = "Hands";
    }
  }

  function updateDockUi() {
    if (!dom) return;
    dom.dock.classList.toggle("hidden", !isOpen);
    dom.dock.dataset.mode = paused ? "paused" : mode;
    dom.hudCanvas.classList.toggle("hidden", !isOpen || (mode !== "live" && mode !== "demo"));

    dom.loadingOverlay.classList.toggle("hidden", mode !== "loading");
    dom.errorOverlay.classList.toggle("hidden", mode !== "error");
    dom.simBar.classList.toggle("hidden", mode !== "demo");

    if (mode === "error" && errorInfo) {
      dom.errTitle.textContent = errorInfo.title;
      dom.errMsg.textContent = errorInfo.message;
      if (errorInfo.code) {
        dom.errCode.textContent = errorInfo.code;
        dom.errCode.classList.remove("hidden");
      } else {
        dom.errCode.classList.add("hidden");
      }
    }

    const pillText = paused ? "PAUSED"
      : mode === "live" ? "LIVE CAM"
      : mode === "demo" ? "DEMO SIM"
      : mode === "loading" ? "LOADING"
      : mode === "error" ? "BLOCKED"
      : "IDLE";
    dom.modePill.textContent = pillText;
    dom.delegate.textContent = mode === "demo" ? "SIM" : delegateName;
    dom.modeBtnLabel.textContent = mode === "demo" ? "Live Cam" : "Demo Sim";
    dom.modeBtn.classList.remove("is-active");
    dom.dock.classList.toggle("is-kb-open", kbOpen);

    dom.pauseBtn.classList.toggle("is-active", paused);
    dom.pauseBtn.querySelector("span").textContent = paused ? "Resume" : "Pause";
    dom.pauseBtn.querySelector("svg").innerHTML = paused
      ? `<path d="M5 3.6l7.2 4.4L5 12.4V3.6Z" fill="currentColor"/>`
      : `<path d="M5.5 3.5v9M10.5 3.5v9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>`;

    dom.kbBtn.classList.toggle("is-active", kbOpen);
    if (dom.simClutchChip) dom.simClutchChip.classList.toggle("is-active", sim.fist);

    updateTriggerButton();
  }

  function showBanner(text, ms = 1250) {
    if (!dom) return;
    dom.banner.textContent = text;
    dom.banner.classList.remove("hidden");
    dom.banner.classList.add("is-show");
    clearTimeout(bannerTimer);
    bannerTimer = setTimeout(() => {
      dom?.banner.classList.remove("is-show");
      setTimeout(() => dom?.banner.classList.add("hidden"), 200);
    }, ms);
  }

  // ---- MediaPipe Loader (lazy, cached, 100% self-hosted) ----
  function isSoftwareWebGL() {
    try {
      const c = document.createElement("canvas");
      const gl = c.getContext("webgl2") || c.getContext("webgl");
      if (!gl) return true;
      const dbg = gl.getExtension("WEBGL_debug_renderer_info");
      if (!dbg) return false;
      const renderer = String(gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) || "");
      return /swiftshader|llvmpipe|software|basic render|mesa offscreen|angle.*warp/i.test(renderer);
    } catch {
      return true;
    }
  }

  async function fetchModelWithProgress(onProgress) {
    if (cachedModelBytes) return cachedModelBytes;
    const resp = await fetch(MEDIAPIPE_MODEL);
    if (!resp.ok) throw Object.assign(new Error(`Model HTTP ${resp.status}`), { name: "ModelFetchError" });
    const total = parseInt(resp.headers.get("content-length") || "0", 10) || 7819105;
    if (!resp.body || !resp.body.getReader) {
      const buf = new Uint8Array(await resp.arrayBuffer());
      cachedModelBytes = buf;
      onProgress?.(1, buf.byteLength, buf.byteLength);
      return buf;
    }
    const reader = resp.body.getReader();
    const chunks = [];
    let received = 0;
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (value) {
        chunks.push(value);
        received += value.byteLength;
        onProgress?.(clamp(received / total, 0, 1), received, total);
      }
    }
    const out = new Uint8Array(received);
    let offset = 0;
    for (const ch of chunks) { out.set(ch, offset); offset += ch.byteLength; }
    cachedModelBytes = out;
    return out;
  }

  function setLoadStatus(title, sub, pct = null) {
    if (!dom) return;
    dom.loadingTitle.textContent = title;
    dom.loadingSub.textContent = sub || "";
    if (pct === null) {
      dom.progTrack.classList.add("hidden");
    } else {
      dom.progTrack.classList.remove("hidden");
      dom.progFill.style.width = `${Math.round(clamp(pct, 0, 1) * 100)}%`;
    }
  }

  async function ensureLandmarker(forceCpu = false) {
    const wantCpu = !!(forceCpu || prefs.forceCpu);
    if (landmarker && (!wantCpu || delegateName === "CPU")) return landmarker;
    if (landmarkerPromise) return landmarkerPromise;

    landmarkerPromise = (async () => {
      setLoadStatus("Camera live · Step 1/3", "Loading local MediaPipe runtime…", 0.08);
      const vision = await import(MEDIAPIPE_BUNDLE);
      const { FilesetResolver, HandLandmarker } = vision;
      setLoadStatus("Camera live · Step 2/3", "Loading local WASM engine…", 0.25);
      const fileset = await FilesetResolver.forVisionTasks(MEDIAPIPE_WASM);

      const modelBytes = await fetchModelWithProgress((frac, got, tot) => {
        const mbGot = (got / (1024 * 1024)).toFixed(1);
        const mbTot = (tot / (1024 * 1024)).toFixed(1);
        setLoadStatus("Camera live · Step 3/3", `Loading 21-pt model ${Math.round(frac * 100)}% (${mbGot}/${mbTot} MB)`, 0.3 + frac * 0.6);
      });

      const baseOpts = {
        runningMode: "VIDEO",
        numHands: 2,
        minHandDetectionConfidence: 0.45,
        minHandPresenceConfidence: 0.45,
        minTrackingConfidence: 0.45,
      };

      const preferCpu = wantCpu || isSoftwareWebGL();
      setLoadStatus("Camera live · Initializing", preferCpu ? "Starting CPU tracker…" : "Starting GPU tracker…", 0.94);
      if (!preferCpu) {
        try {
          const hl = await HandLandmarker.createFromOptions(fileset, {
            ...baseOpts,
            baseOptions: { modelAssetBuffer: modelBytes.slice(0), delegate: "GPU" },
          });
          if (landmarker && landmarker !== hl) { try { landmarker.close?.(); } catch { /* ignore */ } }
          delegateName = "GPU";
          lastInferTs = 0;
          slowGpuStreak = 0;
          inferErrStreak = 0;
          landmarker = hl;
          return hl;
        } catch {
          setLoadStatus("Camera live · Initializing", "GPU unavailable — starting CPU tracker…", 0.95);
        }
      }
      const hl = await HandLandmarker.createFromOptions(fileset, {
        ...baseOpts,
        baseOptions: { modelAssetBuffer: modelBytes.slice(0), delegate: "CPU" },
      });
      if (landmarker && landmarker !== hl) { try { landmarker.close?.(); } catch { /* ignore */ } }
      delegateName = "CPU";
      lastInferTs = 0;
      slowGpuStreak = 0;
      inferErrStreak = 0;
      landmarker = hl;
      return hl;
    })();

    try {
      return await landmarkerPromise;
    } catch (err) {
      throw err;
    } finally {
      landmarkerPromise = null;
    }
  }

  function getCameraPolicyAllowed() {
    try {
      const pp = document.permissionsPolicy || document.featurePolicy;
      if (pp && typeof pp.allowsFeature === "function") return pp.allowsFeature("camera");
    } catch { /* ignore */ }
    return null;
  }

  function describeCameraError(err) {
    const inIframe = (() => { try { return window.self !== window.top; } catch { return true; } })();
    const policyAllowed = getCameraPolicyAllowed();
    const name = (err && err.name) || "Error";
    const msg = (err && err.message) || "";
    const code = `${name}${inIframe ? " · iframe" : ""}${policyAllowed === false ? " · policy:off" : ""}`;
    if (policyAllowed === false || /permissions? policy/i.test(msg)) {
      return {
        title: "Blocked by preview iframe",
        message: "This embedded preview blocks webcam access even after you click Allow. Run MapScout on localhost:8000 / HTTPS, or use Demo Sim.",
        code,
      };
    }
    if (!window.isSecureContext && location.hostname !== "localhost" && location.hostname !== "127.0.0.1") {
      return {
        title: "HTTPS required for camera",
        message: "Browsers only allow webcam access on HTTPS or localhost. Try Demo Sim here, or run MapScout locally via localhost:8000.",
        code,
      };
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      return {
        title: "Camera API unavailable",
        message: inIframe
          ? "This embedded preview does not expose the webcam API. Run MapScout directly on localhost:8000 or HTTPS, or use Demo Sim."
          : "Your browser blocked or does not support navigator.mediaDevices.getUserMedia. Try Demo Sim to test all gestures.",
        code,
      };
    }
    if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") {
      const bySystem = /system/i.test(msg);
      return {
        title: bySystem ? "Blocked by OS camera privacy" : (inIframe ? "Camera blocked by preview or browser" : "Camera permission denied"),
        message: bySystem
          ? "Your OS (Windows/macOS) privacy settings blocked browser camera access. Enable camera for your browser in system settings and click Retry."
          : (inIframe
            ? "If you already allowed camera in your browser, click Retry — or if the preview blocks it, run MapScout on localhost:8000."
            : "Grant camera permission in your browser's address bar and click Retry (or wait — it will auto-start once allowed)."),
        code,
      };
    }
    if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      return {
        title: "No webcam detected",
        message: "Connect a camera and click Retry, or use Demo Sim to test the holographic HUD and gestures.",
      };
    }
    if (name === "NotReadableError" || name === "TrackStartError") {
      return {
        title: "Camera in use",
        message: "Another app or tab is using your webcam. Close it and retry, or use Demo Sim.",
      };
    }
    return {
      title: name === "ModelFetchError" ? "Could not load hand model" : "Could not start hand tracking",
      message: msg ? `${msg.slice(0, 140)} — click Retry or try Demo Sim.` : "Unexpected error starting webcam. Try Demo Sim.",
      code,
    };
  }

  // ---- Lifecycle ----
  function stopCamera() {
    camSessionSeq += 1;
    if (stream) {
      stream.getTracks().forEach((t) => {
        try { t.stop(); } catch { /* ignore */ }
      });
      stream = null;
    }
    if (dom && dom.video) {
      try { dom.video.pause(); } catch { /* ignore */ }
      dom.video.srcObject = null;
    }
    lastVideoTime = -1;
  }

  function resetTrackingState() {
    cursorFilter.reset();
    hasHand = false;
    handCount = 0;
    latestHands = [];
    gestureState = "IDLE";
    isPinching = false;
    pinchDragging = false;
    pinchHoldProgress = 0;
    pinchSuppressReleaseClick = false;
    scrollLastY = null;
    palmHistory = [];
    escHoldStart = 0;
    zoomActive = false;
    zoomP1 = zoomP2 = null;
    scrollVelFx = 0;
    trail.length = 0;
    clearHover();
    closeRadial();
  }

  function startLoop() {
    if (rafId) cancelAnimationFrame(rafId);
    fpsFrames = 0;
    fpsLastT = performance.now();
    const tick = (now) => {
      if (!isOpen) { rafId = 0; return; }
      rafId = requestAnimationFrame(tick);
      if (isAuthLocked()) {
        close();
        return;
      }
      stepFrame(now);
    };
    rafId = requestAnimationFrame(tick);
  }

  function stopLoop() {
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = 0;
    }
  }

  async function startCamera() {
    ensureDom();
    stopCamera();
    resetTrackingState();
    const seq = camSessionSeq;
    isOpen = true;
    paused = false;
    mode = "loading";
    errorInfo = null;
    dom.loadingOverlay.classList.remove("is-cam-ready");
    setLoadStatus("Requesting camera…", "Allow webcam access when prompted", null);
    updateDockUi();

    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        throw Object.assign(new Error("getUserMedia unavailable"), { name: "NotSupportedError" });
      }
      let media = null;
      try {
        media = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "user", width: { ideal: 480 }, height: { ideal: 300 }, frameRate: { ideal: 30 } },
          audio: false,
        });
      } catch (firstErr) {
        const fn = (firstErr && firstErr.name) || "";
        if (["OverconstrainedError", "ConstraintNotSatisfiedError", "NotReadableError", "AbortError", "TypeError"].includes(fn)) {
          media = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
        } else {
          throw firstErr;
        }
      }
      if (seq !== camSessionSeq || !isOpen) {
        media.getTracks().forEach((t) => t.stop());
        return;
      }
      stream = media;
      dom.video.srcObject = media;
      await dom.video.play();
      // Reveal live webcam immediately while MediaPipe downloads/initializes
      dom.loadingOverlay.classList.add("is-cam-ready");

      await ensureLandmarker(prefs.forceCpu);
      if (seq !== camSessionSeq || !isOpen) return;

      mode = "live";
      nextInferAt = performance.now() + 90;
      slowGpuStreak = 0;
      inferErrStreak = 0;
      inferFrames = 0;
      dom.loadingOverlay.classList.remove("is-cam-ready");
      updateDockUi();
      showBanner(`Holo Hands active · ${delegateName}`);
      startLoop();
    } catch (err) {
      if (seq !== camSessionSeq || !isOpen) return;
      stopCamera();
      mode = "error";
      errorInfo = describeCameraError(err);
      updateDockUi();
    }
  }

  function startDemo() {
    ensureDom();
    stopCamera();
    resetTrackingState();
    isOpen = true;
    paused = false;
    mode = "demo";
    errorInfo = null;
    if (!sim.pointerSeen) {
      sim.x = window.innerWidth * 0.44;
      sim.y = window.innerHeight * 0.46;
    }
    sim.pinch = false;
    sim.fist = false;
    sim.scroll = false;
    sim.twoHandZoom = null;
    sim.swipeAnim = null;
    sim.pulsePinchUntil = 0;
    cursorX = sim.x;
    cursorY = sim.y;
    updateDockUi();
    showBanner("Demo Sim active — move mouse to steer hand");
    startLoop();
  }

  function open(preferredMode = "live") {
    if (isAuthLocked()) return;
    ensureDom();
    isOpen = true;
    minimized = false;
    dom.dock.classList.remove("is-minimized");
    if (preferredMode === "demo") startDemo();
    else startCamera();
  }

  function close() {
    stopCamera();
    stopLoop();
    resetTrackingState();
    isOpen = false;
    paused = false;
    mode = "idle";
    errorInfo = null;
    setSubpanel(null);
    if (dom) {
      dom.hudCtx.clearRect(0, 0, window.innerWidth, window.innerHeight);
      dom.pipCtx.clearRect(0, 0, dom.pipCanvas.width, dom.pipCanvas.height);
      updateDockUi();
    } else {
      updateTriggerButton();
    }
  }

  function toggle() {
    if (isOpen) close();
    else open("live");
  }

  function setPaused(val) {
    paused = !!val;
    if (paused) {
      clearHover();
      closeRadial();
      isPinching = false;
      pinchDragging = false;
      zoomActive = false;
      gestureState = "PAUSED";
      showBanner("Gestures paused");
    } else {
      cursorFilter.reset();
      showBanner("Gestures resumed");
    }
    updateDockUi();
  }

  function handleEscape() {
    if (radialOpen) { closeRadial(); return true; }
    if (kbOpen) { toggleKeyboard(false); return true; }
    if (activeSubpanel) { setSubpanel(null); return true; }
    return false;
  }

  // ---- Synthetic 21-point Hand Generator (for Demo Sim mode) ----
  function buildSyntheticHand(cx, cy, opts = {}) {
    const scale = opts.scale || 1.0;
    const pinchAmt = opts.pinch || 0;   // 0..1
    const fistAmt = opts.fist || 0;     // 0..1
    const scrollMode = !!opts.scroll;
    const openPalm = !!opts.openPalm;
    const mirrorSign = opts.left ? -1 : 1;
    const sx = 0.095 * scale * mirrorSign;
    const sy = 0.145 * scale;

    const pt = (x, y) => ({ x: cx + x * sx, y: cy + y * sy, z: 0 });
    const lerp = (a, b, t) => a + (b - a) * t;

    const wrist = pt(0, 0.92);
    // Thumb
    const tCmc = pt(-0.32, 0.72);
    const tMcp = pt(-0.56, 0.44);
    const tIp  = pt(lerp(-0.72, -0.34, pinchAmt), lerp(0.18, 0.08, pinchAmt));
    const tTip = pt(
      lerp(lerp(-0.82, -0.18, fistAmt), -0.04, pinchAmt),
      lerp(lerp(-0.02, 0.24, fistAmt), -0.02, pinchAmt)
    );

    // Index tip anchored near (cx, cy) so reticle sits right on index tip!
    const iMcp = pt(-0.28, 0.36);
    const iCurl = fistAmt * 0.85;
    const iPip = pt(lerp(-0.22, -0.24, iCurl), lerp(0.14, 0.26, iCurl));
    const iDip = pt(lerp(-0.10, -0.20, iCurl), lerp(0.04, 0.38, iCurl));
    const iTip = pt(lerp(0, -0.16, iCurl), lerp(0, 0.48, iCurl));

    // Middle
    const mCurl = (scrollMode || openPalm) ? 0 : lerp(0.55, 0.95, fistAmt);
    const mMcp = pt(0.02, 0.30);
    const mPip = pt(0.05, lerp(0.02, 0.20, mCurl));
    const mDip = pt(0.06, lerp(-0.18, 0.35, mCurl));
    const mTip = pt(0.07, lerp(-0.34, 0.48, mCurl));

    // Ring
    const rCurl = openPalm ? 0 : lerp(0.75, 0.98, fistAmt);
    const rMcp = pt(0.28, 0.36);
    const rPip = pt(0.32, lerp(0.08, 0.26, rCurl));
    const rDip = pt(0.30, lerp(-0.10, 0.40, rCurl));
    const rTip = pt(0.26, lerp(-0.24, 0.52, rCurl));

    // Pinky
    const pCurl = openPalm ? 0 : lerp(0.80, 0.98, fistAmt);
    const pMcp = pt(0.50, 0.48);
    const pPip = pt(0.56, lerp(0.24, 0.38, pCurl));
    const pDip = pt(0.54, lerp(0.08, 0.50, pCurl));
    const pTip = pt(0.48, lerp(-0.04, 0.58, pCurl));

    return [
      wrist, tCmc, tMcp, tIp, tTip,
      iMcp, iPip, iDip, iTip,
      mMcp, mPip, mDip, mTip,
      rMcp, rPip, rDip, rTip,
      pMcp, pPip, pDip, pTip,
    ];
  }

  // ---- Gesture Classification ----
  function isFingerExtended(lm, mcpIdx, pipIdx, dipIdx, tipIdx) {
    const wrist = lm[0];
    const dTip = dist2(lm[tipIdx], wrist);
    const dPip = dist2(lm[pipIdx], wrist);
    const dMcp = dist2(lm[mcpIdx], wrist);
    return dTip > dPip * 1.1 && dTip > dMcp * 1.28;
  }

  function mapToViewport(normX, normY) {
    const m = prefs.margin;
    const ux = (normX - m) / Math.max(0.2, 1 - 2 * m);
    const uy = (normY - m) / Math.max(0.2, 1 - 2 * m);
    const s = prefs.sensitivity;
    const cx = 0.5 + (ux - 0.5) * s;
    const cy = 0.5 + (uy - 0.5) * s;
    return {
      x: clamp(cx, 0, 1) * window.innerWidth,
      y: clamp(cy, 0, 1) * window.innerHeight,
    };
  }

  // ---- DOM Interaction Helpers ----
  function clearHover() {
    if (hoveredEl) {
      hoveredEl.classList.remove("gesture-hover");
      hoveredEl = null;
    }
  }

  function elementAtCursor(x, y) {
    const el = document.elementFromPoint(x, y);
    if (!el) return null;
    return el;
  }

  function updateHover(x, y) {
    const raw = elementAtCursor(x, y);
    const target = raw ? (raw.closest(INTERACTIVE_SEL) || null) : null;
    if (target !== hoveredEl) {
      clearHover();
      if (target) {
        target.classList.add("gesture-hover");
        hoveredEl = target;
      }
    }
  }

  function isOverRadarMap(x, y) {
    if (ctx.getActiveView && ctx.getActiveView() !== "radar") return false;
    const el = document.elementFromPoint(x, y);
    if (el && (el.closest("#gestureDock") || el.closest("#holoKeyboard") || el.closest("#gestureRadial") || el.closest(".modal") || el.closest(".drawer.open"))) {
      return false;
    }
    const container = window.MapScoutMap?.getContainer?.() || document.getElementById("radarMap");
    if (!container) return false;
    const r = container.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && x >= r.left && x <= r.right && y >= r.top && y <= r.bottom;
  }

  function findScrollable(x, y) {
    let el = document.elementFromPoint(x, y);
    while (el && el !== document.body && el !== document.documentElement) {
      const st = getComputedStyle(el);
      const oy = st.overflowY;
      if ((oy === "auto" || oy === "scroll") && el.scrollHeight > el.clientHeight + 4) {
        return el;
      }
      el = el.parentElement;
    }
    return window;
  }

  function scrollByAt(x, y, dy) {
    const sc = findScrollable(x, y);
    if (sc === window) window.scrollBy(0, dy);
    else sc.scrollTop += dy;
  }

  function dispatchSyntheticClick(x, y) {
    ripples.push({ x, y, startT: performance.now(), color: "#22d3ee" });
    playTone("click");
    const raw = elementAtCursor(x, y);
    if (!raw) return;
    const target = raw.closest(INTERACTIVE_SEL) || raw;
    const opts = { bubbles: true, cancelable: true, view: window, clientX: x, clientY: y, button: 0, buttons: 1 };
    try {
      target.dispatchEvent(new PointerEvent("pointerdown", { ...opts, pointerId: 1, pointerType: "mouse" }));
      target.dispatchEvent(new MouseEvent("mousedown", opts));
      target.dispatchEvent(new PointerEvent("pointerup", { ...opts, buttons: 0, pointerId: 1, pointerType: "mouse" }));
      target.dispatchEvent(new MouseEvent("mouseup", { ...opts, buttons: 0 }));
      if (typeof target.click === "function") target.click();
      else target.dispatchEvent(new MouseEvent("click", { ...opts, buttons: 0 }));
    } catch {
      try { target.click?.(); } catch { /* ignore */ }
    }
    if (isTextInput(target)) {
      target.focus?.();
      lastFocusedInput = target;
      updateKeyboardTargetLabel();
      if (prefs.autoKeyboard && !kbOpen) toggleKeyboard(true);
    } else if (target.tagName === "SELECT") {
      target.focus?.();
    }
  }

  function isTextInput(el) {
    if (!el) return false;
    if (el.tagName === "TEXTAREA") return true;
    if (el.tagName === "INPUT") {
      const t = (el.type || "text").toLowerCase();
      return !["checkbox", "radio", "range", "button", "submit", "reset", "file", "color", "hidden"].includes(t);
    }
    return false;
  }

  function cycleView(dir) {
    const cur = ctx.getActiveView ? ctx.getActiveView() : "radar";
    let idx = VIEW_ORDER.findIndex((v) => v.id === cur);
    if (idx < 0) idx = 0;
    const next = VIEW_ORDER[(idx + dir + VIEW_ORDER.length) % VIEW_ORDER.length];
    ctx.switchView?.(next.id);
    playTone("swipe");
    swipeFx = { dir, startT: performance.now(), label: next.label };
    showBanner(dir > 0 ? `${next.label} ›` : `‹ ${next.label}`);
  }

  function dismissTopOverlay() {
    if (radialOpen) { closeRadial(); return; }
    if (kbOpen) { toggleKeyboard(false); return; }
    ctx.closeCmdModal?.();
    ctx.closeLeadDrawer?.();
    ["orgAutoListsModalBackdrop", "packsModalBackdrop", "resetWorkspaceModalBackdrop",
      "addLeadModalBackdrop", "importCsvModalBackdrop", "templateModalBackdrop",
      "listModalBackdrop", "scheduleModalBackdrop"].forEach((id) => {
      document.getElementById(id)?.classList.add("hidden");
    });
    showBanner("Dismissed overlay");
  }

  // ---- Radial Command Wheel ----
  function openRadialAt(x, y) {
    ensureDom();
    radialCX = clamp(x, 148, Math.max(148, window.innerWidth - 148));
    radialCY = clamp(y, 148, Math.max(148, window.innerHeight - 148));
    dom.radial.style.left = `${radialCX}px`;
    dom.radial.style.top = `${radialCY}px`;
    dom.radial.classList.remove("hidden");
    requestAnimationFrame(() => dom?.radial.classList.add("is-open"));
    radialOpen = true;
    radialActiveIdx = -1;
    setRadialActive(-1);
    playTone("radial");
  }

  function closeRadial() {
    if (!radialOpen) return;
    radialOpen = false;
    radialActiveIdx = -1;
    if (dom) {
      dom.radial.classList.remove("is-open");
      dom.radial.classList.add("hidden");
      dom.radial.querySelectorAll(".gesture-radial-slice.is-active").forEach((el) => el.classList.remove("is-active"));
    }
  }

  function setRadialActive(idx) {
    if (radialActiveIdx === idx) return;
    radialActiveIdx = idx;
    if (!dom) return;
    dom.radial.querySelectorAll(".gesture-radial-slice").forEach((el, i) => {
      el.classList.toggle("is-active", i === idx);
    });
  }

  function updateRadialSelection(x, y) {
    const dx = x - radialCX;
    const dy = y - radialCY;
    const d = Math.hypot(dx, dy);
    if (d < 34) { setRadialActive(-1); return; }
    let deg = Math.atan2(dy, dx) * (180 / Math.PI) + 90;
    if (deg < 0) deg += 360;
    const step = 360 / RADIAL_SLICES.length;
    const idx = Math.floor(((deg + step / 2) % 360) / step);
    setRadialActive(idx);
  }

  function executeRadialSlice(idx) {
    const slice = RADIAL_SLICES[idx];
    closeRadial();
    if (!slice) return;
    playTone("click");
    if (slice.id === "radar") ctx.switchView?.("radar");
    else if (slice.id === "leads") ctx.switchView?.("leads");
    else if (slice.id === "locations") ctx.switchView?.("locations");
    else if (slice.id === "command") ctx.openCmdModal?.();
    else if (slice.id === "keyboard") toggleKeyboard();
    else if (slice.id === "reset") {
      if (ctx.getActiveView?.() === "radar" && window.MapScoutMap?.fitAll) {
        window.MapScoutMap.fitAll();
        showBanner("Radar view reset");
      } else {
        window.scrollTo({ top: 0, behavior: "smooth" });
        showBanner("Scrolled to top");
      }
      return;
    }
    showBanner(slice.label);
  }

  // ---- Holographic Virtual Keyboard ----
  function toggleKeyboard(force) {
    ensureDom();
    kbOpen = typeof force === "boolean" ? force : !kbOpen;
    dom.kb.classList.toggle("hidden", !kbOpen);
    if (kbOpen) {
      updateKeyboardTargetLabel();
      renderKeyboard();
      playTone("radial");
    }
    updateDockUi();
  }

  function getActiveTargetInput() {
    if (lastFocusedInput && document.contains(lastFocusedInput) && isVisible(lastFocusedInput) && !lastFocusedInput.disabled && !lastFocusedInput.readOnly) {
      return lastFocusedInput;
    }
    return null;
  }

  function isVisible(el) {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function updateKeyboardTargetLabel() {
    if (!dom) return;
    const inp = getActiveTargetInput();
    if (inp) {
      const label = inp.getAttribute("aria-label") || inp.placeholder || inp.id || "Text field";
      dom.kbTarget.textContent = `Typing → ${label.slice(0, 34)}`;
      dom.kbBufferRow.classList.add("is-linked");
      dom.kbBufferRow.classList.remove("is-empty");
      dom.kbBufferText.textContent = inp.value;
    } else {
      dom.kbTarget.textContent = "Target: Inline command buffer";
      dom.kbBufferRow.classList.remove("is-linked");
      dom.kbBufferText.textContent = kbBuffer || "Tap keys or pinch any input…";
      dom.kbBufferRow.classList.toggle("is-empty", !kbBuffer);
    }
  }

  function getHoloText() {
    const inp = getActiveTargetInput();
    return inp ? inp.value : kbBuffer;
  }

  function setInputValueNative(inp, nextVal) {
    const proto = inp.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
    if (setter) setter.call(inp, nextVal);
    else inp.value = nextVal;
    inp.dispatchEvent(new Event("input", { bubbles: true }));
    inp.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function clearHoloTarget() {
    const inp = getActiveTargetInput();
    if (inp) {
      setInputValueNative(inp, "");
    } else {
      kbBuffer = "";
    }
    playTone("key");
    updateKeyboardTargetLabel();
  }

  function pressHoloKey(key) {
    playTone("key");
    if (key === "SHIFT") { kbShift = !kbShift; renderKeyboard(); return; }
    if (key === "NUM") { kbLayer = "num"; kbShift = false; renderKeyboard(); return; }
    if (key === "SYM") { kbLayer = "sym"; kbShift = false; renderKeyboard(); return; }
    if (key === "ABC") { kbLayer = "alpha"; kbShift = false; renderKeyboard(); return; }

    const inp = getActiveTargetInput();
    if (key === "ENTER") {
      if (inp) {
        inp.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true, cancelable: true }));
        inp.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", code: "Enter", bubbles: true }));
        const form = inp.closest("form");
        if (form) {
          if (typeof form.requestSubmit === "function") form.requestSubmit();
          else form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
        }
      } else if (kbBuffer.trim()) {
        const text = kbBuffer.trim();
        toggleKeyboard(false);
        ctx.runCommand?.(text);
      }
      return;
    }

    if (key === "BACK") {
      if (inp) {
        const start = inp.selectionStart ?? inp.value.length;
        const end = inp.selectionEnd ?? inp.value.length;
        if (end > start) {
          setInputValueNative(inp, inp.value.slice(0, start) + inp.value.slice(end));
          inp.setSelectionRange?.(start, start);
        } else if (start > 0) {
          setInputValueNative(inp, inp.value.slice(0, start - 1) + inp.value.slice(start));
          inp.setSelectionRange?.(start - 1, start - 1);
        }
      } else {
        kbBuffer = kbBuffer.slice(0, -1);
      }
      updateKeyboardTargetLabel();
      return;
    }

    const ch = key === "SPACE" ? " " : (kbLayer === "alpha" && kbShift ? key.toUpperCase() : key);
    if (inp) {
      const start = inp.selectionStart ?? inp.value.length;
      const end = inp.selectionEnd ?? inp.value.length;
      const next = inp.value.slice(0, start) + ch + inp.value.slice(end);
      setInputValueNative(inp, next);
      inp.setSelectionRange?.(start + ch.length, start + ch.length);
    } else {
      kbBuffer += ch;
    }
    if (kbLayer === "alpha" && kbShift && key.length === 1) {
      kbShift = false;
      renderKeyboard();
    }
    updateKeyboardTargetLabel();
  }

  function renderKeyboard() {
    if (!dom) return;
    const rows = KB_LAYERS[kbLayer] || KB_LAYERS.alpha;
    dom.kbRows.innerHTML = rows.map((row, rIdx) => {
      const mid = (row.length - 1) / 2;
      const keysHtml = row.map((k, i) => {
        const norm = mid > 0 ? (i - mid) / mid : 0; // -1..1
        // Gentle Stark-style curved holographic arc (edges curve subtly down)
        const arcY = (norm * norm * (rIdx === 3 ? 3.5 : 8.5)).toFixed(1);
        const arcR = (norm * (rIdx === 3 ? 1.8 : 4.2)).toFixed(1);
        let label = k;
        let cls = "holo-key";
        if (k === "SHIFT") { label = kbShift ? "▲" : "⇧"; cls += kbShift ? " is-wide is-active" : " is-wide is-fn"; }
        else if (k === "BACK") { label = "⌫"; cls += " is-wide is-fn"; }
        else if (k === "SPACE") { label = "SPACE"; cls += " is-space"; }
        else if (k === "ENTER") { label = "↵"; cls += " is-wide is-enter"; }
        else if (k === "NUM") { label = "123"; cls += " is-wide is-fn"; }
        else if (k === "SYM") { label = "#+="; cls += " is-wide is-fn"; }
        else if (k === "ABC") { label = "ABC"; cls += " is-wide is-fn"; }
        else if (kbLayer === "alpha" && kbShift) { label = k.toUpperCase(); }
        return `<button type="button" class="${cls}" data-key="${esc(k)}" style="--arc-y:${arcY}px;--arc-r:${arcR}deg">${esc(label)}</button>`;
      }).join("");
      return `<div class="hkb-row hkb-row-${rIdx}">${keysHtml}</div>`;
    }).join("");
  }

  // ---- Demo Sim Trigger Helpers ----
  function triggerSimGesture(name) {
    if (mode !== "demo") startDemo();
    const now = performance.now();
    if (name === "pinch") {
      sim.pulsePinchUntil = now + 220;
      dispatchSyntheticClick(sim.x, sim.y);
      showBanner("Pinch click");
    } else if (name === "radial") {
      if (radialOpen) closeRadial();
      else openRadialAt(window.innerWidth * 0.5, window.innerHeight * 0.48);
    } else if (name === "swipe_prev") {
      sim.swipeAnim = { startT: now, dur: 380, dir: -1 };
      cycleView(-1);
    } else if (name === "swipe_next") {
      sim.swipeAnim = { startT: now, dur: 380, dir: 1 };
      cycleView(1);
    } else if (name === "zoom_in" || name === "zoom_out") {
      const dir = name === "zoom_in" ? 1 : -1;
      const baseZ = window.MapScoutMap?.getZoom?.() ?? 12;
      sim.twoHandZoom = { startT: now, dur: 950, dir, baseZoom: baseZ, applied: false };
      if (ctx.getActiveView?.() === "radar" && window.MapScoutMap?.zoomAroundPoint) {
        const cont = window.MapScoutMap.getContainer?.() || document.getElementById("radarMap");
        const r = cont ? cont.getBoundingClientRect() : { left: 0, top: 0, width: window.innerWidth, height: window.innerHeight };
        window.MapScoutMap.zoomAroundPoint(r.left + r.width * 0.5, r.top + r.height * 0.5, baseZ + dir, true);
        showBanner(dir > 0 ? `2-Hand Zoom + (${baseZ + dir})` : `2-Hand Zoom − (${baseZ + dir})`);
      } else {
        showBanner(dir > 0 ? "2-Hand Zoom + (open Radar to zoom map)" : "2-Hand Zoom − (open Radar to zoom map)");
      }
      playTone("swipe");
    } else if (name === "clutch") {
      sim.fist = !sim.fist;
      if (sim.fist) {
        clearHover();
        playTone("clutch");
        showBanner("Fist clutch — cursor frozen");
      } else {
        showBanner("Clutch released");
      }
      updateDockUi();
    }
  }

  // ---- Main Frame Processing ----
  function stepFrame(now) {
    // FPS counter (tracks real MediaPipe inference rate in live mode)
    fpsFrames += 1;
    if (now - fpsLastT >= 500) {
      const count = mode === "live" ? inferFrames : fpsFrames;
      fpsValue = Math.round((count * 1000) / (now - fpsLastT));
      fpsFrames = 0;
      inferFrames = 0;
      fpsLastT = now;
    }

    if (mode === "live") {
      processLiveFrame(now);
    } else if (mode === "demo") {
      processDemoFrame(now);
    }

    renderPip(now);
    renderHud(now);

    if (dom) {
      dom.telem.textContent = `${fpsValue} FPS · ${handCount} ${handCount === 1 ? "HAND" : "HANDS"}`;
      dom.stateTag.textContent = paused ? "PAUSED" : gestureState;
      dom.stateTag.dataset.state = paused ? "PAUSED" : gestureState;
    }
  }

  function processLiveFrame(now) {
    if (paused) {
      gestureState = "PAUSED";
      return;
    }
    const v = dom.video;
    if (!landmarker || !v || v.readyState < 2 || v.videoWidth === 0 || v.videoHeight === 0 || switchingDelegate) return;
    if (now < nextInferAt) return;
    if (v.currentTime === lastVideoTime) return;
    lastVideoTime = v.currentTime;

    const ts = Math.max(lastInferTs + 1, Math.round(now));
    lastInferTs = ts;

    let res = null;
    const t0 = performance.now();
    try {
      res = landmarker.detectForVideo(v, ts);
      inferErrStreak = 0;
      inferFrames += 1;
    } catch (err) {
      inferErrStreak += 1;
      nextInferAt = performance.now() + 180;
      if (delegateName === "GPU" && inferErrStreak >= 3 && !switchingDelegate) {
        switchingDelegate = true;
        ensureLandmarker(true)
          .then(() => {
            if (dom) dom.delegate.textContent = delegateName;
            showBanner("Switched to CPU tracker");
          })
          .catch(() => {})
          .finally(() => { switchingDelegate = false; });
      } else if (inferErrStreak >= 6) {
        mode = "error";
        errorInfo = {
          title: "Hand tracker interrupted",
          message: ((err && err.message) || "Inference failed on this frame.").slice(0, 140) + " — try Retry or Force CPU in Tune.",
          code: `${(err && err.name) || "InferError"} · ${delegateName}`,
        };
        stopLoop();
        updateDockUi();
      }
      return;
    }
    const inferMs = performance.now() - t0;
    // Adaptive pacing: keep UI clicks & map rendering responsive on any hardware
    nextInferAt = performance.now() + Math.max(28, inferMs * 1.25);

    // If GPU delegate is unexpectedly slow (e.g., throttled/software WebGL), switch to CPU XNNPACK
    if (delegateName === "GPU") {
      if (inferMs > 180) {
        slowGpuStreak += 1;
        if (slowGpuStreak >= 3 && !switchingDelegate) {
          switchingDelegate = true;
          ensureLandmarker(true)
            .then(() => { if (dom) dom.delegate.textContent = delegateName; })
            .catch(() => {})
            .finally(() => { switchingDelegate = false; });
        }
      } else {
        slowGpuStreak = 0;
      }
    }

    const rawHands = (res && res.landmarks) ? res.landmarks : [];
    // Convert into display-mirrored normalized coordinates when prefs.mirror is true
    latestHands = rawHands.map((lm) =>
      lm.map((p) => ({ x: prefs.mirror ? 1 - p.x : p.x, y: p.y, z: p.z || 0 }))
    );
    handCount = latestHands.length;
    hasHand = handCount > 0;

    if (!hasHand) {
      onNoHands();
      return;
    }

    processHandsGestures(latestHands, now);
  }

  function processDemoFrame(now) {
    const w = window.innerWidth;
    const h = window.innerHeight;
    let nx = clamp(sim.x / w, 0.06, 0.94);
    let ny = clamp(sim.y / h, 0.06, 0.94);
    const pinchOn = sim.pinch || now < sim.pulsePinchUntil;

    if (sim.twoHandZoom) {
      const t = clamp((now - sim.twoHandZoom.startT) / sim.twoHandZoom.dur, 0, 1);
      const ease = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      const spread = sim.twoHandZoom.dir > 0 ? (0.14 + 0.24 * ease) : (0.38 - 0.24 * ease);
      latestHands = [
        buildSyntheticHand(0.5 - spread, 0.52, { left: true, pinch: 1, scale: 0.95 }),
        buildSyntheticHand(0.5 + spread, 0.52, { left: false, pinch: 1, scale: 0.95 }),
      ];
      handCount = 2;
      hasHand = true;
      zoomActive = true;
      zoomP1 = { x: (0.5 - spread) * w, y: 0.52 * h };
      zoomP2 = { x: (0.5 + spread) * w, y: 0.52 * h };
      zoomMidX = w * 0.5;
      zoomMidY = h * 0.52;
      zoomFactor = sim.twoHandZoom.dir > 0 ? 1 + 0.6 * ease : 1 - 0.35 * ease;
      gestureState = "ZOOM";
      if (t >= 1) {
        sim.twoHandZoom = null;
        zoomActive = false;
        gestureState = "POINT";
      }
      return;
    }

    let openPalm = false;
    if (sim.swipeAnim) {
      const t = clamp((now - sim.swipeAnim.startT) / sim.swipeAnim.dur, 0, 1);
      nx = 0.5 + (t - 0.5) * 0.58 * sim.swipeAnim.dir;
      ny = 0.5;
      openPalm = true;
      if (t >= 1) sim.swipeAnim = null;
    }

    const hand = buildSyntheticHand(nx, ny, {
      pinch: pinchOn ? 1 : 0,
      fist: sim.fist ? 1 : 0,
      scroll: sim.scroll,
      openPalm,
    });
    latestHands = [hand];
    handCount = 1;
    hasHand = true;
    zoomActive = false;

    if (paused) { gestureState = "PAUSED"; return; }

    if (sim.fist) {
      gestureState = "CLUTCH";
      clearHover();
      return;
    }

    // Move cursor directly to sim pointer with smooth filter
    const f = cursorFilter.filter(sim.x, sim.y, now, 3.2, 0.04);
    cursorX = f.x;
    cursorY = f.y;
    pushTrail(cursorX, cursorY, now);

    // Handle Shift pinch state machine in demo mode
    if (sim.pinch && !isPinching) {
      beginPinch(now);
    } else if (sim.pinch && isPinching) {
      continuePinch(now);
    } else if (!sim.pinch && isPinching) {
      endPinch(now);
    } else {
      gestureState = now < sim.pulsePinchUntil ? "PINCH" : (sim.swipeAnim ? "SWIPE" : "POINT");
      pinchHoldProgress = 0;
      if (radialOpen) updateRadialSelection(cursorX, cursorY);
      else updateHover(cursorX, cursorY);
    }
  }

  function onNoHands() {
    hasHand = false;
    gestureState = "IDLE";
    pinchHoldProgress = 0;
    scrollLastY = null;
    escHoldStart = 0;
    palmHistory = [];
    zoomActive = false;
    scrollVelFx *= 0.8;
    if (isPinching) {
      if (radialOpen) {
        if (radialActiveIdx >= 0) executeRadialSlice(radialActiveIdx);
        else closeRadial();
      }
      isPinching = false;
      pinchDragging = false;
    }
    clearHover();
  }

  function processHandsGestures(hands, now) {
    // Check 2-hand pinch zoom first
    if (hands.length >= 2) {
      const h0 = hands[0];
      const h1 = hands[1];
      const p0Size = Math.max(0.05, dist2(h0[0], h0[9]));
      const p1Size = Math.max(0.05, dist2(h1[0], h1[9]));
      const r0 = dist2(h0[4], h0[8]) / p0Size;
      const r1 = dist2(h1[4], h1[8]) / p1Size;
      const thresh = zoomActive ? prefs.pinchEngage + 0.16 : prefs.pinchEngage + 0.04;
      if (r0 < thresh && r1 < thresh) {
        const pt0 = mapToViewport((h0[4].x + h0[8].x) * 0.5, (h0[4].y + h0[8].y) * 0.5);
        const pt1 = mapToViewport((h1[4].x + h1[8].x) * 0.5, (h1[4].y + h1[8].y) * 0.5);
        const d = Math.max(24, Math.hypot(pt1.x - pt0.x, pt1.y - pt0.y));
        zoomP1 = pt0;
        zoomP2 = pt1;
        zoomMidX = (pt0.x + pt1.x) * 0.5;
        zoomMidY = (pt0.y + pt1.y) * 0.5;

        if (!zoomActive) {
          zoomActive = true;
          zoomBaseDist = d;
          zoomBaseMapZoom = window.MapScoutMap?.getZoom?.() ?? 12;
          zoomLastApplied = zoomBaseMapZoom;
          isPinching = false;
          pinchDragging = false;
          clearHover();
          closeRadial();
        }
        zoomFactor = clamp(d / zoomBaseDist, 0.35, 3.0);
        gestureState = "ZOOM";

        if (ctx.getActiveView?.() === "radar" && window.MapScoutMap?.zoomAroundPoint) {
          const deltaZ = Math.log2(zoomFactor) * 2.4;
          const targetZ = Math.round(zoomBaseMapZoom + deltaZ);
          if (targetZ !== zoomLastApplied) {
            const actual = window.MapScoutMap.zoomAroundPoint(zoomMidX, zoomMidY, targetZ, false);
            if (actual !== null) {
              zoomLastApplied = actual;
              playTone("key");
            }
          }
        }
        return;
      }
    }
    zoomActive = false;
    zoomP1 = zoomP2 = null;

    // Primary hand = hand with largest palm area (closest to camera)
    const lm = hands.length === 1
      ? hands[0]
      : (dist2(hands[0][0], hands[0][9]) >= dist2(hands[1][0], hands[1][9]) ? hands[0] : hands[1]);

    const palmSize = Math.max(0.05, dist2(lm[0], lm[9]));
    pinchRatio = dist2(lm[4], lm[8]) / palmSize;

    const indexUp = isFingerExtended(lm, 5, 6, 7, 8);
    const middleUp = isFingerExtended(lm, 9, 10, 11, 12);
    const ringUp = isFingerExtended(lm, 13, 14, 15, 16);
    const pinkyUp = isFingerExtended(lm, 17, 18, 19, 20);
    const upCount = (indexUp ? 1 : 0) + (middleUp ? 1 : 0) + (ringUp ? 1 : 0) + (pinkyUp ? 1 : 0);

    // Dual-threshold pinch hysteresis
    const engage = prefs.pinchEngage;
    const release = engage + 0.14;
    const wantsPinch = isPinching ? (pinchRatio < release) : (pinchRatio < engage);

    // Closed fist = clutch (freeze cursor so you can reposition comfortably)
    const isFist = upCount === 0 && !isPinching;
    if (isFist) {
      if (gestureState !== "CLUTCH") playTone("clutch");
      gestureState = "CLUTCH";
      pinchHoldProgress = 0;
      scrollLastY = null;
      escHoldStart = 0;
      palmHistory = [];
      clearHover();
      return;
    }

    // 3-finger salute hold (index + middle + ring up, pinky down) = dismiss overlay
    if (indexUp && middleUp && ringUp && !pinkyUp && !wantsPinch) {
      if (!escHoldStart) escHoldStart = now;
      gestureState = "ESC_HOLD";
      if (now - escHoldStart >= 480 && now > escCooldownUntil) {
        escCooldownUntil = now + 1200;
        escHoldStart = 0;
        dismissTopOverlay();
      }
      return;
    }
    escHoldStart = 0;

    // Two-finger smooth scroll (index + middle up, ring + pinky down)
    if (indexUp && middleUp && !ringUp && !pinkyUp && !wantsPinch && !radialOpen) {
      const midY = (lm[8].y + lm[12].y) * 0.5;
      if (scrollLastY !== null) {
        const dy = (midY - scrollLastY) * window.innerHeight * 2.1 * prefs.sensitivity;
        if (Math.abs(dy) > 1.2) {
          scrollByAt(cursorX, cursorY, dy);
          scrollVelFx = clamp(dy * 1.4, -36, 36);
        } else {
          scrollVelFx *= 0.82;
        }
      }
      scrollLastY = midY;
      gestureState = "SCROLL";
      palmHistory = [];
      clearHover();
      return;
    }
    scrollLastY = null;
    scrollVelFx *= 0.8;

    // Open-palm horizontal swipe (all 4 fingers up)
    if (upCount === 4 && !wantsPinch && !radialOpen) {
      const palmX = (lm[0].x + lm[9].x) * 0.5;
      const palmY = (lm[0].y + lm[9].y) * 0.5;
      palmHistory.push({ x: palmX, y: palmY, t: now });
      while (palmHistory.length && now - palmHistory[0].t > 280) palmHistory.shift();
      if (now > swipeCooldownUntil && palmHistory.length >= 4) {
        const first = palmHistory[0];
        const dx = palmX - first.x;
        const dy = palmY - first.y;
        const dt = Math.max(80, now - first.t);
        if (Math.abs(dx) > 0.21 && Math.abs(dx) > Math.abs(dy) * 1.9 && (Math.abs(dx) / dt) > 0.00075) {
          swipeCooldownUntil = now + 850;
          palmHistory = [];
          cycleView(dx > 0 ? 1 : -1);
          gestureState = "SWIPE";
          return;
        }
      }
    } else {
      palmHistory = [];
    }

    // Track index tip (blend slightly toward thumb midpoint during active pinch for stability)
    const tipX = wantsPinch ? lm[8].x * 0.65 + lm[4].x * 0.35 : lm[8].x;
    const tipY = wantsPinch ? lm[8].y * 0.65 + lm[4].y * 0.35 : lm[8].y;
    const rawPt = mapToViewport(tipX, tipY);
    const filtered = cursorFilter.filter(rawPt.x, rawPt.y, now, prefs.minCutoff, prefs.beta);
    cursorX = filtered.x;
    cursorY = filtered.y;
    pushTrail(cursorX, cursorY, now);

    // Pinch state machine
    if (wantsPinch && !isPinching) {
      beginPinch(now);
    } else if (wantsPinch && isPinching) {
      continuePinch(now);
    } else if (!wantsPinch && isPinching) {
      endPinch(now);
    } else {
      gestureState = "POINT";
      pinchHoldProgress = 0;
      if (radialOpen) updateRadialSelection(cursorX, cursorY);
      else updateHover(cursorX, cursorY);
    }
  }

  function pushTrail(x, y, now) {
    trail.push({ x, y, t: now });
    while (trail.length > 22 || (trail.length && now - trail[0].t > 240)) {
      trail.shift();
    }
  }

  function beginPinch(now) {
    isPinching = true;
    pinchStartT = now;
    pinchStartX = pinchLastX = cursorX;
    pinchStartY = pinchLastY = cursorY;
    pinchDragging = false;
    pinchHoldProgress = 0;
    pinchSuppressReleaseClick = false;

    if (radialOpen) {
      updateRadialSelection(cursorX, cursorY);
      if (radialActiveIdx >= 0) {
        executeRadialSlice(radialActiveIdx);
        pinchSuppressReleaseClick = true;
      } else {
        closeRadial();
        pinchSuppressReleaseClick = true;
      }
      gestureState = "PINCH";
      return;
    }

    pinchDragTarget = isOverRadarMap(cursorX, cursorY) ? "map" : findScrollable(cursorX, cursorY);
    gestureState = "PINCH";
    ripples.push({ x: cursorX, y: cursorY, startT: now, color: "#ff3b6b", small: true });
  }

  function continuePinch(now) {
    if (radialOpen) {
      gestureState = "RADIAL";
      updateRadialSelection(cursorX, cursorY);
      return;
    }
    const moved = Math.hypot(cursorX - pinchStartX, cursorY - pinchStartY);
    if (!pinchDragging && moved >= 16) {
      pinchDragging = true;
      pinchHoldProgress = 0;
      clearHover();
    }
    if (pinchDragging) {
      const dx = cursorX - pinchLastX;
      const dy = cursorY - pinchLastY;
      pinchLastX = cursorX;
      pinchLastY = cursorY;
      if (pinchDragTarget === "map" && window.MapScoutMap?.panBy) {
        window.MapScoutMap.panBy(-dx, -dy);
      } else if (pinchDragTarget === window) {
        window.scrollBy(-dx, -dy);
      } else if (pinchDragTarget && typeof pinchDragTarget.scrollTop === "number") {
        pinchDragTarget.scrollTop -= dy;
        pinchDragTarget.scrollLeft -= dx;
      }
      gestureState = "DRAG";
      return;
    }

    // Hold-pinch charge -> open radial wheel
    const elapsed = now - pinchStartT;
    pinchHoldProgress = clamp((elapsed - 140) / 440, 0, 1);
    gestureState = "PINCH";
    if (elapsed >= 580 && !pinchSuppressReleaseClick) {
      pinchHoldProgress = 1;
      pinchSuppressReleaseClick = true;
      clearHover();
      openRadialAt(pinchStartX, pinchStartY);
      gestureState = "RADIAL";
    }
  }

  function endPinch(now) {
    const wasDragging = pinchDragging;
    const elapsed = now - pinchStartT;
    const suppress = pinchSuppressReleaseClick;
    isPinching = false;
    pinchDragging = false;
    pinchHoldProgress = 0;
    pinchSuppressReleaseClick = false;
    pinchDragTarget = null;

    if (radialOpen) {
      if (radialActiveIdx >= 0) executeRadialSlice(radialActiveIdx);
      else closeRadial();
      gestureState = "POINT";
      return;
    }
    if (!wasDragging && !suppress && elapsed < 520) {
      dispatchSyntheticClick(pinchStartX, pinchStartY);
    }
    gestureState = "POINT";
  }

  // ---- Canvas Renderers ----
  function drawSkeleton(c, lm, w, h, alpha, isPrimary, highlightPinch) {
    c.save();
    c.globalAlpha = alpha;
    const stroke = highlightPinch ? "#ff3b6b" : (isPrimary ? "#22d3ee" : "#60a5fa");
    c.strokeStyle = stroke;
    c.lineWidth = isPrimary ? 1.8 : 1.4;
    c.lineCap = "round";
    c.beginPath();
    for (let i = 0; i < HAND_CONNECTIONS.length; i++) {
      const a = lm[HAND_CONNECTIONS[i][0]];
      const b = lm[HAND_CONNECTIONS[i][1]];
      c.moveTo(a.x * w, a.y * h);
      c.lineTo(b.x * w, b.y * h);
    }
    c.stroke();

    // Joints
    for (let i = 0; i < lm.length; i++) {
      const p = lm[i];
      const isTip = i === 4 || i === 8 || i === 12 || i === 16 || i === 20;
      c.beginPath();
      c.arc(p.x * w, p.y * h, isTip ? (i === 8 || i === 4 ? 3.8 : 2.6) : 1.9, 0, Math.PI * 2);
      c.fillStyle = (i === 8 || i === 4) ? (highlightPinch ? "#ffe4e6" : "#ecfeff") : stroke;
      c.fill();
    }

    // Glowing link between thumb tip & index tip
    if (isPrimary) {
      const t = lm[4];
      const ix = lm[8];
      c.setLineDash([3, 3]);
      c.strokeStyle = highlightPinch ? "#ff3b6b" : "rgba(34,211,238,0.65)";
      c.lineWidth = highlightPinch ? 2.4 : 1.2;
      c.beginPath();
      c.moveTo(t.x * w, t.y * h);
      c.lineTo(ix.x * w, ix.y * h);
      c.stroke();
      c.setLineDash([]);
    }
    c.restore();
  }

  function renderPip(now) {
    if (!dom || minimized) return;
    const c = dom.pipCtx;
    const w = dom.pipCanvas.width;
    const h = dom.pipCanvas.height;
    c.clearRect(0, 0, w, h);

    if (mode === "demo") {
      // Subtle Doppler grid backdrop in demo mode
      c.fillStyle = "#060b14";
      c.fillRect(0, 0, w, h);
      c.strokeStyle = "rgba(34, 211, 238, 0.08)";
      c.lineWidth = 1;
      for (let x = 26; x < w; x += 26) { c.beginPath(); c.moveTo(x, 0); c.lineTo(x, h); c.stroke(); }
      for (let y = 27; y < h; y += 27) { c.beginPath(); c.moveTo(0, y); c.lineTo(w, y); c.stroke(); }
      // Faint radar rings
      c.beginPath();
      c.arc(w * 0.5, h * 0.5, 42, 0, Math.PI * 2);
      c.arc(w * 0.5, h * 0.5, 76, 0, Math.PI * 2);
      c.stroke();
      // Rotating sweep line
      const ang = (now * 0.0014) % (Math.PI * 2);
      c.strokeStyle = "rgba(34, 211, 238, 0.25)";
      c.beginPath();
      c.moveTo(w * 0.5, h * 0.5);
      c.lineTo(w * 0.5 + Math.cos(ang) * 90, h * 0.5 + Math.sin(ang) * 90);
      c.stroke();
    } else if (mode === "live") {
      // Active-zone reach box
      const mx = w * prefs.margin;
      const my = h * prefs.margin;
      c.strokeStyle = "rgba(34, 211, 238, 0.2)";
      c.setLineDash([4, 4]);
      c.lineWidth = 1;
      c.strokeRect(mx, my, w - mx * 2, h - my * 2);
      c.setLineDash([]);
    }

    for (let i = 0; i < latestHands.length; i++) {
      drawSkeleton(c, latestHands[i], w, h, 0.95, i === 0, isPinching || gestureState === "PINCH" || gestureState === "ZOOM");
    }
  }

  function renderHud(now) {
    if (!dom || (mode !== "live" && mode !== "demo")) return;
    const c = dom.hudCtx;
    const w = window.innerWidth;
    const h = window.innerHeight;
    c.clearRect(0, 0, w, h);

    // 1. Optional translucent full-screen 21-point skeleton overlay
    if (prefs.fullSkeleton && hasHand && !paused) {
      for (let i = 0; i < latestHands.length; i++) {
        drawSkeleton(c, latestHands[i], w, h, mode === "demo" ? 0.28 : 0.26, i === 0, isPinching || gestureState === "ZOOM");
      }
    }

    // 2. Fingertip motion trail
    if (trail.length > 1 && hasHand && !paused && gestureState !== "CLUTCH" && gestureState !== "ZOOM") {
      c.save();
      for (let i = 1; i < trail.length; i++) {
        const a = trail[i - 1];
        const b = trail[i];
        const age = 1 - (now - b.t) / 240;
        if (age <= 0) continue;
        c.strokeStyle = isPinching ? `rgba(255,59,107,${age * 0.45})` : `rgba(34,211,238,${age * 0.36})`;
        c.lineWidth = 1 + age * 2.5;
        c.lineCap = "round";
        c.beginPath();
        c.moveTo(a.x, a.y);
        c.lineTo(b.x, b.y);
        c.stroke();
      }
      c.restore();
    }

    // 3. Click ripple bursts
    for (let i = ripples.length - 1; i >= 0; i--) {
      const rp = ripples[i];
      const t = (now - rp.startT) / 420;
      if (t >= 1) { ripples.splice(i, 1); continue; }
      const ease = 1 - Math.pow(1 - t, 3);
      const rad = (rp.small ? 8 : 12) + ease * (rp.small ? 22 : 38);
      c.save();
      c.globalAlpha = (1 - t) * 0.85;
      c.strokeStyle = rp.color;
      c.lineWidth = 2.2 * (1 - t * 0.5);
      c.beginPath();
      c.arc(rp.x, rp.y, rad, 0, Math.PI * 2);
      c.stroke();
      c.restore();
    }

    // 4. Two-hand zoom holographic bridge
    if (zoomActive && zoomP1 && zoomP2 && !paused) {
      c.save();
      c.strokeStyle = "rgba(34, 211, 238, 0.8)";
      c.lineWidth = 2;
      c.setLineDash([8, 6]);
      c.lineDashOffset = -(now * 0.05);
      c.beginPath();
      c.moveTo(zoomP1.x, zoomP1.y);
      c.lineTo(zoomP2.x, zoomP2.y);
      c.stroke();
      c.setLineDash([]);

      [zoomP1, zoomP2].forEach((p) => {
        c.beginPath();
        c.arc(p.x, p.y, 12, 0, Math.PI * 2);
        c.strokeStyle = "#22d3ee";
        c.lineWidth = 2;
        c.stroke();
        c.beginPath();
        c.arc(p.x, p.y, 3.5, 0, Math.PI * 2);
        c.fillStyle = "#ecfeff";
        c.fill();
      });

      const ringR = clamp(Math.hypot(zoomP2.x - zoomP1.x, zoomP2.y - zoomP1.y) * 0.16, 28, 62);
      c.beginPath();
      c.arc(zoomMidX, zoomMidY, ringR, 0, Math.PI * 2);
      c.fillStyle = "rgba(8, 12, 20, 0.72)";
      c.fill();
      c.strokeStyle = "#22d3ee";
      c.lineWidth = 2;
      c.stroke();
      c.font = "600 11px 'JetBrains Mono', monospace";
      c.fillStyle = "#ecfeff";
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.fillText(`${zoomFactor.toFixed(2)}×`, zoomMidX, zoomMidY);
      c.restore();
    }

    // 5. Sweeping swipe chevron arc
    if (swipeFx) {
      const t = (now - swipeFx.startT) / 480;
      if (t >= 1) {
        swipeFx = null;
      } else {
        const alpha = Math.sin(t * Math.PI);
        const cx = swipeFx.dir > 0 ? w * (0.28 + t * 0.44) : w * (0.72 - t * 0.44);
        const cy = h * 0.48;
        c.save();
        c.globalAlpha = alpha * 0.75;
        c.strokeStyle = "#22d3ee";
        c.lineWidth = 3;
        c.lineCap = "round";
        c.lineJoin = "round";
        for (let k = -1; k <= 1; k++) {
          const ox = cx + k * 18 * swipeFx.dir;
          c.globalAlpha = alpha * (0.35 + (k + 1) * 0.25);
          c.beginPath();
          c.moveTo(ox - 12 * swipeFx.dir, cy - 22);
          c.lineTo(ox + 10 * swipeFx.dir, cy);
          c.lineTo(ox - 12 * swipeFx.dir, cy + 22);
          c.stroke();
        }
        c.restore();
      }
    }

    // 6. Stark-style Rotating Target Reticle
    if (hasHand && !paused && !zoomActive) {
      drawReticle(c, cursorX, cursorY, now);
    }
  }

  function drawReticle(c, x, y, now) {
    const color = gestureState === "PINCH" || gestureState === "DRAG" || gestureState === "RADIAL" ? "#ff3b6b"
      : gestureState === "CLUTCH" ? "#facc15"
      : gestureState === "SCROLL" ? "#22c55e"
      : gestureState === "ESC_HOLD" ? "#ff8c24"
      : "#22d3ee";

    const outerR = isPinching ? 15 : (hoveredEl ? 22 : 19);
    const spin = now * (isPinching ? 0.004 : 0.0018);

    c.save();
    c.translate(x, y);

    // Outer segmented rotating ring (3 arcs)
    c.save();
    c.rotate(spin);
    c.strokeStyle = color;
    c.lineWidth = 2;
    c.lineCap = "round";
    for (let i = 0; i < 3; i++) {
      const start = i * ((Math.PI * 2) / 3) + 0.25;
      c.beginPath();
      c.arc(0, 0, outerR, start, start + 1.45);
      c.stroke();
    }
    c.restore();

    // Inner counter-rotating subtle dashed ring
    c.save();
    c.rotate(-spin * 1.4);
    c.strokeStyle = color;
    c.globalAlpha = 0.55;
    c.lineWidth = 1.2;
    c.setLineDash([4, 4]);
    c.beginPath();
    c.arc(0, 0, outerR - 6, 0, Math.PI * 2);
    c.stroke();
    c.setLineDash([]);
    c.restore();

    // Hold-pinch charge arc (for radial wheel)
    if (pinchHoldProgress > 0.02 && !radialOpen) {
      c.strokeStyle = "#22d3ee";
      c.lineWidth = 3.2;
      c.lineCap = "round";
      c.beginPath();
      c.arc(0, 0, outerR + 6, -Math.PI / 2, -Math.PI / 2 + pinchHoldProgress * Math.PI * 2);
      c.stroke();
    }

    // Center crosshair ticks & pinpoint dot
    c.strokeStyle = color;
    c.globalAlpha = 0.8;
    c.lineWidth = 1.2;
    const t0 = outerR + 2;
    const t1 = outerR + 6;
    c.beginPath();
    c.moveTo(-t1, 0); c.lineTo(-t0, 0);
    c.moveTo(t0, 0); c.lineTo(t1, 0);
    c.moveTo(0, -t1); c.lineTo(0, -t0);
    c.moveTo(0, t0); c.lineTo(0, t1);
    c.stroke();

    c.globalAlpha = 1;
    c.beginPath();
    c.arc(0, 0, isPinching ? 3.5 : 2.6, 0, Math.PI * 2);
    c.fillStyle = "#ffffff";
    c.fill();

    // Scroll gauge next to reticle
    if (gestureState === "SCROLL") {
      c.fillStyle = "rgba(8, 12, 20, 0.7)";
      c.fillRect(outerR + 10, -24, 5, 48);
      c.fillStyle = "#22c55e";
      const barH = clamp(scrollVelFx * 0.7, -22, 22);
      c.fillRect(outerR + 10, barH >= 0 ? 0 : barH, 5, Math.abs(barH) + 2);
    }

    // Tiny micro state label below reticle
    if (gestureState !== "POINT" && gestureState !== "IDLE") {
      const label = gestureState === "ESC_HOLD" ? "DISMISS" : gestureState;
      c.font = "600 9.5px 'JetBrains Mono', monospace";
      const tw = c.measureText(label).width + 10;
      c.fillStyle = "rgba(8, 12, 20, 0.82)";
      c.strokeStyle = color;
      c.lineWidth = 1;
      const by = outerR + 11;
      c.beginPath();
      c.roundRect ? c.roundRect(-tw / 2, by, tw, 16, 4) : c.rect(-tw / 2, by, tw, 16);
      c.fill();
      c.stroke();
      c.fillStyle = "#f1f5f9";
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.fillText(label, 0, by + 8.5);
    }

    c.restore();
  }

  // ---- Global Listeners ----
  function bindGlobalEvents() {
    const btn = document.getElementById("toggleGesturesBtn");
    if (btn) btn.addEventListener("click", () => toggle());

    window.addEventListener("resize", () => {
      if (dom) resizeHud();
    });

    // Track last focused text input for Holo Keyboard
    document.addEventListener("focusin", (e) => {
      if (isTextInput(e.target)) {
        lastFocusedInput = e.target;
        if (kbOpen) updateKeyboardTargetLabel();
      }
    });

    // Demo Sim pointer mirror (never blocks normal clicks!)
    window.addEventListener("pointermove", (e) => {
      if (isOpen && mode === "demo") {
        sim.x = e.clientX;
        sim.y = e.clientY;
        sim.pointerSeen = true;
      }
    }, { passive: true });

    // Demo Sim hotkeys (only active when Demo Sim is open and not typing in an input)
    document.addEventListener("keydown", (e) => {
      if (!isOpen || mode !== "demo" || paused) return;
      if (e.key === "Shift" && !e.repeat) {
        if (!isTextInput(document.activeElement)) sim.pinch = true;
        return;
      }
      if (isTextInput(document.activeElement)) return;
      if (e.key === "[") { e.preventDefault(); triggerSimGesture("swipe_prev"); }
      else if (e.key === "]") { e.preventDefault(); triggerSimGesture("swipe_next"); }
      else if (e.key.toLowerCase() === "x") { e.preventDefault(); triggerSimGesture("zoom_in"); }
      else if (e.key.toLowerCase() === "z") { e.preventDefault(); triggerSimGesture("zoom_out"); }
      else if (e.key.toLowerCase() === "f" && !e.repeat) { e.preventDefault(); triggerSimGesture("clutch"); }
    });
    document.addEventListener("keyup", (e) => {
      if (e.key === "Shift") sim.pinch = false;
    });

    // Stop camera cleanly if page hides or unloads
    window.addEventListener("pagehide", () => stopCamera());
    window.addEventListener("beforeunload", () => stopCamera());
    document.addEventListener("visibilitychange", () => {
      if (document.hidden && isOpen && mode === "live") {
        setPaused(true);
      }
    });

    // Auto-start camera if user grants camera permission while dock is sitting on Blocked/Error
    if (!permWatchBound && navigator.permissions && typeof navigator.permissions.query === "function") {
      permWatchBound = true;
      navigator.permissions.query({ name: "camera" }).then((perm) => {
        perm.addEventListener?.("change", () => {
          if (perm.state === "granted" && isOpen && mode === "error") {
            startCamera();
          }
        });
      }).catch(() => { /* Safari / unsupported */ });
    }
  }

  function init(appCtx = {}) {
    ctx = appCtx || {};
    if (initialized) return;
    initialized = true;
    bindGlobalEvents();
    updateTriggerButton();
  }

  function getState() {
    return {
      isOpen,
      mode,
      paused,
      minimized,
      delegate: delegateName,
      handCount,
      gestureState,
      radialOpen,
      kbOpen,
      kbLayer,
      hasStream: !!(stream && stream.getTracks().some((t) => t.readyState === "live")),
      hasLandmarker: !!landmarker,
      policyAllowed: getCameraPolicyAllowed(),
      error: errorInfo,
      prefs: { ...prefs },
    };
  }

  return {
    init,
    open,
    close,
    toggle,
    startCamera,
    startDemo,
    stopCamera,
    setPaused,
    toggleKeyboard,
    openRadialAt,
    closeRadial,
    triggerSimGesture,
    handleEscape,
    getState,
  };
})();
