"""
HTTP engine supporting both sync and async requests with native Safari iOS / Chrome TLS
impersonation, ProxyPool (per-proxy pacing + WAF cooldown + failover), and Mobile Proxy
IP rotation (proxy_change_url).
Prefers curl_cffi when available; falls back cleanly to httpx/requests.
"""

from __future__ import annotations

import logging
import os
import random
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Set, Tuple, Union

from avito_sdk.proxy_pool import ProxyPool, ProxySlot, normalize_proxy_url, parse_proxy_list

logger = logging.getLogger("avito_sdk")

_UNSET = object()
_REAL_SESSION_MARKER = object()

try:
    import curl_cffi  # noqa: F401
    CURL_CFFI_AVAILABLE = True
except Exception:
    CURL_CFFI_AVAILABLE = False

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

# Realistic modern Android profiles (used for fallback / explicit get_random_mobile_headers)
MOBILE_PROFILES = [
    ("Android 14; Pixel 8", "131.0.6778.200", "131"),
    ("Android 14; Pixel 8 Pro", "131.0.6778.200", "131"),
    ("Android 14; SM-S918B", "131.0.6778.260", "131"),  # Samsung Galaxy S23 Ultra
    ("Android 14; SM-S928B", "131.0.6778.260", "131"),  # Samsung Galaxy S24 Ultra
    ("Android 13; 2210132G", "131.0.6778.135", "131"),  # Xiaomi 13
    ("Android 14; 23127PN0CG", "131.0.6778.200", "131"),  # Xiaomi 14
    ("Android 14; CPH2551", "131.0.6778.200", "131"),   # OnePlus Open
]

# Realistic modern iOS Safari profiles for fallback mode when curl_cffi is unavailable
IOS_MOBILE_PROFILES = [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPad; CPU OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
]

_PREFERRED_SAFARI_IOS_PROFILES: Tuple[str, ...] = (
    "safari172_ios",
    "safari180_ios",
    "safari184_ios",
    "safari260_ios",
    "safari270_ios",
    "safari17_2_ios",
    "safari18_0_ios",
    "safari_ios",
)


def _discover_safari_ios_profiles() -> Tuple[str, ...]:
    """Discover native Safari iOS TLS impersonations supported by installed curl_cffi."""
    try:
        from curl_cffi.requests import BrowserType

        supported = {str(getattr(b, "value", b)) for b in BrowserType}
        selected = []
        seen_canonical = set()
        for candidate in _PREFERRED_SAFARI_IOS_PROFILES:
            if candidate not in supported:
                continue
            canonical = candidate.replace("_", "")
            if canonical in seen_canonical:
                continue
            seen_canonical.add(canonical)
            selected.append(candidate)
        if selected:
            return tuple(selected)
    except Exception:
        pass
    return ("safari172_ios", "safari180_ios", "safari184_ios")


SAFARI_IOS_PROFILES: Tuple[str, ...] = _discover_safari_ios_profiles()
_STABLE_SAFARI_IOS_PROFILES: Tuple[str, ...] = ("safari184_ios", "safari180_ios")


def is_safari_impersonate(impersonate: Optional[str]) -> bool:
    """Return True when the active TLS impersonation profile targets Safari / iOS Safari."""
    return bool(impersonate and str(impersonate).strip().lower().startswith("safari"))


def pick_safari_ios_impersonate(exclude: Optional[str] = None) -> str:
    """Pick a native iOS Safari impersonation profile, preferring stable iOS 18 profiles."""
    stable = [p for p in _STABLE_SAFARI_IOS_PROFILES if p in SAFARI_IOS_PROFILES]
    pool = stable if stable else list(SAFARI_IOS_PROFILES)
    if exclude and len(pool) > 1:
        filtered = [p for p in pool if p != exclude]
        if filtered:
            return random.choice(filtered)
    if exclude and len(SAFARI_IOS_PROFILES) > 1:
        fallback = [p for p in SAFARI_IOS_PROFILES if p != exclude]
        if fallback:
            return random.choice(fallback)
    return random.choice(pool)


def build_native_impersonate_headers(
    accept_html: bool = False,
    referer: str = "https://m.avito.ru/",
) -> Dict[str, str]:
    """
    Build minimal contextual headers for native curl_cffi TLS impersonation.

    Intentionally avoids setting User-Agent, sec-ch-ua*, or Accept-Language so
    curl_cffi emits exact browser-native headers matching its TLS/HTTP2 fingerprint
    (explicit Accept-Language or UA overrides on Safari iOS can trigger Avito 429).
    """
    headers: Dict[str, str] = {"referer": referer}
    if not accept_html:
        headers["accept"] = "application/json, text/plain, */*"
    return headers


def get_random_mobile_headers(accept_html: bool = False, profile: str = "android") -> Dict[str, str]:
    """
    Generate realistic mobile headers for non-curl_cffi HTTP fallbacks or explicit callers.
    When profile='ios', generates Safari Mobile headers without sec-ch-ua.
    """
    if profile == "ios":
        ua = random.choice(IOS_MOBILE_PROFILES)
        accept = (
            "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
            if accept_html
            else "application/json, text/plain, */*"
        )
        return {
            "accept": accept,
            "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "referer": "https://m.avito.ru/",
            "user-agent": ua,
        }

    device, chrome_ver, major = random.choice(MOBILE_PROFILES)
    ua = (
        f"Mozilla/5.0 (Linux; {device}) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{chrome_ver} Mobile Safari/537.36"
    )
    accept = (
        "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        if accept_html
        else "application/json, text/plain, */*"
    )
    return {
        "accept": accept,
        "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "referer": "https://m.avito.ru/",
        "sec-ch-ua": f'"Chromium";v="{major}", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?1",
        "sec-ch-ua-platform": '"Android"',
        "user-agent": ua,
    }


CARD_API_HEADERS = get_random_mobile_headers(accept_html=False)
MOBILE_SEARCH_HEADERS = get_random_mobile_headers(accept_html=True)

WEB_HEADERS = {
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
    "referer": "https://www.avito.ru/",
    "user-agent": DEFAULT_USER_AGENT,
}


def normalize_proxy(proxy: Optional[str]) -> Optional[str]:
    """Normalize proxy string to full URL scheme if omitted (e.g. user:pass@ip:port)."""
    return normalize_proxy_url(proxy)


def get_ca_bundle() -> str | bool:
    """Locates a valid CA certificate bundle path, or returns False if unavailable/broken.

    Protects against curl: (77) in PyInstaller frozen apps (_MEIPASS) and Windows non-ASCII paths.
    """
    for env_var in ("SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE"):
        path = os.environ.get(env_var)
        if path and os.path.isfile(path):
            return _normalize_ca_path(path)

    try:
        import certifi
        cert_path = certifi.where()
        if cert_path and os.path.isfile(cert_path):
            return _normalize_ca_path(cert_path)
    except Exception:
        pass

    if hasattr(sys, "_MEIPASS"):
        mei_path = os.path.join(sys._MEIPASS, "certifi", "cacert.pem")
        if os.path.isfile(mei_path):
            return _normalize_ca_path(mei_path)

    return False


