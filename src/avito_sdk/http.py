"""
HTTP engine supporting both sync and async requests with TLS fingerprint impersonation
and automatic Mobile Proxy IP rotation (proxy_change_url).
Prefers curl_cffi when available; falls back cleanly to httpx/requests.
"""

from __future__ import annotations

import logging
import os
import random
import sys
import threading
import time
from typing import Any, Dict, Optional

logger = logging.getLogger("avito_sdk")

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

# Realistic modern Android profiles for seamless rotation without TLS fingerprint mismatch
MOBILE_PROFILES = [
    ("Android 14; Pixel 8", "131.0.6778.200", "131"),
    ("Android 14; Pixel 8 Pro", "131.0.6778.200", "131"),
    ("Android 14; SM-S918B", "131.0.6778.260", "131"),  # Samsung Galaxy S23 Ultra
    ("Android 14; SM-S928B", "131.0.6778.260", "131"),  # Samsung Galaxy S24 Ultra
    ("Android 13; 2210132G", "131.0.6778.135", "131"),  # Xiaomi 13
    ("Android 14; 23127PN0CG", "131.0.6778.200", "131"),  # Xiaomi 14
    ("Android 14; CPH2551", "131.0.6778.200", "131"),   # OnePlus Open
]

# Realistic modern iOS Safari profiles for seamless rotation without TLS/Client Hints mismatch
IOS_MOBILE_PROFILES = [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_6_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPad; CPU OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
]


