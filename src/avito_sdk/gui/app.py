"""
Avito SDK Pro — Modern Desktop GUI Application.
High-performance, dark-themed, resilient desktop interface for Avito monitoring & sniping.
"""

from __future__ import annotations

import json
import logging
import os
import queue
import random
import sys
import threading
import time
import webbrowser
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

try:
    import customtkinter as ctk
except ImportError:
    ctk = None

from avito_sdk import __version__
from avito_sdk.client import AvitoClient
from avito_sdk.config import ISSUES_URL, TELEGRAM_CHANNEL_URL
from avito_sdk.cookies import (
    ExternalApiCookiesProvider,
    extract_cookies_bundle,
    parse_proxy_config,
)
from avito_sdk.export import to_excel, to_json
from avito_sdk.filters import AdsFilter, evaluate_and_process_feed_items
from avito_sdk.http import CURL_CFFI_AVAILABLE
from avito_sdk.mobileproxy import DEFAULT_FREE_TRIAL_URL, DEFAULT_REFERRAL_URL
from avito_sdk.models import Item
from avito_sdk.telegram import TelegramNotifier, format_published_age
from avito_sdk.tracker import PriceTracker

logger = logging.getLogger("avito_sdk.gui")


def _get_base_dir() -> Path:
    """Return the application base directory (safe for both normal and PyInstaller frozen execution)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    try:
        # parent of src/ is repository root
        return Path(__file__).resolve().parent.parent.parent.parent
    except Exception:
        return Path.cwd()


def has_masked_proxy_password(proxy_str: Optional[str]) -> bool:
    """Return True if the proxy password appears to contain '**' masking characters."""
    if not proxy_str:
        return False
    try:
        parsed = parse_proxy_config(proxy_str)
        if parsed and parsed.password and "**" in parsed.password:
            return True
    except Exception:
        pass
    return "**" in str(proxy_str).split("@")[0]


DEFAULT_PROXY_CHECK_URL = "https://www.avito.ru/all/bytovaya_tehnika?q=smartmi"


def pick_proxy_check_url(urls_text: Optional[str] = None) -> str:
    """Pick a real search/catalog URL for proxy verification instead of bare /rossiya rubricator."""
    if urls_text:
        for line in str(urls_text).splitlines():
            candidate = line.strip()
            if not candidate or "avito.ru" not in candidate:
                continue
            stripped = candidate.rstrip("/").lower()
            if stripped in ("https://www.avito.ru", "https://m.avito.ru", "https://www.avito.ru/rossiya", "https://m.avito.ru/rossiya"):
                continue
            return candidate
    return DEFAULT_PROXY_CHECK_URL


def resolve_gui_proxy_context(
    proxy_str: Optional[str],
    proxies_text: Optional[str],
    spfa_key: Optional[str],
) -> tuple[Optional[str], bool, Optional[str]]:
    """Resolve primary proxy, masked-password flag, and safe SPFA key without sending masked credentials."""
    from avito_sdk.proxy_pool import parse_proxy_list

    clean_proxy = (proxy_str or "").strip() or None
    pool_lines = [line.strip() for line in (proxies_text or "").splitlines() if line.strip()]
    pool_list = parse_proxy_list(proxies_text or "")
    first_proxy = clean_proxy or (pool_list[0] if pool_list else None)
    has_masked = has_masked_proxy_password(clean_proxy) or any(
        has_masked_proxy_password(line) for line in pool_lines
    )
    clean_spfa = (spfa_key or "").strip() or None
    effective_spfa = (
        None if (clean_spfa and first_proxy and has_masked_proxy_password(first_proxy)) else clean_spfa
    )
    return first_proxy, has_masked, effective_spfa


def classify_proxy_error(
    exc: Exception,
    has_proxy: bool = True,
    spfa_error: Optional[str] = None,
    masked_password: bool = False,
) -> tuple[str, str]:
    """Classify a proxy check exception into a user-facing GUI status message and color."""
    parts: List[str] = []
    cur: Optional[BaseException] = exc
    seen: Set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        parts.append(str(cur))
        cur = cur.__cause__ or cur.__context__
    combined = " ".join(parts).lower()

    if "407" in combined or "proxy auth" in combined:
        if masked_password:
            return "Статус: ❌ Ошибка авторизации прокси (407 — замените '**' на реальный пароль)", "#ef4444"
        return "Статус: ❌ Ошибка авторизации прокси (407)", "#ef4444"
    if any(tok in combined for tok in ("403", "429", "439", "security challenge", "waf")):
        if not has_proxy:
            return "Статус: ⚠️ Прямой IP заблокирован Avito (403/429 WAF) — нужен прокси", "#f59e0b"
        return "Статус: ⚠️ Прокси работает, но Avito заблокировал IP (403/429 WAF)", "#f59e0b"
    if "timed out" in combined or "timeout" in combined:
        return "Статус: ❌ Таймаут подключения к прокси", "#ef4444"
    if spfa_error:
        return "Статус: ❌ Ошибка spfa.pro / подключения (см. Журнал событий)", "#ef4444"
    return "Статус: ❌ Ошибка подключения к прокси", "#ef4444"


def compute_gui_url_pause(
    has_proxy_pool: bool,
    has_rotation: bool,
    urls_count: int,
    had_empty_or_waf: bool = False,
) -> float:
    """Compute interruptible inter-URL delay so direct-IP multi-URL polling avoids WAF bursts."""
    if urls_count <= 1 and not had_empty_or_waf:
        return 0.0
    if has_proxy_pool:
        base = 1.2 if urls_count > 1 else 0.0
        extra = 2.0 if had_empty_or_waf else 0.0
    elif has_rotation:
        base = 2.0 if urls_count > 1 else 0.0
        extra = 3.0 if had_empty_or_waf else 0.0
    else:
        base = (6.0 + random.uniform(0.4, 1.6)) if urls_count > 1 else 0.0
        extra = 8.0 if had_empty_or_waf else 0.0
    return base + extra


class GUIConfig:
    """Persistent configuration for the GUI application."""

    CONFIG_PATH = _get_base_dir() / "storage" / "gui_config.json"

    def __init__(self):
        self.urls: List[str] = [
            "https://www.avito.ru/all/bytovaya_tehnika/klimaticheskoe_oborudovanie/pribory_dlia_obrabotki_vozduxa-ASgBAgICAkRguE_SB8BP/category-uvlazhnitel-vozduha?s=104",
            "https://www.avito.ru/all/bytovaya_tehnika?q=smartmi&s=104",
            "https://www.avito.ru/all/bytovaya_tehnika/klimaticheskoe_oborudovanie/category-moyka-vozduha?s=104",
        ]
        self.interval_sec: int = 30
        self.min_price: str = ""
        self.max_price: str = "5000"
        self.max_age_minutes: str = ""
        self.white_keywords: str = ""
        self.black_keywords: str = ""
        self.title_black_keywords: str = ""
        self.description_black_keywords: str = ""
        self.seller_blacklist: str = ""
        self.whole_words: bool = False
        self.proxy_string: str = ""
        self.proxies_text: str = ""
        self.proxy_change_url: str = ""
        self.spfa_api_key: str = ""
        self.tg_token: str = ""
        self.tg_chat_id: str = ""
        self.tg_proxy: str = ""
        self.tg_notify: bool = True
        self.tg_only_text: bool = False
        self.tg_max_photos: int = 1
        self.tg_include_params: bool = True
        self.tg_include_description: bool = True
        self.tg_show_emojis: bool = True
        self.only_new: bool = True
        self.persist_seen: bool = True
        self.enrich_details: bool = True
        self.track_price_drops: bool = True

    @classmethod
    def load(cls) -> "GUIConfig":
        cfg = cls()
        candidate = cls.CONFIG_PATH
        if not candidate.exists() and hasattr(sys, "_MEIPASS"):
            bundled = Path(sys._MEIPASS) / "storage" / "gui_config.json"
            if bundled.exists():
                candidate = bundled
        if candidate.exists():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                for k, v in data.items():
                    if hasattr(cfg, k):
                        setattr(cfg, k, v)
            except Exception as e:
                logger.warning(f"Failed to load gui_config.json: {e}")
        return cfg

    def save(self) -> None:
        try:
            self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            self.CONFIG_PATH.write_text(
                json.dumps(self.__dict__, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.warning(f"Failed to save gui_config.json: {e}")


def build_gui_ads_filter(cfg: GUIConfig) -> AdsFilter:
    """Construct an ``AdsFilter`` instance from persistent GUI settings."""
    min_p = int(cfg.min_price) if str(cfg.min_price).strip().isdigit() else None
    max_p = int(cfg.max_price) if str(cfg.max_price).strip().isdigit() else None
    max_age_min = int(cfg.max_age_minutes) if str(cfg.max_age_minutes).strip().isdigit() else 0
    return AdsFilter(
        min_price=min_p,
        max_price=max_p,
        white_keywords=cfg.white_keywords or None,
        black_keywords=cfg.black_keywords or None,
        title_black_keywords=cfg.title_black_keywords or None,
        description_black_keywords=cfg.description_black_keywords or None,
        seller_blacklist=cfg.seller_blacklist or None,
        max_age=max_age_min * 60 if max_age_min > 0 else None,
        whole_words=bool(getattr(cfg, "whole_words", False)),
    )


_TG_PHOTO_MODE_CHOICES = [
    ("1 главное фото", 1),
    ("Альбом до 3 фото", 3),
    ("Альбом до 4 фото", 4),
]


def _tg_photo_label_for_count(count: int) -> str:
    for label, val in _TG_PHOTO_MODE_CHOICES:
        if int(count) <= val:
            return label
    return _TG_PHOTO_MODE_CHOICES[-1][0]


def classify_telegram_error(exc: Exception, has_tg_proxy: bool = False) -> tuple[str, str]:
    """Classify a Telegram API / proxy error into a clear, actionable GUI status message."""
    msg = str(exc or "").lower()
    if "401" in msg or "unauthorized" in msg:
        return "Статус: ❌ Неверный Telegram Bot Token (401)", "#ef4444"
    if "chat not found" in msg:
        return "Статус: ❌ Чат не найден — откройте бота и нажмите /start (или проверьте Chat ID)", "#ef4444"
    if "bot was blocked" in msg or "user is deactivated" in msg:
        return "Статус: ❌ Пользователь заблокировал бота", "#ef4444"
    if "not enough rights" in msg or "have no rights" in msg or "member" in msg and "kicked" in msg:
        return "Статус: ❌ У бота нет прав писать в этот канал/чат", "#ef4444"
    if "407" in msg or "proxy auth" in msg:
        return "Статус: ❌ Ошибка авторизации tg_proxy (407)", "#ef4444"
    if "socks" in msg:
        return "Статус: ❌ Ошибка SOCKS5 tg_proxy — проверьте формат или оставьте поле пустым", "#ef4444"
    if any(tok in msg for tok in ("proxyerror", "unable to connect to proxy", "connection aborted", "connection refused")):
        if has_tg_proxy:
            return "Статус: ❌ Прокси Telegram недоступен (оставьте пустым, если Telegram работает без VPN)", "#ef4444"
        return "Статус: ❌ Нет соединения с api.telegram.org (нужен рабочий tg_proxy)", "#ef4444"
    if "timed out" in msg or "timeout" in msg:
        if has_tg_proxy:
            return "Статус: ❌ Таймаут через tg_proxy (попробуйте очистить поле tg_proxy)", "#ef4444"
        return "Статус: ❌ Таймаут подключения к api.telegram.org", "#ef4444"
    short = str(exc or "Ошибка отправки").strip().splitlines()[0][:72]
    return f"Статус: ❌ {short}", "#ef4444"


def _tg_photo_count_from_label(label: str) -> int:
    for lbl, val in _TG_PHOTO_MODE_CHOICES:
        if lbl == label:
            return val
    digits = "".join(ch for ch in str(label) if ch.isdigit())
    return max(1, min(10, int(digits))) if digits else 1


def get_monitoring_controls_state(is_running: bool, has_started_once: bool = False) -> Dict[str, str]:
    """Return synchronized labels and colors for the unified Start/Pause monitoring controls."""
    if is_running:
        return {
            "main_text": "⏸ ПАУЗА (ОСТАНОВИТЬ)",
            "top_text": "⏸ Пауза",
            "fg_color": "#dc2626",
            "hover_color": "#b91c1c",
            "status_text": "● МОНИТОРИНГ АКТИВЕН",
            "status_fg": "#38bdf8",
            "status_bg": "#0369a1",
        }
    if has_started_once:
        return {
            "main_text": "▶ ПРОДОЛЖИТЬ МОНИТОРИНГ",
            "top_text": "▶ Продолжить",
            "fg_color": "#16a34a",
            "hover_color": "#15803d",
            "status_text": "⏸ НА ПАУЗЕ",
            "status_fg": "#fbbf24",
            "status_bg": "#78350f",
        }
    return {
        "main_text": "▶ ЗАПУСТИТЬ МОНИТОРИНГ",
        "top_text": "▶ Запустить",
        "fg_color": "#16a34a",
        "hover_color": "#15803d",
        "status_text": "● ГОТОВ К РАБОТЕ",
        "status_fg": "#22c55e",
        "status_bg": "#064e3b",
    }


class AvitoGUIApp:
    """Main desktop application window built on CustomTkinter."""

    def __init__(self):
        if ctk is None:
            raise RuntimeError(
                "customtkinter is required for the GUI. Run: uv pip install customtkinter"
            )

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.root = ctk.CTk()
        self.root.title("Avito SDK Pro — Мониторинг & Снайпинг Объявлений")
        self.root.geometry("1160x800")
        self.root.minsize(980, 680)

        # Windows Taskbar AppUserModelID (ensures custom icon appears on taskbar)
        if sys.platform.startswith("win"):
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                    f"eminsk.avitosdkpro.monitor.{__version__}"
                )
            except Exception:
                pass

        # Set window icon and taskbar / Alt-Tab icon for main and all child windows
        self._app_photo_icon = None
        for icon_candidate in [
            _get_base_dir() / "assets" / "icon.ico",
            Path(__file__).resolve().parent / "assets" / "icon.ico",
        ]:
            if icon_candidate.exists():
                try:
                    self.root.iconbitmap(str(icon_candidate))
                    break
                except Exception:
                    pass

        for png_candidate in [
            _get_base_dir() / "assets" / "icon_256.png",
            _get_base_dir() / "assets" / "icon.png",
            Path(__file__).resolve().parent / "assets" / "icon.png",
        ]:
            if png_candidate.exists():
                try:
                    from PIL import Image, ImageTk
                    pil_img = Image.open(png_candidate)
                    self._app_photo_icon = ImageTk.PhotoImage(pil_img)
                    self.root.iconphoto(True, self._app_photo_icon)
                    break
                except Exception:
                    pass

        self.config = GUIConfig.load()
        self.worker_thread: Optional[threading.Thread] = None
        self.is_running = False
        self._has_started_once = False
        self.stop_event = threading.Event()
        self.log_queue: queue.Queue[str] = queue.Queue()
        self.item_queue: queue.Queue[Item] = queue.Queue()

        self.seen_ids: Set[int] = set()
        self.seen_prices: Dict[int, int] = {}
        self.discovered_items: List[Item] = []
        self.stats_found = 0
        self.stats_tg_sent = 0
        self.stats_checks = 0

        self._sdk_log_handler = self._attach_sdk_logger()
        self._build_ui()
        self._load_config_into_ui()
        self._start_pollers()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self) -> None:
        # Header bar
        header_frame = ctk.CTkFrame(self.root, corner_radius=0, height=65, fg_color="#1a1c23")
        header_frame.pack(fill="x", side="top", padx=0, pady=0)

        # App logo icon
        self.logo_image = None
        for png_candidate in [
            _get_base_dir() / "assets" / "icon_256.png",
            _get_base_dir() / "assets" / "icon.png",
            Path(__file__).resolve().parent / "assets" / "icon.png",
        ]:
            if png_candidate.exists():
                try:
                    from PIL import Image
                    pil_img = Image.open(png_candidate)
                    self.logo_image = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(38, 38))
                    break
                except Exception:
                    pass

        if self.logo_image:
            lbl_logo = ctk.CTkLabel(header_frame, image=self.logo_image, text="")
            lbl_logo.pack(side="left", padx=(18, 8), pady=12)

        title_label = ctk.CTkLabel(
            header_frame,
            text="AVITO SDK PRO",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color="#38bdf8",
        )
        title_label.pack(side="left", padx=(0 if self.logo_image else 20, 8), pady=12)

        tls_mode = "Safari iOS / Chrome TLS (curl_cffi)" if CURL_CFFI_AVAILABLE else "Standard HTTP"
        badge_label = ctk.CTkLabel(
            header_frame,
            text=f"v{__version__} • {tls_mode}",
            font=ctk.CTkFont(size=11),
            text_color="#94a3b8",
            fg_color="#334155",
            corner_radius=6,
            padx=8,
            pady=2,
        )
        badge_label.pack(side="left", padx=5, pady=18)

        btn_issues = self._make_link_button(
            header_frame,
            text="🐛 Баги / GitHub",
            url=ISSUES_URL,
            width=120,
            height=28,
            fg_color="#334155",
            hover_color="#475569",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        btn_issues.pack(side="right", padx=(6, 16), pady=16)

        btn_tg_header = self._make_link_button(
            header_frame,
            text="✈️ Telegram",
            url=TELEGRAM_CHANNEL_URL,
            width=110,
            height=28,
            fg_color="#0284c7",
            hover_color="#0369a1",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        btn_tg_header.pack(side="right", padx=(6, 0), pady=16)

        self.status_pill = ctk.CTkLabel(
            header_frame,
            text="● ГОТОВ К РАБОТЕ",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#22c55e",
            fg_color="#064e3b",
            corner_radius=12,
            padx=14,
            pady=4,
        )
        self.status_pill.pack(side="right", padx=(10, 6), pady=15)

        # Quick Stats strip
        stats_strip = ctk.CTkFrame(self.root, height=36, fg_color="#0f172a", corner_radius=0)
        stats_strip.pack(fill="x", side="top", padx=0, pady=0)

        self.lbl_stats_found = ctk.CTkLabel(
            stats_strip,
            text="📦 Найдено лотов: 0",
            font=ctk.CTkFont(size=12),
            text_color="#cbd5e1",
        )
        self.lbl_stats_found.pack(side="left", padx=20, pady=4)

        self.lbl_stats_tg = ctk.CTkLabel(
            stats_strip,
            text="✈️ Отправлено в TG: 0",
            font=ctk.CTkFont(size=12),
            text_color="#cbd5e1",
        )
        self.lbl_stats_tg.pack(side="left", padx=20, pady=4)

        self.lbl_stats_checks = ctk.CTkLabel(
            stats_strip,
            text="⏱️ Проверок: 0",
            font=ctk.CTkFont(size=12),
            text_color="#cbd5e1",
        )
        self.lbl_stats_checks.pack(side="left", padx=20, pady=4)

        self.btn_top_toggle = ctk.CTkButton(
            stats_strip,
            text="▶ Запустить",
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color="#16a34a",
            hover_color="#15803d",
            width=150,
            height=28,
            corner_radius=6,
            command=self.toggle_monitoring,
        )
        self.btn_top_toggle.pack(side="right", padx=(8, 16), pady=4)

        # Main Tabview
        self.tabview = ctk.CTkTabview(self.root, corner_radius=10, fg_color="#1e293b")
        self.tabview.pack(fill="both", expand=True, padx=16, pady=12)

        self.tab_monitor = self.tabview.add("🔍 Мониторинг")
        self.tab_feed = self.tabview.add("⚡ Живая лента")
        self.tab_proxy = self.tabview.add("🌐 Прокси")
        self.tab_tg = self.tabview.add("✈️ Telegram")
        self.tab_logs = self.tabview.add("📋 Журнал событий")

        self._build_monitor_tab()
        self._build_feed_tab()
        self._build_proxy_tab()
        self._build_tg_tab()
        self._build_logs_tab()

    def _make_labeled_entry(
        self, parent: Any, label: str, placeholder: str, width: Optional[int] = None, expand: bool = False
    ) -> Any:
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.pack(side="left", fill="x" if expand else "none", expand=expand, padx=4)
        ctk.CTkLabel(
            box, text=label, font=ctk.CTkFont(size=11), text_color="#94a3b8"
        ).pack(anchor="w", padx=2, pady=(0, 2))
        kwargs: Dict[str, Any] = {"placeholder_text": placeholder}
        if width is not None:
            kwargs["width"] = width
        entry = ctk.CTkEntry(box, **kwargs)
        entry.pack(fill="x" if expand else "none")
        return entry

    def _build_monitor_tab(self) -> None:
        tab = self.tab_monitor

        # Left / Right columns
        col_left = ctk.CTkFrame(tab, fg_color="transparent")
        col_left.pack(side="left", fill="both", expand=True, padx=10, pady=10)

        lbl_urls = ctk.CTkLabel(
            col_left,
            text="Ссылки Avito для мониторинга (по одной на строке):",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        lbl_urls.pack(anchor="w", padx=4, pady=(0, 4))

        self.txt_urls = ctk.CTkTextbox(col_left, height=130, font=ctk.CTkFont(size=12))
        self.txt_urls.pack(fill="x", padx=4, pady=(0, 8))

        # Filters Row
        filter_card = ctk.CTkFrame(col_left, fg_color="#0f172a", corner_radius=8)
        filter_card.pack(fill="x", padx=4, pady=4)

        lbl_filters = ctk.CTkLabel(
            filter_card,
            text="Фильтры снайпинга (цена, свежесть, белый и раздельный чёрный список):",
            font=ctk.CTkFont(size=12, weight="bold"),
        )
        lbl_filters.pack(anchor="w", padx=12, pady=(8, 4))

        price_row = ctk.CTkFrame(filter_card, fg_color="transparent")
        price_row.pack(fill="x", padx=10, pady=3)

        self.ent_min_price = self._make_labeled_entry(
            price_row, "Мин. цена (₽):", "Например: 500", width=135
        )
        self.ent_max_price = self._make_labeled_entry(
            price_row, "Макс. цена (₽):", "Например: 5000", width=135
        )
        self.ent_max_age_min = self._make_labeled_entry(
            price_row, "Макс. возраст (мин):", "Пусто = все (напр. 15)", width=155
        )

        kw_row = ctk.CTkFrame(filter_card, fg_color="transparent")
        kw_row.pack(fill="x", padx=10, pady=3)

        self.ent_white_kw = self._make_labeled_entry(
            kw_row, "Белый список (обяз. слова):", "Например: smartmi, новый", expand=True
        )
        self.ent_black_kw = self._make_labeled_entry(
            kw_row, "Общий ЧС (название + описание):", "Например: под восстановление", expand=True
        )

        split_kw_row = ctk.CTkFrame(filter_card, fg_color="transparent")
        split_kw_row.pack(fill="x", padx=10, pady=3)

        self.ent_title_black_kw = self._make_labeled_entry(
            split_kw_row,
            "ЧС только в названии:",
            "Например: чехол, коробка, ремонт",
            expand=True,
        )
        self.ent_desc_black_kw = self._make_labeled_entry(
            split_kw_row,
            "ЧС только в описании:",
            "Например: без торга, дефект, не включается",
            expand=True,
        )

        seller_row = ctk.CTkFrame(filter_card, fg_color="transparent")
        seller_row.pack(fill="x", padx=10, pady=(3, 10))

        self.ent_seller_black = self._make_labeled_entry(
            seller_row,
            "ЧС продавцов (имя или ID, через запятую):",
            "Например: ПерекупStore, user_hash_123",
            expand=True,
        )
        self.chk_whole_words = ctk.CTkCheckBox(
            seller_row,
            text="Точные слова (или =слово)",
            onvalue=True,
            offvalue=False,
        )
        self.chk_whole_words.pack(side="right", padx=(10, 4), pady=(14, 0))

        # Right side: Control buttons & settings
        col_right = ctk.CTkFrame(tab, width=330, fg_color="#0f172a", corner_radius=10)
        col_right.pack(side="right", fill="y", padx=10, pady=10)

        lbl_params = ctk.CTkLabel(
            col_right, text="Параметры снайпинга", font=ctk.CTkFont(size=14, weight="bold")
        )
        lbl_params.pack(anchor="w", padx=16, pady=(14, 8))

        lbl_interval = ctk.CTkLabel(col_right, text="Интервал проверки (сек):")
        lbl_interval.pack(anchor="w", padx=16, pady=(4, 2))

        self.combo_interval = ctk.CTkComboBox(
            col_right,
            values=["10", "15", "30", "45", "60", "120", "300"],
            width=260,
        )
        self.combo_interval.set("30")
        self.combo_interval.pack(padx=16, pady=(0, 8))

        self.chk_only_new = ctk.CTkCheckBox(
            col_right, text="Только новые объявления", onvalue=True, offvalue=False
        )
        self.chk_only_new.select()
        self.chk_only_new.pack(anchor="w", padx=16, pady=5)

        self.chk_persist_seen = ctk.CTkCheckBox(
            col_right, text="Помнить историю (SQLite)", onvalue=True, offvalue=False
        )
        self.chk_persist_seen.select()
        self.chk_persist_seen.pack(anchor="w", padx=16, pady=5)

        self.chk_enrich_details = ctk.CTkCheckBox(
            col_right,
            text="Догружать описание/параметры/фото",
            onvalue=True,
            offvalue=False,
        )
        self.chk_enrich_details.select()
        self.chk_enrich_details.pack(anchor="w", padx=16, pady=5)

        self.chk_price_drops = ctk.CTkCheckBox(
            col_right, text="Отслеживать падение цен (📉)", onvalue=True, offvalue=False
        )
        self.chk_price_drops.select()
        self.chk_price_drops.pack(anchor="w", padx=16, pady=5)

        self.chk_tg_notify = ctk.CTkCheckBox(
            col_right, text="Слать алерты в Telegram", onvalue=True, offvalue=False
        )
        self.chk_tg_notify.select()
        self.chk_tg_notify.pack(anchor="w", padx=16, pady=5)

        # Unified 2-in-1 Launch / Pause Action Button
        self.btn_toggle_monitor = ctk.CTkButton(
            col_right,
            text="▶ ЗАПУСТИТЬ МОНИТОРИНГ",
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#16a34a",
            hover_color="#15803d",
            height=46,
            command=self.toggle_monitoring,
        )
        self.btn_toggle_monitor.pack(fill="x", padx=16, pady=(18, 10))
        self.btn_start = self.btn_toggle_monitor

        self.btn_reset_history = ctk.CTkButton(
            col_right,
            text="🧹 Сбросить историю (seen)",
            font=ctk.CTkFont(size=12),
            fg_color="#334155",
            hover_color="#475569",
            height=32,
            command=self._reset_seen_history,
        )
        self.btn_reset_history.pack(fill="x", padx=16, pady=(0, 12))

    def _build_feed_tab(self) -> None:
        tab = self.tab_feed

        top_bar = ctk.CTkFrame(tab, fg_color="transparent")
        top_bar.pack(fill="x", padx=8, pady=(4, 8))

        lbl_feed_title = ctk.CTkLabel(
            top_bar,
            text="Свежие карточки лотов (нажмите кнопку для быстрого выкупа):",
            font=ctk.CTkFont(size=13, weight="bold"),
        )
        lbl_feed_title.pack(side="left", padx=4)

        btn_export_xlsx = ctk.CTkButton(
            top_bar,
            text="📊 Экспорт в Excel",
            width=130,
            fg_color="#0284c7",
            hover_color="#0369a1",
            command=self._export_excel,
        )
        btn_export_xlsx.pack(side="right", padx=6)

        btn_clear_feed = ctk.CTkButton(
            top_bar,
            text="🗑 Очистить",
            width=90,
            fg_color="#475569",
            hover_color="#334155",
            command=self._clear_feed,
        )
        btn_clear_feed.pack(side="right", padx=4)

        self.feed_scroll = ctk.CTkScrollableFrame(tab, fg_color="#0f172a", corner_radius=8)
        self.feed_scroll.pack(fill="both", expand=True, padx=8, pady=4)

    def _build_proxy_tab(self) -> None:
        tab = self.tab_proxy
        card = ctk.CTkFrame(tab, fg_color="#0f172a", corner_radius=10)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        lbl_desc = ctk.CTkLabel(
            card,
            text="Настройка сетевых прокси для безопасного парсинга Avito",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color="#38bdf8",
        )
        lbl_desc.pack(anchor="w", padx=20, pady=(16, 6))

        lbl_info = ctk.CTkLabel(
            card,
            text="Поддерживаются любые типы: Серверные РФ, AstroProxy, Asocks, MobileProxy.space или без прокси.",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        )
        lbl_info.pack(anchor="w", padx=20, pady=(0, 10))

        # Mobile Proxy Recommendation Banner
        promo_frame = ctk.CTkFrame(card, fg_color="#1e293b", corner_radius=8)
        promo_frame.pack(fill="x", padx=20, pady=(0, 14))

        lbl_promo = ctk.CTkLabel(
            promo_frame,
            text="📱 Нужен надежный мобильный 4G прокси с ротацией IP без банов?",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#f8fafc",
        )
        lbl_promo.pack(side="left", padx=14, pady=8)

        btn_mobile_link = self._make_link_button(
            promo_frame,
            text="MobileProxy.space ↗",
            url=DEFAULT_REFERRAL_URL,
            width=165,
            height=28,
            fg_color="#e11d48",
            hover_color="#be123c",
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        btn_mobile_link.pack(side="right", padx=(6, 12), pady=8)

        btn_mobile_trial = self._make_link_button(
            promo_frame,
            text="🎁 Тест 3ч бесплатно",
            url=DEFAULT_FREE_TRIAL_URL,
            width=145,
            height=28,
            fg_color="#0f766e",
            hover_color="#115e59",
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        btn_mobile_trial.pack(side="right", padx=(6, 0), pady=8)

        lbl_proxy = ctk.CTkLabel(card, text="Строка прокси (HTTP / SOCKS5):", font=ctk.CTkFont(size=12, weight="bold"))
        lbl_proxy.pack(anchor="w", padx=20, pady=(6, 2))

        self.ent_proxy_str = ctk.CTkEntry(
            card,
            placeholder_text="Например: логин:пароль@mproxy.site:8000  или  user:pass@host:port",
            width=650,
        )
        self.ent_proxy_str.pack(anchor="w", padx=20, pady=(0, 10))

        lbl_pool = ctk.CTkLabel(
            card,
            text="Пул серверных прокси (опционально, по одному на строке — 4 сек/IP + cooldown при 429/439):",
            font=ctk.CTkFont(size=12),
        )
        lbl_pool.pack(anchor="w", padx=20, pady=(2, 2))

        self.txt_proxies = ctk.CTkTextbox(card, height=62, width=650, font=ctk.CTkFont(size=11))
        self.txt_proxies.pack(anchor="w", padx=20, pady=(0, 10))

        lbl_rot = ctk.CTkLabel(
            card,
            text="URL смены IP или ключ (только если используете мобильный модем с ротацией):",
            font=ctk.CTkFont(size=12),
        )
        lbl_rot.pack(anchor="w", padx=20, pady=(2, 2))

        self.ent_proxy_change = ctk.CTkEntry(
            card, placeholder_text="Ссылка смены IP (опционально, для серверных прокси оставить пустым)", width=650
        )
        self.ent_proxy_change.pack(anchor="w", padx=20, pady=(0, 10))

        lbl_spfa = ctk.CTkLabel(
            card,
            text="API-ключ spfa.pro (опционально — помогает серверным прокси без ротации обходить 429):",
            font=ctk.CTkFont(size=12),
        )
        lbl_spfa.pack(anchor="w", padx=20, pady=(2, 2))

        self.ent_spfa_key = ctk.CTkEntry(
            card,
            placeholder_text="Оставьте пустым для мобильных прокси или вставьте ключ от spfa.pro для серверных",
            width=650,
            show="*",
        )
        self.ent_spfa_key.pack(anchor="w", padx=20, pady=(0, 12))

        # Check proxy button & status
        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(anchor="w", padx=20, pady=8)

        self.btn_check_proxy = ctk.CTkButton(
            btn_row,
            text="🔍 Проверить прокси",
            width=160,
            fg_color="#0284c7",
            hover_color="#0369a1",
            command=self._check_proxy,
        )
        self.btn_check_proxy.pack(side="left", padx=(0, 12))

        self.lbl_proxy_status = ctk.CTkLabel(
            btn_row, text="Статус: Не проверен", font=ctk.CTkFont(size=12), text_color="#94a3b8"
        )
        self.lbl_proxy_status.pack(side="left", padx=6)

        btn_proxy_help = self._make_link_button(
            btn_row,
            text="🐛 Сообщить о баге на GitHub",
            url=ISSUES_URL,
            width=190,
            height=28,
            fg_color="#334155",
            hover_color="#475569",
            font=ctk.CTkFont(size=11),
        )
        btn_proxy_help.pack(side="right", padx=10)

    def _build_tg_tab(self) -> None:
        tab = self.tab_tg
        card = ctk.CTkFrame(tab, fg_color="#0f172a", corner_radius=10)
        card.pack(fill="both", expand=True, padx=16, pady=16)

        lbl_tg_title = ctk.CTkLabel(
            card,
            text="Настройка Telegram-бота для мгновенных алертов",
            font=ctk.CTkFont(size=15, weight="bold"),
            text_color="#38bdf8",
        )
        lbl_tg_title.pack(anchor="w", padx=20, pady=(16, 6))

        lbl_tg_info = ctk.CTkLabel(
            card,
            text="Создайте бота через @BotFather, получите токен и отправьте любое сообщение боту, чтобы узнать свой Chat ID.",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        )
        lbl_tg_info.pack(anchor="w", padx=20, pady=(0, 14))

        lbl_token = ctk.CTkLabel(card, text="Telegram Bot Token:", font=ctk.CTkFont(size=12, weight="bold"))
        lbl_token.pack(anchor="w", padx=20, pady=(6, 2))

        self.ent_tg_token = ctk.CTkEntry(
            card, placeholder_text="1234567890:AAHdqTcvCH1vGWJxj84xG9_Kqwmtx444444", width=550
        )
        self.ent_tg_token.pack(anchor="w", padx=20, pady=(0, 12))

        lbl_chat_id = ctk.CTkLabel(card, text="Chat ID получателя (можно несколько через запятую):", font=ctk.CTkFont(size=12, weight="bold"))
        lbl_chat_id.pack(anchor="w", padx=20, pady=(4, 2))

        self.ent_tg_chat_id = ctk.CTkEntry(card, placeholder_text="987654321", width=550)
        self.ent_tg_chat_id.pack(anchor="w", padx=20, pady=(0, 12))

        lbl_tg_proxy = ctk.CTkLabel(
            card,
            text="Прокси ТОЛЬКО для api.telegram.org (оставьте ПУСТЫМ, если Telegram работает без VPN; прокси для Авито задаётся на вкладке 🌐 Прокси):",
            font=ctk.CTkFont(size=12),
            wraplength=760,
            justify="left",
        )
        lbl_tg_proxy.pack(anchor="w", padx=20, pady=(4, 2))

        self.ent_tg_proxy = ctk.CTkEntry(
            card, placeholder_text="Оставьте пустым, если не требуется (или socks5://user:pass@host:1080)", width=550
        )
        self.ent_tg_proxy.pack(anchor="w", padx=20, pady=(0, 14))

        tg_opts = ctk.CTkFrame(card, fg_color="transparent")
        tg_opts.pack(fill="x", padx=20, pady=(0, 10))
        tg_opts.grid_columnconfigure(0, weight=1)
        tg_opts.grid_columnconfigure(1, weight=1)

        self.chk_tg_text_only = ctk.CTkCheckBox(
            tg_opts, text="Присылать только текст без изображений", onvalue=True, offvalue=False
        )
        self.chk_tg_text_only.grid(row=0, column=0, sticky="w", pady=(0, 6))

        self.chk_tg_show_emojis = ctk.CTkCheckBox(
            tg_opts, text="Показывать эмодзи в карточках (📍 📝 📌 📋 и др.)", onvalue=True, offvalue=False
        )
        self.chk_tg_show_emojis.grid(row=0, column=1, sticky="w", padx=(16, 0), pady=(0, 6))

        self.chk_tg_include_params = ctk.CTkCheckBox(
            tg_opts, text="Показывать характеристики товара", onvalue=True, offvalue=False
        )
        self.chk_tg_include_params.grid(row=1, column=0, sticky="w")

        self.chk_tg_include_desc = ctk.CTkCheckBox(
            tg_opts, text="Показывать текст описания", onvalue=True, offvalue=False
        )
        self.chk_tg_include_desc.grid(row=1, column=1, sticky="w", padx=(16, 0))

        photo_row = ctk.CTkFrame(card, fg_color="transparent")
        photo_row.pack(fill="x", padx=20, pady=(0, 14))

        ctk.CTkLabel(
            photo_row,
            text="Фото в уведомлении Telegram:",
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="left", padx=(0, 12))

        self.combo_tg_photos = ctk.CTkComboBox(
            photo_row,
            values=[lbl for lbl, _ in _TG_PHOTO_MODE_CHOICES],
            width=210,
        )
        self.combo_tg_photos.set(_TG_PHOTO_MODE_CHOICES[0][0])
        self.combo_tg_photos.pack(side="left")

        # Test TG Button
        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=8)

        self.btn_test_tg = ctk.CTkButton(
            btn_row,
            text="🚀 Отправить тестовое сообщение",
            width=220,
            fg_color="#0284c7",
            hover_color="#0369a1",
            command=self._test_telegram,
        )
        self.btn_test_tg.pack(side="left", padx=(0, 12))

        self.lbl_tg_status = ctk.CTkLabel(
            btn_row,
            text="Статус: Не проверялся",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
            wraplength=420,
            justify="left",
        )
        self.lbl_tg_status.pack(side="left", padx=6)

        btn_tg_community = self._make_link_button(
            btn_row,
            text="📢 Канал и чат (@avito_sdk_pro)",
            url=TELEGRAM_CHANNEL_URL,
            width=220,
            height=28,
            fg_color="#1e293b",
            hover_color="#334155",
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        btn_tg_community.pack(side="right", padx=10)

    def _make_link_button(self, parent: Any, text: str, url: str, **kwargs: Any) -> Any:
        """Create a CustomTkinter button that opens ``url`` in the default browser."""
        return ctk.CTkButton(
            parent,
            text=text,
            command=lambda target_url=url: webbrowser.open(target_url),
            **kwargs,
        )

    def _build_logs_tab(self) -> None:
        tab = self.tab_logs

        top_bar = ctk.CTkFrame(tab, fg_color="transparent")
        top_bar.pack(fill="x", padx=8, pady=(4, 8))

        lbl_logs = ctk.CTkLabel(top_bar, text="Журнал событий в реальном времени:", font=ctk.CTkFont(size=13, weight="bold"))
        lbl_logs.pack(side="left", padx=4)

        btn_clear_log = ctk.CTkButton(
            top_bar, text="Очистить лог", width=110, fg_color="#475569", hover_color="#334155", command=self._clear_log
        )
        btn_clear_log.pack(side="right", padx=4)

        self.txt_logs = ctk.CTkTextbox(tab, font=ctk.CTkFont(family="Consolas", size=11))
        self.txt_logs.pack(fill="both", expand=True, padx=8, pady=4)

    # ------------------ Configuration Management ------------------

    def _load_config_into_ui(self) -> None:
        if self.config.urls:
            self.txt_urls.delete("1.0", "end")
            self.txt_urls.insert("1.0", "\n".join(self.config.urls))

        self.combo_interval.set(str(self.config.interval_sec))
        self.ent_min_price.insert(0, str(self.config.min_price or ""))
        self.ent_max_price.insert(0, str(self.config.max_price or ""))
        self.ent_max_age_min.insert(0, str(getattr(self.config, "max_age_minutes", "") or ""))
        self.ent_white_kw.insert(0, str(self.config.white_keywords or ""))
        self.ent_black_kw.insert(0, str(self.config.black_keywords or ""))
        self.ent_title_black_kw.insert(0, str(getattr(self.config, "title_black_keywords", "") or ""))
        self.ent_desc_black_kw.insert(0, str(getattr(self.config, "description_black_keywords", "") or ""))
        self.ent_seller_black.insert(0, str(getattr(self.config, "seller_blacklist", "") or ""))

        self.ent_proxy_str.insert(0, str(self.config.proxy_string or ""))
        if self.config.proxies_text:
            self.txt_proxies.insert("1.0", str(self.config.proxies_text))
        self.ent_proxy_change.insert(0, str(self.config.proxy_change_url or ""))
        self.ent_spfa_key.insert(0, str(self.config.spfa_api_key or ""))

        self.ent_tg_token.insert(0, str(self.config.tg_token or ""))
        self.ent_tg_chat_id.insert(0, str(self.config.tg_chat_id or ""))
        self.ent_tg_proxy.insert(0, str(self.config.tg_proxy or ""))
        self.combo_tg_photos.set(_tg_photo_label_for_count(getattr(self.config, "tg_max_photos", 1)))

        if self.config.only_new:
            self.chk_only_new.select()
        else:
            self.chk_only_new.deselect()

        if getattr(self.config, "persist_seen", True):
            self.chk_persist_seen.select()
        else:
            self.chk_persist_seen.deselect()

        if getattr(self.config, "enrich_details", True):
            self.chk_enrich_details.select()
        else:
            self.chk_enrich_details.deselect()

        if getattr(self.config, "whole_words", False):
            self.chk_whole_words.select()
        else:
            self.chk_whole_words.deselect()

        if self.config.track_price_drops:
            self.chk_price_drops.select()
        else:
            self.chk_price_drops.deselect()

        if self.config.tg_notify:
            self.chk_tg_notify.select()
        else:
            self.chk_tg_notify.deselect()

        for attr, widget, default in (
            ("tg_only_text", self.chk_tg_text_only, False),
            ("tg_show_emojis", self.chk_tg_show_emojis, True),
            ("tg_include_params", self.chk_tg_include_params, True),
            ("tg_include_description", self.chk_tg_include_desc, True),
        ):
            widget.select() if getattr(self.config, attr, default) else widget.deselect()

    def _save_ui_to_config(self) -> None:
        raw_urls = self.txt_urls.get("1.0", "end").strip().splitlines()
        self.config.urls = [u.strip() for u in raw_urls if u.strip()]

        try:
            self.config.interval_sec = int(self.combo_interval.get())
        except ValueError:
            self.config.interval_sec = 30

        self.config.min_price = self.ent_min_price.get().strip()
        self.config.max_price = self.ent_max_price.get().strip()
        self.config.max_age_minutes = self.ent_max_age_min.get().strip()
        self.config.white_keywords = self.ent_white_kw.get().strip()
        self.config.black_keywords = self.ent_black_kw.get().strip()
        self.config.title_black_keywords = self.ent_title_black_kw.get().strip()
        self.config.description_black_keywords = self.ent_desc_black_kw.get().strip()
        self.config.seller_blacklist = self.ent_seller_black.get().strip()
        self.config.whole_words = bool(self.chk_whole_words.get())

        self.config.proxy_string = self.ent_proxy_str.get().strip()
        self.config.proxies_text = self.txt_proxies.get("1.0", "end").strip()
        self.config.proxy_change_url = self.ent_proxy_change.get().strip()
        self.config.spfa_api_key = self.ent_spfa_key.get().strip()

        self.config.tg_token = self.ent_tg_token.get().strip()
        self.config.tg_chat_id = self.ent_tg_chat_id.get().strip()
        self.config.tg_proxy = self.ent_tg_proxy.get().strip()
        self.config.tg_max_photos = _tg_photo_count_from_label(self.combo_tg_photos.get())

        self.config.only_new = bool(self.chk_only_new.get())
        self.config.persist_seen = bool(self.chk_persist_seen.get())
        self.config.enrich_details = bool(self.chk_enrich_details.get())
        self.config.track_price_drops = bool(self.chk_price_drops.get())
        self.config.tg_notify = bool(self.chk_tg_notify.get())
        self.config.tg_only_text = bool(self.chk_tg_text_only.get())
        self.config.tg_show_emojis = bool(self.chk_tg_show_emojis.get())
        self.config.tg_include_params = bool(self.chk_tg_include_params.get())
        self.config.tg_include_description = bool(self.chk_tg_include_desc.get())

        self.config.save()

    # ------------------ Logging & Item Queue Poller ------------------

    def log(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_queue.put(f"[{ts}] {message}\n")

    def _start_pollers(self) -> None:
        self._drain_queues()

    def _drain_queues(self) -> None:
        # Drain log queue
        while not self.log_queue.empty():
            try:
                msg = self.log_queue.get_nowait()
                self.txt_logs.insert("end", msg)
                self.txt_logs.see("end")
            except queue.Empty:
                break

        # Drain items queue
        while not self.item_queue.empty():
            try:
                item = self.item_queue.get_nowait()
                self._add_item_card(item)
            except queue.Empty:
                break

        # Refresh stats counters
        self.lbl_stats_found.configure(text=f"📦 Найдено лотов: {self.stats_found}")
        self.lbl_stats_tg.configure(text=f"✈️ Отправлено в TG: {self.stats_tg_sent}")
        self.lbl_stats_checks.configure(text=f"⏱️ Проверок: {self.stats_checks}")

        # Schedule next poll in 100ms
        self.root.after(100, self._drain_queues)

    def _clear_log(self) -> None:
        self.txt_logs.delete("1.0", "end")

    def _clear_feed(self) -> None:
        for widget in self.feed_scroll.winfo_children():
            widget.destroy()
        self.discovered_items.clear()
        self.stats_found = 0
        self.lbl_stats_found.configure(text="📦 Найдено лотов: 0")

    def _reset_seen_history(self) -> None:
        self.seen_ids.clear()
        self.seen_prices.clear()
        state_file = _get_base_dir() / "storage" / "gui_state.json"
        db_file = _get_base_dir() / "storage" / "avito_prices.db"
        for p in (state_file, db_file):
            try:
                if p.exists():
                    p.unlink()
            except Exception as e:
                logger.warning(f"Could not delete {p.name}: {e}")
        self.log("🧹 История просмотренных объявлений и кэш цен сброшены.")

    def _add_item_card(self, item: Item) -> None:
        use_emoji = bool(getattr(self.config, "tg_show_emojis", True))
        show_params = bool(getattr(self.config, "tg_include_params", True))
        show_desc = bool(getattr(self.config, "tg_include_description", True))

        card = ctk.CTkFrame(self.feed_scroll, fg_color="#1e293b", corner_radius=8)
        card.pack(fill="x", padx=4, pady=4)

        row_top = ctk.CTkFrame(card, fg_color="transparent")
        row_top.pack(fill="x", padx=10, pady=(6, 2))

        time_str = datetime.now().strftime("%H:%M:%S")
        left_badges = [f"⏱️ {time_str}" if use_emoji else time_str]
        age_str = format_published_age(getattr(item, "published_at", None))
        if age_str:
            left_badges.append(f"🕒 {age_str}" if use_emoji else age_str)
        if getattr(item, "is_reserved", False):
            left_badges.append("📌 Бронь" if use_emoji else "Бронь")
        if item.images:
            left_badges.append(f"📷 {len(item.images)}" if use_emoji else f"Фото: {len(item.images)}")
        lbl_time = ctk.CTkLabel(
            row_top, text="  •  ".join(left_badges), font=ctk.CTkFont(size=11), text_color="#94a3b8"
        )
        lbl_time.pack(side="left")

        price_text = f"{item.price:,} ₽".replace(",", " ") if item.price else "Цена не указана"
        if item.price_drop:
            drop_str = f"{item.price_drop:,} ₽".replace(",", " ")
            drop_part = f"📉 -{drop_str}" if use_emoji else f"-{drop_str}"
            price_text = f"{price_text} ({drop_part})"
        lbl_price = ctk.CTkLabel(
            row_top,
            text=f"💰 {price_text}" if use_emoji else price_text,
            font=ctk.CTkFont(size=14, weight="bold"),
            text_color="#22c55e",
        )
        lbl_price.pack(side="right")

        # Title
        lbl_title = ctk.CTkLabel(
            card,
            text=item.title,
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#f8fafc",
            anchor="w",
            justify="left",
            wraplength=760,
        )
        lbl_title.pack(anchor="w", padx=10, pady=(2, 2))

        meta_parts = []
        location_text = item.address or item.location_name
        if location_text:
            meta_parts.append(f"📍 {location_text}" if use_emoji else location_text)
        if item.seller_name:
            meta_parts.append(f"👤 {item.seller_name}" if use_emoji else item.seller_name)
        if item.total_views is not None:
            view_lbl = f"👁 {item.total_views}" if use_emoji else f"Просмотры: {item.total_views}"
            if item.today_views is not None:
                view_lbl += f" (+{item.today_views})"
            meta_parts.append(view_lbl)

        if meta_parts:
            lbl_meta = ctk.CTkLabel(
                card,
                text="  •  ".join(meta_parts),
                font=ctk.CTkFont(size=11),
                text_color="#94a3b8",
                anchor="w",
            )
            lbl_meta.pack(anchor="w", padx=10, pady=(0, 2))

        if show_params and item.params:
            params_text = "; ".join(f"{k}: {v}" for k, v in list(item.params.items())[:5])
            lbl_params = ctk.CTkLabel(
                card,
                text=f"📋 {params_text}" if use_emoji else params_text,
                font=ctk.CTkFont(size=11),
                text_color="#cbd5e1",
                anchor="w",
                justify="left",
                wraplength=760,
            )
            lbl_params.pack(anchor="w", padx=10, pady=(0, 2))

        if show_desc and item.description:
            desc_clean = " ".join(str(item.description).split())
            if len(desc_clean) > 220:
                desc_clean = desc_clean[:217].rstrip() + "…"
            lbl_desc = ctk.CTkLabel(
                card,
                text=f"📝 {desc_clean}" if use_emoji else desc_clean,
                font=ctk.CTkFont(size=11),
                text_color="#94a3b8",
                anchor="w",
                justify="left",
                wraplength=760,
            )
            lbl_desc.pack(anchor="w", padx=10, pady=(0, 4))

        # Bottom row with Open button
        row_bot = ctk.CTkFrame(card, fg_color="transparent")
        row_bot.pack(fill="x", padx=10, pady=(2, 6))

        btn_open = ctk.CTkButton(
            row_bot,
            text="Открыть на Avito ↗",
            width=140,
            height=28,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color="#0284c7",
            hover_color="#0369a1",
            command=lambda u=item.url: webbrowser.open(u),
        )
        btn_open.pack(side="right")

    # ------------------ Testing Tools & Cookie Helpers ------------------

    def _attach_sdk_logger(self) -> logging.Handler:
        queue_ref = self.log_queue

        class _QueueLogHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                if record.levelno < logging.INFO:
                    return
                ts = datetime.now().strftime("%H:%M:%S")
                msg = record.getMessage()
                if record.levelno >= logging.WARNING:
                    queue_ref.put(f"[{ts}] [WARN] {msg}\n")
                else:
                    queue_ref.put(f"[{ts}] {msg}\n")

        handler = _QueueLogHandler()
        sdk_logger = logging.getLogger("avito_sdk")
        sdk_logger.setLevel(logging.INFO)
        sdk_logger.addHandler(handler)
        return handler

    def _load_cookies_bundle(
        self, proxy: Optional[str], spfa_key: Optional[str]
    ) -> tuple[
        Dict[str, str],
        Optional[ExternalApiCookiesProvider],
        Optional[str],
        Optional[Dict[str, Any]],
    ]:
        cookies: Dict[str, str] = {}
        spfa_provider: Optional[ExternalApiCookiesProvider] = None
        user_agent: Optional[str] = None
        fingerprint: Optional[Dict[str, Any]] = None

        own_cookies_file = _get_base_dir() / "storage" / "own_cookies.json"
        if own_cookies_file.exists():
            try:
                loaded = json.loads(own_cookies_file.read_text(encoding="utf-8"))
                own_cookies, own_ua, own_fp = extract_cookies_bundle(loaded)
                if own_cookies:
                    cookies.update(own_cookies)
                    user_agent = own_ua or user_agent
                    fingerprint = own_fp or fingerprint
                    self.log(f"🍪 Загружены cookies из {own_cookies_file.name} ({len(cookies)} шт.)")
            except Exception as e:
                logger.warning(f"Failed to read own_cookies.json: {e}")

        self._last_spfa_error: Optional[str] = None
        if spfa_key:
            try:
                spfa_provider = ExternalApiCookiesProvider(
                    api_key=spfa_key,
                    proxy=proxy or None,
                    storage_path=str(_get_base_dir() / "storage" / "cookies_external.json"),
                )
                cached_id = spfa_provider.last_id if spfa_provider.last_cookies else None
                ext_cookies, ext_ua = spfa_provider.get_cookies()
                if ext_cookies:
                    cookies.update(ext_cookies)
                    if cached_id and spfa_provider.last_id == cached_id:
                        self.log(
                            f"🔑 Подключены кэшированные cookies spfa.pro (id={spfa_provider.last_id}, {len(ext_cookies)} шт., без списания)"
                        )
                    elif spfa_provider.last_id:
                        self.log(f"🔑 Подключены cookies spfa.pro (id={spfa_provider.last_id}, {len(ext_cookies)} шт.)")
                    else:
                        self.log(f"🔑 Подключены cookies spfa.pro ({len(ext_cookies)} шт.)")
                if ext_ua or spfa_provider.user_agent:
                    user_agent = ext_ua or spfa_provider.user_agent
                if spfa_provider.fingerprint:
                    fingerprint = spfa_provider.fingerprint
            except Exception as e:
                self._last_spfa_error = str(e)
                self.log(f"⚠️ Ошибка получения cookies spfa.pro: {e}")
                err_low = str(e).lower()
                if not proxy and ("no free" in err_low or "403" in err_low or "401" in err_low):
                    self.log(
                        "💡 spfa.pro без прокси сейчас не выдаёт desktop cookies — работаем напрямую на встроенном Safari iOS TLS (повторный запрос SPFA отложен на cooldown)."
                    )

        return cookies, spfa_provider, user_agent, fingerprint

    def _check_proxy(self) -> None:
        proxy = self.ent_proxy_str.get().strip()
        proxies_text = self.txt_proxies.get("1.0", "end").strip() if hasattr(self, "txt_proxies") else ""
        proxy_change = self.ent_proxy_change.get().strip()
        spfa_key = self.ent_spfa_key.get().strip()
        urls_text = self.txt_urls.get("1.0", "end").strip() if hasattr(self, "txt_urls") else ""
        check_url = pick_proxy_check_url(urls_text)
        first_proxy, has_masked, effective_spfa_key = resolve_gui_proxy_context(
            proxy, proxies_text, spfa_key
        )
        if has_masked:
            self.log("⚠️ Внимание: в строке прокси обнаружена маска '**' — убедитесь, что вставлен реальный пароль.")
        self.lbl_proxy_status.configure(text="Статус: Проверка соединения...", text_color="#f59e0b")

        def _run():
            client = None
            try:
                t0 = time.time()
                from avito_sdk.proxy_pool import parse_proxy_list

                pool_list = parse_proxy_list(proxies_text)
                cookies, _spfa, user_agent, fingerprint = self._load_cookies_bundle(
                    first_proxy, effective_spfa_key
                )
                retries = min(len(pool_list), 5) if len(pool_list) > 1 else (2 if proxy_change else 1)
                client = AvitoClient(
                    proxy=proxy or None,
                    proxies=proxies_text or None,
                    proxy_change_url=proxy_change or None,
                    cookies=cookies or None,
                    cookies_provider=_spfa,
                    user_agent=user_agent,
                    fingerprint=fingerprint,
                    max_retries=retries,
                )
                res = client.scrape_page_items(check_url)
                dt = int((time.time() - t0) * 1000)
                pool_info = (
                    f" [пул: {client.transport.proxy_pool.healthy_count()}/{len(client.transport.proxy_pool)}]"
                    if client.transport.has_proxy_pool
                    else ""
                )
                if res:
                    self.log(f"Проверка прокси успешна ({check_url[:55]})! Ответ за {dt} мс, карточек получено: {len(res)}{pool_info}")
                    self.root.after(
                        0,
                        lambda: self.lbl_proxy_status.configure(
                            text=f"Статус: ✅ Работает ({dt} мс, {len(res)} лотов){pool_info}", text_color="#22c55e"
                        ),
                    )
                else:
                    self.log(f"Ответ 200 OK получен ({check_url[:55]}), но Авито вернул 0 карточек (возможно, пустая выдача или 429 WAF).{pool_info}")
                    self.root.after(
                        0,
                        lambda: self.lbl_proxy_status.configure(
                            text=f"Статус: ⚠️ Страница открылась, но 0 карточек ({dt} мс){pool_info}", text_color="#f59e0b"
                        ),
                    )
            except Exception as e:
                self.log(f"Ошибка проверки прокси: {e}")
                status_text, status_color = classify_proxy_error(
                    e,
                    has_proxy=bool(proxy or proxies_text),
                    spfa_error=getattr(self, "_last_spfa_error", None),
                    masked_password=has_masked,
                )
                self.root.after(
                    0,
                    lambda t=status_text, c=status_color: self.lbl_proxy_status.configure(
                        text=t, text_color=c
                    ),
                )
            finally:
                if client is not None:
                    try:
                        client.close()
                    except Exception:
                        pass

        threading.Thread(target=_run, daemon=True).start()

    def _test_telegram(self) -> None:
        token = self.ent_tg_token.get().strip()
        chat_id = self.ent_tg_chat_id.get().strip()
        tg_proxy = self.ent_tg_proxy.get().strip()
        only_text = bool(self.chk_tg_text_only.get())
        show_emojis = bool(self.chk_tg_show_emojis.get())
        include_params = bool(self.chk_tg_include_params.get())
        include_description = bool(self.chk_tg_include_desc.get())
        max_photos = _tg_photo_count_from_label(self.combo_tg_photos.get())

        if not token or not chat_id:
            self.lbl_tg_status.configure(text="Укажите Token и Chat ID!", text_color="#ef4444")
            return

        self.lbl_tg_status.configure(text="Отправка теста...", text_color="#f59e0b")

        def _run():
            try:
                notifier = TelegramNotifier(
                    bot_token=token,
                    chat_id=chat_id,
                    proxy=tg_proxy or None,
                    only_text=only_text,
                    include_params=include_params,
                    include_description=include_description,
                    max_photos=max_photos,
                    show_emojis=show_emojis,
                )
                test_item = Item(
                    id=999999999,
                    title=("🔥 " if show_emojis else "") + "Тестовое уведомление от Avito SDK Pro",
                    price=15000,
                    old_price=18500,
                    url="https://www.avito.ru",
                    location_name="Москва",
                    address="Москва, ЦАО, м. Тверская",
                    seller_name="Avito SDK Тест",
                    description="Тестовая карточка для проверки информативного формата, возраста, параметров и доставки в Telegram.",
                    params={"Состояние": "Отличное", "Модель": "Pro Test Edition"},
                    total_views=42,
                    today_views=7,
                    published_at=datetime.now(timezone.utc),
                )
                notifier.notify(test_item)
                self.log("Тестовое уведомление успешно доставлено в Telegram!")
                self.root.after(
                    0,
                    lambda: self.lbl_tg_status.configure(
                        text="Статус: ✅ Успешно доставлено", text_color="#22c55e"
                    ),
                )
            except Exception as e:
                self.log(f"Ошибка отправки Telegram: {e}")
                status_text, status_color = classify_telegram_error(e, has_tg_proxy=bool(tg_proxy))
                self.root.after(
                    0,
                    lambda t=status_text, c=status_color: self.lbl_tg_status.configure(
                        text=t, text_color=c
                    ),
                )

        threading.Thread(target=_run, daemon=True).start()

    def _export_excel(self) -> None:
        if not self.discovered_items:
            self.log("Живая лента пуста, нечего экспортировать в Excel.")
            return

        out_path = _get_base_dir() / "result" / f"export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            to_excel(self.discovered_items, out_path)
            self.log(f"Экспорт успешно сохранен в: {out_path.resolve()}")
            webbrowser.open(str(out_path.parent.resolve()))
        except Exception as e:
            self.log(f"Ошибка экспорта в Excel: {e}")

    # ------------------ Monitoring Engine ------------------

    def _sync_monitoring_controls(self) -> None:
        spec = get_monitoring_controls_state(
            self.is_running,
            getattr(self, "_has_started_once", False),
        )
        for btn_attr, text_key in (
            ("btn_toggle_monitor", "main_text"),
            ("btn_top_toggle", "top_text"),
        ):
            btn = getattr(self, btn_attr, None)
            if btn is not None:
                btn.configure(
                    text=spec[text_key],
                    fg_color=spec["fg_color"],
                    hover_color=spec["hover_color"],
                )
        pill = getattr(self, "status_pill", None)
        if pill is not None:
            pill.configure(
                text=spec["status_text"],
                text_color=spec["status_fg"],
                fg_color=spec["status_bg"],
            )

    def toggle_monitoring(self) -> None:
        """Toggle between starting/resuming and pausing the monitoring engine."""
        if self.is_running:
            self.stop_monitoring()
        else:
            self.start_monitoring()

    def start_monitoring(self) -> None:
        if self.is_running:
            return

        self._save_ui_to_config()

        if not self.config.urls:
            self.log("Ошибка: не указаны ссылки для мониторинга!")
            return

        was_started = bool(getattr(self, "_has_started_once", False))
        run_stop_event = threading.Event()
        self.stop_event = run_stop_event
        self.is_running = True
        self._has_started_once = True
        self._sync_monitoring_controls()

        self.log("=== ПРОДОЛЖЕНИЕ МОНИТОРИНГА ===" if was_started else "=== ЗАПУСК ЦИКЛА МОНИТОРИНГА ===")
        self.log(f"Интервал: {self.config.interval_sec} сек. Ссылок в работе: {len(self.config.urls)}")

        self.worker_thread = threading.Thread(
            target=self._monitoring_loop,
            args=(run_stop_event,),
            daemon=True,
        )
        self.worker_thread.start()

    def stop_monitoring(self) -> None:
        if not self.is_running:
            return

        self.is_running = False
        self.stop_event.set()
        self._sync_monitoring_controls()
        self.log("=== МОНИТОРИНГ НА ПАУЗЕ (ОСТАНОВЛЕН ПОЛЬЗОВАТЕЛЕМ) ===")

    def _monitoring_loop(self, stop_event: Optional[threading.Event] = None) -> None:
        active_stop = stop_event or self.stop_event
        client = None
        notifier = None
        spfa_provider = None
        tracker: Optional[PriceTracker] = None

        try:
            first_proxy, has_masked, effective_spfa_key = resolve_gui_proxy_context(
                self.config.proxy_string,
                self.config.proxies_text,
                self.config.spfa_api_key,
            )
            if has_masked:
                self.log("⚠️ Внимание: в строке прокси обнаружена маска '**' — убедитесь, что указан реальный пароль без звёздочек.")
            cookies, spfa_provider, user_agent, fingerprint = self._load_cookies_bundle(
                first_proxy,
                effective_spfa_key,
            )
            persist_seen = bool(getattr(self.config, "persist_seen", True))
            if persist_seen:
                try:
                    db_path = _get_base_dir() / "storage" / "avito_prices.db"
                    db_path.parent.mkdir(parents=True, exist_ok=True)
                    tracker = PriceTracker(db_path=db_path)
                    known_prices = tracker.get_known_prices()
                    if known_prices:
                        self.seen_ids.update(known_prices.keys())
                        self.seen_prices.update(known_prices)
                        self.log(f"💾 Загружена история просмотренных: {len(known_prices)} объявлений.")
                except Exception as tr_err:
                    logger.warning(f"Could not load persistent GUI PriceTracker: {tr_err}")

            state_file = _get_base_dir() / "storage" / "gui_state.json"
            seeded_urls: Set[str] = set()
            if persist_seen and state_file.exists():
                try:
                    loaded_state = json.loads(state_file.read_text(encoding="utf-8"))
                    seeded_urls = {str(u).strip() for u in (loaded_state.get("seeded_urls") or []) if str(u).strip()}
                except Exception:
                    seeded_urls = set()

            if spfa_provider is not None and spfa_provider.last_cookies:
                cookies.update(spfa_provider.last_cookies)
                user_agent = spfa_provider.user_agent or user_agent
                fingerprint = spfa_provider.fingerprint or fingerprint

            client = AvitoClient(
                proxy=self.config.proxy_string or None,
                proxies=self.config.proxies_text or None,
                proxy_change_url=self.config.proxy_change_url or None,
                cookies=cookies or None,
                user_agent=user_agent,
                fingerprint=fingerprint,
                cookies_provider=spfa_provider,
                enable_tracking=False,
                tracker_db=None,
            )

            if self.config.tg_token and self.config.tg_chat_id:
                notifier = TelegramNotifier(
                    bot_token=self.config.tg_token,
                    chat_id=self.config.tg_chat_id,
                    proxy=self.config.tg_proxy or None,
                    only_text=self.config.tg_only_text,
                    include_params=bool(getattr(self.config, "tg_include_params", True)),
                    include_description=bool(getattr(self.config, "tg_include_description", True)),
                    max_photos=int(getattr(self.config, "tg_max_photos", 1) or 1),
                    show_emojis=bool(getattr(self.config, "tg_show_emojis", True)),
                )

            ads_filter = build_gui_ads_filter(self.config)
            enrich_candidates = bool(getattr(self.config, "enrich_details", True))
            has_pool = bool(client and client.transport.has_proxy_pool)
            has_rotation = bool(client and client.transport.proxy_change_url)
            waf_cycle_streak = 0

            while not active_stop.is_set():
                cycle_waf_errors = 0
                cycle_successes = 0
                for idx, url in enumerate(self.config.urls):
                    if active_stop.is_set():
                        break

                    had_waf_or_empty = False
                    norm_url = url.strip()
                    is_url_first_pass = norm_url not in seeded_urls
                    self.log(f"Опрос ссылки: {norm_url[:70]}...")
                    try:
                        raw_items = client.scrape_page_items(norm_url)

                        if not raw_items:
                            had_waf_or_empty = True
                        else:
                            cycle_successes += 1

                        self.stats_checks += 1

                        if raw_items:
                            feed_items, notify_pairs = evaluate_and_process_feed_items(
                                raw_items,
                                ads_filter=ads_filter,
                                seen_ids=self.seen_ids,
                                seen_prices=self.seen_prices,
                                is_url_first_pass=is_url_first_pass,
                                only_new=self.config.only_new,
                                track_price_drops=self.config.track_price_drops,
                                enrich_details=enrich_candidates,
                                enrich_fn=client.enrich_item,
                                tracker=tracker,
                            )

                            if is_url_first_pass:
                                seeded_urls.add(norm_url)
                                if persist_seen:
                                    try:
                                        state_file.parent.mkdir(parents=True, exist_ok=True)
                                        state_file.write_text(
                                            json.dumps({"seeded_urls": sorted(seeded_urls)}, ensure_ascii=False, indent=2),
                                            encoding="utf-8",
                                        )
                                    except Exception:
                                        pass

                            for item in feed_items:
                                self.discovered_items.insert(0, item)
                                self.stats_found += 1
                                self.item_queue.put(item)

                            if notifier and self.config.tg_notify:
                                for item, is_price_drop in notify_pairs:
                                    try:
                                        notifier.notify(item)
                                        self.stats_tg_sent += 1
                                        tag = "📉 Снижение цены" if is_price_drop else "✈️ Алерт"
                                        self.log(f"{tag} отправлен в TG: {item.title[:45]} ({item.price} ₽)")
                                    except Exception as e:
                                        self.log(f"Ошибка отправки алерта: {e}")

                            if feed_items:
                                self.log(f"Найдено новых лотов: {len(feed_items)}")

                    except Exception as e:
                        had_waf_or_empty = True
                        err_low = str(e).lower()
                        is_waf_err = any(tok in err_low for tok in ("403", "429", "439", "security challenge", "waf"))
                        if is_waf_err:
                            cycle_waf_errors += 1
                        self.log(f"Ошибка при запросе к Avito: {e}")
                        if (
                            is_waf_err
                            and not has_pool
                            and not has_rotation
                            and cycle_waf_errors >= 2
                            and idx < len(self.config.urls) - 1
                        ):
                            self.log(
                                "🛡️ Зафиксировано несколько подряд блокировок WAF на одном IP — пропускаю оставшиеся ссылки цикла, чтобы не усугубить бан."
                            )
                            break

                    # Respectful, interruptible delay between URLs (especially without proxy pool)
                    is_last_url = idx == len(self.config.urls) - 1
                    url_pause = compute_gui_url_pause(
                        has_proxy_pool=has_pool,
                        has_rotation=has_rotation,
                        urls_count=len(self.config.urls),
                        had_empty_or_waf=had_waf_or_empty,
                    )
                    if is_last_url and not had_waf_or_empty:
                        url_pause = 0.0
                    if url_pause > 0 and active_stop.wait(timeout=url_pause):
                        break

                if active_stop.is_set():
                    break

                if cycle_successes > 0:
                    waf_cycle_streak = 0
                elif cycle_waf_errors > 0 and not has_pool and not has_rotation:
                    waf_cycle_streak += 1

                # Jittered sleep interval (with exponential cooldown when single IP stays WAF-throttled)
                jitter = random.uniform(0.9, 1.15)
                sleep_time = max(5.0, self.config.interval_sec * jitter)
                if waf_cycle_streak > 0 and not has_pool and not has_rotation:
                    waf_backoff = min(300.0, 60.0 * (2 ** min(waf_cycle_streak - 1, 2)))
                    sleep_time = max(sleep_time, waf_backoff)
                    self.log(
                        f"🛡️ Режим остывания WAF (цикл #{waf_cycle_streak}, профиль TLS={client.transport.impersonate}): пауза {sleep_time:.0f} сек."
                    )
                else:
                    self.log(f"Пауза перед следующей проверкой: {sleep_time:.1f} сек.")
                active_stop.wait(timeout=sleep_time)

        except Exception as e:
            self.log(f"Фатальная ошибка в цикле мониторинга: {e}")
        finally:
            if client:
                try:
                    client.close()
                except Exception:
                    pass
            if tracker:
                try:
                    tracker.close()
                except Exception:
                    pass
            if self.stop_event is active_stop and self.is_running:
                self.is_running = False
                try:
                    self.root.after(0, self._sync_monitoring_controls)
                except Exception:
                    pass

    def _on_close(self) -> None:
        self.stop_monitoring()
        self._save_ui_to_config()
        if getattr(self, "_sdk_log_handler", None):
            logging.getLogger("avito_sdk").removeHandler(self._sdk_log_handler)
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def run_app() -> None:
    app = AvitoGUIApp()
    app.run()


if __name__ == "__main__":
    run_app()
