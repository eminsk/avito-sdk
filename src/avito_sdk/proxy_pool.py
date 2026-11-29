"""
Thread-safe and asyncio-compatible ProxyPool with per-proxy rate limiting,
exponential WAF cooldown/quarantine (403/429/439), and LRU load balancing.
"""

from __future__ import annotations

import asyncio
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple, Union


def normalize_proxy_url(proxy: Optional[str]) -> Optional[str]:
    """
    Normalize flexible proxy strings into a canonical URL (`scheme://[user:pass@]host:port`).

    Supports:
    - http://user:pass@ip:port / https://... / socks5://... / socks4://...
    - user:pass@ip:port
    - ip:port@user:pass
    - ip:port:user:pass
    - user:pass:ip:port
    - ip:port
    """
    if not proxy:
        return None
    raw = str(proxy).strip()
    if not raw:
        return None

    lower = raw.lower()
    scheme = "http://"
    rest = raw
    for candidate in ("http://", "https://", "socks5://", "socks5h://", "socks4://", "socks4a://"):
        if lower.startswith(candidate):
            scheme = candidate
            rest = raw[len(candidate) :]
            break

    if "@" in rest:
        left, right = rest.split("@", 1)
        # Disambiguate ip:port@user:pass vs user:pass@ip:port
        if ":" in left and ":" in right:
            left_host, left_port = left.rsplit(":", 1)
            right_host, right_port = right.rsplit(":", 1)
            if left_port.isdigit() and not right_port.isdigit():
                host_port, user_pass = left, right
            elif right_port.isdigit() and not left_port.isdigit():
                host_port, user_pass = right, left
            elif "." in right_host and "." not in left_host:
                host_port, user_pass = right, left
            else:
                host_port, user_pass = right, left
            return f"{scheme}{user_pass}@{host_port}"
        return f"{scheme}{rest}"

    parts = rest.split(":")
    if len(parts) == 4:
        # ip:port:user:pass vs user:pass:ip:port
        if parts[1].isdigit() and not parts[3].isdigit():
            ip, port, user, password = parts
        elif parts[3].isdigit() and not parts[1].isdigit():
            user, password, ip, port = parts
        elif "." in parts[0]:
            ip, port, user, password = parts
        else:
            user, password, ip, port = parts
        return f"{scheme}{user}:{password}@{ip}:{port}"

    return f"{scheme}{rest}"


def parse_proxy_list(
    proxies: Optional[Union[str, Path, Sequence[str]]],
) -> List[str]:
    """
    Parse proxy inputs (list, multi-line string, or .txt file path) into
    a deduplicated list of normalized proxy URLs.
    """
    if not proxies:
        return []

    raw_items: List[str] = []
    if isinstance(proxies, Path):
        if proxies.exists():
            raw_items.extend(proxies.read_text(encoding="utf-8").splitlines())
    elif isinstance(proxies, str):
        stripped = proxies.strip()
        if not stripped:
            return []
        # Check if string points to an existing proxy list file
        if "\n" not in stripped and "\r" not in stripped and len(stripped) < 260:
            try:
                p = Path(stripped)
                if p.is_file():
                    raw_items.extend(p.read_text(encoding="utf-8").splitlines())
                else:
                    raw_items.append(stripped)
            except OSError:
                raw_items.append(stripped)
        else:
            raw_items.extend(stripped.splitlines())
    else:
        for entry in proxies:
            if entry:
                raw_items.extend(str(entry).splitlines())

    expanded: List[str] = []
    for line in raw_items:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Support comma/semicolon-separated proxy strings only when multiple host:port tokens exist
        if "," in line and line.count(":") >= 2:
            parts = [chunk.strip() for chunk in line.split(",") if chunk.strip()]
            if len(parts) > 1 and all(":" in chunk for chunk in parts):
                expanded.extend(parts)
                continue
        if ";" in line and line.count(":") >= 2:
            parts = [chunk.strip() for chunk in line.split(";") if chunk.strip()]
            if len(parts) > 1 and all(":" in chunk for chunk in parts):
                expanded.extend(parts)
                continue
        expanded.append(line)

    normalized: List[str] = []
    seen: Set[str] = set()
    for item in expanded:
        norm = normalize_proxy_url(item)
        if norm and norm not in seen:
            seen.add(norm)
            normalized.append(norm)
    return normalized


@dataclass
class ProxySlot:
    """State and health telemetry for a single proxy endpoint in a ProxyPool."""

    url: str
    change_url: Optional[str] = None
    impersonate: Optional[str] = None
    last_used_ts: float = 0.0
    cooldown_until: float = 0.0
    consecutive_failures: int = 0
    total_requests: int = 0
    total_blocks: int = 0
    last_error: Optional[str] = None

    def is_healthy(self, now: Optional[float] = None) -> bool:
        """Return True if this proxy is not currently in WAF/error cooldown."""
        current = time.monotonic() if now is None else now
        return current >= self.cooldown_until


