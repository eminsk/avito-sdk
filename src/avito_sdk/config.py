"""
Configuration loader and writer for avito-sdk, compatible with standard config.toml.
Supports Python 3.11+ built-in tomllib as well as fallback TOML parsing for Python 3.8-3.10.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

TELEGRAM_CHANNEL_URL = "https://t.me/avito_sdk_pro"
DOCS_URL = "https://eminsk.github.io/#avito-sdk"
ISSUES_URL = "https://github.com/eminsk/avito-sdk/issues"


@dataclass
class AvitoConfig:
    """Full configuration model compatible with parser_avito's config.toml."""

    urls: List[str] = field(default_factory=list)
    proxy_string: Optional[str] = None
    proxies: List[str] = field(default_factory=list)
    proxy_change_url: Optional[str] = None
    mobileproxy_key: Optional[str] = None
    proxy_min_interval: Optional[float] = None
    proxy_cooldown: float = 60.0
    impersonate: str = "auto"
    keys_word_white_list: List[str] = field(default_factory=list)
    keys_word_black_list: List[str] = field(default_factory=list)
    seller_black_list: List[str] = field(default_factory=list)
    count: int = 1
    tg_token: Optional[str] = None
    tg_chat_id: List[str] = field(default_factory=list)
    vk_token: Optional[str] = None
    vk_user_id: List[str] = field(default_factory=list)
    max_price: int = 999_999_999
    min_price: int = 0
    geo: Optional[str] = None
    max_age: int = 0
    debug_mode: int = 0
    pause_general: int = 60
    pause_between_links: int = 5
    max_count_of_retry: int = 5
    ignore_reserv: bool = True
    ignore_promotion: bool = False
    one_time_start: bool = False
    one_file_for_link: bool = False
    parse_views: bool = False
    parse_description: bool = False
    parse_params: bool = False
    save_xlsx: bool = True
    use_webdriver: bool = True
    use_bypass_api: bool = False
    cookies_api_key: Optional[str] = None
    purchase_cooldown: int = 600
    output_dir: Path = Path("result")
    use_own_cookies: bool = False
    parse_phone: bool = False
    proxy_notifier: Optional[str] = None
    tg_only_text: bool = False
    retry_delay: int = 5
    timeout: int = 20
    block_threshold: int = 3
    max_workers: int = 1


def _parse_toml_bytes(raw_bytes: bytes) -> Dict[str, Any]:
    try:
        import tomllib
        return tomllib.loads(raw_bytes.decode("utf-8"))
    except ImportError:
        try:
            import tomli
            return tomli.loads(raw_bytes.decode("utf-8"))
        except ImportError:
            import toml
            return toml.loads(raw_bytes.decode("utf-8"))


