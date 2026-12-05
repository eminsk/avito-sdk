"""
Configuration loader and writer for avito-sdk, compatible with standard config.toml.
Supports Python 3.11+ built-in tomllib as well as fallback TOML parsing for Python 3.8-3.10.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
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
    keys_word_title_black_list: List[str] = field(default_factory=list)
    keys_word_description_black_list: List[str] = field(default_factory=list)
    seller_black_list: List[str] = field(default_factory=list)
    whole_words: bool = False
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
    enrich_details: Optional[bool] = None
    seed_initial: bool = True
    persist_seen: bool = True
    track_price_drops: bool = True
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
    tg_max_photos: int = 1
    tg_include_description: bool = True
    tg_include_params: bool = True
    tg_show_emojis: bool = True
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


def _load_gui_json_config(raw_bytes: bytes) -> AvitoConfig:
    """Load an AvitoConfig directly from Desktop GUI's ``storage/gui_config.json``."""
    from avito_sdk.filters import parse_keywords
    from avito_sdk.proxy_pool import parse_proxy_list

    data = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid JSON configuration format: expected JSON object")

    def _int_or(val: Any, default: int) -> int:
        s = str(val or "").strip()
        return int(s) if s.isdigit() else default

    tg_chat_raw = data.get("tg_chat_id") or ""
    if isinstance(tg_chat_raw, list):
        tg_chat = [str(x).strip() for x in tg_chat_raw if str(x).strip()]
    else:
        tg_chat = [c.strip() for c in str(tg_chat_raw).split(",") if c.strip()]

    raw_proxy = str(data.get("proxy_string") or "").strip() or None
    parsed_proxies = parse_proxy_list(data.get("proxies_text") or "")
    mp_key = str(data.get("mobileproxy_key") or "").strip() or None
    change_url = str(data.get("proxy_change_url") or "").strip() or None
    if mp_key and not change_url:
        from avito_sdk.mobileproxy import MobileProxySpace
        change_url = MobileProxySpace.build_change_url(mp_key)

    max_age_min = _int_or(data.get("max_age_minutes"), 0)
    spfa_key = str(data.get("spfa_api_key") or "").strip() or None
    enrich_flag = bool(data.get("enrich_details", True))

    return AvitoConfig(
        urls=[str(u).strip() for u in (data.get("urls") or []) if str(u).strip()],
        proxy_string=raw_proxy,
        proxies=parsed_proxies,
        proxy_change_url=change_url,
        mobileproxy_key=mp_key,
        keys_word_white_list=parse_keywords(data.get("white_keywords")),
        keys_word_black_list=parse_keywords(data.get("black_keywords")),
        keys_word_title_black_list=parse_keywords(data.get("title_black_keywords")),
        keys_word_description_black_list=parse_keywords(data.get("description_black_keywords")),
        seller_black_list=parse_keywords(data.get("seller_blacklist")),
        whole_words=bool(data.get("whole_words", False)),
        count=1,
        tg_token=str(data.get("tg_token") or "").strip() or None,
        tg_chat_id=tg_chat,
        max_price=_int_or(data.get("max_price"), 999_999_999),
        min_price=_int_or(data.get("min_price"), 0),
        max_age=max_age_min * 60 if max_age_min > 0 else 0,
        pause_general=max(5, _int_or(data.get("interval_sec"), 30)),
        parse_description=enrich_flag,
        parse_params=enrich_flag,
        enrich_details=enrich_flag,
        seed_initial=bool(data.get("only_new", True)),
        persist_seen=bool(data.get("persist_seen", True)),
        track_price_drops=bool(data.get("track_price_drops", True)),
        use_bypass_api=bool(spfa_key),
        cookies_api_key=spfa_key,
        output_dir=Path("storage"),
        proxy_notifier=str(data.get("tg_proxy") or "").strip() or None,
        tg_only_text=bool(data.get("tg_only_text", False)),
        tg_max_photos=max(1, min(10, int(data.get("tg_max_photos", 1) or 1))),
        tg_include_description=bool(data.get("tg_include_description", True)),
        tg_include_params=bool(data.get("tg_include_params", True)),
        tg_show_emojis=bool(data.get("tg_show_emojis", True)),
    )