def _normalize_ca_path(path: str) -> str:
    """Normalizes certificate path for Windows libcurl compatibility."""
    if sys.platform == "win32":
        if not all(ord(c) < 128 for c in path):
            try:
                import ctypes
                buf = ctypes.create_unicode_buffer(1024)
                if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024) > 0:
                    short_path = buf.value
                    if short_path and os.path.isfile(short_path) and all(ord(c) < 128 for c in short_path):
                        return short_path
            except Exception:
                pass
    return path


def _is_waf_response(resp: Any) -> bool:
    status = getattr(resp, "status_code", None)
    if status in (429, 439):
        return True
    text_low = (getattr(resp, "text", "") or "").lower()
    if status == 200 and any(
        kw in text_low for kw in ("проблема с ip", "доступ ограничен", "проверка безопасности")
    ):
        return True
    if status == 403 and any(
        kw in text_low for kw in ("доступ ограничен", "проверка безопасности", "smartcaptcha")
    ):
        return True
    return False


def _is_curl_77_error(err_msg: str) -> bool:
    return (
        "(77)" in err_msg
        or "certificate verify locations" in err_msg
        or "trust anchors" in err_msg
    )


def _rewrite_mobile_avito_url(url: str) -> str:
    import re

    target_url = url
    if "m.avito.ru" not in url:
        target_url = url.replace("https://www.avito.ru", "https://m.avito.ru").replace(
            "http://www.avito.ru", "https://m.avito.ru"
        )
        if "https://avito.ru" in target_url:
            target_url = target_url.replace("https://avito.ru", "https://m.avito.ru")
        elif "http://avito.ru" in target_url:
            target_url = target_url.replace("http://avito.ru", "https://m.avito.ru")
    # Strip bot-flagging params (?cd=1, ?d=1, &s=104, &s=101) which trigger 439 WAF blocks on mobile
    target_url = re.sub(r"[?&](cd=1|d=1)(?=&|$)", "", target_url)
    target_url = re.sub(r"[?&]s=(101|104)(?=&|$)", "", target_url)
    if "?" not in target_url and "&" in target_url:
        target_url = target_url.replace("&", "?", 1)
    return target_url