def load_avito_config(path: Union[str, Path] = "config.toml") -> AvitoConfig:
    """Load an AvitoConfig from a parser_avito-compatible config.toml file."""
    cfg_path = Path(path)
    if not cfg_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {cfg_path}")

    data = _parse_toml_bytes(cfg_path.read_bytes())
    avito_sec = data.get("avito", data) if isinstance(data, dict) else {}

    out_dir = avito_sec.get("output_dir", "result")
    tg_chat = avito_sec.get("tg_chat_id") or []
    if isinstance(tg_chat, (str, int)):
        tg_chat = [str(tg_chat)] if str(tg_chat).strip() else []

    vk_users = avito_sec.get("vk_user_id") or []
    if isinstance(vk_users, (str, int)):
        vk_users = [str(vk_users)] if str(vk_users).strip() else []

    mp_key = avito_sec.get("mobileproxy_key") or (data.get("mobileproxy_key") if isinstance(data, dict) else None)
    change_url = avito_sec.get("proxy_change_url") or None
    if mp_key and not change_url:
        from avito_sdk.mobileproxy import MobileProxySpace
        change_url = MobileProxySpace.build_change_url(str(mp_key))

    from avito_sdk.proxy_pool import parse_proxy_list

    raw_proxy_str = avito_sec.get("proxy_string") or None
    parsed_proxies = parse_proxy_list(avito_sec.get("proxies"))
    if raw_proxy_str and ("\n" in str(raw_proxy_str) or "\r" in str(raw_proxy_str)):
        for item in parse_proxy_list(str(raw_proxy_str)):
            if item not in parsed_proxies:
                parsed_proxies.append(item)
        raw_proxy_str = parsed_proxies[0] if parsed_proxies else None

    raw_min_interval = avito_sec.get("proxy_min_interval")
    proxy_min_interval = float(raw_min_interval) if raw_min_interval is not None else None
    raw_cooldown = avito_sec.get("proxy_cooldown")
    proxy_cooldown = float(raw_cooldown) if raw_cooldown is not None else 60.0
    proxy_notifier = avito_sec.get("proxy_notifier") or avito_sec.get("tg_proxy") or None

    return AvitoConfig(
        urls=list(avito_sec.get("urls") or []),
        proxy_string=raw_proxy_str,
        proxies=parsed_proxies,
        proxy_change_url=change_url,
        mobileproxy_key=str(mp_key) if mp_key else None,
        proxy_min_interval=proxy_min_interval,
        proxy_cooldown=proxy_cooldown,
        impersonate=str(avito_sec.get("impersonate") or "auto"),
        keys_word_white_list=list(avito_sec.get("keys_word_white_list") or []),
        keys_word_black_list=list(avito_sec.get("keys_word_black_list") or []),
        seller_black_list=list(avito_sec.get("seller_black_list") or []),
        count=int(avito_sec.get("count", 1)),
        tg_token=avito_sec.get("tg_token") or None,
        tg_chat_id=[str(x) for x in tg_chat],
        vk_token=avito_sec.get("vk_token") or None,
        vk_user_id=[str(x) for x in vk_users],
        max_price=int(avito_sec.get("max_price", 999_999_999)),
        min_price=int(avito_sec.get("min_price", 0)),
        geo=avito_sec.get("geo") or None,
        max_age=int(avito_sec.get("max_age", 0)),
        debug_mode=int(avito_sec.get("debug_mode", 0)),
        pause_general=int(avito_sec.get("pause_general", 60)),
        pause_between_links=int(avito_sec.get("pause_between_links", 5)),
        max_count_of_retry=int(avito_sec.get("max_count_of_retry", 5)),
        ignore_reserv=bool(avito_sec.get("ignore_reserv", True)),
        ignore_promotion=bool(avito_sec.get("ignore_promotion", False)),
        one_time_start=bool(avito_sec.get("one_time_start", False)),
        one_file_for_link=bool(avito_sec.get("one_file_for_link", False)),
        parse_views=bool(avito_sec.get("parse_views", False)),
        parse_description=bool(avito_sec.get("parse_description", False)),
        parse_params=bool(avito_sec.get("parse_params", False)),
        save_xlsx=bool(avito_sec.get("save_xlsx", True)),
        use_webdriver=bool(avito_sec.get("use_webdriver", True)),
        use_bypass_api=bool(avito_sec.get("use_bypass_api", False)),
        cookies_api_key=avito_sec.get("cookies_api_key") or None,
        purchase_cooldown=int(avito_sec.get("purchase_cooldown", 600)),
        output_dir=Path(out_dir),
        use_own_cookies=bool(avito_sec.get("use_own_cookies", False)),
        parse_phone=bool(avito_sec.get("parse_phone", False)),
        proxy_notifier=proxy_notifier,
        tg_only_text=bool(avito_sec.get("tg_only_text", False)),
        retry_delay=int(avito_sec.get("retry_delay", 5)),
        timeout=int(avito_sec.get("timeout", 20)),
        block_threshold=int(avito_sec.get("block_threshold", 3)),
        max_workers=int(avito_sec.get("max_workers", 1)),
    )