def render_example_config_toml() -> str:
    """Return a ready-to-edit ``config.toml`` template for headless Linux VPS sniping."""
    return """# Конфигурация Avito SDK Pro для запуска 24/7 на VPS: avito-sdk monitor config.toml
[avito]
# 1. Ссылки Авито для отслеживания (?s=104 = сортировка по дате, сначала новые!)
urls = [
    "https://www.avito.ru/all/bytovaya_tehnika?q=dyson&s=104",
]

# 2. Цена и свежесть объявлений
min_price = 1000
max_price = 50000
max_age = 900          # Макс. возраст в секундах (900 = 15 минут; 0 = без ограничения)

# 3. Умные списки слов (поддерживает '=слово' для точного совпадения целого слова)
keys_word_white_list = []
keys_word_black_list = []
keys_word_title_black_list = ["чехол", "коробка", "ремонт", "на запчасти"]
keys_word_description_black_list = ["дефект", "не включается", "без торга"]
seller_black_list = []
whole_words = false

# 4. Скорость, дозагрузка карточки и защита от спама на первом проходе
pause_general = 25     # Интервал цикла в секундах
enrich_details = true  # Догружать описание, параметры, просмотры и доп. фото для новых кандидатов
seed_initial = true    # Не слать старую выдачу в Telegram на самом первом проходе
persist_seen = true    # Помнить просмотренные ID и цены в SQLite между перезапусками
track_price_drops = true

# 5. Прокси для Avito (для VPS лучше указать RU/мобильные прокси или оставить пустым только на личном IP)
proxy_string = ""
proxies = []
mobileproxy_key = ""
proxy_change_url = ""

# 6. Уведомления Telegram (Chat ID узнаётся через @userinfobot; сначала нажмите /start у своего бота!)
tg_token = ""
tg_chat_id = []
# Заполнять ТОЛЬКО если с самого VPS api.telegram.org недоступен (для обычных VPS оставьте пустым!):
tg_proxy = ""
tg_only_text = false
tg_max_photos = 3      # 1 = одно фото, 2..4 = медиа-альбом
tg_include_params = true
tg_include_description = true
tg_show_emojis = true  # false = чистые карточки без 📍 📝 📌 📋 🔗 и др.
"""


def load_avito_config(path: Union[str, Path] = "config.toml") -> AvitoConfig:
    """Load an AvitoConfig from a ``config.toml`` or Desktop GUI ``gui_config.json`` file."""
    cfg_path = Path(path)
    if not cfg_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {cfg_path}")

    raw_bytes = cfg_path.read_bytes()
    if cfg_path.suffix.lower() == ".json":
        return _load_gui_json_config(raw_bytes)

    try:
        data = _parse_toml_bytes(raw_bytes)
    except Exception:
        if raw_bytes.lstrip().startswith(b"{"):
            return _load_gui_json_config(raw_bytes)
        raise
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
        keys_word_title_black_list=list(
            avito_sec.get("keys_word_title_black_list")
            or avito_sec.get("title_black_list")
            or []
        ),
        keys_word_description_black_list=list(
            avito_sec.get("keys_word_description_black_list")
            or avito_sec.get("description_black_list")
            or []
        ),
        seller_black_list=list(avito_sec.get("seller_black_list") or []),
        whole_words=bool(avito_sec.get("whole_words", False)),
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
        enrich_details=(
            bool(avito_sec["enrich_details"])
            if "enrich_details" in avito_sec
            else None
        ),
        seed_initial=bool(avito_sec.get("seed_initial", True)),
        persist_seen=bool(avito_sec.get("persist_seen", True)),
        track_price_drops=bool(avito_sec.get("track_price_drops", True)),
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
        tg_max_photos=max(1, min(10, int(avito_sec.get("tg_max_photos", 1)))),
        tg_include_description=bool(avito_sec.get("tg_include_description", True)),
        tg_include_params=bool(avito_sec.get("tg_include_params", True)),
        tg_show_emojis=bool(avito_sec.get("tg_show_emojis", True)),
        retry_delay=int(avito_sec.get("retry_delay", 5)),
        timeout=int(avito_sec.get("timeout", 20)),
        block_threshold=int(avito_sec.get("block_threshold", 3)),
        max_workers=int(avito_sec.get("max_workers", 1)),
    )
