"""Defense-in-depth security utilities for MapScout AI.

Provides:
- Proxy-aware client IP extraction (resists X-Forwarded-For spoofing)
- Sliding-window rate limiter & exponential login brute-force lockout
- Concurrent SSE connection limiter (per-IP and global)
- CSRF verification (Origin / Referer / Sec-Fetch-Site + double-submit token)
- Strict HTTP security headers & Content-Security-Policy (no unsafe-inline scripts)
- HTTPS / cross-site preview iframe-aware cookie attribute selection
- Hardened SSRF URL & host validation (IPv4/IPv6/mapped/CGNAT/metadata/DNS/ports)
- Secret-redacting outbound error formatting
- Password strength & DoS-length validation
- Spreadsheet (CSV / XLSX) formula-injection neutralization (CWE-1236)
- Safe URL, hex color, filename slug, and finite numeric helpers
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
import os
import re
import secrets
import socket
import threading
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import urlparse

import httpx
from aiohttp import web

# ---- Cookie / Header Constants ----
AUTH_COOKIE = "mapscout_session"
CSRF_COOKIE = "mapscout_csrf"
CSRF_HEADER = "X-CSRF-Token"

MAX_REQUEST_BODY_BYTES = 4 * 1024 * 1024       # 4 MB explicit cap
MAX_CSV_IMPORT_BYTES = 2 * 1024 * 1024         # 2 MB CSV import cap
MAX_AUDIT_RESPONSE_BYTES = 512 * 1024          # 512 KB HTML fetch cap
MAX_PASSWORD_LENGTH = 256                      # Prevents scrypt CPU/RAM DoS
MIN_PASSWORD_LENGTH = 10

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Allowed ports for outbound HTTP requests
AUDIT_ALLOWED_PORTS = frozenset({80, 443, 8080, 8443})
WEBHOOK_ALLOWED_PORTS = frozenset({80, 443, 8000, 8080, 8443})
SMTP_ALLOWED_PORTS = frozenset({25, 465, 587, 2525})

# Regexes
TELEGRAM_TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{20,80}$")
TELEGRAM_CHAT_ID_RE = re.compile(r"^-?\d{3,20}$|^@[A-Za-z0-9_]{5,40}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
HEADER_INJECT_RE = re.compile(r"[\r\n\x00]")
FORMULA_TRIGGER_RE = re.compile(r"^[\s\x00-\x1f]*[=+\-@\t\r]")

# CGNAT 100.64.0.0/10 + cloud metadata IPv6
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "broadcasthost",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "169.254.169.254",
})
_BLOCKED_HOST_SUFFIXES = (
    ".local",
    ".localhost",
    ".localdomain",
    ".internal",
    ".arpa",
    ".home.arpa",
    ".lan",
    ".corp",
    ".intranet",
)


# ---- Environment Flags ----

def strict_framing_enabled() -> bool:
    return (os.environ.get("MAPSCOUT_STRICT_FRAMING") or "").strip().lower() in ("1", "true", "yes")


def strict_cookies_enabled() -> bool:
    return (os.environ.get("MAPSCOUT_STRICT_COOKIES") or "").strip().lower() in ("1", "true", "yes")


def trust_proxy_enabled() -> bool:
    val = (os.environ.get("MAPSCOUT_TRUST_PROXY") or "auto").strip().lower()
    if val in ("0", "false", "no"):
        return False
    return True


def _is_private_or_loopback_ip(raw_ip: str) -> bool:
    if not raw_ip:
        return False
    try:
        ip = ipaddress.ip_address(raw_ip.strip())
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_loopback or ip.is_private or ip.is_link_local
    except ValueError:
        return False


def get_client_ip(request: web.Request) -> str:
    """Return canonical client IP.

    Only honors X-Forwarded-For / X-Real-IP when MAPSCOUT_TRUST_PROXY is enabled
    AND the immediate peer (request.remote) is a loopback/private reverse proxy.
    """
    remote = (request.remote or "0.0.0.0").strip()
    if trust_proxy_enabled():
        explicit = (os.environ.get("MAPSCOUT_TRUST_PROXY") or "auto").strip().lower()
        if explicit in ("1", "true", "yes") or _is_private_or_loopback_ip(remote):
            xff = request.headers.get("X-Forwarded-For", "").strip()
            if xff:
                first = xff.split(",")[0].strip()
                try:
                    ipaddress.ip_address(first)
                    return first
                except ValueError:
                    pass
            xri = request.headers.get("X-Real-IP", "").strip()
            if xri:
                try:
                    ipaddress.ip_address(xri)
                    return xri
                except ValueError:
                    pass
    return remote


def is_https_request(request: web.Request) -> bool:
    if request.secure or request.scheme == "https":
        return True
    if trust_proxy_enabled():
        remote = (request.remote or "").strip()
        explicit = (os.environ.get("MAPSCOUT_TRUST_PROXY") or "auto").strip().lower()
        if explicit in ("1", "true", "yes") or _is_private_or_loopback_ip(remote):
            proto = request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
            if proto == "https":
                return True
    return False


def expected_hosts(request: web.Request) -> set[str]:
    """Return lowercased host[:port] values considered same-origin for this request."""
    hosts: set[str] = set()
    if request.host:
        hosts.add(request.host.strip().lower())
    if trust_proxy_enabled():
        xfh = request.headers.get("X-Forwarded-Host", "").split(",")[0].strip().lower()
        if xfh:
            hosts.add(xfh)
    # Strip default :80 / :443 variants so reverse proxies match cleanly
    extra: set[str] = set()
    for h in hosts:
        if h.endswith(":443"):
            extra.add(h[:-4])
        elif h.endswith(":80"):
            extra.add(h[:-3])
    return hosts | extra


def _netloc_matches_hosts(url_str: str, allowed_hosts: set[str]) -> bool:
    try:
        p = urlparse(url_str)
        if p.scheme not in ("http", "https") or not p.hostname:
            return False
        netloc = (p.netloc or "").strip().lower()
        if netloc in allowed_hosts:
            return True
        if p.port in (80, 443) and p.hostname.lower() in allowed_hosts:
            return True
        return False
    except Exception:
        return False


def cookie_kwargs(request: web.Request, *, httponly: bool, max_age: int) -> dict[str, Any]:
    """Compute Secure and SameSite cookie flags safely across localhost, HTTPS, and preview iframes."""
    https = is_https_request(request)
    if strict_cookies_enabled():
        return {"max_age": max_age, "httponly": httponly, "secure": https, "samesite": "Strict", "path": "/"}

    host_low = (request.host or "").lower()
    sfs = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()
    sfd = (request.headers.get("Sec-Fetch-Dest") or "").strip().lower()
    in_cross_site_iframe = (
        https
        and (not strict_framing_enabled())
        and (sfs == "cross-site" or sfd == "iframe" or ".e2b.app" in host_low)
    )
    if in_cross_site_iframe:
        # Cross-site HTTPS preview iframe requires SameSite=None; Secure for session cookies to persist.
        return {"max_age": max_age, "httponly": httponly, "secure": True, "samesite": "None", "path": "/"}
    return {"max_age": max_age, "httponly": httponly, "secure": https, "samesite": "Lax", "path": "/"}


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def ensure_csrf_cookie(request: web.Request, response: web.StreamResponse) -> str:
    """Return existing valid CSRF cookie or issue a fresh one on `response`."""
    existing = request.cookies.get(CSRF_COOKIE, "").strip()
    if existing and 32 <= len(existing) <= 128 and re.fullmatch(r"[A-Za-z0-9_-]+", existing):
        return existing
    tok = new_csrf_token()
    kw = cookie_kwargs(request, httponly=False, max_age=86400 * 7)
    response.set_cookie(CSRF_COOKIE, tok, **kw)
    return tok


def verify_csrf(request: web.Request, *, auth_enabled: bool, form_token: str = "") -> tuple[bool, str]:
    """Validate Origin / Referer / Sec-Fetch-Site and double-submit CSRF token."""
    if request.method not in MUTATING_METHODS:
        return True, ""

    allowed = expected_hosts(request)
    origin = (request.headers.get("Origin") or "").strip()
    referer = (request.headers.get("Referer") or "").strip()
    sfs = (request.headers.get("Sec-Fetch-Site") or "").strip().lower()

    # 1. Explicit Origin check (browsers send Origin on POST/PUT/PATCH/DELETE and CORS requests)
    if origin:
        if origin.lower() == "null" or not _netloc_matches_hosts(origin, allowed):
            return False, "Cross-origin request blocked (Origin mismatch)"
    elif referer:
        # 2. Referer fallback when Origin is absent
        if not _netloc_matches_hosts(referer, allowed):
            return False, "Cross-origin request blocked (Referer mismatch)"
    elif sfs == "cross-site":
        # 3. Sec-Fetch-Site cross-site with no matching Origin
        return False, "Cross-site request blocked"

    # Note: Even inside a cross-site iframe (e.g. arena.ai embedding 8000-xxx.e2b.app),
    # fetch("/api/...") carries Origin: https://8000-xxx.e2b.app (matches Host above).
    # Block if Sec-Fetch-Site says cross-site AND Origin did NOT match (already handled above).

    # 4. Double-submit CSRF token whenever a session cookie or CSRF cookie is present
    #    (or auth is enabled and browser is calling a non-login endpoint).
    csrf_cookie = (request.cookies.get(CSRF_COOKIE) or "").strip()
    has_session = bool((request.cookies.get(AUTH_COOKIE) or "").strip())
    is_login = request.path == "/api/auth/login"

    if csrf_cookie or (auth_enabled and has_session and not is_login):
        supplied = (request.headers.get(CSRF_HEADER) or "").strip() or form_token.strip()
        if not csrf_cookie or not supplied or not hmac.compare_digest(csrf_cookie, supplied):
            return False, "Missing or invalid CSRF token"

    return True, ""


# ---- Security Headers & CSP ----

def build_csp(*, strict_framing: bool | None = None) -> str:
    if strict_framing is None:
        strict_framing = strict_framing_enabled()
    frame_anc = "'none'" if strict_framing else "'self' https://arena.ai https://*.arena.ai https://lmarena.ai https://*.lmarena.ai"
    directives = [
        "default-src 'self'",
        # No 'unsafe-inline' and no 'unsafe-eval'! 'wasm-unsafe-eval' is required for MediaPipe WASM only.
        "script-src 'self' 'wasm-unsafe-eval'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com data:",
        "img-src 'self' data: blob: https://server.arcgisonline.com https://*.arcgisonline.com https://*.arcgis.com https://tile.openstreetmap.org https://*.tile.openstreetmap.org",
        "connect-src 'self' https://server.arcgisonline.com https://*.arcgisonline.com https://*.arcgis.com https://tile.openstreetmap.org https://*.tile.openstreetmap.org",
        "media-src 'self' blob:",
        "worker-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        f"frame-ancestors {frame_anc}",
    ]
    return "; ".join(directives)


def apply_security_headers(request: web.Request, response: web.StreamResponse) -> None:
    hdrs = response.headers
    hdrs.setdefault("X-Content-Type-Options", "nosniff")
    hdrs.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    hdrs.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    hdrs.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    # Allow camera so optional Holo Hands works when user grants permission; lock down other sensors.
    hdrs.setdefault(
        "Permissions-Policy",
        "geolocation=(), microphone=(), payment=(), usb=(), magnetometer=(), gyroscope=(), accelerometer=()",
    )
    if strict_framing_enabled():
        hdrs.setdefault("X-Frame-Options", "DENY")
    if is_https_request(request):
        hdrs.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    # Apply strict CSP unless a handler already set a tighter sandbox CSP (e.g. downloaded HTML report)
    if "Content-Security-Policy" not in hdrs:
        hdrs["Content-Security-Policy"] = build_csp()

    # Never cache API responses or backups
    if request.path.startswith("/api/") and request.path != "/api/events":
        hdrs.setdefault("Cache-Control", "no-store, no-cache, must-revalidate")
        hdrs.setdefault("Pragma", "no-cache")


# ---- Rate Limiting, Brute-Force Lockout & SSE Cap ----

class RateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by (bucket, ip)."""

    def __init__(self, max_keys: int = 8192) -> None:
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._max_keys = max_keys

    def check(self, bucket: str, ip: str, limit: int, window_seconds: float) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        key = (bucket, ip)
        with self._lock:
            dq = self._hits[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry = max(1, int(math.ceil(dq[0] + window_seconds - now)))
                return False, retry
            dq.append(now)
            # Opportunistic cleanup to keep memory bounded
            if len(self._hits) > self._max_keys:
                stale = [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]
                for k in stale[: self._max_keys // 2]:
                    self._hits.pop(k, None)
        return True, 0


class LoginLockout:
    """Per-IP exponential lockout after repeated failed login attempts."""

    def __init__(self, max_failures: int = 5, window_seconds: float = 900.0, base_lock_seconds: float = 60.0, max_lock_seconds: float = 900.0) -> None:
        self._lock = threading.Lock()
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self.base_lock_seconds = base_lock_seconds
        self.max_lock_seconds = max_lock_seconds
        self._fails: dict[str, deque[float]] = defaultdict(deque)
        self._locked_until: dict[str, float] = {}
        self._strikes: dict[str, int] = defaultdict(int)

    def check_locked(self, ip: str) -> int:
        """Return remaining lockout seconds (0 if not locked)."""
        now = time.monotonic()
        with self._lock:
            until = self._locked_until.get(ip, 0.0)
            if until > now:
                return max(1, int(math.ceil(until - now)))
            if ip in self._locked_until:
                self._locked_until.pop(ip, None)
        return 0

    def record_failure(self, ip: str) -> tuple[bool, int]:
        """Record a failed login. Returns (newly_locked, lock_seconds)."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._fails[ip]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            dq.append(now)
            if len(dq) >= self.max_failures:
                strikes = self._strikes[ip]
                lock_sec = min(self.max_lock_seconds, self.base_lock_seconds * (2 ** strikes))
                self._strikes[ip] = strikes + 1
                self._locked_until[ip] = now + lock_sec
                dq.clear()
                return True, int(lock_sec)
        return False, 0

    def record_success(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)
            self._locked_until.pop(ip, None)
            self._strikes.pop(ip, None)

    def active_count(self) -> int:
        now = time.monotonic()
        with self._lock:
            expired = [ip for ip, until in self._locked_until.items() if until <= now]
            for ip in expired:
                self._locked_until.pop(ip, None)
            return len(self._locked_until)


class SSETracker:
    """Caps concurrent SSE streams per IP and globally."""

    def __init__(self, max_per_ip: int = 12, max_total: int = 40) -> None:
        self._lock = threading.Lock()
        self.max_per_ip = max_per_ip
        self.max_total = max_total
        self._per_ip: dict[str, int] = defaultdict(int)
        self._total = 0

    def acquire(self, ip: str) -> bool:
        with self._lock:
            if self._total >= self.max_total or self._per_ip[ip] >= self.max_per_ip:
                return False
            self._per_ip[ip] += 1
            self._total += 1
            return True

    def release(self, ip: str) -> None:
        with self._lock:
            if self._per_ip.get(ip, 0) > 1:
                self._per_ip[ip] -= 1
            else:
                self._per_ip.pop(ip, None)
            self._total = max(0, self._total - 1)

    @property
    def total(self) -> int:
        with self._lock:
            return self._total


# ---- Password Strength & Hashing Helpers ----

def validate_password_strength(password: str) -> tuple[bool, str]:
    """Enforce length and complexity for newly set dashboard passwords."""
    if not isinstance(password, str) or not password:
        return False, "Password is required."
    if len(password) > MAX_PASSWORD_LENGTH or len(password.encode("utf-8", errors="ignore")) > MAX_PASSWORD_LENGTH * 2:
        return False, f"Password must be at most {MAX_PASSWORD_LENGTH} characters."
    if len(password) < MIN_PASSWORD_LENGTH:
        return False, f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    classes = sum([
        bool(re.search(r"[a-z]", password)),
        bool(re.search(r"[A-Z]", password)),
        bool(re.search(r"\d", password)),
        bool(re.search(r"[^A-Za-z0-9]", password)),
    ])
    if classes < 2:
        return False, "Use at least 2 character types (e.g. letters plus numbers or symbols)."
    common = {"password123", "1234567890", "admin12345", "qwerty12345", "mapscout123", "letmein123"}
    if password.lower() in common:
        return False, "Password is too common. Choose a stronger passphrase."
    return True, ""


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="ignore")).hexdigest()


# ---- SSRF Guard ----

def _is_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return _is_public_ip(ip_obj.ipv4_mapped)
        if ip_obj.sixtofour is not None and not _is_public_ip(ip_obj.sixtofour):
            return False
        if ip_obj.teredo is not None:
            return False
        # Explicitly reject AWS/cloud unique-local metadata (fd00::/8 is covered by is_private/!is_global)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified or ip_obj.is_site_local:
            return False
        return bool(ip_obj.is_global)

    # IPv4
    if ip_obj in _CGNAT_NET:
        return False
    if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified:
        return False
    return bool(ip_obj.is_global)


def is_safe_public_host(host: str, port: int = 443) -> bool:
    """Verify a hostname or IP literal resolves strictly to public, routable IP(s)."""
    try:
        raw = (host or "").strip()
        if not raw or len(raw) > 253 or CONTROL_CHARS_RE.search(raw) or " " in raw:
            return False
        low = raw.rstrip(".").lower()
        if not low or low in _BLOCKED_HOSTNAMES:
            return False
        if any(low.endswith(suf) for suf in _BLOCKED_HOST_SUFFIXES):
            return False
        # Reject single-label hostnames (e.g. Docker internal service "redis", "db")
        # unless it's a numeric IP literal checked below.
        try:
            ip = ipaddress.ip_address(low.strip("[]"))
            return _is_public_ip(ip)
        except ValueError:
            pass
        if "." not in low:
            return False
        # Reject octal/hex/decimal shorthand IPs like 0x7f000001 or 2130706433
        if re.fullmatch(r"(?:0x[0-9a-f]+|\d+)", low):
            return False
        infos = socket.getaddrinfo(low, port, type=socket.SOCK_STREAM)
        if not infos:
            return False
        for info in infos:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr.split("%")[0])
            if not _is_public_ip(ip):
                return False
        return True
    except Exception:
        return False


def is_safe_public_url(url: str, *, allowed_ports: frozenset[int] | None = None) -> bool:
    """Hardened SSRF guard: validate scheme, userinfo, port, hostname, and resolved IPs."""
    try:
        raw = (url or "").strip()
        if not raw or len(raw) > 2048 or CONTROL_CHARS_RE.search(raw):
            return False
        parsed = urlparse(raw)
        if parsed.scheme not in ("http", "https"):
            return False
        # Reject embedded credentials (e.g. http://user:pass@127.0.0.1)
        if parsed.username is not None or parsed.password is not None:
            return False
        # Reject backslashes which can confuse URL parsers vs HTTP clients
        if "\\" in (parsed.netloc or ""):
            return False
        host = parsed.hostname
        if not host:
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not (1 <= port <= 65535):
            return False
        if allowed_ports is not None and port not in allowed_ports:
            return False
        return is_safe_public_host(host, port=port)
    except Exception:
        return False


def safe_outbound_error(exc: Exception, channel: str = "service") -> str:
    """Return a concise error message without ever exposing URLs, bot tokens, or credentials."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"{channel} returned HTTP {exc.response.status_code}"
    if isinstance(exc, httpx.TimeoutException):
        return f"{channel} request timed out"
    if isinstance(exc, httpx.ConnectError):
        msg = str(exc).lower()
        if "ssl" in msg or "certificate" in msg:
            return f"{channel} SSL/TLS certificate verification failed"
        return f"Could not connect to {channel}"
    if isinstance(exc, httpx.HTTPError):
        return f"{channel} network error"
    return f"{channel} delivery failed"


# ---- Sanitization & Validation Helpers ----

def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Neutralize CSV/Excel formula injection (CWE-1236) while preserving native numbers."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    s = str(value)
    if s and FORMULA_TRIGGER_RE.match(s):
        return "'" + s
    return s


def safe_http_url(url: str) -> str:
    """Return URL only if http(s) without control chars/whitespace injection, else empty string."""
    raw = (url or "").strip()
    if not raw or CONTROL_CHARS_RE.search(raw) or len(raw) > 2048:
        return ""
    low = raw.lower()
    if low.startswith(("https://", "http://")):
        return raw
    return ""


def safe_hex_color(color: str, default: str = "#06b6d4") -> str:
    raw = (color or "").strip()
    return raw if HEX_COLOR_RE.fullmatch(raw) else default


def safe_filename_slug(raw: str, default: str = "export", max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    return (slug[:max_len].strip("-_")) or default


def has_header_injection(value: str) -> bool:
    return bool(HEADER_INJECT_RE.search(value or ""))


def safe_int(value: Any, default: int, *, min_val: int | None = None, max_val: int | None = None) -> int:
    try:
        if value is None or str(value).strip() == "":
            out = default
        else:
            out = int(value)
    except (TypeError, ValueError):
        raise ValueError("Invalid integer parameter")
    if min_val is not None:
        out = max(min_val, out)
    if max_val is not None:
        out = min(max_val, out)
    return out


def safe_float(value: Any, default: float, *, min_val: float | None = None, max_val: float | None = None) -> float:
    try:
        if value is None or str(value).strip() == "":
            out = default
        else:
            out = float(value)
    except (TypeError, ValueError):
        raise ValueError("Invalid numeric parameter")
    if not math.isfinite(out):
        raise ValueError("Numeric parameter must be finite")
    if min_val is not None:
        out = max(min_val, out)
    if max_val is not None:
        out = min(max_val, out)
    return out


def is_valid_telegram_token(token: str) -> bool:
    return bool(TELEGRAM_TOKEN_RE.fullmatch((token or "").strip()))


def is_valid_telegram_chat_id(chat_id: str) -> bool:
    return bool(TELEGRAM_CHAT_ID_RE.fullmatch((chat_id or "").strip()))


def tighten_path_permissions(path: str | os.PathLike[str], mode: int) -> bool:
    """Best-effort chmod (POSIX owner-only)."""
    try:
        os.chmod(path, mode)
        return True
    except OSError:
        return False