class _TransportBase:
    """Shared proxy pool, impersonation, and header-building helpers for sync/async transports."""

    def _init_common(
        self,
        proxy: Optional[str] = None,
        proxies: Optional[Union[str, Path, Sequence[str]]] = None,
        proxy_change_url: Optional[str] = None,
        mobileproxy_key: Optional[str] = None,
        proxy_min_interval: Optional[float] = None,
        proxy_cooldown: float = 60.0,
        cookies: Optional[Dict[str, str]] = None,
        timeout: int = 25,
        max_retries: int = 3,
        impersonate: str = "auto",
        verify: str | bool | None = None,
        user_agent: Optional[str] = None,
        fingerprint: Optional[dict] = None,
        cookies_provider: Optional[Any] = None,
        block_threshold: int = 3,
    ) -> None:
        merged_proxies = parse_proxy_list(proxy)
        for p in parse_proxy_list(proxies):
            if p not in merged_proxies:
                merged_proxies.append(p)

        self.proxies: list[str] = merged_proxies
        self.proxy: Optional[str] = merged_proxies[0] if merged_proxies else None
        if mobileproxy_key and not proxy_change_url:
            from avito_sdk.mobileproxy import MobileProxySpace
            self.proxy_change_url: Optional[str] = MobileProxySpace.build_change_url(mobileproxy_key)
        else:
            self.proxy_change_url = proxy_change_url
        self.mobileproxy_key = mobileproxy_key
        self.cookies: Dict[str, str] = dict(cookies) if cookies else {}
        self.cookies_provider = cookies_provider
        self.block_threshold = max(1, int(block_threshold or 3))
        self._consecutive_blocks: int = 0
        self._warmed_keys: Set[str] = set()
        self.timeout = timeout
        self.max_retries = max_retries
        self._default_impersonate = (impersonate or "auto").strip()
        self._auto_impersonate = self._default_impersonate.lower() in ("auto", "safari_ios", "ios")
        self._using_fp_impersonate = False
        self.impersonate: str = (
            pick_safari_ios_impersonate() if self._auto_impersonate else self._default_impersonate
        )
        self.user_agent: Optional[str] = user_agent
        self.fingerprint: dict = dict(fingerprint) if isinstance(fingerprint, dict) else {}
        self._sync_profile_from_fingerprint()
        self.verify = get_ca_bundle() if verify is None else verify
        self.ip_rotations = 0
        stable_pool = tuple(p for p in _STABLE_SAFARI_IOS_PROFILES if p in SAFARI_IOS_PROFILES) or SAFARI_IOS_PROFILES
        self.proxy_pool = ProxyPool(
            proxies=merged_proxies,
            change_url=self.proxy_change_url,
            min_interval=proxy_min_interval,
            cooldown_seconds=proxy_cooldown,
            impersonate_pool=stable_pool if (self._auto_impersonate and not self._using_fp_impersonate) else None,
        )
        self._proxy_min_interval = proxy_min_interval

    @property
    def has_proxy_pool(self) -> bool:
        """True when multiple proxies are configured for pooled rotation and failover."""
        return self.proxy_pool.is_multi

    @staticmethod
    def _derive_impersonate_for_ua(ua: str) -> Optional[str]:
        low = ua.lower()
        if not low:
            return None
        if "iphone" in low or "ipad" in low or ("safari" in low and "chrome" not in low):
            return pick_safari_ios_impersonate()
        if "chrome" in low or "windows" in low or "android" in low or "edg" in low:
            return "chrome"
        return None

    def _sync_profile_from_fingerprint(self) -> None:
        """Align transport TLS impersonation and User-Agent with the active fingerprint."""
        if isinstance(self.fingerprint, dict):
            fp_headers = self.fingerprint.get("headers")
            if not self.user_agent and isinstance(fp_headers, dict):
                for hk, hv in fp_headers.items():
                    if str(hk).lower() == "user-agent" and hv:
                        self.user_agent = str(hv)
                        break
            fp_imp = self.fingerprint.get("impersonate")
            if isinstance(fp_imp, str) and fp_imp.strip():
                self.impersonate = fp_imp.strip()
                self._using_fp_impersonate = True
            else:
                derived = self._derive_impersonate_for_ua(self.user_agent or "")
                if derived and not is_safari_impersonate(derived):
                    self.impersonate = derived
                    self._using_fp_impersonate = True
                else:
                    self._using_fp_impersonate = False
                    if self._auto_impersonate:
                        if not is_safari_impersonate(getattr(self, "impersonate", None)):
                            self.impersonate = pick_safari_ios_impersonate()
                    else:
                        self.impersonate = self._default_impersonate

    def _rotate_auto_impersonate(self) -> None:
        """Switch to another native iOS Safari TLS profile if auto impersonation is active."""
        if self._auto_impersonate and not self._using_fp_impersonate:
            self.impersonate = pick_safari_ios_impersonate(exclude=self.impersonate)

    def _strip_challenge_cookies(self, session: Any = None) -> None:
        """Drop transient challenge cookies (_avisc, pow_challenge) without discarding session telemetry."""
        for bad_name in ("_avisc", "pow_challenge"):
            self.cookies.pop(bad_name, None)
            if session is not None and hasattr(session, "cookies"):
                try:
                    if isinstance(session.cookies, dict):
                        session.cookies.pop(bad_name, None)
                    elif hasattr(session.cookies, "delete"):
                        session.cookies.delete(bad_name)
                except Exception:
                    pass

    def _sync_cookies_from_response(self, resp: Any) -> None:
        """Persist benign Avito telemetry cookies (u, v, h_u, srv_id) back into transport & provider."""
        raw_cookies = getattr(resp, "cookies", None)
        if raw_cookies:
            try:
                cookie_map = dict(raw_cookies)
            except Exception:
                cookie_map = {}
            for k, v in cookie_map.items():
                if k in ("_avisc", "pow_challenge") or not k or v is None:
                    continue
                self.cookies[str(k)] = str(v)
        if self.cookies_provider is not None and hasattr(self.cookies_provider, "update_from_response"):
            try:
                self.cookies_provider.update_from_response(resp)
            except Exception:
                pass

    @staticmethod
    def _merge_headers_ci(base: dict, overrides: dict) -> dict:
        merged = dict(base)
        for k, v in overrides.items():
            if v is None:
                continue
            k_str = str(k)
            k_low = k_str.lower()
            for existing_key in [ek for ek in merged if str(ek).lower() == k_low]:
                del merged[existing_key]
            merged[k_str] = str(v)
        return merged

    def _prepare_html_request(self, url: str) -> Tuple[str, Dict[str, str]]:
        target_url = url
        fp_headers = (
            self.fingerprint.get("headers")
            if isinstance(getattr(self, "fingerprint", None), dict)
            and isinstance(self.fingerprint.get("headers"), dict)
            else {}
        )
        custom_ua = getattr(self, "user_agent", None)
        has_profile = bool(fp_headers or custom_ua)

        if "avito.ru" in url and not has_profile:
            target_url = _rewrite_mobile_avito_url(url)
            if CURL_CFFI_AVAILABLE:
                # Let curl_cffi supply native Safari iOS / Android User-Agent, Accept, Accept-Language
                headers = build_native_impersonate_headers(accept_html=True, referer="https://m.avito.ru/")
            else:
                headers = get_random_mobile_headers(accept_html=True, profile="ios")
        elif "avito.ru" in url and has_profile:
            ua_val = custom_ua or ""
            if not ua_val and fp_headers:
                for hk, hv in fp_headers.items():
                    if str(hk).lower() == "user-agent" and hv:
                        ua_val = str(hv)
                        break
            is_mobile_ua = any(tok in ua_val for tok in ("Mobile", "Android", "iPhone"))
            if is_mobile_ua:
                target_url = _rewrite_mobile_avito_url(url)
            if fp_headers:
                base_hdrs = get_random_mobile_headers(accept_html=True, profile="ios") if is_mobile_ua else WEB_HEADERS
                headers = self._merge_headers_ci(base_hdrs, fp_headers)
                if custom_ua and not any(str(k).lower() == "user-agent" for k in fp_headers):
                    headers = self._merge_headers_ci(headers, {"User-Agent": custom_ua})
            elif is_mobile_ua:
                headers = get_random_mobile_headers(accept_html=True, profile="ios")
                headers = self._merge_headers_ci(headers, {"User-Agent": custom_ua})
            else:
                headers = self._merge_headers_ci(WEB_HEADERS, {"User-Agent": custom_ua})
        else:
            headers = WEB_HEADERS.copy()
        return target_url, headers

    def _prepare_card_headers(self) -> Dict[str, str]:
        if CURL_CFFI_AVAILABLE:
            return build_native_impersonate_headers(accept_html=False, referer="https://m.avito.ru/")
        return get_random_mobile_headers(accept_html=False, profile="ios")

    def _compute_pacing_wait(self, now: float, last_ts: float) -> float:
        """Compute delay before the next outbound request when not using multi-proxy Pool."""
        if self.has_proxy_pool:
            return 0.0
        if not self.proxy:
            if last_ts <= 0:
                return 0.0
            min_gap = (
                max(0.0, float(self._proxy_min_interval))
                if self._proxy_min_interval is not None
                else 3.5 + random.uniform(0.25, 0.85)
            )
            return max(0.0, min_gap - (now - last_ts))

        if self._proxy_min_interval is not None:
            min_gap = max(0.0, float(self._proxy_min_interval)) + random.uniform(0.05, 0.20)
        elif "PyPy" in sys.version:
            min_gap = 0.45 + random.uniform(0.08, 0.22)
        elif not getattr(sys, "_is_gil_enabled", lambda: True)():
            min_gap = 0.40 + random.uniform(0.05, 0.20)
        else:
            min_gap = 0.35 + random.uniform(0.05, 0.15)
        return max(0.0, min_gap - (now - last_ts))

    def _direct_waf_retry_plan(self, attempt: int) -> Tuple[bool, float]:
        """Allow at most one fresh-session/TLS retry when no IP rotation is configured."""
        if attempt >= 2 or self.max_retries <= 1:
            return False, 0.0
        return True, 4.0 + random.uniform(0.5, 1.5)

    @staticmethod
    def _resolve_warmup_target(url: str) -> Optional[Tuple[str, str]]:
        """Return (host, warmup_url) for initial benign session cookie initialization on Avito."""
        from urllib.parse import urlsplit

        if "avito.ru" not in url:
            return None
        parts = urlsplit(url)
        host = (parts.netloc or "").lower()
        if not host.endswith("avito.ru"):
            return None
        path = (parts.path or "").lower()
        if path in ("/favicon.ico", "/robots.txt"):
            return None
        return host, f"https://{host}/favicon.ico"

    def _needs_warmup(self, session: Any, warm_key: str) -> bool:
        """Return True when a real transport session has not yet obtained baseline Avito cookies."""
        if getattr(session, "_avito_real_marker", None) is not _REAL_SESSION_MARKER:
            return False
        if warm_key in self._warmed_keys:
            return False
        jar_keys: Set[str] = set(self.cookies.keys())
        raw_jar = getattr(session, "cookies", None)
        if raw_jar:
            try:
                jar_keys.update(str(k) for k in raw_jar.keys())
            except Exception:
                pass
        if any(tok in jar_keys for tok in ("u", "v", "h_u", "ft")):
            self._warmed_keys.add(warm_key)
            return False
        return True

    def _format_request_failure(
        self, prefix: str, attempts_done: int, url: str, last_error: Optional[BaseException]
    ) -> str:
        """Build a concise request-failure message preserving the real attempt count and root cause."""
        count = attempts_done or self.max_retries
        cause = f" ({last_error})" if last_error else ""
        return f"{prefix} after {count} attempt{'s' if count != 1 else ''}{cause}: {url}"