class ProxyPool:
    """
    Thread-safe proxy pool providing:
    - LRU load distribution across multiple proxies
    - Per-proxy pacing (`min_interval`, default 4.0s for multi-proxy static pools)
    - Exponential cooldown/quarantine on 403/429/439 WAF blocks or socket errors
    - Failover selection excluding proxies already tried for the current request
    """

    def __init__(
        self,
        proxies: Optional[Union[str, Path, Sequence[str]]] = None,
        change_url: Optional[str] = None,
        min_interval: Optional[float] = None,
        cooldown_seconds: float = 60.0,
        max_cooldown_seconds: float = 900.0,
        jitter_range: Tuple[float, float] = (0.05, 0.35),
        impersonate_pool: Optional[Sequence[str]] = None,
    ):
        urls = parse_proxy_list(proxies)
        imp_choices = tuple(impersonate_pool) if impersonate_pool else ()
        self._slots: List[ProxySlot] = []
        for idx, url in enumerate(urls):
            imp = imp_choices[idx % len(imp_choices)] if imp_choices else None
            self._slots.append(
                ProxySlot(
                    url=url,
                    change_url=change_url if len(urls) == 1 else None,
                    impersonate=imp,
                )
            )

        if min_interval is not None:
            self.min_interval = max(0.0, float(min_interval))
        elif len(self._slots) > 1 and not change_url:
            # Server/static IP pools: keep >= 4.0s gap per individual IP to prevent 429/439
            self.min_interval = 4.0
        elif len(self._slots) == 1:
            self.min_interval = 0.35
        else:
            self.min_interval = 0.0

        self.cooldown_seconds = max(1.0, float(cooldown_seconds))
        self.max_cooldown_seconds = max(self.cooldown_seconds, float(max_cooldown_seconds))
        self.jitter_range = jitter_range
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._slots)

    def __bool__(self) -> bool:
        return bool(self._slots)

    @property
    def slots(self) -> List[ProxySlot]:
        return list(self._slots)

    @property
    def urls(self) -> List[str]:
        return [s.url for s in self._slots]

    @property
    def is_multi(self) -> bool:
        return len(self._slots) > 1

    def healthy_count(self, now: Optional[float] = None) -> int:
        current = time.monotonic() if now is None else now
        with self._lock:
            return sum(1 for s in self._slots if s.is_healthy(current))

    def _reserve_slot_locked(
        self, exclude: Optional[Set[str]] = None
    ) -> Tuple[Optional[ProxySlot], float]:
        if not self._slots:
            return None, 0.0

        now = time.monotonic()
        excluded = exclude or set()
        candidates = [s for s in self._slots if s.url not in excluded]
        if not candidates:
            candidates = list(self._slots)

        healthy = [s for s in candidates if s.is_healthy(now)]
        if healthy:
            # Prefer least-recently-used healthy slot
            slot = min(healthy, key=lambda s: s.last_used_ts)
            ready_at = (
                slot.last_used_ts + self.min_interval + random.uniform(*self.jitter_range)
                if slot.last_used_ts > 0 and self.min_interval > 0
                else now
            )
            wait = max(0.0, ready_at - now)
        else:
            # All candidates are in cooldown: pick the one recovering soonest
            slot = min(candidates, key=lambda s: (s.cooldown_until, s.last_used_ts))
            ready_at = max(slot.cooldown_until, slot.last_used_ts + self.min_interval)
            wait = max(0.0, ready_at - now)

        # Reserve timestamp now so parallel threads spread to other proxies instead of colliding
        slot.last_used_ts = now + wait
        slot.total_requests += 1
        return slot, wait

    def acquire_sync(self, exclude: Optional[Set[str]] = None) -> Optional[ProxySlot]:
        """Select and pace the best proxy slot synchronously."""
        with self._lock:
            slot, wait = self._reserve_slot_locked(exclude=exclude)
        if slot is not None and wait > 0:
            time.sleep(wait)
        return slot

    async def acquire_async(self, exclude: Optional[Set[str]] = None) -> Optional[ProxySlot]:
        """Select and pace the best proxy slot asynchronously."""
        with self._lock:
            slot, wait = self._reserve_slot_locked(exclude=exclude)
        if slot is not None and wait > 0:
            await asyncio.sleep(wait)
        return slot

    def mark_success(self, slot: Optional[ProxySlot]) -> None:
        """Reset failure counters after a clean response."""
        if slot is None:
            return
        with self._lock:
            slot.consecutive_failures = 0
            slot.cooldown_until = 0.0
            slot.last_error = None

    def mark_blocked(
        self,
        slot: Optional[ProxySlot],
        reason: Optional[str] = None,
        cooldown_seconds: Optional[float] = None,
    ) -> float:
        """
        Put a proxy slot into exponential cooldown after WAF 403/429/439 or socket failure.
        Returns the applied cooldown duration in seconds.
        """
        if slot is None:
            return 0.0
        with self._lock:
            slot.consecutive_failures += 1
            slot.total_blocks += 1
            slot.last_error = reason
            base = self.cooldown_seconds if cooldown_seconds is None else max(0.0, float(cooldown_seconds))
            duration = min(
                self.max_cooldown_seconds,
                base * (2 ** min(slot.consecutive_failures - 1, 4)),
            )
            slot.cooldown_until = time.monotonic() + duration
            return duration

    def reset_cooldowns(self) -> None:
        """Clear cooldown timers on all slots (e.g., after modem IP rotation)."""
        with self._lock:
            for slot in self._slots:
                slot.consecutive_failures = 0
                slot.cooldown_until = 0.0
                slot.last_error = None

    def stats(self) -> List[Dict[str, Any]]:
        """Return a snapshot of per-proxy health and usage counters."""
        now = time.monotonic()
        with self._lock:
            return [
                {
                    "url": s.url,
                    "impersonate": s.impersonate,
                    "healthy": s.is_healthy(now),
                    "cooldown_remaining": max(0.0, round(s.cooldown_until - now, 2)),
                    "total_requests": s.total_requests,
                    "total_blocks": s.total_blocks,
                    "consecutive_failures": s.consecutive_failures,
                    "last_error": s.last_error,
                }
                for s in self._slots
            ]