def get_random_mobile_headers(accept_html: bool = False, profile: str = "android") -> Dict[str, str]:
    """
    Generate realistic mobile headers.
    When profile='ios', generates Safari Mobile headers without sec-ch-ua to eliminate
    OpenSSL TLS fingerprint mismatches on Avito WAF.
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
    if not proxy:
        return None
    proxy = proxy.strip()
    if "://" not in proxy:
        return f"http://{proxy}"
    return proxy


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


class SyncHttpTransport:
    """Synchronous HTTP transport with mobile proxy rotation support."""

    def __init__(
        self,
        proxy: Optional[str] = None,
        proxy_change_url: Optional[str] = None,
        mobileproxy_key: Optional[str] = None,
        cookies: Optional[Dict[str, str]] = None,
        timeout: int = 25,
        max_retries: int = 3,
        impersonate: str = "chrome",
        verify: str | bool | None = None,
        user_agent: Optional[str] = None,
        fingerprint: Optional[dict] = None,
        **kwargs,
    ):
        self.proxy = normalize_proxy(proxy)
        if mobileproxy_key and not proxy_change_url:
            from avito_sdk.mobileproxy import MobileProxySpace
            self.proxy_change_url = MobileProxySpace.build_change_url(mobileproxy_key)
        else:
            self.proxy_change_url = proxy_change_url
        self.mobileproxy_key = mobileproxy_key
        self.cookies: Dict[str, str] = dict(cookies) if cookies else {}
        self.timeout = timeout
        self.max_retries = max_retries
        self._default_impersonate = impersonate
        self.impersonate = impersonate
        self.user_agent: Optional[str] = user_agent
        self.fingerprint: dict = dict(fingerprint) if isinstance(fingerprint, dict) else {}
        self._sync_profile_from_fingerprint()
        self.verify = get_ca_bundle() if verify is None else verify
        self.ip_rotations = 0
        self._rotation_lock = threading.Lock()
        self._last_rotation_ts = 0.0
        self._session_generation = 0
        self._pacing_delay = 0.35 if self.proxy else 0.0
        self._pacing_lock = threading.Lock()
        self._last_request_ts = 0.0
        self._thread_local = threading.local()
        self._session = self._create_session()

    def _sync_profile_from_fingerprint(self) -> None:
        """Align transport TLS impersonation and User-Agent with the active fingerprint."""
        if isinstance(self.fingerprint, dict):
            fp_imp = self.fingerprint.get("impersonate")
            if isinstance(fp_imp, str) and fp_imp.strip():
                self.impersonate = fp_imp.strip()
            else:
                self.impersonate = self._default_impersonate
            fp_headers = self.fingerprint.get("headers")
            if not self.user_agent and isinstance(fp_headers, dict):
                for hk, hv in fp_headers.items():
                    if str(hk).lower() == "user-agent" and hv:
                        self.user_agent = str(hv)
                        break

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
        self._sync_profile_from_fingerprint()
        self._session_generation += 1
        old = getattr(self, "_session", None)
        if old is not None and hasattr(old, "close"):
            try:
                old.close()
            except Exception:
                pass
        self._session = self._create_session()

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

    def _create_session(self):
        try:
            from curl_cffi import requests as cffi_requests
            session = cffi_requests.Session(impersonate=self.impersonate, verify=self.verify)
            if self.proxy:
                session.proxies = {"http": self.proxy, "https": self.proxy}
            if self.cookies:
                session.cookies.update(self.cookies)
            return session
        except ImportError:
            import requests
            session = requests.Session()
            if self.verify is not None:
                session.verify = self.verify
            if self.proxy:
                session.proxies = {"http": self.proxy, "https": self.proxy}
            if self.cookies:
                session.cookies.update(self.cookies)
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
                # Advance session generation so ALL threads discard stale sockets and connect fresh
                self._session_generation += 1
                if hasattr(self._session, "close"):
                    try:
                        self._session.close()
                    except Exception:
                        pass
                self._session = self._create_session()
                sess = getattr(self._thread_local, "session", None)
                if sess and hasattr(sess, "close"):
                    try:
                        sess.close()
                    except Exception:
                        pass
                self._thread_local.session = None
                return True
            return False

    def _apply_adaptive_pacing(self) -> None:
        """
        Global rate controller per mobile modem:
        Guarantees that outbound requests from all parallel threads are staggered
        with natural human/cellular micro-delays, preventing sudden burst spikes
        that trigger Avito WAF rate-limiting.
        """
        if not self.proxy:
            return

        with self._pacing_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts

            import sys
            if "PyPy" in sys.version:
                # PyPy JIT micro-loops are extremely fast -> smooth baseline 0.45s + jitter
                min_gap = 0.45 + random.uniform(0.08, 0.22)
            elif not getattr(sys, "_is_gil_enabled", lambda: True)():
                # Free-threaded No-GIL: true hardware concurrent execution across CPU cores
                min_gap = 0.40 + random.uniform(0.05, 0.20)
            else:
                # Standard CPython with GIL
                min_gap = 0.35 + random.uniform(0.05, 0.15)

            if elapsed < min_gap:
                time.sleep(min_gap - elapsed)

            self._last_request_ts = time.monotonic()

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
        for attempt in range(1, self.max_retries + 1):
            session = self._get_thread_session()
            if self.cookies and hasattr(session, "cookies"):
                session.cookies.update(self.cookies)
            self._apply_adaptive_pacing()
            try:
                resp = session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    timeout=self.timeout,
                    **kwargs,
                )
                is_waf_challenge = resp.status_code in (429, 439) or (
                    resp.status_code == 200
                    and any(kw in resp.text.lower() for kw in ("проблема с ip", "доступ ограничен", "проверка безопасности"))
                ) or (
                    resp.status_code == 403
                    and any(kw in resp.text.lower() for kw in ("доступ ограничен", "проверка безопасности", "smartcaptcha"))
                )
                if is_waf_challenge:
                    last_error = RuntimeError(
                        f"Avito security challenge/block detected (status {resp.status_code}) on {url}"
                    )
                    logger.warning(f"Avito security challenge/block detected (status {resp.status_code}) on {url}")
                    if self.proxy_change_url and allow_rotation:
                        self.rotate_proxy_ip()
                        logger.info(
                            f"[ProxyAudit] [OK] Mobile proxy IP rotated successfully (cause: WAF {resp.status_code}). "
                            f"Total rotations in session: {self.ip_rotations}."
                        )
                        time.sleep(3.5)
                    elif not allow_rotation:
                        return resp
                    elif not self.proxy_change_url:
                        from avito_sdk.mobileproxy import DEFAULT_FREE_TRIAL_URL
                        delay = 1.5 * attempt + random.uniform(0.5, 1.5)
                        logger.warning(
                            f"[ProxyAudit] [WARN] Avito WAF block ({resp.status_code}) on {url}. "
                            "Request made without mobile proxy IP rotation. "
                            f"For reliable high-volume scraping, connect MobileProxy.space (trial: {DEFAULT_FREE_TRIAL_URL})."
                        )
                        time.sleep(delay)
                    continue
                elif resp.status_code == 403:
                    last_error = RuntimeError(
                        f"Avito security challenge/block detected (status 403) on {url}"
                    )
                    if not allow_rotation:
                        return resp
                    # Transient 403 rate burst: pause briefly and retry without rotating mobile proxy
                    delay = 0.8 + random.uniform(0.2, 0.5)
                    time.sleep(delay)
                    continue

                if resp.status_code == 404:
                    return resp
                resp.raise_for_status()
                return resp
            except Exception as e:
                last_error = e
                err_msg = str(e)
                if (
                    "(77)" in err_msg
                    or "certificate verify locations" in err_msg
                    or "trust anchors" in err_msg
                ) and self.verify is not False:
                    logger.warning(
                        f"curl (77) SSL certificate error detected ({e}). "
                        "Switching session to verify=False to prevent network failure."
                    )
                    self.verify = False
                    sess = getattr(self._thread_local, "session", None)
                    if sess and hasattr(sess, "close"):
                        try:
                            sess.close()
                        except Exception:
                            pass
                    self._thread_local.session = None
                    continue

                # Clean up broken session so next attempt opens a brand new socket
                sess = getattr(self._thread_local, "session", None)
                if sess and hasattr(sess, "close"):
                    try:
                        sess.close()
                    except Exception:
                        pass
                self._thread_local.session = None

                if attempt >= 2 and self.proxy_change_url and allow_rotation:
                    logger.info(f"Connection issue on attempt {attempt} ({e}). Rotating mobile proxy IP...")
                    self.rotate_proxy_ip()

                delay = 1.0 * attempt + random.uniform(0.2, 0.8)
                time.sleep(delay)

        raise RuntimeError(f"HTTP request failed after {self.max_retries} attempts: {url}") from last_error

    def fetch_item_card(self, item_id: int) -> dict:
        """Fetch mobile JSON card for an item without causing unnecessary IP rotations."""
        if getattr(self, "_pacing_delay", 0) > 0:
            time.sleep(random.uniform(0.15, self._pacing_delay))
        url = f"https://m.avito.ru/api/1/card/items/{item_id}"
        headers = get_random_mobile_headers(accept_html=False, profile="android" if CURL_CFFI_AVAILABLE else "ios")
        try:
            resp = self.request("GET", url, headers=headers, allow_rotation=False)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    return data
        except Exception as e:
            logger.debug(f"Card {item_id} fetch failed ({e}), skipping enrichment.")
        return {}

    def _merge_headers_ci(self, base: dict, overrides: dict) -> dict:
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

    def fetch_html(self, url: str, allow_rotation: bool = True) -> str:
        """Fetch raw HTML for an Avito page, honoring SPFA/custom fingerprint if set."""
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
            if "m.avito.ru" not in url:
                target_url = url.replace("https://www.avito.ru", "https://m.avito.ru").replace("http://www.avito.ru", "https://m.avito.ru")
                if "https://avito.ru" in target_url:
                    target_url = target_url.replace("https://avito.ru", "https://m.avito.ru")
                elif "http://avito.ru" in target_url:
                    target_url = target_url.replace("http://avito.ru", "https://m.avito.ru")
            # Strip bot-flagging params (?cd=1, ?d=1, &s=104, &s=101) which trigger 439 WAF blocks on mobile
            import re
            target_url = re.sub(r'[?&](cd=1|d=1)(?=&|$)', '', target_url)
            target_url = re.sub(r'[?&]s=(101|104)(?=&|$)', '', target_url)
            if "?" not in target_url and "&" in target_url:
                target_url = target_url.replace("&", "?", 1)
            profile = "android" if CURL_CFFI_AVAILABLE else "ios"
            headers = get_random_mobile_headers(accept_html=True, profile=profile)
        elif "avito.ru" in url and has_profile:
            ua_val = custom_ua or ""
            if not ua_val and fp_headers:
                for hk, hv in fp_headers.items():
                    if str(hk).lower() == "user-agent" and hv:
                        ua_val = str(hv)
                        break
            is_mobile_ua = any(tok in ua_val for tok in ("Mobile", "Android", "iPhone"))
            if fp_headers:
                headers = self._merge_headers_ci(WEB_HEADERS, fp_headers)
                if custom_ua and not any(str(k).lower() == "user-agent" for k in fp_headers):
                    headers = self._merge_headers_ci(headers, {"User-Agent": custom_ua})
            elif is_mobile_ua:
                profile = "android" if CURL_CFFI_AVAILABLE else "ios"
                headers = get_random_mobile_headers(accept_html=True, profile=profile)
                headers = self._merge_headers_ci(headers, {"User-Agent": custom_ua})
            else:
                headers = self._merge_headers_ci(WEB_HEADERS, {"User-Agent": custom_ua})
        else:
            headers = WEB_HEADERS.copy()
        resp = self.request("GET", target_url, headers=headers, allow_rotation=allow_rotation)
        return resp.text

    def close(self) -> None:
        """Close main HTTP session and any active thread-local sessions to prevent dangling sockets."""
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


class AsyncHttpTransport:
    """Asynchronous HTTP transport with mobile proxy rotation support."""

    def __init__(
        self,
        proxy: Optional[str] = None,
        proxy_change_url: Optional[str] = None,
        mobileproxy_key: Optional[str] = None,
        cookies: Optional[Dict[str, str]] = None,
        timeout: int = 25,
        max_retries: int = 3,
        impersonate: str = "chrome",
        verify: str | bool | None = None,
        **kwargs,
    ):
        self.proxy = normalize_proxy(proxy)
        if mobileproxy_key and not proxy_change_url:
            from avito_sdk.mobileproxy import MobileProxySpace
            self.proxy_change_url = MobileProxySpace.build_change_url(mobileproxy_key)
        else:
            self.proxy_change_url = proxy_change_url
        self.mobileproxy_key = mobileproxy_key
        self.cookies: Dict[str, str] = dict(cookies) if cookies else {}
        self.timeout = timeout
        self.max_retries = max_retries
        self.impersonate = impersonate
        self.verify = get_ca_bundle() if verify is None else verify
        self.ip_rotations = 0
        self._session = None

    async def _get_session(self):
        if self._session is None:
            try:
                from curl_cffi.requests import AsyncSession
                self._session = AsyncSession(impersonate=self.impersonate, verify=self.verify)
                if self.proxy:
                    self._session.proxies = {"http": self.proxy, "https": self.proxy}
                if self.cookies:
                    self._session.cookies.update(self.cookies)
            except ImportError:
                import httpx
                self._session = httpx.AsyncClient(
                    proxy=self.proxy,
                    cookies=self.cookies,
                    timeout=self.timeout,
                    verify=self.verify,
                )
        return self._session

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
                    if self._session and hasattr(self._session, "close"):
                        try:
                            await self._session.close()
                        except Exception:
                            pass
                    self._session = None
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
            if self._session and hasattr(self._session, "close"):
                try:
                    await self._session.close()
                except Exception:
                    pass
            self._session = None
            return True
        except Exception as err:
            logger.warning(f"Failed to rotate mobile proxy IP: {err}")
            return False

    async def request(
        self,
        method: str,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        params: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Any:
        import asyncio
        last_error = None

        for attempt in range(1, self.max_retries + 1):
            session = await self._get_session()
            if self.cookies and hasattr(session, "cookies"):
                session.cookies.update(self.cookies)
            try:
                resp = await session.request(
                    method=method,
                    url=url,
                    headers=headers,
                    params=params,
                    timeout=self.timeout,
                    **kwargs,
                )
                is_blocked = resp.status_code in (403, 429, 439) or (
                    resp.status_code == 200
                    and any(kw in resp.text.lower() for kw in ("проблема с ip", "доступ ограничен", "проверка безопасности"))
                )
                if is_blocked:
                    last_error = RuntimeError(
                        f"Async Avito security challenge/block detected (status {resp.status_code}) on {url}"
                    )
                    logger.warning(f"Async Avito security challenge/block detected (status {resp.status_code}) on {url}")
                    if self.proxy_change_url:
                        await self.rotate_proxy_ip()
                        await asyncio.sleep(3.5)
                    elif not self.proxy_change_url:
                        from avito_sdk.mobileproxy import DEFAULT_FREE_TRIAL_URL
                        delay = 1.5 * attempt + random.uniform(0.5, 1.5)
                        logger.warning(
                            f"Async request rate limited ({resp.status_code}) on {url}. "
                            f"Tip: Use real 4G/LTE mobile proxies from MobileProxy.space (Free 3h trial: {DEFAULT_FREE_TRIAL_URL}) "
                            f"to avoid IP bans. Retrying in {delay:.1f}s"
                        )
                        await asyncio.sleep(delay)
                    continue

                resp.raise_for_status()
                return resp
            except Exception as e:
                last_error = e
                err_msg = str(e)
                if (
                    "(77)" in err_msg
                    or "certificate verify locations" in err_msg
                    or "trust anchors" in err_msg
                ) and self.verify is not False:
                    logger.warning(
                        f"curl (77) SSL certificate error detected in AsyncSession ({e}). "
                        "Switching session to verify=False to prevent network failure."
                    )
                    self.verify = False
                    if self._session and hasattr(self._session, "close"):
                        try:
                            await self._session.close()
                        except Exception:
                            pass
                    self._session = None
                    continue

                if self._session and hasattr(self._session, "close"):
                    try:
                        await self._session.close()
                    except Exception:
                        pass
                self._session = None
                if attempt >= 2 and self.proxy_change_url:
                    logger.info(f"Async connection issue on attempt {attempt} ({e}). Rotating mobile proxy IP...")
                    await self.rotate_proxy_ip()
                await asyncio.sleep(1.0 * attempt + random.uniform(0.2, 0.8))

        raise RuntimeError(f"Async HTTP request failed after {self.max_retries} attempts: {url}") from last_error

    async def fetch_item_card(self, item_id: int) -> dict:
        url = f"https://m.avito.ru/api/1/card/items/{item_id}"
        headers = get_random_mobile_headers(accept_html=False, profile="android" if CURL_CFFI_AVAILABLE else "ios")
        resp = await self.request("GET", url, headers=headers)
        data = resp.json()
        if isinstance(data, dict):
            return data
        return {}

    async def fetch_html(self, url: str) -> str:
        """Fetch raw HTML for an Avito page with automatic mobile routing and sort cleaning."""
        target_url = url
        headers = WEB_HEADERS.copy()
        if "avito.ru" in url:
            if "m.avito.ru" not in url:
                target_url = url.replace("https://www.avito.ru", "https://m.avito.ru").replace("http://www.avito.ru", "https://m.avito.ru")
                if "https://avito.ru" in target_url:
                    target_url = target_url.replace("https://avito.ru", "https://m.avito.ru")
                elif "http://avito.ru" in target_url:
                    target_url = target_url.replace("http://avito.ru", "https://m.avito.ru")
            import re
            target_url = re.sub(r'[?&](cd=1|d=1)(?=&|$)', '', target_url)
            target_url = re.sub(r'[?&]s=(101|104)(?=&|$)', '', target_url)
            if "?" not in target_url and "&" in target_url:
                target_url = target_url.replace("&", "?", 1)
            profile = "android" if CURL_CFFI_AVAILABLE else "ios"
            headers = get_random_mobile_headers(accept_html=True, profile=profile)
        resp = await self.request("GET", target_url, headers=headers)
        return resp.text

    async def close(self) -> None:
        if self._session and hasattr(self._session, "close"):
            res = self._session.close()
            import inspect
            if inspect.isawaitable(res):
                await res