class SyncHttpTransport(_TransportBase):
    """Synchronous HTTP transport with Safari iOS TLS impersonation, ProxyPool, and mobile rotation."""

    def __init__(
        self,
        proxy: Optional[str] = None,
        proxy_change_url: Optional[str] = None,
        mobileproxy_key: Optional[str] = None,
        cookies: Optional[Dict[str, str]] = None,
        timeout: int = 25,
        max_retries: int = 3,
        impersonate: str = "auto",
        verify: str | bool | None = None,
        user_agent: Optional[str] = None,
        fingerprint: Optional[dict] = None,
        proxies: Optional[Union[str, Path, Sequence[str]]] = None,
        proxy_min_interval: Optional[float] = None,
        proxy_cooldown: float = 60.0,
        cookies_provider: Optional[Any] = None,
        block_threshold: int = 3,
        **kwargs,
    ):
        self._init_common(
            proxy=proxy,
            proxies=proxies,
            proxy_change_url=proxy_change_url,
            mobileproxy_key=mobileproxy_key,
            proxy_min_interval=proxy_min_interval,
            proxy_cooldown=proxy_cooldown,
            cookies=cookies,
            timeout=timeout,
            max_retries=max_retries,
            impersonate=impersonate,
            verify=verify,
            user_agent=user_agent,
            fingerprint=fingerprint,
            cookies_provider=cookies_provider,
            block_threshold=block_threshold,
        )
        self._rotation_lock = threading.Lock()
        self._last_rotation_ts = 0.0
        self._session_generation = 0
        if proxy_min_interval is not None and self.proxy:
            self._pacing_delay = max(0.0, float(proxy_min_interval))
        else:
            self._pacing_delay = 0.35 if self.proxy else 0.0
        self._pacing_lock = threading.Lock()
        self._last_request_ts = 0.0
        self._thread_local = threading.local()
        self._session = self._create_session()

    def apply_fingerprint(
        self,
        fingerprint: Optional[dict] = None,
        user_agent: Optional[str] = None,
        cookies: Optional[Dict[str, str]] = None,
    ) -> None:
        """Apply updated cookies, User-Agent, and fingerprint and recycle transport sessions."""
        if fingerprint is not None:
            self.fingerprint = dict(fingerprint) if isinstance(fingerprint, dict) else {}
        if user_agent is not None:
            self.user_agent = user_agent
        if cookies:
            self.cookies.update(cookies)
        self._warmed_keys.clear()
        self._sync_profile_from_fingerprint()
        self._recycle_all_sessions()

    def _recycle_all_sessions(self) -> None:
        self._session_generation += 1
        old = getattr(self, "_session", None)
        if old is not None and hasattr(old, "close"):
            try:
                old.close()
            except Exception:
                pass
        self._session = self._create_session()
        sess = getattr(self._thread_local, "session", None)
        if sess is not None and hasattr(sess, "close"):
            try:
                sess.close()
            except Exception:
                pass
        self._thread_local.session = None
        pool_sessions = getattr(self._thread_local, "pool_sessions", None)
        if isinstance(pool_sessions, dict):
            for _gen, ps in list(pool_sessions.values()):
                if ps is not None and hasattr(ps, "close"):
                    try:
                        ps.close()
                    except Exception:
                        pass
            pool_sessions.clear()

    def _get_thread_session(self):
        gen = getattr(self._thread_local, "generation", -1)
        sess = getattr(self._thread_local, "session", None)
        if sess is None or gen != self._session_generation:
            if sess is not None and hasattr(sess, "close"):
                try:
                    sess.close()
                except Exception:
                    pass
            sess = self._create_session()
            self._thread_local.session = sess
            self._thread_local.generation = self._session_generation
        return sess

    def _get_session_for_slot(self, slot: Optional[ProxySlot]):
        if not self.has_proxy_pool and (slot is None or slot.url == self.proxy):
            return self._get_thread_session()
        key = slot.url if slot else "__direct__"
        pool_sessions = getattr(self._thread_local, "pool_sessions", None)
        if pool_sessions is None:
            pool_sessions = {}
            self._thread_local.pool_sessions = pool_sessions
        entry = pool_sessions.get(key)
        if entry is not None:
            gen, sess = entry
            if sess is not None and gen == self._session_generation:
                return sess
            if sess is not None and hasattr(sess, "close"):
                try:
                    sess.close()
                except Exception:
                    pass
        imp = (slot.impersonate if slot and slot.impersonate else None) or self.impersonate
        sess = self._create_session(proxy=slot.url if slot else None, impersonate=imp)
        pool_sessions[key] = (self._session_generation, sess)
        return sess

    def _discard_session_for_slot(self, slot: Optional[ProxySlot]) -> None:
        if not self.has_proxy_pool and (slot is None or slot.url == self.proxy):
            sess = getattr(self._thread_local, "session", None)
            if sess and hasattr(sess, "close"):
                try:
                    sess.close()
                except Exception:
                    pass
            self._thread_local.session = None
            return
        key = slot.url if slot else "__direct__"
        pool_sessions = getattr(self._thread_local, "pool_sessions", None)
        if isinstance(pool_sessions, dict) and key in pool_sessions:
            _gen, sess = pool_sessions.pop(key)
            if sess is not None and hasattr(sess, "close"):
                try:
                    sess.close()
                except Exception:
                    pass

    def _create_session(self, proxy: Any = _UNSET, impersonate: Optional[str] = None):
        target_proxy = self.proxy if proxy is _UNSET else proxy
        target_impersonate = impersonate or self.impersonate
        try:
            from curl_cffi import requests as cffi_requests

            try:
                session = cffi_requests.Session(impersonate=target_impersonate, verify=self.verify)
            except Exception:
                session = cffi_requests.Session(impersonate="chrome", verify=self.verify)
            if target_proxy:
                session.proxies = {"http": target_proxy, "https": target_proxy}
            if self.cookies:
                session.cookies.update(self.cookies)
            try:
                setattr(session, "_avito_real_marker", _REAL_SESSION_MARKER)
            except Exception:
                pass
            return session
        except ImportError:
            import requests

            session = requests.Session()
            if self.verify is not None:
                session.verify = self.verify
            if target_proxy:
                session.proxies = {"http": target_proxy, "https": target_proxy}
            if self.cookies:
                session.cookies.update(self.cookies)
            try:
                setattr(session, "_avito_real_marker", _REAL_SESSION_MARKER)
            except Exception:
                pass
            return session

    def refresh_cookies(self, *args, **kwargs) -> Dict[str, str]:
        """Rotate mobile proxy IP to obtain fresh session state."""
        self.rotate_proxy_ip()
        return self.cookies

    def rotate_proxy_ip(self) -> bool:
        """Trigger mobile proxy IP change via proxy_change_url (thread-safe for 3.15t/3.16t No-GIL)."""
        if not self.proxy_change_url:
            return False
        with self._rotation_lock:
            now = time.monotonic()
            if self._last_rotation_ts > 0 and (now - self._last_rotation_ts) < 5.0:
                return True

            rotated = False
            if "mobileproxy.space" in self.proxy_change_url:
                try:
                    from avito_sdk.mobileproxy import MobileProxySpace
                    mps = MobileProxySpace(change_url=self.proxy_change_url, reconnect_delay=4.5)
                    res = mps.rotate_ip(wait_reconnect=True)
                    if res.get("success"):
                        self.ip_rotations += 1
                        self._last_rotation_ts = time.monotonic()
                        rotated = True
                except Exception as err:
                    logger.warning(f"[MobileProxy.space] IP rotation failed: {err}")
                    return False
            else:
                try:
                    import urllib.request
                    logger.info("Rotating mobile proxy IP via proxy_change_url...")
                    req = urllib.request.Request(
                        self.proxy_change_url,
                        headers={"User-Agent": DEFAULT_USER_AGENT},
                    )
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        logger.debug(f"Mobile proxy rotation status: {resp.status}")
                    self.ip_rotations += 1
                    self._last_rotation_ts = time.monotonic()
                    time.sleep(4.5)
                    rotated = True
                except Exception as err:
                    logger.warning(f"Failed to rotate mobile proxy IP: {err}")
                    return False

            if rotated:
                self._rotate_auto_impersonate()
                self.proxy_pool.reset_cooldowns()
                self._recycle_all_sessions()
                return True
            return False

    def _apply_adaptive_pacing(self) -> None:
        """
        Rate controller for single-proxy / direct-IP / mobile-modem transport:
        guarantees outbound requests are staggered cleanly without stalling the first call.
        (Multi-proxy pools pace per individual proxy inside ProxyPool.acquire_sync.)
        """
        if self.has_proxy_pool:
            return

        with self._pacing_lock:
            now = time.monotonic()
            wait = self._compute_pacing_wait(now, self._last_request_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_request_ts = time.monotonic()

    def _ensure_warmed_sync(self, session: Any, slot: Optional[ProxySlot], url: str) -> None:
        warm_info = self._resolve_warmup_target(url)
        if not warm_info:
            return
        host, warm_url = warm_info
        proxy_key = slot.url if slot else (self.proxy or "__direct__")
        warm_key = f"{proxy_key}|{host}"
        if not self._needs_warmup(session, warm_key):
            return
        self._warmed_keys.add(warm_key)
        try:
            warm_resp = session.request(
                method="GET",
                url=warm_url,
                headers={"referer": f"https://{host}/"},
                timeout=min(self.timeout, 12),
            )
            if getattr(warm_resp, "status_code", 0) == 200:
                self._sync_cookies_from_response(warm_resp)
                time.sleep(random.uniform(0.9, 1.5))
        except Exception as exc:
            logger.debug(f"Session warmup on {warm_url} skipped: {exc}")

    def request(
        self,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        allow_rotation: bool = True,
        **kwargs,
    ) -> Any:
        last_error = None
        excluded_proxies: Set[str] = set()
        attempts_done = 0

        for attempt in range(1, self.max_retries + 1):
            slot: Optional[ProxySlot] = None
            if self.has_proxy_pool:
                if len(excluded_proxies) >= len(self.proxy_pool):
                    break
                slot = self.proxy_pool.acquire_sync(exclude=excluded_proxies)
                session = self._get_session_for_slot(slot)
            else:
                session = self._get_thread_session()
                self._apply_adaptive_pacing()

            attempts_done = attempt

            if self.cookies and hasattr(session, "cookies"):
                session.cookies.update(self.cookies)

            self._ensure_warmed_sync(session, slot, url)

            try:
                resp = session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    timeout=self.timeout,
                    **kwargs,
                )
                is_waf_challenge = _is_waf_response(resp)
                if is_waf_challenge or resp.status_code == 403:
                    last_error = RuntimeError(
                        f"Avito security challenge/block detected (status {resp.status_code}) on {url}"
                    )
                    if self.has_proxy_pool and slot is not None:
                        if not allow_rotation:
                            return resp
                        self._strip_challenge_cookies(session)
                        self._sync_cookies_from_response(resp)
                        cd = self.proxy_pool.mark_blocked(slot, reason=f"WAF {resp.status_code}")
                        excluded_proxies.add(slot.url)
                        self._discard_session_for_slot(slot)
                        if self._auto_impersonate and not self._using_fp_impersonate:
                            slot.impersonate = pick_safari_ios_impersonate(exclude=slot.impersonate)
                        logger.warning(
                            f"[ProxyPool] WAF {resp.status_code} on {url} — proxy cooled down for {cd:.0f}s, "
                            f"failing over to another proxy ({len(excluded_proxies)}/{len(self.proxy_pool)} tried)."
                        )
                        if len(excluded_proxies) >= len(self.proxy_pool):
                            break
                        continue

                    if not allow_rotation:
                        self._strip_challenge_cookies(session)
                        return resp

                    self._consecutive_blocks += 1
                    self._strip_challenge_cookies(session)
                    self._sync_cookies_from_response(resp)

                    if self.proxy_change_url:
                        if is_waf_challenge:
                            logger.warning(f"Avito security challenge/block detected (status {resp.status_code}) on {url}")
                        self.rotate_proxy_ip()
                        self._warmed_keys.clear()
                        if (
                            self.cookies_provider is not None
                            and not getattr(self.cookies_provider, "is_in_cooldown", False)
                            and self._consecutive_blocks >= self.block_threshold
                        ):
                            try:
                                self.cookies_provider.handle_block()
                                self.cookies_provider.apply_to_transport(self)
                            except Exception as cp_err:
                                logger.warning(f"SPFA refresh after IP rotation skipped: {cp_err}")
                        self._consecutive_blocks = 0
                        logger.info(
                            f"[ProxyAudit] [OK] Mobile proxy IP rotated successfully (cause: WAF {resp.status_code}). "
                            f"Total rotations in session: {self.ip_rotations}."
                        )
                        time.sleep(3.5 if is_waf_challenge else (0.8 + random.uniform(0.2, 0.5)))
                        continue

                    # Static proxy or direct IP recovery without IP rotation URL
                    from avito_sdk.mobileproxy import DEFAULT_FREE_TRIAL_URL

                    should_retry, delay = self._direct_waf_retry_plan(attempt)
                    recovered_spfa = False
                    if (
                        self.cookies_provider is not None
                        and not getattr(self.cookies_provider, "is_in_cooldown", False)
                        and should_retry
                    ):
                        try:
                            logger.info(
                                f"[AutoRecovery] WAF {resp.status_code} — обновляем сессию через spfa.pro /unblock/..."
                            )
                            self.cookies_provider.handle_block()
                            self.cookies_provider.apply_to_transport(self)
                            recovered_spfa = True
                        except Exception as spfa_err:
                            logger.warning(f"[AutoRecovery] spfa.pro не обновил cookies: {spfa_err}")

                    if not recovered_spfa:
                        self._discard_session_for_slot(slot)
                        self._rotate_auto_impersonate()
                        self._warmed_keys.clear()
                    else:
                        self._consecutive_blocks = 0

                    if is_waf_challenge:
                        logger.warning(f"Avito security challenge/block detected (status {resp.status_code}) on {url}")
                        logger.warning(
                            f"[ProxyAudit] [WARN] Avito WAF block ({resp.status_code}) on {url}. "
                            "Request made without mobile proxy IP rotation. "
                            f"For reliable high-volume scraping, connect MobileProxy.space (trial: {DEFAULT_FREE_TRIAL_URL})."
                        )
                    else:
                        logger.warning(
                            f"[AutoRecovery] WAF {resp.status_code} (подряд: {self._consecutive_blocks}) — "
                            f"обновлён профиль TLS ({self.impersonate}) и сессия."
                        )

                    if not should_retry:
                        break
                    if not recovered_spfa:
                        time.sleep(delay)
                    continue

                if resp.status_code == 404:
                    self._consecutive_blocks = 0
                    self._sync_cookies_from_response(resp)
                    if slot is not None:
                        self.proxy_pool.mark_success(slot)
                    return resp
                resp.raise_for_status()
                self._consecutive_blocks = 0
                self._sync_cookies_from_response(resp)
                if slot is not None:
                    self.proxy_pool.mark_success(slot)
                return resp
            except Exception as e:
                last_error = e
                err_msg = str(e)
                if _is_curl_77_error(err_msg) and self.verify is not False:
                    logger.warning(
                        f"curl (77) SSL certificate error detected ({e}). "
                        "Switching session to verify=False to prevent network failure."
                    )
                    self.verify = False
                    self._discard_session_for_slot(slot)
                    continue

                self._discard_session_for_slot(slot)

                if self.has_proxy_pool and slot is not None:
                    cd = self.proxy_pool.mark_blocked(slot, reason=err_msg[:120])
                    excluded_proxies.add(slot.url)
                    logger.warning(
                        f"[ProxyPool] Connection error ({e}) — proxy cooled down for {cd:.0f}s, "
                        f"switching to next proxy."
                    )
                    if len(excluded_proxies) >= len(self.proxy_pool):
                        break
                    continue

                if attempt >= 2 and self.proxy_change_url and allow_rotation:
                    logger.info(f"Connection issue on attempt {attempt} ({e}). Rotating mobile proxy IP...")
                    self.rotate_proxy_ip()

                delay = 1.0 * attempt + random.uniform(0.2, 0.8)
                time.sleep(delay)

        raise RuntimeError(self._format_request_failure("HTTP request failed", attempts_done, url, last_error)) from last_error

    def fetch_item_card(self, item_id: int) -> dict:
        """Fetch mobile JSON card for an item without causing unnecessary IP rotations."""
        if not self.has_proxy_pool and getattr(self, "_pacing_delay", 0) > 0:
            time.sleep(random.uniform(0.15, min(self._pacing_delay, 0.5)))
        url = f"https://m.avito.ru/api/1/card/items/{item_id}"
        headers = self._prepare_card_headers()
        try:
            resp = self.request("GET", url, headers=headers, allow_rotation=False)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    return data
        except Exception as e:
            logger.debug(f"Card {item_id} fetch failed ({e}), skipping enrichment.")
        return {}

    def fetch_html(self, url: str, allow_rotation: bool = True) -> str:
        """Fetch raw HTML for an Avito page, honoring native Safari TLS or SPFA fingerprint."""
        target_url, headers = self._prepare_html_request(url)
        resp = self.request("GET", target_url, headers=headers, allow_rotation=allow_rotation)
        return resp.text

    def close(self) -> None:
        """Close main HTTP session and any active thread-local/pool sessions to prevent dangling sockets."""
        if hasattr(self._session, "close"):
            try:
                self._session.close()
            except Exception:
                pass
        sess = getattr(self._thread_local, "session", None)
        if sess and hasattr(sess, "close"):
            try:
                sess.close()
            except Exception:
                pass
        self._thread_local.session = None
        pool_sessions = getattr(self._thread_local, "pool_sessions", None)
        if isinstance(pool_sessions, dict):
            for _gen, ps in list(pool_sessions.values()):
                if ps is not None and hasattr(ps, "close"):
                    try:
                        ps.close()
                    except Exception:
                        pass
            pool_sessions.clear()


