"""
Mobile proxy configuration parsing, external cookie providers, and phone extraction utilities:
- Flexible mobile proxy parsing (user:pass@ip:port, ip:port@user:pass, ip:port:user:pass)
- External API cookie providers (SPFA)
- URL conversion to mobile API
- Phone number extraction
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("avito_sdk")


@dataclass
class ParsedProxy:
    server: str
    username: Optional[str] = None
    password: Optional[str] = None
    change_ip_url: Optional[str] = None

    def __getitem__(self, key: str):
        return getattr(self, key)


def parse_proxy_config(proxy_str: Optional[str], change_ip_url: Optional[str] = None) -> Optional[ParsedProxy]:
    """
    Parse flexible proxy formats:
    - http://user:pass@ip:port
    - user:pass@ip:port
    - ip:port@user:pass
    - ip:port:user:pass
    - user:pass:ip:port
    - ip:port
    """
    if not proxy_str:
        return None
    raw = proxy_str.strip()
    if "//" in raw:
        raw = raw.split("//", 1)[1]

    if "@" in raw:
        left, right = raw.split("@", 1)
        if "." in right and ":" in right:
            ip_port, user_pass = right, left
        else:
            ip_port, user_pass = left, right
        if ":" in user_pass:
            login, password = user_pass.split(":", 1)
        else:
            login, password = user_pass, ""
    else:
        parts = raw.split(":")
        if len(parts) == 4:
            if "." in parts[0]:
                ip, port, login, password = parts
            else:
                login, password, ip, port = parts
            ip_port = f"{ip}:{port}"
        elif len(parts) == 2:
            ip_port = raw
            login, password = None, None
        else:
            raise ValueError(
                f"Unsupported proxy format: '{proxy_str}'. "
                "Use http://user:pass@ip:port, ip:port@user:pass, or ip:port:user:pass"
            )

    if not ip_port.startswith("http://") and not ip_port.startswith("https://"):
        ip_port = f"http://{ip_port}"

    return ParsedProxy(
        server=ip_port,
        username=login,
        password=password,
        change_ip_url=change_ip_url,
    )


def normalize_spfa_proxy(proxy_str: Optional[str]) -> Optional[str]:
    """
    Normalize flexible proxy strings into SPFA's expected `user:pass@ip:port`
    (or `socks5://user:pass@ip:port` / `ip:port`) format.
    """
    if not proxy_str or not str(proxy_str).strip():
        return None
    raw = str(proxy_str).strip()
    lower = raw.lower()
    socks_scheme = ""
    if lower.startswith("socks5://"):
        socks_scheme = "socks5://"
    elif lower.startswith("socks4://"):
        socks_scheme = "socks4://"

    try:
        parsed = parse_proxy_config(raw)
    except ValueError:
        return raw

    if not parsed:
        return None
    host_port = parsed.server.split("//", 1)[-1]
    auth = f"{parsed.username}:{parsed.password or ''}@" if parsed.username else ""
    return f"{socks_scheme}{auth}{host_port}"


def extract_cookies_bundle(
    data: Any,
) -> Tuple[Dict[str, str], Optional[str], Optional[Dict[str, Any]]]:
    """
    Extract (cookies, user_agent, fingerprint) from either a flat `{name: val}`
    JSON dict or a structured bundle (`{"cookies": {...}, "user_agent": ..., "fingerprint": ...}`).
    """
    if not isinstance(data, dict):
        return {}, None, None

    if isinstance(data.get("cookies"), dict):
        raw_cookies = data["cookies"]
        fingerprint = data.get("fingerprint") if isinstance(data.get("fingerprint"), dict) else None
        fp_headers = fingerprint.get("headers", {}) if fingerprint else {}
        user_agent = data.get("user_agent") or (
            fp_headers.get("user-agent") if isinstance(fp_headers, dict) else None
        )
        cookies = {str(k): str(v) for k, v in raw_cookies.items() if k and v is not None}
        return cookies, (str(user_agent) if user_agent else None), fingerprint

    cookies = {
        str(k): str(v)
        for k, v in data.items()
        if k and v is not None and not isinstance(v, (dict, list))
    }
    return cookies, None, None


class ExternalApiCookiesProvider:
    """
    External API cookie provider (SPFA).
    Purchases and unblocks mobile session cookies & TLS fingerprints via https://spfa.pro/api
    with persistent purchase_cooldown throttling and status-history unblock recovery.
    """

    API_URL = "https://spfa.pro/api"
    MAX_STATUS_HISTORY = 20
    UNBLOCK_TIMEOUT = 300.0

    def __init__(
        self,
        api_key: str,
        proxy: Optional[str] = None,
        purchase_cooldown: int = 600,
        storage_path: str = "storage/cookies_external.json",
    ):
        from pathlib import Path

        self.api_key = api_key
        self.raw_proxy = proxy
        self.proxy = normalize_spfa_proxy(proxy)
        self.purchase_cooldown = max(60, int(purchase_cooldown or 600))
        self.storage_path = Path(storage_path)
        self.last_id: Optional[str] = None
        self.last_cookies: Optional[Dict[str, str]] = None
        self.user_agent: Optional[str] = None
        self.fingerprint: Optional[Dict[str, Any]] = None
        self.last_saved_at: Optional[float] = None
        self.last_purchase_at: Optional[float] = None
        self.unblock_started_at: Optional[float] = None
        self.status_history: list[int] = []
        self._unblock_attempts: int = 0
        self._ttl_seconds: float = 12 * 3600
        self._blocked_until: float = 0.0
        self._last_error: Optional[str] = None
        self._load_from_disk()

    def cooldown_remaining(self) -> float:
        """Seconds remaining before SPFA API requests should resume after a quota/auth failure."""
        import time

        return max(0.0, self._blocked_until - time.monotonic())

    def purchase_cooldown_remaining(self) -> float:
        """Seconds remaining before another paid cookie purchase is permitted."""
        import time

        if not self.last_purchase_at:
            return 0.0
        elapsed = time.time() - float(self.last_purchase_at)
        return max(0.0, float(self.purchase_cooldown) - elapsed)

    @property
    def is_in_cooldown(self) -> bool:
        """True when SPFA recently returned 401/403/429 and should not be hammered again yet."""
        return self.cooldown_remaining() > 0.0

    def _enter_cooldown(self, seconds: float, error_msg: str) -> None:
        import time

        self._last_error = error_msg
        self._blocked_until = max(self._blocked_until, time.monotonic() + max(1.0, float(seconds)))
        if self.storage_path:
            self._save_to_disk(self.last_saved_at or time.time())

    def update_from_response(self, response: Any) -> None:
        """Record HTTP response status and persist refreshed non-challenge cookies."""
        import time

        if response is None:
            return
        code = getattr(response, "status_code", None)
        if code is None:
            return
        code = int(code)
        last_code = self.status_history[-1] if self.status_history else None
        self.status_history.append(code)
        if len(self.status_history) > self.MAX_STATUS_HISTORY:
            self.status_history = self.status_history[-self.MAX_STATUS_HISTORY :]

        updated_cookies = False
        raw_cookies = getattr(response, "cookies", None)
        if raw_cookies:
            try:
                resp_dict = dict(raw_cookies)
            except Exception:
                resp_dict = {}
            for k, v in resp_dict.items():
                if k in ("_avisc", "pow_challenge") or not k or v is None:
                    continue
                if self.last_cookies is None:
                    self.last_cookies = {}
                if self.last_cookies.get(str(k)) != str(v):
                    self.last_cookies[str(k)] = str(v)
                    updated_cookies = True

        if updated_cookies or code != last_code or code in (403, 429, 439) or last_code is None:
            self._save_to_disk(time.time())

    update = update_from_response

    @staticmethod
    def _extract_ua_from_fingerprint(fingerprint: Any) -> Optional[str]:
        if not isinstance(fingerprint, dict):
            return None
        fp_headers = fingerprint.get("headers")
        if not isinstance(fp_headers, dict):
            return None
        for hk, hv in fp_headers.items():
            if str(hk).lower() == "user-agent" and hv:
                return str(hv)
        return None

    def _apply_results(self, data: Dict[str, Any], saved_at: Optional[float] = None) -> None:
        if data.get("id") is not None:
            self.last_id = data.get("id")
        if isinstance(data.get("cookies"), dict):
            self.last_cookies = {str(k): str(v) for k, v in data["cookies"].items() if v is not None}
        if isinstance(data.get("fingerprint"), dict):
            self.fingerprint = data["fingerprint"]
        elif self.fingerprint is None:
            self.fingerprint = {}
        if data.get("user_agent"):
            self.user_agent = str(data["user_agent"])
        else:
            fp_ua = self._extract_ua_from_fingerprint(self.fingerprint)
            if fp_ua:
                self.user_agent = fp_ua
        if saved_at is not None:
            self._save_to_disk(saved_at)

    def get_cookies(self) -> Tuple[Dict[str, str], Optional[str]]:
        if self.last_cookies:
            return self.last_cookies, self.user_agent
        return self.purchase_new_cookies()

    def purchase_new_cookies(self, force: bool = False) -> Tuple[Dict[str, str], Optional[str]]:
        import time
        import requests

        rem = self.cooldown_remaining()
        if rem > 0:
            raise RuntimeError(f"{self._last_error or 'SPFA cooldown active'} (cooldown {int(rem)}s)")

        if not force:
            purchase_rem = self.purchase_cooldown_remaining()
            if purchase_rem > 0 and self.last_cookies:
                logger.info(
                    "SPFA purchase_cooldown active (%ds left); reusing existing cookies id=%s.",
                    int(purchase_rem),
                    self.last_id,
                )
                return self.last_cookies, self.user_agent

        self._unblock_attempts = 0
        self.unblock_started_at = None

        def _extract_error(response: Any) -> str:
            try:
                body = response.json()
                if isinstance(body, dict):
                    return str(body.get("message") or body.get("error") or body)
            except Exception:
                pass
            return (getattr(response, "text", "") or "").strip()[:200] or f"HTTP {response.status_code}"

        if self.proxy:
            resp = requests.post(
                f"{self.API_URL}/cookies/mobile/",
                json={"api_key": self.api_key, "mobile": True, "proxy": self.proxy},
                timeout=120,
            )
        else:
            # Per https://spfa.pro/api/docs/: /api/cookies/ works without user proxy,
            # whereas /api/cookies/mobile/ requires proxy (user@host:port) and returns 400 without it.
            resp = requests.post(
                f"{self.API_URL}/cookies/",
                json={"api_key": self.api_key, "full_format": False},
                timeout=120,
            )
            if resp.status_code in (404, 405):
                resp = requests.post(
                    f"{self.API_URL}/cookies/mobile/",
                    json={"api_key": self.api_key, "mobile": True, "proxy": None},
                    timeout=120,
                )

        if resp.status_code >= 400:
            err_msg = f"SPFA HTTP {resp.status_code}: {_extract_error(resp)}"
            if resp.status_code in (401, 403):
                self._enter_cooldown(max(60.0, float(self.purchase_cooldown or 600)), err_msg)
            elif resp.status_code == 429:
                self._enter_cooldown(max(30.0, min(float(self.purchase_cooldown or 120), 120.0)), err_msg)
            raise RuntimeError(err_msg)

        payload = resp.json()
        if not payload.get("success"):
            detail = payload.get("message") or payload.get("error") or payload
            err_msg = f"SPFA cookies service returned success=false: {detail}"
            self._enter_cooldown(60.0, err_msg)
            raise RuntimeError(err_msg)
        data = payload.get("results", {}) or {}
        now = time.time()
        self.last_cookies = {}
        self.fingerprint = {}
        self._blocked_until = 0.0
        self._last_error = None
        self.last_purchase_at = now
        self.status_history.clear()
        self._apply_results(data, saved_at=now)
        return self.last_cookies or {}, self.user_agent

    def unblock_or_refresh(self) -> Tuple[Dict[str, str], Optional[str]]:
        import time
        import requests

        rem = self.cooldown_remaining()
        if rem > 0:
            raise RuntimeError(f"{self._last_error or 'SPFA cooldown active'} (cooldown {int(rem)}s)")

        if not self.last_id:
            return self.purchase_new_cookies()

        # Respect purchase_cooldown before buying replacement cookies, matching parser_avito safeguards
        if (
            self.purchase_cooldown_remaining() <= 0
            and (
                self._unblock_attempts >= 2
                or (
                    len(self.status_history) >= self.MAX_STATUS_HISTORY
                    and all(c in (403, 429, 439) for c in self.status_history[-self.MAX_STATUS_HISTORY :])
                )
            )
        ):
            return self.purchase_new_cookies()

        now = time.time()
        if self.unblock_started_at and (now - self.unblock_started_at) < self.UNBLOCK_TIMEOUT and self._unblock_attempts >= 2:
            logger.info("SPFA unblock already in progress (id=%s); waiting briefly instead of re-buying.", self.last_id)
            time.sleep(5.0)
            return self.last_cookies or {}, self.user_agent

        req_json: Dict[str, Any] = {"id": self.last_id, "api_key": self.api_key}
        if self.proxy:
            req_json["proxy"] = self.proxy

        try:
            res = requests.post(
                f"{self.API_URL}/unblock/",
                json=req_json,
                timeout=120,
            )
            if res.status_code in (200, 202, 409):
                self._unblock_attempts += 1
                self.unblock_started_at = self.unblock_started_at or now
                try:
                    payload = res.json()
                except Exception:
                    payload = {}
                results = payload.get("results") if isinstance(payload, dict) else None
                has_new_cookies = isinstance(results, dict) and bool(results.get("cookies"))
                if has_new_cookies:
                    self._apply_results(results, saved_at=time.time())

                if res.status_code == 409:
                    time.sleep(8.0)
                elif res.status_code == 202:
                    time.sleep(6.0)
                elif not has_new_cookies:
                    time.sleep(3.0)
                return self.last_cookies or {}, self.user_agent
            if res.status_code in (401, 403):
                err_msg = f"SPFA unblock HTTP {res.status_code}"
                self._enter_cooldown(max(60.0, float(self.purchase_cooldown or 600)), err_msg)
                raise RuntimeError(err_msg)
            if res.status_code in (404, 410):
                self.last_id = None
                self.last_cookies = None
                self.unblock_started_at = None
                return self.purchase_new_cookies(force=True)
        except RuntimeError:
            raise
        except Exception as exc:
            logger.warning(f"SPFA unblock request failed ({exc}); checking cooldown...")

        if self.purchase_cooldown_remaining() > 0 and self.last_cookies:
            return self.last_cookies, self.user_agent
        return self.purchase_new_cookies()

    handle_block = unblock_or_refresh

    def apply_to_transport(self, transport: Any) -> None:
        """Push current SPFA cookies, user-agent, and fingerprint onto an HTTP transport."""
        if hasattr(transport, "apply_fingerprint"):
            transport.apply_fingerprint(
                self.fingerprint,
                user_agent=self.user_agent,
                cookies=self.last_cookies,
            )
        elif hasattr(transport, "cookies") and isinstance(transport.cookies, dict) and self.last_cookies:
            transport.cookies.update(self.last_cookies)

    def _save_to_disk(self, saved_at: float) -> None:
        import json
        import time

        self.last_saved_at = saved_at
        blocked_wall = None
        if self._blocked_until > time.monotonic():
            blocked_wall = time.time() + (self._blocked_until - time.monotonic())
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self.storage_path.write_text(
                json.dumps(
                    {
                        "id": self.last_id,
                        "proxy": self.proxy,
                        "cookies": self.last_cookies,
                        "user_agent": self.user_agent,
                        "fingerprint": self.fingerprint,
                        "saved_at": saved_at,
                        "last_purchase_at": self.last_purchase_at,
                        "unblock_attempts": self._unblock_attempts,
                        "status_history": self.status_history[-self.MAX_STATUS_HISTORY :],
                        "blocked_until_wall": blocked_wall,
                        "last_error": self._last_error,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def _load_from_disk(self) -> None:
        import json
        import time

        if not self.storage_path.exists():
            return
        try:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            saved_proxy = data.get("proxy")
            if saved_proxy != self.proxy:
                logger.info(
                    "SPFA cookie cache proxy mismatch (%r != %r); ignoring stale cached cookies.",
                    saved_proxy,
                    self.proxy,
                )
                return
            saved_purchase = data.get("last_purchase_at")
            if isinstance(saved_purchase, (int, float)):
                self.last_purchase_at = float(saved_purchase)
            blocked_wall = data.get("blocked_until_wall")
            if isinstance(blocked_wall, (int, float)) and blocked_wall > time.time():
                self._blocked_until = time.monotonic() + (float(blocked_wall) - time.time())
                self._last_error = data.get("last_error")

            saved_at = data.get("saved_at")
            if isinstance(saved_at, (int, float)) and (time.time() - float(saved_at)) > self._ttl_seconds:
                logger.info("SPFA cached cookies exceeded 12h lifetime; ignoring expired cache.")
                return
            self.last_id = data.get("id")
            self.last_cookies = data.get("cookies")
            self.fingerprint = data.get("fingerprint")
            self.user_agent = data.get("user_agent") or self._extract_ua_from_fingerprint(self.fingerprint)
            self.last_saved_at = saved_at
            self._unblock_attempts = int(data.get("unblock_attempts") or 0)
            if isinstance(data.get("status_history"), list):
                self.status_history = [int(c) for c in data["status_history"][-self.MAX_STATUS_HISTORY :]]
        except Exception:
            pass


class AvitoUrlConverter:
    """
    Converts public Avito web URLs into mobile API URLs via https://spfa.pro/api/avito-url/
    with local JSON caching.
    """

    ENDPOINT = "https://spfa.pro/api/avito-url/"

    def __init__(self, cache_path: str = "storage/avito_api_urls.json", timeout: int = 20):
        from pathlib import Path
        import json
        self.cache_path = Path(cache_path)
        self.timeout = timeout
        self._cache: Dict[str, str] = {}
        if self.cache_path.exists():
            try:
                data = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._cache = {str(k): str(v) for k, v in data.items() if k and v}
            except Exception:
                pass

    def convert(self, url: str) -> str:
        import json
        import requests
        if url in self._cache:
            return self._cache[url]
        resp = requests.post(self.ENDPOINT, json={"url": url}, timeout=self.timeout)
        resp.raise_for_status()
        payload = resp.json()
        api_url = payload.get("api_url")
        if not payload.get("success") or not api_url:
            raise RuntimeError(f"SPFA did not return api_url for {url}")
        self._cache[url] = api_url
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return api_url


class ParsePhone:
    """
    Batch phone number extractor via https://spfa.pro/api/phone/.
    """

    API_URL = "https://spfa.pro/api/phone/"
    BATCH_SIZE = 10

    def __init__(self, api_key: str, timeout: int = 30):
        self.api_key = api_key
        self.timeout = timeout

    @staticmethod
    def clean_phone(phone: Optional[str]) -> Optional[str]:
        import re
        if not phone or not isinstance(phone, str):
            return phone
        cleaned = re.sub(r"\D", "", phone)
        return cleaned if cleaned else phone

    def enrich_phones(self, items: list) -> list:
        import requests
        if not self.api_key or not items:
            return items
        phone_map: Dict[str, str] = {}
        for i in range(0, len(items), self.BATCH_SIZE):
            batch = items[i : i + self.BATCH_SIZE]
            ad_ids = [str(it.id) for it in batch if getattr(it, "has_phone", True)]
            if not ad_ids:
                continue
            try:
                resp = requests.post(
                    self.API_URL,
                    json={"api_key": self.api_key, "ads": ad_ids},
                    timeout=self.timeout,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("success") and isinstance(data.get("results"), list):
                        for entry in data["results"]:
                            if entry.get("ad_id") is not None and entry.get("phone"):
                                phone_map[str(entry["ad_id"])] = self.clean_phone(entry["phone"]) or ""
            except Exception as err:
                logger.warning(f"Phone batch extraction error: {err}")

        for it in items:
            if str(it.id) in phone_map:
                it.phone = phone_map[str(it.id)]
        return items

