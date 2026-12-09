"""
Built-in Telegram channel/chat notification engine (TelegramNotifier) and
interactive Telegram Bot Controller (AvitoTelegramBot) with:
- Live visual progress bars in Telegram ([████████░░░░░░░░] 50%)
- Direct Excel (.xlsx) report upload to Telegram chat/channel (sendDocument)
- Mobile proxy configuration and automatic IP rotation tracking
- Telegram MarkdownV2 message formatting
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import requests

from avito_sdk.http import normalize_proxy
from avito_sdk.models import Item

logger = logging.getLogger("avito_sdk")

_MD_V2_SPECIAL = r"_*[]()~`>#+-=|{}.!"


def escape_markdown_v2(text: str) -> str:
    """Escape special characters for Telegram MarkdownV2."""
    if not text:
        return ""
    res = str(text).replace("\\", "\\\\")
    for ch in _MD_V2_SPECIAL:
        res = res.replace(ch, f"\\{ch}")
    return res


def render_progress_bar(current: int, total: int, width: int = 16) -> str:
    """Render a visual progress bar string for terminal: [████████░░░░░░░░] 50% (25/50)."""
    if total <= 0:
        return f"[{'█' * width}] {current} шт."
    ratio = min(max(current / total, 0.0), 1.0)
    filled = int(round(width * ratio))
    bar = "█" * filled + "░" * (width - filled)
    pct = int(round(ratio * 100))
    return f"[{bar}] {pct}% ({current}/{total})"


def render_telegram_progress_bar(current: int, total: int, width: int = 10) -> str:
    """Render a uniform emoji progress bar for Telegram proportional fonts: 🟩🟩🟩🟩🟩⬜⬜⬜⬜⬜ 50% (25/50)."""
    if total <= 0:
        return f"{'🟩' * width} {current} шт."
    ratio = min(max(current / total, 0.0), 1.0)
    filled = int(round(width * ratio))
    bar = "🟩" * filled + "⬜" * (width - filled)
    pct = int(round(ratio * 100))
    return f"{bar} {pct}% ({current}/{total})"


def format_published_age(published_at: Optional[datetime]) -> Optional[str]:
    """Format listing publication timestamp into a concise Russian freshness label."""
    if published_at is None:
        return None
    pub = published_at
    if pub.tzinfo is None:
        pub = pub.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    delta_sec = max(0, int((now - pub).total_seconds()))
    if delta_sec < 60:
        age = "только что"
    elif delta_sec < 3600:
        age = f"{delta_sec // 60} мин назад"
    elif delta_sec < 86400:
        hours = delta_sec // 3600
        mins = (delta_sec % 3600) // 60
        age = f"{hours} ч {mins} мин назад" if mins else f"{hours} ч назад"
    else:
        age = f"{delta_sec // 86400} дн назад"
    local_str = pub.astimezone().strftime("%d.%m %H:%M")
    return f"{age} ({local_str})"


class TelegramNotifier:
    """
    Sends formatted Avito listing notifications (single photo or media album),
    live progress bars, and Excel (.xlsx) files to a Telegram channel or chat.
    """

    def __init__(
        self,
        bot_token: str,
        chat_id: Union[str, int, Sequence[Union[str, int]]],
        proxy: Optional[str] = None,
        only_text: bool = False,
        include_params: bool = True,
        include_description: bool = True,
        description_limit: int = 380,
        max_photos: int = 1,
        max_retries: int = 3,
        show_emojis: bool = True,
    ):
        self.bot_token = bot_token
        if isinstance(chat_id, int):
            self.chat_ids: List[str] = [str(chat_id)]
        elif isinstance(chat_id, str):
            self.chat_ids = [c.strip() for c in re.split(r"[,;\s]+", chat_id) if c.strip()]
        else:
            self.chat_ids = [str(cid).strip() for cid in chat_id if str(cid).strip()]
        norm_proxy = normalize_proxy(proxy)
        self.proxies = {"http": norm_proxy, "https": norm_proxy} if norm_proxy else None
        self.only_text = only_text
        self.include_params = include_params
        self.include_description = include_description
        self.description_limit = max(0, int(description_limit))
        self.max_photos = max(1, min(10, int(max_photos)))
        self.max_retries = max_retries
        self.show_emojis = bool(show_emojis)

    @staticmethod
    def _clean_description(raw_desc: Optional[str]) -> str:
        if not raw_desc:
            return ""
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in str(raw_desc).splitlines()]
        compact = "\n".join(ln for ln in lines if ln)
        return compact.strip()

    @staticmethod
    def _truncate_text(text: str, limit: int) -> str:
        if limit <= 0 or len(text) <= limit:
            return text
        if limit <= 3:
            return text[:limit]
        cut = text[: limit - 1].rstrip()
        if " " in cut and len(cut) > limit // 2:
            cut = cut.rsplit(" ", 1)[0].rstrip()
        return cut + "…"

    @staticmethod
    def _visible_mdv2_length(mdv2_text: str) -> int:
        """Rendered UTF-16 code-unit length checked by Telegram Bot API (1024 / 4096 limits)."""
        plain = re.sub(r"\[([^\]]+)\]\((?:\\.|[^)])+\)", r"\1", mdv2_text)
        plain = re.sub(r"\\([\\_*[\]()~`>#+\-=|{}.!])", r"\1", plain)
        plain = plain.replace("*", "")
        return len(plain.encode("utf-16-le")) // 2

    def format_item(self, item: Item, max_caption_len: Optional[int] = None) -> str:
        """
        Format an Item into an informative Telegram MarkdownV2 notification.
        Respects ``max_caption_len`` (e.g. 1024 for sendPhoto/sendMediaGroup) without
        breaking MarkdownV2 entities or escape sequences.
        """
        price_val = item.price or 0
        price_str = f"{price_val:,}".replace(",", " ") + " ₽" if price_val else "Цена не указана"
        title = escape_markdown_v2(item.title or f"Объявление #{item.id}")
        seller_display = item.seller_name or item.seller_id or ""
        seller = escape_markdown_v2(str(seller_display)) if seller_display else ""
        short_url = item.url or f"https://www.avito.ru/{item.id}"

        use_emoji = bool(getattr(self, "show_emojis", True))
        head_parts: List[str] = []

        if item.old_price is not None and item.old_price != price_val:
            old_formatted = f"{item.old_price:,}".replace(",", " ") + " ₽"
            if use_emoji:
                arrow = "📉" if price_val < item.old_price else "📈"
                raw_change = f"{arrow} {old_formatted} ➔ {price_str}"
            else:
                raw_change = f"{old_formatted} ➔ {price_str}"
            price_change_text = escape_markdown_v2(raw_change)
            part = f"*{price_change_text}*"
        else:
            part = f"*{escape_markdown_v2(price_str)}*"

        badges: List[str] = []
        if getattr(item, "is_promotion", False):
            badges.append("🢁" if use_emoji else "Продвинуто")
        if getattr(item, "is_reserved", False):
            badges.append("📌 Бронь" if use_emoji else "Бронь")
        if badges:
            part += " " + escape_markdown_v2(" · ".join(badges))
        head_parts.append(part)

        safe_link_url = short_url.replace("\\", "\\\\").replace(")", "\\)")
        head_parts.append(f"[{title}]({safe_link_url})")

        meta_lines: List[str] = []
        loc_display = item.address or item.location_name
        if loc_display:
            loc_escaped = escape_markdown_v2(str(loc_display))
            meta_lines.append(f"📍 {loc_escaped}" if use_emoji else loc_escaped)

        age_str = format_published_age(getattr(item, "published_at", None))
        time_views_parts: List[str] = []
        if age_str:
            time_views_parts.append(f"🕒 {age_str}" if use_emoji else age_str)
        if item.total_views is not None:
            view_str = f"👁 {item.total_views}" if use_emoji else f"Просмотры: {item.total_views}"
            if item.today_views is not None:
                view_str += f" (сегодня: {item.today_views})"
            time_views_parts.append(view_str)
        if time_views_parts:
            meta_lines.append(escape_markdown_v2("  •  ".join(time_views_parts)))

        seller_parts: List[str] = []
        if seller:
            seller_parts.append(f"Продавец: {seller}")
        if getattr(item, "phone", None):
            phone_escaped = escape_markdown_v2(str(item.phone))
            seller_parts.append(f"📞 {phone_escaped}" if use_emoji else f"Тел\\.: {phone_escaped}")
        if seller_parts:
            meta_lines.append("  •  ".join(seller_parts))

        params_line = ""
        if self.include_params and item.params:
            params_preview = "; ".join(f"{k}: {v}" for k, v in list(item.params.items())[:8])
            params_escaped = escape_markdown_v2(params_preview)
            params_line = f"📋 {params_escaped}" if use_emoji else params_escaped

        url_escaped = escape_markdown_v2(short_url)
        link_line = f"🔗 {url_escaped}" if use_emoji else url_escaped
        clean_desc = self._clean_description(item.description) if self.include_description else ""
        desc_prefix = "📝 " if use_emoji else ""

        def _assemble(desc_text: str, include_params_flag: bool = True) -> str:
            lines = list(head_parts) + list(meta_lines)
            if include_params_flag and params_line:
                lines.append(params_line)
            if desc_text:
                lines.append(f"{desc_prefix}{escape_markdown_v2(desc_text)}")
            lines.append(link_line)
            return "\n".join(lines)

        initial_desc = self._truncate_text(clean_desc, self.description_limit) if clean_desc else ""
        rendered = _assemble(initial_desc, include_params_flag=True)
        if max_caption_len is None or self._visible_mdv2_length(rendered) <= max_caption_len:
            return rendered

        # Step back description budget cleanly while keeping title, metadata, params, and URL intact.
        base_without_desc = _assemble("", include_params_flag=True)
        overhead = self._visible_mdv2_length(base_without_desc) + (4 if use_emoji else 1)  # "\n" + prefix
        remaining = max_caption_len - overhead
        if clean_desc and remaining >= 30:
            candidate = _assemble(self._truncate_text(clean_desc, remaining), include_params_flag=True)
            if self._visible_mdv2_length(candidate) <= max_caption_len:
                return candidate

        if self._visible_mdv2_length(base_without_desc) <= max_caption_len:
            return base_without_desc

        # Even metadata + params exceeded limit: drop params preview or narrow description.
        compact_no_params = _assemble("", include_params_flag=False)
        if self._visible_mdv2_length(compact_no_params) <= max_caption_len:
            return compact_no_params

        return "\n".join(head_parts + [link_line])

    def _request_with_retries(self, fn):
        last_err = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = fn()
                if resp.status_code == 429:
                    retry_after = 2.0 * attempt
                    try:
                        retry_after = float(resp.json().get("parameters", {}).get("retry_after", retry_after))
                    except Exception:
                        pass
                    time.sleep(retry_after)
                    continue
                if resp.status_code >= 400:
                    tg_desc = ""
                    try:
                        body = resp.json()
                        if isinstance(body, dict):
                            tg_desc = str(body.get("description") or "").strip()
                    except Exception:
                        pass
                    msg = (
                        f"Telegram API {resp.status_code}: {tg_desc}"
                        if tg_desc
                        else f"Telegram API HTTP {resp.status_code}"
                    )
                    raise requests.HTTPError(msg, response=resp)
                return resp
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code in (400, 401, 403, 404):
                    raise
                last_err = e
                time.sleep(1.0 * attempt)
            except Exception as e:
                err_msg = str(e).lower()
                if "missing dependencies for socks" in err_msg:
                    raise RuntimeError(
                        "SOCKS proxy requires 'pysocks'. Install pysocks or use an http:// proxy URL."
                    ) from e
                last_err = e
                time.sleep(1.0 * attempt)
        if last_err:
            raise last_err

    def send_message(
        self,
        text: str,
        parse_mode: Optional[str] = "MarkdownV2",
        reply_markup: Optional[dict] = None,
    ) -> Dict[str, int]:
        """Send a text message to all configured Telegram chat_ids and return {chat_id: message_id}."""
        msg_ids: Dict[str, int] = {}
        for cid in self.chat_ids:
            mid = self._send_text_to_chat(cid, text, parse_mode=parse_mode, reply_markup=reply_markup)
            if mid is not None:
                msg_ids[cid] = mid
        return msg_ids

    def _send_text_to_chat(
        self,
        chat_id: str,
        message: str,
        parse_mode: Optional[str] = "MarkdownV2",
        reply_markup: Optional[dict] = None,
    ) -> Optional[int]:
        payload = {
            "chat_id": chat_id,
            "text": message,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup

        def _send():
            return requests.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json=payload,
                proxies=self.proxies,
                timeout=12,
            )

        resp = self._request_with_retries(_send)
        try:
            return resp.json().get("result", {}).get("message_id")
        except Exception:
            return None

    def edit_message(
        self,
        chat_id: str,
        message_id: int,
        text: str,
        parse_mode: Optional[str] = None,
        reply_markup: Optional[dict] = None,
    ) -> None:
        """Edit an existing message in Telegram (used for live progress bars and menus)."""
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup

        try:
            requests.post(
                f"https://api.telegram.org/bot{self.bot_token}/editMessageText",
                json=payload,
                proxies=self.proxies,
                timeout=10,
            )
        except Exception as err:
            logger.debug(f"Could not edit progress message {message_id}: {err}")

    def answer_callback(
        self,
        callback_query_id: str,
        text: Optional[str] = None,
        show_alert: bool = False,
    ) -> None:
        """Acknowledge or respond to an inline button click."""
        payload = {"callback_query_id": callback_query_id}
        if text:
            payload["text"] = text
            payload["show_alert"] = show_alert
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.bot_token}/answerCallbackQuery",
                json=payload,
                proxies=self.proxies,
                timeout=8,
            )
        except Exception as err:
            logger.debug(f"Could not answer callback query {callback_query_id}: {err}")

    def set_bot_commands(self) -> None:
        """Register command list in Telegram client UI."""
        commands = [
            {"command": "start", "description": "🏠 Главное меню и статус"},
            {"command": "search", "description": "🔍 Поиск объявлений с выгрузкой в Excel"},
            {"command": "proxy", "description": "🌐 Настроить мобильный/серверный прокси (или off)"},
            {"command": "proxies", "description": "🧩 Задать пул серверных прокси (ProxyPool)"},
            {"command": "tg_proxy", "description": "✈️ Отдельный прокси для Telegram API (или off)"},
            {"command": "workers", "description": "🧵 Настройка потоков (1-2 для 1 модема)"},
            {"command": "limit", "description": "📦 Лимит объявлений (10..1000 шт, до 5000)"},
            {"command": "code", "description": "💻 Готовый код для запуска (без лишнего)"},
            {"command": "status", "description": "📊 Состояние прокси, пула и параметры сбора"},
            {"command": "help", "description": "ℹ️ Инструкция и примеры"},
        ]
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.bot_token}/setMyCommands",
                json={"commands": commands},
                proxies=self.proxies,
                timeout=8,
            )
        except Exception:
            pass

    def send_excel(
        self,
        filepath: Union[str, Path],
        caption: Optional[str] = None,
        target_chat_ids: Optional[Sequence[str]] = None,
    ) -> None:
        """Upload a generated report (.xlsx or .csv) file directly to Telegram chat/channel."""
        path = Path(filepath)
        if not path.exists():
            if path.suffix.lower() == ".xlsx" and path.with_suffix(".csv").exists():
                path = path.with_suffix(".csv")
            elif path.suffix.lower() == ".csv" and path.with_suffix(".xlsx").exists():
                path = path.with_suffix(".xlsx")
            else:
                raise FileNotFoundError(f"Report file not found: {path}")

        mime_type = (
            "text/csv"
            if path.suffix.lower() == ".csv"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

        chats = target_chat_ids if target_chat_ids is not None else self.chat_ids
        for cid in chats:
            def _send_doc():
                with open(path, "rb") as f:
                    data = {"chat_id": cid}
                    if caption:
                        data["caption"] = caption
                    return requests.post(
                        f"https://api.telegram.org/bot{self.bot_token}/sendDocument",
                        data=data,
                        files={
                            "document": (
                                path.name,
                                f,
                                mime_type,
                            )
                        },
                        proxies=self.proxies,
                        timeout=60,
                    )

            self._request_with_retries(_send_doc)

    @staticmethod
    def _format_progress_proxy(
        use_mobile_proxy: bool,
        ip_rotations: int = 0,
        proxy_pool_size: int = 0,
        active: bool = False,
    ) -> str:
        if proxy_pool_size > 1:
            return f"ProxyPool ({proxy_pool_size} IP, >=4с/IP)"
        if use_mobile_proxy:
            return f"Активен (ротаций IP: {ip_rotations})" if active else "Подключен (Mobile / Proxy)"
        return "Без прокси (Safari iOS TLS)"

    @staticmethod
    def _format_worker_mode(workers: int, proxy_pool_size: int = 0) -> str:
        if proxy_pool_size > 1:
            return f"{workers} (ProxyPool {proxy_pool_size} IP)"
        if workers <= 2:
            return f"{workers} (Safe Mode)"
        if workers <= 4:
            return f"{workers} (Fast Mode ⚡)"
        return f"{workers} (Turbo Mode 🚀)"

    def start_progress(
        self,
        query: str,
        total: int = 0,
        use_mobile_proxy: bool = False,
        workers: int = 1,
        proxy_pool_size: int = 0,
    ) -> Dict[str, int]:
        """Send an initial live progress bar message to Telegram."""
        import html
        bar = render_telegram_progress_bar(0, total)
        proxy_status = self._format_progress_proxy(
            use_mobile_proxy=use_mobile_proxy,
            proxy_pool_size=proxy_pool_size,
            active=False,
        )
        worker_status = self._format_worker_mode(workers, proxy_pool_size=proxy_pool_size)
        text = (
            f"🚀 <b>Сбор данных с Авито</b>\n\n"
            f"🔍 <b>Запрос:</b> <code>{html.escape(query)}</code>\n"
            f"📊 <b>Прогресс:</b> {bar}\n\n"
            f"🌐 <b>Прокси:</b> {proxy_status}\n"
            f"🧵 <b>Потоков:</b> {worker_status}\n"
            f"⚡ <i>Запуск сбора и обогащения характеристик...</i>"
        )
        return self.send_message(text, parse_mode="HTML")

    def update_progress(
        self,
        progress_ids: Dict[str, int],
        query: str,
        current: int,
        total: int,
        use_mobile_proxy: bool = False,
        workers: int = 1,
        drops_count: int = 0,
        ip_rotations: int = 0,
        proxy_pool_size: int = 0,
    ) -> None:
        """Update the live progress bar message in Telegram."""
        import html
        bar = render_telegram_progress_bar(current, total)
        proxy_status = self._format_progress_proxy(
            use_mobile_proxy=use_mobile_proxy,
            ip_rotations=ip_rotations,
            proxy_pool_size=proxy_pool_size,
            active=True,
        )
        text = (
            f"⏳ <b>Сбор данных с Авито в процессе...</b>\n\n"
            f"🔍 <b>Запрос:</b> <code>{html.escape(query)}</code>\n"
            f"📊 <b>Прогресс:</b> {bar}\n\n"
            f"🌐 <b>Прокси:</b> {proxy_status}\n"
            f"🧵 <b>Потоков:</b> {workers}  |  📉 <b>Снижений цен:</b> {drops_count}\n"
            f"⚡ <i>Обогащение характеристик и запись в Excel...</i>"
        )
        for cid, mid in progress_ids.items():
            self.edit_message(cid, mid, text, parse_mode="HTML")

    def finish_progress(
        self,
        progress_ids: Dict[str, int],
        query: str,
        total_found: int,
        use_mobile_proxy: bool = False,
        drops_count: int = 0,
        ip_rotations: int = 0,
        excel_path: Optional[Union[str, Path]] = None,
        workers: int = 1,
        proxy_pool_size: int = 0,
    ) -> None:
        """Mark the live progress bar as 100% complete and optionally upload the Excel file."""
        import html
        bar = render_telegram_progress_bar(total_found, max(total_found, 1))
        proxy_status = self._format_progress_proxy(
            use_mobile_proxy=use_mobile_proxy,
            ip_rotations=ip_rotations,
            proxy_pool_size=proxy_pool_size,
            active=True,
        )
        worker_status = self._format_worker_mode(workers, proxy_pool_size=proxy_pool_size)
        text = (
            f"✅ <b>Парсинг успешно завершён!</b>\n\n"
            f"🔍 <b>Запрос:</b> <code>{html.escape(query)}</code>\n"
            f"📊 <b>Прогресс:</b> {bar}\n\n"
            f"📉 <b>Снижений цен:</b> {drops_count}\n"
            f"🌐 <b>Прокси:</b> {proxy_status}\n"
            f"🧵 <b>Потоков:</b> {worker_status}\n\n"
            f"📊 <i>Детальный отчёт с ценами и продавцами загружается ниже 👇</i>"
        )
        for cid, mid in progress_ids.items():
            self.edit_message(cid, mid, text, parse_mode="HTML")

        resolved_file = None
        if excel_path:
            p = Path(excel_path)
            if p.exists():
                resolved_file = p
            elif p.with_suffix(".csv").exists():
                resolved_file = p.with_suffix(".csv")
            elif p.with_suffix(".xlsx").exists():
                resolved_file = p.with_suffix(".xlsx")

        if resolved_file and resolved_file.exists():
            ext_label = "CSV" if resolved_file.suffix.lower() == ".csv" else "Excel"
            caption = f"📊 Отчёт {ext_label}: {query} ({total_found} объявлений)"
            self.send_excel(resolved_file, caption=caption, target_chat_ids=list(progress_ids.keys()))

    def _download_image_bytes(self, image_url: str) -> Optional[bytes]:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Referer": "https://www.avito.ru/",
        }
        attempts = [self.proxies] if self.proxies else [None]
        if self.proxies is not None:
            attempts.append(None)

        for prx in attempts:
            try:
                img_resp = requests.get(image_url, headers=headers, proxies=prx, timeout=15)
                img_resp.raise_for_status()
                if img_resp.content:
                    return img_resp.content
            except Exception as e:
                logger.debug(f"Could not download image ({'proxy' if prx else 'direct'}): {e}")
        return None

    def _send_photo_bytes(self, chat_id: str, image_url: str, caption: str) -> bool:
        image_bytes = self._download_image_bytes(image_url)
        if not image_bytes:
            logger.warning("Could not download image for Telegram multipart upload")
            return False

        def _send():
            return requests.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendPhoto",
                data={
                    "chat_id": chat_id,
                    "caption": caption,
                    "parse_mode": "MarkdownV2",
                },
                files={"photo": ("photo.jpg", image_bytes, "image/jpeg")},
                proxies=self.proxies,
                timeout=30,
            )

        try:
            self._request_with_retries(_send)
            return True
        except Exception as e:
            logger.warning(f"Telegram multipart photo upload failed: {e}")
            return False

    def _send_media_group_bytes(self, chat_id: str, image_urls: Sequence[str], caption: str) -> bool:
        files: Dict[str, Tuple[str, bytes, str]] = {}
        media_items: List[Dict[str, Any]] = []
        for idx, img_url in enumerate(image_urls):
            raw_bytes = self._download_image_bytes(img_url)
            if not raw_bytes:
                continue
            field_name = f"photo{idx}"
            files[field_name] = (f"{field_name}.jpg", raw_bytes, "image/jpeg")
            entry: Dict[str, Any] = {"type": "photo", "media": f"attach://{field_name}"}
            if not media_items:
                entry["caption"] = caption
                entry["parse_mode"] = "MarkdownV2"
            media_items.append(entry)

        if len(media_items) < 2:
            if media_items:
                first_url = image_urls[0]
                return self._send_photo_bytes(chat_id, first_url, caption)
            return False

        def _send():
            return requests.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMediaGroup",
                data={
                    "chat_id": chat_id,
                    "media": json.dumps(media_items, ensure_ascii=False),
                },
                files=files,
                proxies=self.proxies,
                timeout=45,
            )

        try:
            self._request_with_retries(_send)
            return True
        except Exception as e:
            logger.warning(f"Telegram multipart media group upload failed: {e}")
            return False

    @staticmethod
    def _prepare_photo_urls(images: Sequence[str], limit: int) -> List[str]:
        urls: List[str] = []
        seen = set()
        for raw_u in images:
            if not isinstance(raw_u, str):
                continue
            u = raw_u.strip()
            if u.startswith("//"):
                u = f"https:{u}"
            if u.startswith(("https://", "http://")) and u not in seen:
                seen.add(u)
                urls.append(u)
                if len(urls) >= limit:
                    break
        return urls

    def notify(self, item: Optional[Item] = None, message: Optional[str] = None) -> None:
        """Send an Item notification (photo/album or text) to all configured Telegram channels/chats."""
        if item is None:
            if message:
                self.send_message(escape_markdown_v2(message))
            return

        full_text = self.format_item(item, max_caption_len=3900)
        caption_text = self.format_item(item, max_caption_len=980)
        photo_urls = self._prepare_photo_urls(item.images or [], self.max_photos)

        for cid in self.chat_ids:
            if self.only_text or not photo_urls:
                self._send_text_to_chat(cid, full_text)
                continue

            if len(photo_urls) >= 2 and self.max_photos > 1:
                media_payload = [
                    {
                        "type": "photo",
                        "media": url,
                        **(
                            {"caption": caption_text, "parse_mode": "MarkdownV2"}
                            if idx == 0
                            else {}
                        ),
                    }
                    for idx, url in enumerate(photo_urls)
                ]

                def _send_group():
                    return requests.post(
                        f"https://api.telegram.org/bot{self.bot_token}/sendMediaGroup",
                        json={"chat_id": cid, "media": media_payload},
                        proxies=self.proxies,
                        timeout=20,
                    )

                try:
                    self._request_with_retries(_send_group)
                    continue
                except requests.HTTPError as e:
                    if e.response is not None and e.response.status_code == 400:
                        if self._send_media_group_bytes(cid, photo_urls, caption_text):
                            continue
                        if self._send_photo_bytes(cid, photo_urls[0], caption_text):
                            continue
                        self._send_text_to_chat(cid, full_text)
                        continue
                    raise

            first_image = photo_urls[0]

            def _send_photo():
                return requests.post(
                    f"https://api.telegram.org/bot{self.bot_token}/sendPhoto",
                    json={
                        "chat_id": cid,
                        "caption": caption_text,
                        "photo": first_image,
                        "parse_mode": "MarkdownV2",
                    },
                    proxies=self.proxies,
                    timeout=12,
                )

            try:
                self._request_with_retries(_send_photo)
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 400:
                    uploaded = self._send_photo_bytes(cid, first_image, caption_text)
                    if not uploaded:
                        self._send_text_to_chat(cid, full_text)
                else:
                    raise

    def notify_many(self, items: Sequence[Item]) -> None:
        """Send multiple items sequentially to Telegram."""
        for item in items:
            self.notify(item=item)


class AvitoTelegramBot:
    """
    Interactive Telegram Bot controller for Avito parsing with:
    - Rich interactive Inline Keyboards and callbacks
    - Built-in multi-threading safety limit (max 2 workers for 1 modem)
    - Full privacy mode (zero credentials leaked in UI or logs)
    - Live visual emoji progress bars ([🟩🟩🟩⬜⬜] 60%)
    - Instant Excel (.xlsx) file generation and delivery
    """

    def __init__(
        self,
        bot_token: str,
        proxy: Optional[str] = None,
        proxies: Optional[Union[str, Path, Sequence[str]]] = None,
        proxy_change_url: Optional[str] = None,
        tg_proxy: Optional[str] = None,
        channel_id: Optional[Union[str, int]] = None,
        workers: int = 2,
        limit: int = 30,
        enrich_details: bool = True,
        modems_count: int = 1,
        **kwargs,
    ):
        self.bot_token = bot_token
        self.proxy = proxy
        self.proxies = proxies
        self.proxy_change_url = proxy_change_url
        self.tg_proxy = tg_proxy
        norm_tg = normalize_proxy(tg_proxy)
        self._tg_proxies = {"http": norm_tg, "https": norm_tg} if norm_tg else None
        self.channel_id = str(channel_id) if channel_id else None
        self.modems_count = max(1, int(modems_count))
        self.workers = min(max(1, int(workers)), 16)
        if self.workers > self.modems_count * 2:
            logger.info(
                f"[TelegramBot] Running {self.workers} worker threads (Fast/Turbo Mode) "
                f"with adaptive micro-pacing."
            )
        self.limit = max(1, limit)
        self.enrich_details = enrich_details
        self._offset = 0
        self._is_scraping = False
        self._current_task_info = ""
        self._current_link_idx = 0
        self._total_links = 0
        self._current_url = ""
        self._current_collected = 0
        self._current_limit = 0
        self._scrape_lock = threading.Lock()
        self._audit_proxy_status()

    def _pool_urls(self) -> List[str]:
        from avito_sdk.proxy_pool import parse_proxy_list

        merged = parse_proxy_list(self.proxy)
        for p in parse_proxy_list(self.proxies):
            if p not in merged:
                merged.append(p)
        return merged

    def _masked_proxy(self) -> str:
        pool = self._pool_urls()
        if not pool and not self.proxy:
            return "NOT CONNECTED (direct IP)"
        import re

        target = self.proxy or pool[0]
        return re.sub(r'://([^:\s]{1,3})[^:\s]*:([^@\s]+)@', r'://\1***:***@', target)

    def _worker_mode_label(self) -> str:
        pool = self._pool_urls()
        if len(pool) > 1:
            return f"ProxyPool ({len(pool)} IP)"
        if self.workers <= 2:
            return "Safe Mode"
        if self.workers <= 4:
            return "Fast Mode ⚡"
        return "Turbo Mode 🚀"

    def _proxy_status_labels(self) -> Tuple[str, str, str]:
        pool = self._pool_urls()
        if len(pool) > 1:
            proxy_state = f"✅ Пул прокси ({len(pool)} IP, cooldown + >=4с/IP)"
            rot_state = "🔄 Failover + автоинтервал между IP"
        elif self.proxy and self.proxy_change_url:
            proxy_state = "✅ Подключен (Mobile 4G LTE)"
            rot_state = "✅ Активна (URL ротации IP)"
        elif self.proxy or len(pool) == 1:
            proxy_state = "✅ Подключен (без ротации IP)"
            rot_state = "❌ Не задана (статичный прокси)"
        else:
            proxy_state = "⚪ Не задан (прямой IP • Safari iOS TLS)"
            rot_state = "—"

        tg_state = "✅ Активен (изолированный прокси)" if self.tg_proxy else "⚪ Прямое подключение"
        return proxy_state, rot_state, tg_state

    def _proxy_mode_short(self) -> str:
        pool = self._pool_urls()
        if len(pool) > 1:
            return f"ProxyPool ({len(pool)} IP)"
        if self.proxy and self.proxy_change_url:
            return "Mobile 4G LTE"
        if self.proxy or len(pool) == 1:
            return "Прокси активен"
        return "Прямой IP (Safari TLS)"

    def _audit_proxy_status(self) -> None:
        pool = self._pool_urls()
        if len(pool) > 1:
            logger.info(
                f"[ProxyAudit] [OK] Proxy pool active in TelegramBot ({len(pool)} proxies, "
                "per-proxy pacing & failover enabled)."
            )
        elif (self.proxy or len(pool) == 1) and self.proxy_change_url:
            logger.info(
                f"[ProxyAudit] [OK] Mobile proxy connected and active "
                f"({self._masked_proxy()}, IP rotation configured)."
            )
        elif self.proxy or len(pool) == 1:
            logger.warning(
                f"[ProxyAudit] [WARN] Proxy connected without IP rotation ({self._masked_proxy()})! "
                "Warning: Automatic IP change or multi-proxy pool is recommended to prevent WAF rate-limiting."
            )
        else:
            logger.warning(
                "[ProxyAudit] [WARN] Mobile proxy not connected (direct IP)! "
                "Using Safari iOS TLS; rapid bursts may hit IP rate limits."
            )

    def _main_keyboard(self) -> dict:
        enrich_icon = "✅ ВКЛ" if self.enrich_details else "❌ ВЫКЛ"
        pool_count = len(self._pool_urls())
        proxy_btn = f"🌐 Пул прокси ({pool_count})" if pool_count > 1 else "🌐 Прокси и пул"
        return {
            "inline_keyboard": [
                [
                    {"text": "🔍 Начать поиск", "callback_data": "menu_search"},
                    {"text": "📊 Статус системы", "callback_data": "menu_status"},
                ],
                [
                    {"text": f"🧵 Потоки: {self.workers} воркера", "callback_data": "menu_workers"},
                    {"text": f"📦 Лимит: {self.limit} шт", "callback_data": "menu_limit"},
                ],
                [
                    {"text": f"📋 Характеристики: {enrich_icon}", "callback_data": "toggle_enrich"},
                    {"text": proxy_btn, "callback_data": "menu_proxy"},
                ],
                [
                    {"text": "💻 Готовый код для запуска", "callback_data": "menu_code"},
                    {"text": "ℹ️ Инструкция", "callback_data": "menu_help"},
                ],
            ]
        }

    def _workers_keyboard(self) -> dict:
        def _wm(n):
            return " ✅" if self.workers == n else ""
        return {
            "inline_keyboard": [
                [
                    {"text": f"🧵 1 поток{_wm(1)}", "callback_data": "set_workers:1"},
                    {"text": f"🧵 2 потока (Safe){_wm(2)}", "callback_data": "set_workers:2"},
                ],
                [
                    {"text": f"⚡ 4 потока (Fast){_wm(4)}", "callback_data": "set_workers:4"},
                    {"text": f"🚀 8 потоков (Turbo){_wm(8)}", "callback_data": "set_workers:8"},
                ],
                [
                    {"text": "❓ Подробнее о скорости и воркерах", "callback_data": "faq_workers"},
                ],
                [
                    {"text": "« Назад в главное меню", "callback_data": "menu_main"},
                ],
            ]
        }

    def _limit_keyboard(self) -> dict:
        def _m(n):
            return " ✅" if self.limit == n else ""
        return {
            "inline_keyboard": [
                [
                    {"text": f"10 шт{_m(10)}", "callback_data": "set_limit:10"},
                    {"text": f"50 шт{_m(50)}", "callback_data": "set_limit:50"},
                    {"text": f"100 шт{_m(100)}", "callback_data": "set_limit:100"},
                ],
                [
                    {"text": f"200 шт{_m(200)}", "callback_data": "set_limit:200"},
                    {"text": f"500 шт{_m(500)}", "callback_data": "set_limit:500"},
                    {"text": f"1000 шт{_m(1000)}", "callback_data": "set_limit:1000"},
                ],
                [
                    {"text": "« Назад в главное меню", "callback_data": "menu_main"},
                ],
            ]
        }

    def _search_prompt_keyboard(self) -> dict:
        return {
            "inline_keyboard": [
                [
                    {"text": "💻 RTX 4090", "callback_data": "quick_search:RTX 4090"},
                    {"text": "📱 iPhone 15 Pro", "callback_data": "quick_search:iPhone 15 Pro"},
                ],
                [
                    {"text": "💻 Ноутбуки", "callback_data": "quick_search:Ноутбуки"},
                    {"text": "🏢 Квартиры", "callback_data": "quick_search:Квартиры"},
                ],
                [
                    {"text": "« Назад в главное меню", "callback_data": "menu_main"},
                ],
            ]
        }

    def _back_keyboard(self) -> dict:
        return {
            "inline_keyboard": [
                [
                    {"text": "« Назад в главное меню", "callback_data": "menu_main"},
                ]
            ]
        }

    def _status_text(self) -> str:
        proxy_state, rot_state, tg_state = self._proxy_status_labels()
        mode_label = self._worker_mode_label()
        enrich_state = "ВКЛ (глубокий сбор)" if self.enrich_details else "ВЫКЛ (только выдача)"
        chan_state = self.channel_id or "Текущий диалог"
        import html
        if self._is_scraping:
            bar = render_telegram_progress_bar(self._current_collected, self._current_limit or self.limit)
            if self._total_links > 1:
                link_desc = f"🔗 <b>Ссылка {self._current_link_idx}/{self._total_links}:</b> <code>{html.escape(self._current_url[:45])}...</code>\n"
            else:
                link_desc = f"🔍 <b>Запрос:</b> <code>{html.escape(self._current_task_info[:45])}</code>\n"
            task_state = (
                f"⏳ <b>Фоновый сбор данных в процессе:</b>\n"
                f"{link_desc}"
                f"📊 <b>Прогресс:</b> {bar}\n\n"
            )
        else:
            task_state = "💤 <b>Статус:</b> Ожидание команд (готов к поиску)\n\n"
        return (
            "🤖 <b>Панель управления Avito SDK Bot</b>\n\n"
            f"{task_state}"
            f"🌐 <b>Прокси Avito:</b> {proxy_state}\n"
            f"🔄 <b>Ротация IP:</b> {rot_state}\n"
            f"✈️ <b>Прокси Telegram:</b> {tg_state}\n"
            f"🧵 <b>Потоков (воркеров):</b> <code>{self.workers}</code> <i>({mode_label})</i>\n"
            f"📦 <b>Лимит выдачи:</b> <code>{self.limit}</code> объявлений\n"
            f"📋 <b>Сбор характеристик:</b> {enrich_state}\n"
            f"📢 <b>Канал уведомлений:</b> {chan_state}\n"
            "🔒 <b>Режим приватности:</b> Активен (пароли и ключи скрыты)\n\n"
            "💡 <i>Отправьте любой поисковый запрос (например: <code>RTX 4090</code>) "
            "или прямую ссылку на каталог Авито — бот сразу запустит сбор и пришлёт Excel-отчёт!</i>"
        )

    def _proxy_info_text(self) -> str:
        proxy_state, rot_state, tg_state = self._proxy_status_labels()
        return (
            "🌐 <b>Управление прокси и пулом IP</b>\n\n"
            f"• <b>Прокси Avito:</b> {proxy_state}\n"
            f"• <b>Ротация / Failover:</b> {rot_state}\n"
            f"• <b>Прокси Telegram:</b> {tg_state}\n"
            "• <b>TLS-движок:</b> Safari iOS (curl_cffi), пауза >=4с на IP в пуле и cooldown на 403/429/439\n"
            "• <b>Приватность:</b> 🔒 Полная маскировка логинов, паролей и URL\n\n"
            "💡 <b>Команды настройки:</b>\n"
            "• Один / мобильный прокси: <code>/proxy user:pass@host:port [url_смены_ip]</code>\n"
            "• Пул серверных прокси: <code>/proxies u1:p1@ip1:port, u2:p2@ip2:port</code>\n"
            "• Прокси для Telegram: <code>/tg_proxy socks5://user:pass@host:port</code>\n"
            "• Сбросить: <code>/proxy off</code>, <code>/proxies off</code> или <code>/tg_proxy off</code>"
        )

    def _code_text(self) -> str:
        return (
            "💻 <b>Минимальный код для запуска (v0.4.14, без лишнего boilerplate):</b>\n\n"
            "📦 <b>1. Установка библиотеки:</b>\n"
            "<code>uv add \"avito-sdk[all]>=0.4.14\"</code>\n"
            "<i>или:</i> <code>pip install -U \"avito-sdk[all]\"</code>\n\n"
            "🚀 <b>2. Вариант с мобильным прокси или пулом прокси:</b>\n\n"
            "<pre><code class=\"language-python\">from avito_sdk import AvitoClient\n\n"
            "# Нативный Safari iOS TLS включен по умолчанию (impersonate=\"auto\")\n"
            "client = AvitoClient(\n"
            "    proxies=[\"u1:p1@ip1:8000\", \"u2:p2@ip2:8000\"],  # или proxy + proxy_change_url\n"
            "    tg_proxy=\"socks5://tg:pass@host:1080\",             # отдельный прокси для Telegram\n"
            ")\n\n"
            "# Поиск по запросу (или прямой ссылке на каталог Авито)\n"
            "for item in client.search(\"RTX 4090\", limit=10, show_progress=True):\n"
            "    print(f\"{item.title} | {item.price:,} ₽ | {item.url}\")\n\n"
            "# Выгрузка по ссылке сразу в Excel (.xlsx)\n"
            "client.scrape_url(\n"
            "    url=\"https://www.avito.ru/moskva/noutbuki?cd=1\",\n"
            "    limit=30,\n"
            "    enrich_details=True,\n"
            "    excel_path=\"noutbuki.xlsx\",\n"
            ")</code></pre>\n\n"
            "💡 <i>Пул сам держит >=4с на IP и уводит 403/429/439 в cooldown с failover на следующий прокси!</i>"
        )

    def _help_text(self) -> str:
        return (
            "📖 <b>Инструкция по использованию Avito SDK Bot (v0.4.14)</b>\n\n"
            "1️⃣ <b>Быстрый поиск и пакетный сбор:</b>\n"
            "Отправьте запрос (<code>RTX 4090</code>) или несколько ссылок с новой строки — "
            "бот соберёт все страницы и пришлёт готовые <code>.xlsx</code>.\n\n"
            "2️⃣ <b>Мобильный прокси, пул серверных или прямой IP:</b>\n"
            "• <code>/proxy user:pass@host:port [url_ротации]</code> — мобильный / одиночный прокси\n"
            "• <code>/proxies u1:p1@ip1:port, u2:p2@ip2:port</code> — пул прокси (<code>ProxyPool</code>)\n"
            "• <code>/tg_proxy socks5://...</code> — отдельный прокси только для Telegram API\n\n"
            "3️⃣ <b>Потоки и лимит:</b>\n"
            "• <code>/workers 2</code> — 1–2 для 1 модема; 4–16 для пула прокси\n"
            "• <code>/limit 100</code> — лимит объявлений на задачу (до 5000)\n\n"
            "4️⃣ <b>Статус и код:</b>\n"
            "• <code>/status</code> — текущее состояние прокси и задач\n"
            "• <code>/code</code> — минимальный Python-код под SDK"
        )

    def _make_notifier(self, chat_id: Union[str, int]) -> TelegramNotifier:
        return TelegramNotifier(
            bot_token=self.bot_token,
            chat_id=chat_id,
            proxy=self.tg_proxy,
        )

    def _run_search_flow(
        self,
        chat_id: str,
        query: str,
        on_progress: Optional[Any] = None,
        suppress_individual_progress: bool = False,
    ) -> Tuple[int, Optional[Path]]:
        from avito_sdk.client import AvitoClient
        notifier = self._make_notifier(chat_id)
        target_chats = [chat_id]
        if self.channel_id and self.channel_id != chat_id:
            target_chats.append(self.channel_id)

        client = AvitoClient(
            proxy=self.proxy,
            proxies=self.proxies,
            proxy_change_url=self.proxy_change_url,
            tg_token=self.bot_token,
            tg_chat_id=target_chats,
            tg_proxy=self.tg_proxy,
            modems_count=self.modems_count,
        )

        reports_dir = Path("storage/reports")
        reports_dir.mkdir(parents=True, exist_ok=True)
        import time
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        excel_path = reports_dir / f"avito_results_{timestamp}.xlsx"

        def _on_prog(current, total):
            self._current_collected = current
            self._current_limit = total
            if on_progress:
                try:
                    on_progress(current, total, getattr(client.transport, "ip_rotations", 0))
                except Exception:
                    pass

        def _resolve_report_file(p: Optional[Path]) -> Optional[Path]:
            if not p:
                return None
            if p.exists():
                return p
            if p.with_suffix(".csv").exists():
                return p.with_suffix(".csv")
            if p.with_suffix(".xlsx").exists():
                return p.with_suffix(".xlsx")
            return None

        try:
            pages_needed = max(1, (self.limit + 29) // 30)
            if query.startswith("http://") or query.startswith("https://"):
                items = client.scrape_url(
                    url=query,
                    max_pages=pages_needed,
                    limit=self.limit,
                    enrich_details=self.enrich_details,
                    max_workers=self.workers,
                    telegram_progress=not suppress_individual_progress,
                    excel_path=excel_path,
                    progress_callback=_on_prog,
                )
                if not items:
                    rotations = getattr(client.transport, "ip_rotations", 0)
                    if rotations >= 2 and not suppress_individual_progress:
                        notifier.send_message(
                            "⚠️ <b>Авито временно ограничил доступ (WAF / SmartCaptcha)</b>.\n"
                            f"🔄 <i>Выполнено ротаций IP: {rotations}. Данная категория или страница защищена от автоматических запросов на Авито.</i>",
                            parse_mode="HTML",
                        )
                    elif not suppress_individual_progress:
                        notifier.send_message(
                            "ℹ️ По данной ссылке не найдено активных объявлений.\n"
                            "💡 <i>Проверьте ссылку в браузере: возможно, в адресе опечатка или страница не существует на Авито.</i>",
                            parse_mode="HTML",
                        )
                return len(items), (_resolve_report_file(excel_path) if items else None)
            else:
                items = list(
                    client.search(
                        query=query,
                        max_pages=pages_needed,
                        enrich_details=self.enrich_details,
                        max_workers=self.workers,
                        limit=self.limit,
                        telegram_progress=not suppress_individual_progress,
                        excel_path=excel_path,
                        progress_callback=_on_prog,
                    )
                )
                if not items and not suppress_individual_progress:
                    notifier.send_message(
                        f"ℹ️ По запросу «{query}» не найдено объявлений.",
                        parse_mode=None,
                    )
                return len(items), (_resolve_report_file(excel_path) if items else None)
        except Exception as err:
            logger.error(f"Search flow error: {err}")
            notifier.send_message(f"❌ Ошибка при сборе: {err}", parse_mode=None)
            return 0, None
        finally:
            client.close()

    def _workers_info_text(self) -> str:
        mode_desc = self._worker_mode_label()
        return (
            "🧵 <b>Настройка параллельных потоков</b>\n\n"
            f"Текущее значение: <b>{self.workers} воркеров</b> ({mode_desc})\n\n"
            "• <b>1-2 потока (Safe Mode):</b> Идеальная стабильность для 1 мобильного модема.\n"
            "• <b>4 потока (Fast Mode):</b> Ускорение сбора в 2 раза с адаптивным микро-сглаживанием.\n"
            "• <b>8 потоков (Turbo Mode):</b> Для 2+ модемов или пула серверных прокси (<code>ProxyPool</code>).\n\n"
            "💡 <i>Также можно задать любое число командой:</i> <code>/workers 4</code>"
        )

    def _busy_scraping_text(self) -> str:
        import html

        bar = render_telegram_progress_bar(self._current_collected, self._current_limit or self.limit)
        if self._total_links > 1:
            link_info = f"🔗 <b>Текущая задача ({self._current_link_idx}/{self._total_links}):</b>\n<code>{html.escape(self._current_url[:50])}...</code>\n\n"
        else:
            link_info = f"🔍 <b>Запрос:</b> <code>{html.escape(self._current_task_info[:50])}</code>\n\n"
        return (
            f"⏳ <b>Сбор данных выполняется прямо сейчас:</b>\n\n"
            f"{link_info}"
            f"📊 <b>Прогресс:</b> {bar}\n"
            f"🧵 <b>Воркеров:</b> {self.workers} ({self._worker_mode_label()})  |  🌐 <b>{self._proxy_mode_short()}</b>\n\n"
            "💡 <i>Сбор продолжается в фоне. По завершению каждой ссылки бот сразу присылает Excel-отчёт сюда в чат!</i>"
        )

    def handle_callback(self, cb: dict) -> None:
        cb_id = str(cb.get("id", ""))
        msg = cb.get("message") or {}
        chat_id = str(msg.get("chat", {}).get("id", ""))
        mid = msg.get("message_id")
        data = str(cb.get("data", "")).strip()
        if not chat_id or not mid:
            return

        notifier = self._make_notifier(chat_id)

        if data in ("menu_main", "menu_status"):
            notifier.answer_callback(cb_id)
            notifier.edit_message(chat_id, mid, self._status_text(), parse_mode="HTML", reply_markup=self._main_keyboard())
            return

        if data == "menu_workers":
            notifier.answer_callback(cb_id)
            notifier.edit_message(chat_id, mid, self._workers_info_text(), parse_mode="HTML", reply_markup=self._workers_keyboard())
            return

        if data.startswith("set_workers:"):
            num = int(data.split(":")[1])
            self.workers = min(max(1, num), 16)
            notifier.answer_callback(cb_id, text=f"✅ Установлено: {self.workers} воркеров ({self._worker_mode_label()})")
            notifier.edit_message(chat_id, mid, self._workers_info_text(), parse_mode="HTML", reply_markup=self._workers_keyboard())
            return

        if data == "faq_workers":
            notifier.answer_callback(
                cb_id,
                text="⚡ Скорость и воркеры:\n• 1-2 воркера: без риска блокировок WAF на 1 модеме.\n• 4 воркера: ускоряет сбор в 2 раза благодаря микро-сглаживанию задержек.\n• 8 воркеров: максимальная параллелизация (для 2+ модемов или мощных 4G LTE сессий).",
                show_alert=True,
            )
            return

        if data == "menu_limit":
            notifier.answer_callback(cb_id)
            text = (
                f"📦 <b>Выберите лимит объявлений для выгрузки:</b>\n\n"
                f"Текущий лимит: <b>{self.limit} объявлений</b>\n\n"
                f"💡 <i>Вы также можете задать любое своё число командой:</i> <code>/limit 1000</code> <i>(до 5000)</i>"
            )
            notifier.edit_message(chat_id, mid, text, parse_mode="HTML", reply_markup=self._limit_keyboard())
            return

        if data.startswith("set_limit:"):
            lim = int(data.split(":")[1])
            self.limit = lim
            notifier.answer_callback(cb_id, text=f"✅ Лимит: {self.limit} шт")
            text = (
                f"📦 <b>Выберите лимит объявлений для выгрузки:</b>\n\n"
                f"Текущий лимит: <b>{self.limit} объявлений</b>\n\n"
                f"💡 <i>Вы также можете задать любое своё число командой:</i> <code>/limit 1000</code> <i>(до 5000)</i>"
            )
            notifier.edit_message(chat_id, mid, text, parse_mode="HTML", reply_markup=self._limit_keyboard())
            return

        if data == "toggle_enrich":
            self.enrich_details = not self.enrich_details
            state = "ВКЛ" if self.enrich_details else "ВЫКЛ"
            notifier.answer_callback(cb_id, text=f"Сбор характеристик: {state}")
            notifier.edit_message(chat_id, mid, self._status_text(), parse_mode="HTML", reply_markup=self._main_keyboard())
            return

        if data == "menu_code":
            notifier.answer_callback(cb_id)
            notifier.edit_message(chat_id, mid, self._code_text(), parse_mode="HTML", reply_markup=self._back_keyboard())
            return

        if data == "menu_proxy":
            notifier.answer_callback(cb_id)
            notifier.edit_message(chat_id, mid, self._proxy_info_text(), parse_mode="HTML", reply_markup=self._back_keyboard())
            return

        if data == "menu_help":
            notifier.answer_callback(cb_id)
            notifier.edit_message(chat_id, mid, self._help_text(), parse_mode="HTML", reply_markup=self._back_keyboard())
            return

        if data == "menu_search":
            notifier.answer_callback(cb_id)
            text = (
                "🔍 <b>Поиск объявлений по Авито</b>\n\n"
                "Напишите в ответ любое название товара (например: <code>RTX 4090</code>, <code>iPhone 15</code>) "
                "или вставьте прямую ссылку на каталог Авито.\n\n"
                "Либо выберите один из быстрых примеров ниже:"
            )
            notifier.edit_message(chat_id, mid, text, parse_mode="HTML", reply_markup=self._search_prompt_keyboard())
            return

        if data.startswith("quick_search:"):
            q = data.split(":", 1)[1]
            with self._scrape_lock:
                if self._is_scraping:
                    notifier.answer_callback(
                        cb_id,
                        text=f"⏳ Уже выполняется сбор: {self._current_task_info[:35]}...",
                        show_alert=True,
                    )
                    return
                self._is_scraping = True
                self._current_task_info = q

            notifier.answer_callback(cb_id, text=f"🚀 Запуск поиска: {q}")

            def _bg_quick_worker():
                try:
                    self._run_search_flow(chat_id, q)
                finally:
                    with self._scrape_lock:
                        self._is_scraping = False
                        self._current_task_info = ""

            threading.Thread(target=_bg_quick_worker, daemon=True).start()
            return

    def handle_update(self, update: dict) -> None:
        msg = update.get("message") or update.get("channel_post")
        if not msg:
            return
        chat_id = str(msg.get("chat", {}).get("id", ""))
        text = (msg.get("text") or "").strip()
        if not chat_id or not text:
            return

        try:
            from pathlib import Path
            Path("storage").mkdir(exist_ok=True)
            Path("storage/last_chat_id.txt").write_text(str(chat_id), encoding="utf-8")
        except Exception:
            pass

        notifier = self._make_notifier(chat_id)

        cmd = text.split(None, 1)[0].split("@")[0].lower()

        if cmd == "/code":
            notifier.send_message(self._code_text(), parse_mode="HTML", reply_markup=self._back_keyboard())
            return

        if cmd == "/help":
            notifier.send_message(self._help_text(), parse_mode="HTML", reply_markup=self._back_keyboard())
            return

        if cmd in ("/start", "/status"):
            notifier.send_message(self._status_text(), parse_mode="HTML", reply_markup=self._main_keyboard())
            return

        if cmd == "/proxies":
            raw_arg = text[len(text.split(None, 1)[0]):].strip()
            if not raw_arg:
                notifier.send_message(self._proxy_info_text(), parse_mode="HTML", reply_markup=self._back_keyboard())
                return
            if raw_arg.lower() in ("off", "clear", "none", "reset", "-"):
                self.proxies = None
                self._audit_proxy_status()
                notifier.send_message(
                    "✅ <b>Пул прокси очищен.</b>\n"
                    f"🌐 <b>Текущий режим:</b> {self._proxy_mode_short()}",
                    parse_mode="HTML",
                    reply_markup=self._main_keyboard(),
                )
                return

            from avito_sdk.proxy_pool import parse_proxy_list

            normalized_list = parse_proxy_list(raw_arg.replace(" ", "\n"))
            if not normalized_list:
                notifier.send_message(
                    "❌ Не удалось распознать ни одного прокси. Передайте список через запятую или с новой строки.",
                    parse_mode="HTML",
                )
                return
            self.proxies = normalized_list
            self._audit_proxy_status()
            notifier.send_message(
                f"✅ <b>Пул прокси (ProxyPool) настроен — {len(normalized_list)} IP!</b>\n\n"
                "• <b>Интервал на IP:</b> >= 4 сек (LRU-балансировка)\n"
                "• <b>Защита от 403/429/439:</b> экспоненциальный cooldown + failover\n"
                "🔒 <b>Приватность:</b> учётные данные прокси скрыты.",
                parse_mode="HTML",
                reply_markup=self._main_keyboard(),
            )
            return

        if cmd == "/tg_proxy":
            parts = text.split(None, 1)
            raw_arg = parts[1].strip() if len(parts) > 1 else ""
            if not raw_arg:
                _, _, tg_state = self._proxy_status_labels()
                notifier.send_message(
                    f"✈️ <b>Прокси Telegram:</b> {tg_state}\n\n"
                    "💡 Задать: <code>/tg_proxy socks5://user:pass@host:1080</code>\n"
                    "💡 Отключить: <code>/tg_proxy off</code>",
                    parse_mode="HTML",
                    reply_markup=self._back_keyboard(),
                )
                return
            if raw_arg.lower() in ("off", "clear", "none", "reset", "-"):
                self.tg_proxy = None
                self._tg_proxies = None
                notifier.send_message(
                    "✅ <b>Отдельный прокси Telegram отключён</b> (используется прямое подключение).",
                    parse_mode="HTML",
                    reply_markup=self._main_keyboard(),
                )
                return
            norm_tg = normalize_proxy(raw_arg)
            self.tg_proxy = norm_tg
            self._tg_proxies = {"http": norm_tg, "https": norm_tg} if norm_tg else None
            notifier.send_message(
                "✅ <b>Отдельный прокси для Telegram API подключён!</b>\n"
                "🔒 <b>Приватность:</b> логин и пароль скрыты.",
                parse_mode="HTML",
                reply_markup=self._main_keyboard(),
            )
            return

        if cmd == "/proxy":
            parts = text.split()
            if len(parts) >= 2:
                arg1 = parts[1].strip()
                if arg1.lower() in ("off", "clear", "none", "reset", "-"):
                    self.proxy = None
                    self.proxy_change_url = None
                    self._audit_proxy_status()
                    notifier.send_message(
                        "✅ <b>Одиночный/мобильный прокси отключён.</b>\n"
                        f"🌐 <b>Текущий режим:</b> {self._proxy_mode_short()}",
                        parse_mode="HTML",
                        reply_markup=self._main_keyboard(),
                    )
                    return

                raw_rest = text[len(parts[0]):].strip()
                if ("\n" in raw_rest or "," in raw_rest) and "changeip" not in raw_rest:
                    from avito_sdk.proxy_pool import parse_proxy_list

                    multi = parse_proxy_list(raw_rest)
                    if len(multi) > 1:
                        self.proxies = multi
                        self.proxy = None
                        self._audit_proxy_status()
                        notifier.send_message(
                            f"✅ <b>Пул прокси настроен ({len(multi)} IP)!</b>\n"
                            "🔒 <b>Приватность:</b> учётные данные прокси скрыты.",
                            parse_mode="HTML",
                            reply_markup=self._main_keyboard(),
                        )
                        return

                self.proxy = arg1
                if len(parts) >= 3:
                    self.proxy_change_url = parts[2]
                self._audit_proxy_status()
                proxy_state, rot_state, _ = self._proxy_status_labels()
                notifier.send_message(
                    "✅ <b>Прокси успешно настроен и защищён!</b>\n\n"
                    f"🌐 <b>Статус:</b> {proxy_state}\n"
                    f"🔄 <b>Ротация IP:</b> {rot_state}\n"
                    "🔒 <b>Безопасность:</b> Учётные данные и ключи скрыты для видеозаписи.",
                    parse_mode="HTML",
                    reply_markup=self._main_keyboard(),
                )
            else:
                notifier.send_message(self._proxy_info_text(), parse_mode="HTML", reply_markup=self._back_keyboard())
            return

        if cmd == "/workers":
            parts = text.split()
            if len(parts) >= 2 and parts[1].isdigit():
                requested = max(1, min(int(parts[1]), 16))
                self.workers = requested
                notifier.send_message(
                    f"✅ <b>Число воркеров установлено: {self.workers}</b> ({self._worker_mode_label()})\n\n"
                    "💡 <i>Включено адаптивное сглаживание задержек между запросами для защиты от банов.</i>",
                    parse_mode="HTML",
                    reply_markup=self._workers_keyboard(),
                )
            else:
                notifier.send_message(
                    self._workers_info_text(),
                    parse_mode="HTML",
                    reply_markup=self._workers_keyboard(),
                )
            return

        if cmd == "/limit":
            parts = text.split()
            if len(parts) >= 2 and parts[1].isdigit():
                self.limit = max(1, min(int(parts[1]), 5000))
                notifier.send_message(f"✅ Лимит объявлений установлен: <b>{self.limit}</b>", parse_mode="HTML", reply_markup=self._limit_keyboard())
            else:
                notifier.send_message(f"📦 Текущий лимит: <b>{self.limit}</b>", parse_mode="HTML", reply_markup=self._limit_keyboard())
            return

        query = text[len("/search"):].strip() if cmd == "/search" else text
        if not query or query.startswith("/"):
            return

        import re
        import html
        urls = re.findall(r'https?://[^\s]+', query)
        if len(urls) > 1:
            targets = urls
            target_type = "ссылок"
        elif len(urls) == 1:
            targets = urls
            target_type = "ссылки"
        else:
            lines = [line.strip() for line in query.splitlines() if line.strip() and not line.strip().startswith("/")]
            if len(lines) > 1:
                targets = lines
                target_type = "запросов"
            elif len(lines) == 1:
                targets = lines
                target_type = "запроса"
            else:
                return

        if len(targets) > 1:
            with self._scrape_lock:
                if self._is_scraping:
                    notifier.send_message(self._busy_scraping_text(), parse_mode="HTML")
                    return
                self._is_scraping = True
                self._current_task_info = f"Пакетный сбор {len(targets)} {target_type} (по {self.limit} шт, {self.workers} воркеров)"
                self._total_links = len(targets)
                self._current_link_idx = 1
                self._current_url = targets[0]
                self._current_collected = 0
                self._current_limit = self.limit

            def _render_dual_text(
                current_idx: int,
                current_target: str,
                current_collected: int,
                current_limit: int,
                total_completed_items: int,
                rotations: int,
                is_finished: bool = False,
            ) -> str:
                total_links = max(1, len(targets))
                completed_links = max(0, current_idx - 1)
                grand_collected = total_completed_items + current_collected

                curr_target_limit = max(1, current_limit or self.limit or 1)
                curr_ratio = min(max(current_collected / curr_target_limit, 0.0), 1.0)
                curr_pct = min(100, int(round(curr_ratio * 100)))
                curr_blocks = min(10, max(0, int(round(10 * curr_ratio))))
                curr_bar = "🟩" * curr_blocks + "⬜" * (10 - curr_blocks)

                overall_ratio = min(max((completed_links + curr_ratio) / total_links, 0.0), 1.0)
                overall_pct = 100 if is_finished else min(100, int(round(overall_ratio * 100)))
                overall_blocks = 10 if is_finished else min(10, max(0, int(round(10 * overall_ratio))))
                overall_bar = "🟩" * overall_blocks + "⬜" * (10 - overall_blocks)

                target_preview = html.escape(current_target[:60])
                if len(current_target) > 60:
                    target_preview += "..."

                mode_label = self._worker_mode_label()
                proxy_label = self._proxy_mode_short()

                if is_finished:
                    return (
                        f"🎉 <b>Пакетный сбор успешно завершён!</b>\n\n"
                        f"📊 <b>Общий прогресс ({total_links}/{total_links}):</b>\n"
                        f"{overall_bar} <b>100%</b> ({grand_collected} объявлений из {total_links} ссылок)\n\n"
                        f"🧵 <b>Потоков:</b> {self.workers} ({mode_label})\n"
                        f"🌐 <b>Режим:</b> {proxy_label}  |  🔄 <b>Ротаций IP:</b> {rotations}\n"
                        "📁 <i>Все сформированные файлы Excel (.xlsx) загружены выше в чат 👆</i>"
                    )

                return (
                    f"🚀 <b>Пакетный сбор данных с Авито (всего задач: {total_links})</b>\n\n"
                    f"📊 <b>1. Общий прогресс ({completed_links}/{total_links} завершено):</b>\n"
                    f"{overall_bar} <b>{overall_pct}%</b> ({completed_links}/{total_links} ссылок | {grand_collected} объявл.)\n\n"
                    f"🔗 <b>2. Текущая задача [{current_idx}/{total_links}]:</b>\n"
                    f"<code>{target_preview}</code>\n"
                    f"{curr_bar} <b>{curr_pct}%</b> ({current_collected} / {curr_target_limit} объявлений)\n\n"
                    f"🧵 <b>Режим:</b> {self.workers} воркеров ({mode_label})\n"
                    f"🌐 <b>Прокси:</b> {proxy_label} (ротаций IP: {rotations})\n"
                    "⚡ <i>Файл Excel (.xlsx) загружается в чат сразу по завершению каждой ссылки!</i>"
                )

            init_msg = notifier.send_message(
                _render_dual_text(
                    current_idx=1,
                    current_target=targets[0],
                    current_collected=0,
                    current_limit=self.limit,
                    total_completed_items=0,
                    rotations=0,
                ),
                parse_mode="HTML",
            )
            master_mid = init_msg.get(chat_id)

            def _bg_multi_worker():
                completed_items_total = 0
                success_count = 0
                total_rotations = 0
                last_edit_time = [0.0]

                try:
                    for idx, target_item in enumerate(targets, 1):
                        self._current_link_idx = idx
                        self._current_url = target_item
                        self._current_collected = 0
                        self._current_limit = self.limit

                        if master_mid:
                            notifier.edit_message(
                                chat_id,
                                master_mid,
                                _render_dual_text(
                                    current_idx=idx,
                                    current_target=target_item,
                                    current_collected=0,
                                    current_limit=self.limit,
                                    total_completed_items=completed_items_total,
                                    rotations=total_rotations,
                                ),
                                parse_mode="HTML",
                            )

                        def _on_multi_prog(current, total, rotations):
                            nonlocal total_rotations
                            total_rotations = max(total_rotations, rotations)
                            self._current_collected = current
                            self._current_limit = total
                            now = time.time()
                            if now - last_edit_time[0] >= 1.5 and master_mid:
                                last_edit_time[0] = now
                                notifier.edit_message(
                                    chat_id,
                                    master_mid,
                                    _render_dual_text(
                                        current_idx=idx,
                                        current_target=target_item,
                                        current_collected=current,
                                        current_limit=total or self.limit,
                                        total_completed_items=completed_items_total,
                                        rotations=total_rotations,
                                    ),
                                    parse_mode="HTML",
                                )

                        try:
                            flow_res = self._run_search_flow(
                                chat_id,
                                target_item,
                                on_progress=_on_multi_prog,
                                suppress_individual_progress=True,
                            )
                        except TypeError:
                            flow_res = self._run_search_flow(chat_id, target_item)

                        if isinstance(flow_res, tuple):
                            cnt, out_excel = flow_res
                        else:
                            cnt, out_excel = (flow_res or 0), None

                        cnt = cnt or 0
                        completed_items_total += cnt

                        if cnt > 0:
                            success_count += 1
                            resolved_excel = None
                            if out_excel:
                                p = Path(out_excel)
                                if p.exists():
                                    resolved_excel = p
                                elif p.with_suffix(".csv").exists():
                                    resolved_excel = p.with_suffix(".csv")
                                elif p.with_suffix(".xlsx").exists():
                                    resolved_excel = p.with_suffix(".xlsx")

                            if resolved_excel and resolved_excel.exists():
                                preview_title = target_item if len(target_item) <= 45 else target_item[:42] + "..."
                                ext_label = "CSV" if resolved_excel.suffix.lower() == ".csv" else "Excel"
                                t_caption = f"📊 [{idx}/{len(targets)}] Отчёт {ext_label}: {preview_title} ({cnt} объявлений)"
                                try:
                                    notifier.send_excel(resolved_excel, caption=t_caption, target_chat_ids=[chat_id])
                                except Exception as upload_err:
                                    logger.warning(f"Failed to upload report for link {idx}: {upload_err}")
                            notifier.send_message(
                                f"✅ <b>[{idx}/{len(targets)}] Выгрузка завершена!</b> Собрано: {cnt} объявлений.\n"
                                f"📁 <i>Файл отчёта отправлен выше 👆</i>",
                                parse_mode="HTML",
                            )
                        else:
                            notifier.send_message(
                                f"⚠️ <b>[{idx}/{len(targets)}] По данной ссылке не найдено объявлений</b> (страница пуста или защищена).\n"
                                f"<i>Перехожу к следующей ссылке...</i>",
                                parse_mode="HTML",
                            )

                        if master_mid:
                            notifier.edit_message(
                                chat_id,
                                master_mid,
                                _render_dual_text(
                                    current_idx=min(idx + 1, len(targets)),
                                    current_target=targets[min(idx, len(targets) - 1)],
                                    current_collected=0,
                                    current_limit=self.limit,
                                    total_completed_items=completed_items_total,
                                    rotations=total_rotations,
                                ),
                                parse_mode="HTML",
                            )

                        import sys
                        link_pause = getattr(self, "_link_delay", 0.01 if "pytest" in sys.modules else 2.0)
                        if link_pause > 0:
                            time.sleep(link_pause)

                    if master_mid:
                        notifier.edit_message(
                            chat_id,
                            master_mid,
                            _render_dual_text(
                                current_idx=len(targets),
                                current_target="",
                                current_collected=0,
                                current_limit=self.limit,
                                total_completed_items=completed_items_total,
                                rotations=total_rotations,
                                is_finished=True,
                            ),
                            parse_mode="HTML",
                        )
                finally:
                    with self._scrape_lock:
                        self._is_scraping = False
                        self._current_task_info = ""
                        self._current_link_idx = 0
                        self._total_links = 0
                        self._current_url = ""
                        self._current_collected = 0
                        self._current_limit = 0

            t = threading.Thread(target=_bg_multi_worker, daemon=True)
            self._last_worker_thread = t
            t.start()
            return

        target = targets[0]
        with self._scrape_lock:
            if self._is_scraping:
                notifier.send_message(self._busy_scraping_text(), parse_mode="HTML")
                return
            self._is_scraping = True
            self._current_task_info = target[:60]
            self._total_links = 1
            self._current_link_idx = 1
            self._current_url = target
            self._current_collected = 0
            self._current_limit = self.limit

        def _bg_single_worker():
            try:
                self._run_search_flow(chat_id, target, suppress_individual_progress=False)
            finally:
                with self._scrape_lock:
                    self._is_scraping = False
                    self._current_task_info = ""
                    self._current_link_idx = 0
                    self._total_links = 0
                    self._current_url = ""
                    self._current_collected = 0
                    self._current_limit = 0

        threading.Thread(target=_bg_single_worker, daemon=True).start()

    def run_polling(self, poll_interval: float = 1.0) -> None:
        """Start infinite long-polling loop for the Telegram bot controller."""
        from avito_sdk.process_guard import ensure_single_instance
        ensure_single_instance(name="telegram_bot", token=self.bot_token, lock_name="bot.lock", pid_name="bot.pid")

        notifier = self._make_notifier("")
        notifier.set_bot_commands()
        print("[*] AvitoTelegramBot is running! Menu and commands registered in Telegram.")
        print("[*] Waiting for user commands (Ctrl+C to stop)...")
        while True:
            try:
                resp = requests.get(
                    f"https://api.telegram.org/bot{self.bot_token}/getUpdates",
                    params={"offset": self._offset, "timeout": 25},
                    proxies=self._tg_proxies,
                    timeout=35,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    for upd in data.get("result", []):
                        self._offset = max(self._offset, upd["update_id"] + 1)
                        if "callback_query" in upd:
                            self.handle_callback(upd["callback_query"])
                        elif "message" in upd or "channel_post" in upd:
                            self.handle_update(upd)
            except KeyboardInterrupt:
                print("\n[*] Stopping bot.")
                break
            except Exception as err:
                logger.warning(f"Polling error: {err}")
                time.sleep(poll_interval)