class AsyncHttpTransport(_TransportBase):
    """Asynchronous HTTP transport with Safari iOS TLS impersonation, ProxyPool, and mobile rotation."""

    def __init__(
        self,
        proxy: Optional[str] = None,
        proxy_change_url: Optional[str] = None,
        mobileproxy_key: Optional[str] = None,
        cookies: Optional[Dict[str, str]] = None,
        timeout: int = 25,
        max_retries: int = 3,
        impersonate: str = "auto",
        verify: str | bool | None = None,
        user_agent: Optional[str] = None,
        fingerprint: Optional[dict] = None,
        proxies: Optional[Union[str, Path, Sequence[str]]] = None,
        proxy_min_interval: Optional[float] = None,
        proxy_cooldown: float = 60.0,
        cookies_provider: Optional[Any] = None,
        block_threshold: int = 3,
        **kwargs,
    ):
        self._init_common(
            proxy=proxy,
            proxies=proxies,
            proxy_change_url=proxy_change_url,
            mobileproxy_key=mobileproxy_key,
            proxy_min_interval=proxy_min_interval,
            proxy_cooldown=proxy_cooldown,
            cookies=cookies,
            timeout=timeout,
            max_retries=max_retries,
            impersonate=impersonate,
            verify=verify,
            user_agent=user_agent,
            fingerprint=fingerprint,
            cookies_provider=cookies_provider,
            block_threshold=block_threshold,
        )
        self._session = None
        self._pool_sessions: Dict[str, Any] = {}
        self._last_request_ts = 0.0
        self._async_pacing_lock = None

    def apply_fingerprint(
        self,
        fingerprint: Optional[dict] = None,
        user_agent: Optional[str] = None,
        cookies: Optional[Dict[str, str]] = None,
    ) -> None:
        """Apply updated cookies, User-Agent, and fingerprint and invalidate active async sessions."""
        if fingerprint is not None:
            self.fingerprint = dict(fingerprint) if isinstance(fingerprint, dict) else {}
        if user_agent is not None:
            self.user_agent = user_agent
        if cookies:
            self.cookies.update(cookies)
        self._warmed_keys.clear()
        self._sync_profile_from_fingerprint()
        self._session = None
        self._pool_sessions.clear()

    def _create_async_session(self, proxy: Any = _UNSET, impersonate: Optional[str] = None):
        target_proxy = self.proxy if proxy is _UNSET else proxy
        target_impersonate = impersonate or self.impersonate
        try:
            from curl_cffi.requests import AsyncSession

            try:
                sess = AsyncSession(impersonate=target_impersonate, verify=self.verify)
            except Exception:
                sess = AsyncSession(impersonate="chrome", verify=self.verify)
            if target_proxy:
                sess.proxies = {"http": target_proxy, "https": target_proxy}
            if self.cookies:
                sess.cookies.update(self.cookies)
            try:
                setattr(sess, "_avito_real_marker", _REAL_SESSION_MARKER)
            except Exception:
                pass
            return sess
        except ImportError:
            import httpx

            client = httpx.AsyncClient(
                proxy=target_proxy,
                cookies=self.cookies,
                timeout=self.timeout,
                verify=self.verify,
            )
            try:
                setattr(client, "_avito_real_marker", _REAL_SESSION_MARKER)
            except Exception:
                pass
            return client

    async def _get_session(self):
        if self._session is None:
            self._session = self._create_async_session()
        return self._session

    async def _get_session_for_slot(self, slot: Optional[ProxySlot]):
        if not self.has_proxy_pool and (slot is None or slot.url == self.proxy):
            return await self._get_session()
        key = slot.url if slot else "__direct__"
        sess = self._pool_sessions.get(key)
        if sess is None:
            imp = (slot.impersonate if slot and slot.impersonate else None) or self.impersonate
            sess = self._create_async_session(proxy=slot.url if slot else None, impersonate=imp)
            self._pool_sessions[key] = sess
        return sess

    async def _discard_session_for_slot(self, slot: Optional[ProxySlot]) -> None:
        if not self.has_proxy_pool and (slot is None or slot.url == self.proxy):
            if self._session and hasattr(self._session, "close"):
                try:
                    res = self._session.close()
                    import inspect
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    pass
            self._session = None
            return
        key = slot.url if slot else "__direct__"
        sess = self._pool_sessions.pop(key, None)
        if sess and hasattr(sess, "close"):
            try:
                res = sess.close()
                import inspect
                if inspect.isawaitable(res):
                    await res
            except Exception:
                pass

    async def refresh_cookies(self, *args, **kwargs) -> Dict[str, str]:
        """Rotate mobile proxy IP asynchronously to obtain fresh session state."""
        await self.rotate_proxy_ip()
        return self.cookies

    async def rotate_proxy_ip(self) -> bool:
        """Trigger mobile proxy IP change asynchronously."""
        if not self.proxy_change_url:
            return False
        import asyncio
        if "mobileproxy.space" in self.proxy_change_url:
            try:
                from avito_sdk.mobileproxy import MobileProxySpace
                mps = MobileProxySpace(change_url=self.proxy_change_url, reconnect_delay=4.5)
                res = await asyncio.to_thread(mps.rotate_ip, True)
                if res.get("success"):
                    self.ip_rotations += 1
                    self._rotate_auto_impersonate()
                    self.proxy_pool.reset_cooldowns()
                    await self.close()
                    return True
            except Exception as err:
                logger.warning(f"[MobileProxy.space] Async IP rotation failed: {err}")
                return False

        try:
            import urllib.request
            logger.info("Rotating mobile proxy IP via proxy_change_url...")
            req = urllib.request.Request(
                self.proxy_change_url,
                headers={"User-Agent": DEFAULT_USER_AGENT},
            )
            await asyncio.to_thread(urllib.request.urlopen, req, timeout=15)
            self.ip_rotations += 1
            await asyncio.sleep(4.5)
            self._rotate_auto_impersonate()
            self.proxy_pool.reset_cooldowns()
            await self.close()
            return True
        except Exception as err:
            logger.warning(f"Failed to rotate mobile proxy IP: {err}")
            return False

    async def _apply_adaptive_pacing_async(self) -> None:
        """Async rate controller mirroring SyncHttpTransport pacing for direct IP and single proxies."""
        if self.has_proxy_pool:
            return
        import asyncio

        if self._async_pacing_lock is None:
            self._async_pacing_lock = asyncio.Lock()
        async with self._async_pacing_lock:
            now = time.monotonic()
            wait = self._compute_pacing_wait(now, self._last_request_ts)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request_ts = time.monotonic()

    async def _ensure_warmed_async(self, session: Any, slot: Optional[ProxySlot], url: str) -> None:
        import asyncio

        warm_info = self._resolve_warmup_target(url)
        if not warm_info:
            return
        host, warm_url = warm_info
        proxy_key = slot.url if slot else (self.proxy or "__direct__")
        warm_key = f"{proxy_key}|{host}"
        if not self._needs_warmup(session, warm_key):
            return
        self._warmed_keys.add(warm_key)
        try:
            warm_resp = await session.request(
                method="GET",
                url=warm_url,
                headers={"referer": f"https://{host}/"},
                timeout=min(self.timeout, 12),
            )
            if getattr(warm_resp, "status_code", 0) == 200:
                self._sync_cookies_from_response(warm_resp)
                await asyncio.sleep(random.uniform(0.9, 1.5))
        except Exception as exc:
            logger.debug(f"Async session warmup on {warm_url} skipped: {exc}")

    async def request(
        self,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        allow_rotation: bool = True,
        **kwargs,
    ) -> Any:
        import asyncio
        last_error = None
        excluded_proxies: Set[str] = set()
        attempts_done = 0

        for attempt in range(1, self.max_retries + 1):
            slot: Optional[ProxySlot] = None
            if self.has_proxy_pool:
                if len(excluded_proxies) >= len(self.proxy_pool):
                    break
                slot = await self.proxy_pool.acquire_async(exclude=excluded_proxies)
                session = await self._get_session_for_slot(slot)
            else:
                session = await self._get_session()
                await self._apply_adaptive_pacing_async()

            attempts_done = attempt

            if self.cookies and hasattr(session, "cookies"):
                session.cookies.update(self.cookies)

            await self._ensure_warmed_async(session, slot, url)

            try:
                resp = await session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    timeout=self.timeout,
                    **kwargs,
                )
                is_blocked = resp.status_code in (403, 429, 439) or _is_waf_response(resp)
                if is_blocked:
                    last_error = RuntimeError(
                        f"Async Avito security challenge/block detected (status {resp.status_code}) on {url}"
                    )
                    if self.has_proxy_pool and slot is not None:
                        if not allow_rotation:
                            return resp
                        self._strip_challenge_cookies(session)
                        self._sync_cookies_from_response(resp)
                        cd = self.proxy_pool.mark_blocked(slot, reason=f"WAF {resp.status_code}")
                        excluded_proxies.add(slot.url)
                        await self._discard_session_for_slot(slot)
                        if self._auto_impersonate and not self._using_fp_impersonate:
                            slot.impersonate = pick_safari_ios_impersonate(exclude=slot.impersonate)
                        logger.warning(
                            f"[ProxyPool] Async WAF {resp.status_code} on {url} — proxy cooled down for {cd:.0f}s, "
                            f"failing over to another proxy."
                        )
                        if len(excluded_proxies) >= len(self.proxy_pool):
                            break
                        continue

                    if not allow_rotation:
                        self._strip_challenge_cookies(session)
                        return resp

                    self._consecutive_blocks += 1
                    self._strip_challenge_cookies(session)
                    self._sync_cookies_from_response(resp)
                    logger.warning(f"Async Avito security challenge/block detected (status {resp.status_code}) on {url}")

                    if self.proxy_change_url:
                        await self.rotate_proxy_ip()
                        self._warmed_keys.clear()
                        if (
                            self.cookies_provider is not None
                            and not getattr(self.cookies_provider, "is_in_cooldown", False)
                            and self._consecutive_blocks >= self.block_threshold
                        ):
                            try:
                                await asyncio.to_thread(self.cookies_provider.handle_block)
                                self.cookies_provider.apply_to_transport(self)
                            except Exception as cp_err:
                                logger.warning(f"Async SPFA refresh skipped: {cp_err}")
                        self._consecutive_blocks = 0
                        await asyncio.sleep(3.5)
                        continue

                    from avito_sdk.mobileproxy import DEFAULT_FREE_TRIAL_URL

                    should_retry, delay = self._direct_waf_retry_plan(attempt)
                    recovered_spfa = False
                    if (
                        self.cookies_provider is not None
                        and not getattr(self.cookies_provider, "is_in_cooldown", False)
                        and should_retry
                    ):
                        try:
                            await asyncio.to_thread(self.cookies_provider.handle_block)
                            self.cookies_provider.apply_to_transport(self)
                            recovered_spfa = True
                        except Exception as spfa_err:
                            logger.warning(f"[AutoRecovery] Async spfa.pro refresh skipped: {spfa_err}")

                    if not recovered_spfa:
                        await self._discard_session_for_slot(slot)
                        self._rotate_auto_impersonate()
                        self._warmed_keys.clear()
                    else:
                        self._consecutive_blocks = 0

                    logger.warning(
                        f"Async request rate limited ({resp.status_code}) on {url}. "
                        f"Tip: Use real 4G/LTE mobile proxies from MobileProxy.space (Free 3h trial: {DEFAULT_FREE_TRIAL_URL}) "
                        "to avoid IP bans."
                    )
                    if not should_retry:
                        break
                    if not recovered_spfa:
                        await asyncio.sleep(delay)
                    continue

                if resp.status_code == 404:
                    self._consecutive_blocks = 0
                    self._sync_cookies_from_response(resp)
                    if slot is not None:
                        self.proxy_pool.mark_success(slot)
                    return resp
                resp.raise_for_status()
                self._consecutive_blocks = 0
                self._sync_cookies_from_response(resp)
                if slot is not None:
                    self.proxy_pool.mark_success(slot)
                return resp
            except Exception as e:
                last_error = e
                err_msg = str(e)
                if _is_curl_77_error(err_msg) and self.verify is not False:
                    logger.warning(
                        f"curl (77) SSL certificate error detected in AsyncSession ({e}). "
                        "Switching session to verify=False to prevent network failure."
                    )
                    self.verify = False
                    await self._discard_session_for_slot(slot)
                    continue

                await self._discard_session_for_slot(slot)

                if self.has_proxy_pool and slot is not None:
                    cd = self.proxy_pool.mark_blocked(slot, reason=err_msg[:120])
                    excluded_proxies.add(slot.url)
                    logger.warning(
                        f"[ProxyPool] Async connection error ({e}) — proxy cooled down for {cd:.0f}s, "
                        f"switching to next proxy."
                    )
                    if len(excluded_proxies) >= len(self.proxy_pool):
                        break
                    continue

                if attempt >= 2 and self.proxy_change_url and allow_rotation:
                    logger.info(f"Async connection issue on attempt {attempt} ({e}). Rotating mobile proxy IP...")
                    await self.rotate_proxy_ip()
                await asyncio.sleep(1.0 * attempt + random.uniform(0.2, 0.8))

        raise RuntimeError(
            self._format_request_failure("Async HTTP request failed", attempts_done, url, last_error)
        ) from last_error

    async def fetch_item_card(self, item_id: int) -> dict:
        url = f"https://m.avito.ru/api/1/card/items/{item_id}"
        headers = self._prepare_card_headers()
        resp = await self.request("GET", url, headers=headers)
        data = resp.json()
        if isinstance(data, dict):
            return data
        return {}

    async def fetch_html(self, url: str) -> str:
        """Fetch raw HTML for an Avito page, honoring native Safari TLS or SPFA fingerprint."""
        target_url, headers = self._prepare_html_request(url)
        resp = await self.request("GET", target_url, headers=headers)
        return resp.text

    async def close(self) -> None:
        import inspect

        if self._session and hasattr(self._session, "close"):
            try:
                res = self._session.close()
                if inspect.isawaitable(res):
                    await res
            except Exception:
                pass
        self._session = None

        for sess in list(self._pool_sessions.values()):
            if sess and hasattr(sess, "close"):
                try:
                    res = sess.close()
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    pass
        self._pool_sessions.clear()
