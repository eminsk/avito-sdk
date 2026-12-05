"""
Synchronous high-level client for Avito (AvitoClient).
Provides intuitive methods for search, item enrichment, price tracking, and export.
"""

from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any, Generator, List, Optional, Sequence, Union

if TYPE_CHECKING:
    from avito_sdk.config import AvitoConfig

from bs4 import BeautifulSoup

from avito_sdk.export import to_csv, to_dataframe, to_excel, to_json
from avito_sdk.extractors import (
    extract_all_embedded_states,
    extract_catalog_items,
    extract_description,
    extract_embedded_state,
    extract_images,
    extract_location_and_date_from_html,
    extract_params,
    extract_params_from_html,
    extract_seller_id,
    extract_seller_name,
    extract_views,
    safe_int,
)
from avito_sdk.http import SyncHttpTransport
from avito_sdk.models import Item, SearchFilter
from avito_sdk.telegram import TelegramNotifier
from avito_sdk.tracker import PriceTracker
from avito_sdk.url import (
    build_item_web_url,
    build_page_url,
    build_search_url,
)

logger = logging.getLogger("avito_sdk")


class AvitoClient:
    """
    High-level synchronous Avito SDK client.

    Example:
        >>> from avito_sdk import AvitoClient
        >>> client = AvitoClient()
        >>> for item in client.search("ThinkPad", region="moskva", limit=10):
        ...     print(item.title, item.price, item.seller_name)
    """

    def __init__(
        self,
        proxy: Optional[str] = None,
        proxy_change_url: Optional[str] = None,
        mobileproxy_key: Optional[str] = None,
        cookies: Optional[dict] = None,
        timeout: int = 25,
        max_retries: int = 3,
        tracker_db: Optional[Union[str, Path]] = "avito_prices.db",
        enable_tracking: bool = True,
        tg_token: Optional[str] = None,
        tg_chat_id: Optional[Union[str, int, List[Union[str, int]]]] = None,
        telegram_notifier: Optional[TelegramNotifier] = None,
        vk_token: Optional[str] = None,
        vk_user_id: Optional[Union[str, int, List[Union[str, int]]]] = None,
        modems_count: int = 1,
        user_agent: Optional[str] = None,
        fingerprint: Optional[dict] = None,
        proxies: Optional[Union[str, Path, Sequence[str]]] = None,
        proxy_min_interval: Optional[float] = None,
        proxy_cooldown: float = 60.0,
        tg_proxy: Optional[str] = None,
        **kwargs,
    ):
        from avito_sdk.vk import VKNotifier

        self.modems_count = max(1, int(modems_count))
        cookies_provider = kwargs.get("cookies_provider")
        spfa_key = kwargs.get("spfa_api_key") or kwargs.get("cookies_api_key")
        if cookies_provider is None and spfa_key:
            from avito_sdk.cookies import ExternalApiCookiesProvider

            cookies_provider = ExternalApiCookiesProvider(
                api_key=str(spfa_key),
                proxy=proxy,
                purchase_cooldown=int(kwargs.get("purchase_cooldown", 600) or 600),
            )
            try:
                ext_cookies, ext_ua = cookies_provider.get_cookies()
                if ext_cookies:
                    merged_cookies = dict(ext_cookies)
                    if cookies:
                        merged_cookies.update(cookies)
                    cookies = merged_cookies
                if not user_agent:
                    user_agent = ext_ua or cookies_provider.user_agent
                if not fingerprint and cookies_provider.fingerprint:
                    fingerprint = cookies_provider.fingerprint
            except Exception as spfa_err:
                logger.warning(f"[SPFA] Initial cookie setup skipped: {spfa_err}")

        self.cookies_provider = cookies_provider
        self.transport = SyncHttpTransport(
            proxy=proxy,
            proxies=proxies,
            proxy_change_url=proxy_change_url,
            mobileproxy_key=mobileproxy_key,
            proxy_min_interval=proxy_min_interval,
            proxy_cooldown=proxy_cooldown,
            cookies=cookies,
            timeout=timeout,
            max_retries=max_retries,
            user_agent=user_agent,
            fingerprint=fingerprint,
            impersonate=kwargs.get("impersonate", "auto"),
            cookies_provider=cookies_provider,
            block_threshold=int(kwargs.get("block_threshold", 3) or 3),
        )
        self.tracker = PriceTracker(db_path=tracker_db) if (enable_tracking and tracker_db) else None
        if telegram_notifier is not None:
            self.notifier: Optional[TelegramNotifier] = telegram_notifier
        elif tg_token and tg_chat_id:
            self.notifier = TelegramNotifier(
                bot_token=tg_token,
                chat_id=tg_chat_id,
                proxy=tg_proxy,
                only_text=bool(kwargs.get("tg_only_text", False)),
                include_params=bool(kwargs.get("tg_include_params", True)),
                include_description=bool(kwargs.get("tg_include_description", True)),
                max_photos=int(kwargs.get("tg_max_photos", 1)),
                show_emojis=bool(kwargs.get("tg_show_emojis", True)),
            )
        else:
            self.notifier = None

        self.vk_notifier: Optional[VKNotifier] = (
            VKNotifier(
                vk_token=vk_token,
                user_id=vk_user_id,
                show_emojis=bool(kwargs.get("tg_show_emojis", True)),
            )
            if (vk_token and vk_user_id)
            else None
        )
        if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
            try:
                from avito_sdk.logging_utils import setup_logging
                setup_logging(log_file="storage/logs/avito_sdk.log")
            except Exception:
                pass
        self._audit_proxy_status()

    def _masked_proxy(self) -> str:
        if not self.transport.proxy:
            return "NOT CONNECTED (direct IP)"
        import re
        return re.sub(r'://([^:\s]{1,3})[^:\s]*:([^@\s]+)@', r'://\1***:***@', self.transport.proxy)

    def _audit_proxy_status(self) -> None:
        if self.transport.has_proxy_pool:
            logger.info(
                f"[ProxyAudit] [OK] Proxy pool active ({len(self.transport.proxy_pool)} proxies, "
                f"per-proxy min_interval={self.transport.proxy_pool.min_interval:.1f}s, "
                f"TLS={self.transport.impersonate})."
            )
        elif self.transport.proxy and self.transport.proxy_change_url:
            logger.info(
                f"[ProxyAudit] [OK] Mobile proxy connected and active "
                f"({self._masked_proxy()}, IP rotation configured)."
            )
        elif self.transport.proxy:
            logger.warning(
                f"[ProxyAudit] [WARN] Proxy connected without IP rotation ({self._masked_proxy()})! "
                "Warning: Automatic IP change or multi-proxy pool is recommended to prevent WAF rate-limiting."
            )
        else:
            logger.warning(
                "[ProxyAudit] [WARN] Mobile proxy not connected (direct IP)! "
                "Warning: Direct datacenter or residential IPs may be rate-limited by Avito."
            )

    def sanitize_workers(self, requested_workers: int) -> int:
        """
        Enforce safe concurrency limits based on configured proxies or modems.
        Rule for proxy pool (N proxies):
          - Scales up to min(requested_workers, min(N, 16)) with per-proxy pacing.
        Rule for 1 mobile modem:
          - Max 2 concurrent workers. Higher concurrency from 1 mobile IP triggers
            Avito WAF rate-limiting (429/SmartCaptcha) and modem reconnect storms.
        Rule without proxy:
          - Max 1 worker (direct IP scraping without proxy).
        Rule for N modems:
          - Max N * 2 workers.
        """
        if self.transport.has_proxy_pool:
            pool_cap = min(len(self.transport.proxy_pool), 16)
            return min(max(1, requested_workers), pool_cap)

        if not self.transport.proxy:
            if requested_workers > 1:
                logger.warning(
                    "[WorkersSafety] Mobile proxy not configured. Limiting concurrency to 1 to protect direct IP."
                )
                return 1
            return max(1, requested_workers)

        safe_threshold = self.modems_count * 2
        if requested_workers > safe_threshold:
            logger.info(
                f"[TurboMode] Running {requested_workers} parallel workers (Safe threshold: {safe_threshold}). "
                "Adaptive micro-pacing active."
            )
        return min(max(1, requested_workers), 16)

    @classmethod
    def from_config(
        cls,
        config_or_path: Union[str, Path, "AvitoConfig"] = "config.toml",
        tracker_db: Optional[Union[str, Path]] = None,
    ) -> "AvitoClient":
        """Create an AvitoClient instance configured from a parser_avito config.toml file."""
        from avito_sdk.config import AvitoConfig, load_avito_config

        cfg = load_avito_config(config_or_path) if not isinstance(config_or_path, AvitoConfig) else config_or_path
        cfg.output_dir.mkdir(parents=True, exist_ok=True)
        resolved_db = tracker_db or (cfg.output_dir / "avito_prices.db")
        client = cls(
            proxy=cfg.proxy_string,
            proxies=cfg.proxies or None,
            proxy_change_url=cfg.proxy_change_url,
            mobileproxy_key=cfg.mobileproxy_key,
            proxy_min_interval=cfg.proxy_min_interval,
            proxy_cooldown=cfg.proxy_cooldown,
            impersonate=cfg.impersonate,
            cookies_api_key=cfg.cookies_api_key,
            purchase_cooldown=cfg.purchase_cooldown,
            block_threshold=cfg.block_threshold,
            timeout=cfg.timeout,
            max_retries=cfg.max_count_of_retry,
            tracker_db=resolved_db,
            tg_token=cfg.tg_token,
            tg_chat_id=cfg.tg_chat_id if cfg.tg_chat_id else None,
            tg_proxy=cfg.proxy_notifier,
            tg_only_text=cfg.tg_only_text,
            tg_include_params=cfg.tg_include_params,
            tg_include_description=cfg.tg_include_description,
            tg_max_photos=cfg.tg_max_photos,
            tg_show_emojis=cfg.tg_show_emojis,
            vk_token=cfg.vk_token,
            vk_user_id=cfg.vk_user_id if cfg.vk_user_id else None,
        )
        client._avito_config = cfg
        return client

    @staticmethod
    def _merge_images(item: Item, new_images: Sequence[str]) -> None:
        if not new_images:
            return
        existing = list(item.images or [])
        seen = set(existing)
        for img_url in new_images:
            if img_url and img_url not in seen:
                seen.add(img_url)
                existing.append(img_url)
        item.images = existing
        item.images_count = max(item.images_count or 0, len(existing))

    def _prepare_candidates(
        self,
        raw_items: List[Item],
        ads_filter: Any,
        enrich_details: bool,
        safe_workers: int,
        remaining: Optional[int],
        has_filters: bool,
    ) -> tuple[List[Item], bool]:
        """Run Stage-1 tracker + preliminary filter before optional detail enrichment."""
        page_items = raw_items[:remaining] if (remaining and not has_filters) else list(raw_items)
        candidates: List[Item] = []
        for item in page_items:
            if self.tracker:
                self.tracker.check_and_update(item)
            if ads_filter.matches_preliminary(item):
                candidates.append(item)

        enriched_in_parallel = False
        if enrich_details and safe_workers > 1 and len(candidates) > 1:
            from concurrent.futures import ThreadPoolExecutor
            enrich_workers = min(safe_workers, 4) if self.transport.proxy else safe_workers
            with ThreadPoolExecutor(max_workers=enrich_workers) as pool:
                list(pool.map(self.enrich_item, candidates))
            enriched_in_parallel = True

        return candidates, enriched_in_parallel

    def notify_telegram(self, item: Item) -> None:
        """Send an item notification to the configured Telegram channel/chat."""
        if not self.notifier:
            raise ValueError("Telegram notifier is not configured. Pass tg_token and tg_chat_id to AvitoClient.")
        self.notifier.notify(item=item)

    def search(
        self,
        query: str = "",
        region: Optional[str] = "rossiya",
        min_price: Optional[int] = None,
        max_price: Optional[int] = None,
        sort: str = "default",
        category: Optional[str] = None,
        with_delivery: bool = False,
        white_keywords: Optional[Union[str, Sequence[str]]] = None,
        black_keywords: Optional[Union[str, Sequence[str]]] = None,
        title_black_keywords: Optional[Union[str, Sequence[str]]] = None,
        description_black_keywords: Optional[Union[str, Sequence[str]]] = None,
        seller_blacklist: Optional[Union[str, Sequence[str]]] = None,
        geo: Optional[str] = None,
        max_age: Optional[int] = None,
        ignore_reserved: bool = False,
        ignore_promotion: bool = False,
        only_new_or_changed: bool = False,
        whole_words: bool = False,
        enrich_details: bool = False,
        max_workers: int = 1,
        notify_telegram: bool = False,
        notify_vk: bool = False,
        telegram_progress: bool = False,
        show_progress: bool = False,
        excel_path: Optional[Union[str, Path]] = None,
        limit: Optional[int] = None,
        max_pages: int = 5,
        progress_callback: Optional[Any] = None,
    ) -> Generator[Item, None, None]:
        """
        Search Avito for items matching specified criteria and all AdsFilter rules.
        Yields Item objects one by one using fast two-stage filtering before card enrichment.
        """
        from avito_sdk.filters import AdsFilter
        from avito_sdk.telegram import render_progress_bar

        if limit:
            needed_pages = max(1, (limit + 29) // 30)
            if max_pages == 5 or max_pages < needed_pages:
                max_pages = needed_pages

        # If user passed a full Avito URL to search(), seamlessly delegate to scrape_url()
        if query and ("avito.ru" in query or query.startswith(("http://", "https://"))):
            for itm in self.scrape_url(
                url=query,
                max_pages=max_pages,
                min_price=min_price,
                max_price=max_price,
                white_keywords=white_keywords,
                black_keywords=black_keywords,
                title_black_keywords=title_black_keywords,
                description_black_keywords=description_black_keywords,
                seller_blacklist=seller_blacklist,
                geo=geo,
                max_age=max_age,
                ignore_reserved=ignore_reserved,
                ignore_promotion=ignore_promotion,
                only_new_or_changed=only_new_or_changed,
                whole_words=whole_words,
                enrich_details=enrich_details,
                max_workers=max_workers,
                notify_telegram=notify_telegram,
                notify_vk=notify_vk,
                telegram_progress=telegram_progress,
                show_progress=show_progress,
                excel_path=excel_path,
                limit=limit,
                progress_callback=progress_callback,
            ):
                yield itm
            return

        search_filter = SearchFilter(
            query=query,
            region=region,
            min_price=min_price,
            max_price=max_price,
            sort=sort,
            category=category,
            with_delivery=with_delivery,
            page=1,
        )
        ads_filter = AdsFilter(
            min_price=min_price,
            max_price=max_price,
            white_keywords=white_keywords,
            black_keywords=black_keywords,
            title_black_keywords=title_black_keywords,
            description_black_keywords=description_black_keywords,
            seller_blacklist=seller_blacklist,
            geo=geo,
            max_age=max_age,
            ignore_reserved=ignore_reserved,
            ignore_promotion=ignore_promotion,
            only_new_or_changed=only_new_or_changed,
            whole_words=whole_words,
        )
        has_filters = any((
            min_price, max_price, white_keywords, black_keywords,
            title_black_keywords, description_black_keywords, seller_blacklist,
            geo, max_age, ignore_reserved, ignore_promotion, only_new_or_changed,
        ))

        safe_workers = self.sanitize_workers(max_workers)
        collected_for_excel: List[Item] = []
        drops_count = 0
        yielded_count = 0
        total_expected = limit or (max_pages * 30)
        use_mob_proxy = bool(self.transport.proxy)
        pool_size = len(self.transport.proxy_pool) if self.transport.has_proxy_pool else 0

        progress_ids = {}
        if telegram_progress and self.notifier:
            progress_ids = self.notifier.start_progress(
                query=query or region or "Avito",
                total=total_expected,
                use_mobile_proxy=use_mob_proxy,
                workers=safe_workers,
                proxy_pool_size=pool_size,
            )

        consecutive_empty = 0
        try:
            for page_num in range(1, max_pages + 1):
                search_filter.page = page_num
                url = build_search_url(search_filter)
                logger.debug(f"Fetching search page {page_num}: {url}")

                items: List[Item] = []
                for attempt in range(1, 4):
                    try:
                        items = self.scrape_page_items(url)
                    except Exception as page_err:
                        logger.warning(f"Error fetching search page {page_num} attempt {attempt}/3: {page_err}")
                        items = []

                    if items:
                        break

                    if self.transport.proxy_change_url and attempt < 3:
                        logger.info(
                            f"Search page {page_num} returned 0 items / error (attempt {attempt}/3). "
                            "Rotating mobile proxy IP and retrying..."
                        )
                        self.transport.rotate_proxy_ip()
                        time.sleep(3.5)

                if not items:
                    consecutive_empty += 1
                    if consecutive_empty >= 3 and page_num > 3:
                        logger.info(f"End of search results at page {page_num} ({consecutive_empty} consecutive empty pages).")
                        break
                    elif consecutive_empty >= 5:
                        logger.info(f"Stopping at page {page_num} after {consecutive_empty} consecutive empty pages.")
                        break
                    continue
                consecutive_empty = 0

                remaining = (limit - yielded_count) if limit else None
                candidates, enriched_in_parallel = self._prepare_candidates(
                    items,
                    ads_filter=ads_filter,
                    enrich_details=enrich_details,
                    safe_workers=safe_workers,
                    remaining=remaining,
                    has_filters=has_filters,
                )

                for item in candidates:
                    if enrich_details and not enriched_in_parallel:
                        self.enrich_item(item)

                    if not ads_filter.matches(item):
                        continue

                    if item.price_drop and item.price_drop > 0:
                        drops_count += 1

                    if notify_telegram and self.notifier:
                        try:
                            self.notifier.notify(item=item)
                        except Exception as tg_err:
                            logger.warning(f"Failed to send Telegram notification for {item.id}: {tg_err}")

                    if notify_vk and self.vk_notifier:
                        try:
                            self.vk_notifier.notify(item=item)
                        except Exception as vk_err:
                            logger.warning(f"Failed to send VK notification for {item.id}: {vk_err}")

                    collected_for_excel.append(item)
                    yielded_count += 1

                    if show_progress:
                        bar = render_progress_bar(yielded_count, limit or max(yielded_count, len(items)))
                        print(f"\r[*] {bar} | Ротаций IP: {self.transport.ip_rotations}", end="", flush=True)

                    if progress_ids and self.notifier and (yielded_count % 5 == 0 or yielded_count == limit):
                        self.notifier.update_progress(
                            progress_ids=progress_ids,
                            query=query or region or "Avito",
                            current=yielded_count,
                            total=limit or max(yielded_count, len(items)),
                            use_mobile_proxy=use_mob_proxy,
                            workers=safe_workers,
                            drops_count=drops_count,
                            ip_rotations=self.transport.ip_rotations,
                            proxy_pool_size=pool_size,
                        )

                    if progress_callback:
                        try:
                            progress_callback(yielded_count, limit or max(yielded_count, len(items)))
                        except Exception:
                            pass

                    yield item
                    if limit and yielded_count >= limit:
                        break
                if limit and yielded_count >= limit:
                    break
        finally:
            if show_progress and yielded_count > 0:
                print()
            saved_report = None
            if excel_path and collected_for_excel:
                saved_report = to_excel(collected_for_excel, excel_path)
            if progress_ids and self.notifier:
                self.notifier.finish_progress(
                    progress_ids=progress_ids,
                    query=query or region or "Avito",
                    total_found=yielded_count,
                    use_mobile_proxy=use_mob_proxy,
                    drops_count=drops_count,
                    ip_rotations=self.transport.ip_rotations,
                    excel_path=saved_report if collected_for_excel else None,
                    workers=safe_workers,
                    proxy_pool_size=pool_size,
                )
            if progress_callback:
                try:
                    progress_callback(yielded_count, limit or yielded_count)
                except Exception:
                    pass

    def scrape_url(
        self,
        url: str,
        max_pages: int = 1,
        min_price: Optional[int] = None,
        max_price: Optional[int] = None,
        white_keywords: Optional[Union[str, Sequence[str]]] = None,
        black_keywords: Optional[Union[str, Sequence[str]]] = None,
        title_black_keywords: Optional[Union[str, Sequence[str]]] = None,
        description_black_keywords: Optional[Union[str, Sequence[str]]] = None,
        seller_blacklist: Optional[Union[str, Sequence[str]]] = None,
        geo: Optional[str] = None,
        max_age: Optional[int] = None,
        ignore_reserved: bool = False,
        ignore_promotion: bool = False,
        only_new_or_changed: bool = False,
        whole_words: bool = False,
        enrich_details: bool = False,
        max_workers: int = 1,
        notify_telegram: bool = False,
        notify_vk: bool = False,
        telegram_progress: bool = False,
        show_progress: bool = False,
        excel_path: Optional[Union[str, Path]] = None,
        limit: Optional[int] = None,
        progress_callback: Optional[Any] = None,
    ) -> List[Item]:
        """Scrape items from an existing Avito search or catalog URL across multiple pages with two-stage filtering."""
        from avito_sdk.filters import AdsFilter
        from avito_sdk.telegram import render_progress_bar

        ads_filter = AdsFilter(
            min_price=min_price,
            max_price=max_price,
            white_keywords=white_keywords,
            black_keywords=black_keywords,
            title_black_keywords=title_black_keywords,
            description_black_keywords=description_black_keywords,
            seller_blacklist=seller_blacklist,
            geo=geo,
            max_age=max_age,
            ignore_reserved=ignore_reserved,
            ignore_promotion=ignore_promotion,
            only_new_or_changed=only_new_or_changed,
            whole_words=whole_words,
        )
        has_filters = any((
            min_price, max_price, white_keywords, black_keywords,
            title_black_keywords, description_black_keywords, seller_blacklist,
            geo, max_age, ignore_reserved, ignore_promotion, only_new_or_changed,
        ))

        safe_workers = self.sanitize_workers(max_workers)
        results: List[Item] = []
        drops_count = 0
        use_mob_proxy = bool(self.transport.proxy)
        pool_size = len(self.transport.proxy_pool) if self.transport.has_proxy_pool else 0

        if limit:
            needed_pages = max(1, (limit + 29) // 30)
            if max_pages == 5 or max_pages < needed_pages:
                max_pages = needed_pages

        total_expected = limit or (max_pages * 30)

        progress_ids = {}
        if telegram_progress and self.notifier:
            progress_ids = self.notifier.start_progress(
                query=url[:50],
                total=total_expected,
                use_mobile_proxy=use_mob_proxy,
                workers=safe_workers,
                proxy_pool_size=pool_size,
            )

        consecutive_empty = 0
        try:
            for page in range(1, max_pages + 1):
                if limit and len(results) >= limit:
                    break
                page_url = build_page_url(url, page)
                page_items: List[Item] = []
                for attempt in range(1, 4):
                    try:
                        page_items = self.scrape_page_items(page_url)
                    except Exception as page_err:
                        logger.warning(f"Error fetching catalog page {page} attempt {attempt}/3: {page_err}")
                        page_items = []

                    if page_items:
                        break

                    if not self.transport.proxy_change_url:
                        # Static proxy / direct mode cannot rotate IP between page attempts;
                        # break immediately so SPFA / caller logic handles cookie refresh once.
                        break

                    if attempt < 3:
                        logger.info(
                            f"Catalog page {page} returned 0 items / error (attempt {attempt}/3). "
                            "Rotating mobile proxy IP and retrying..."
                        )
                        self.transport.rotate_proxy_ip()
                        time.sleep(3.5)

                if not page_items:
                    consecutive_empty += 1
                    if consecutive_empty >= 3 and page > 3:
                        logger.info(f"End of catalog reached at page {page} ({consecutive_empty} consecutive empty pages).")
                        break
                    elif consecutive_empty >= 5:
                        logger.info(f"Stopping at page {page} after {consecutive_empty} consecutive empty pages.")
                        break
                    continue
                consecutive_empty = 0

                remaining = (limit - len(results)) if limit else None
                candidates, enriched_in_parallel = self._prepare_candidates(
                    page_items,
                    ads_filter=ads_filter,
                    enrich_details=enrich_details,
                    safe_workers=safe_workers,
                    remaining=remaining,
                    has_filters=has_filters,
                )

                for item in candidates:
                    if enrich_details and not enriched_in_parallel:
                        self.enrich_item(item)
                    if not ads_filter.matches(item):
                        continue
                    if item.price_drop and item.price_drop > 0:
                        drops_count += 1
                    if notify_telegram and self.notifier:
                        try:
                            self.notifier.notify(item=item)
                        except Exception as tg_err:
                            logger.warning(f"Failed to send Telegram notification for {item.id}: {tg_err}")
                    if notify_vk and self.vk_notifier:
                        try:
                            self.vk_notifier.notify(item=item)
                        except Exception as vk_err:
                            logger.warning(f"Failed to send VK notification for {item.id}: {vk_err}")
                    results.append(item)

                    if show_progress:
                        bar = render_progress_bar(len(results), limit or max(len(results), len(page_items) * max_pages))
                        print(f"\r[*] {bar} | Ротаций IP: {self.transport.ip_rotations}", end="", flush=True)

                    if limit and len(results) >= limit:
                        break

                if progress_ids and self.notifier:
                    self.notifier.update_progress(
                        progress_ids=progress_ids,
                        query=url[:50],
                        current=len(results),
                        total=limit or max(len(results), len(page_items) * max_pages),
                        use_mobile_proxy=use_mob_proxy,
                        workers=safe_workers,
                        drops_count=drops_count,
                        ip_rotations=self.transport.ip_rotations,
                        proxy_pool_size=pool_size,
                    )
                if progress_callback:
                    try:
                        progress_callback(len(results), limit or total_expected)
                    except Exception:
                        pass
        finally:
            if show_progress and results:
                print()
            saved_report = None
            if excel_path and results:
                saved_report = to_excel(results, excel_path)
            if progress_ids and self.notifier:
                self.notifier.finish_progress(
                    progress_ids=progress_ids,
                    query=url[:50],
                    total_found=len(results),
                    use_mobile_proxy=use_mob_proxy,
                    drops_count=drops_count,
                    ip_rotations=self.transport.ip_rotations,
                    excel_path=saved_report if results else None,
                    workers=safe_workers,
                    proxy_pool_size=pool_size,
                )
            if progress_callback:
                try:
                    progress_callback(len(results), limit or total_expected)
                except Exception:
                    pass

        return results

    def run_config(self, config_or_path: Optional[Union[str, Path, "AvitoConfig"]] = None) -> List[Item]:
        """
        Execute a full parser_avito cycle (or continuous loop if one_time_start=False)
        using a config.toml file or AvitoConfig object.
        """
        import time
        from avito_sdk.config import AvitoConfig, load_avito_config
        from avito_sdk.cookies import ParsePhone

        if config_or_path is not None:
            cfg = load_avito_config(config_or_path) if not isinstance(config_or_path, AvitoConfig) else config_or_path
        elif hasattr(self, "_avito_config"):
            cfg = self._avito_config
        else:
            cfg = load_avito_config("config.toml")

        from avito_sdk.process_guard import ensure_single_instance
        ensure_single_instance(name="avito_scraper", lock_name="scraper.lock", pid_name="scraper.pid")

        enrich = bool(
            cfg.enrich_details
            if cfg.enrich_details is not None
            else (cfg.parse_views or cfg.parse_description or cfg.parse_params)
        )
        all_collected: List[Item] = []

        while True:
            for idx, url in enumerate(cfg.urls):
                out_file = None
                if cfg.save_xlsx:
                    cfg.output_dir.mkdir(parents=True, exist_ok=True)
                    fname = f"avito_link_{idx + 1}.xlsx" if cfg.one_file_for_link else "avito_result.xlsx"
                    out_file = cfg.output_dir / fname

                items = self.scrape_url(
                    url=url,
                    max_pages=cfg.count,
                    min_price=cfg.min_price,
                    max_price=cfg.max_price,
                    white_keywords=cfg.keys_word_white_list,
                    black_keywords=cfg.keys_word_black_list,
                    title_black_keywords=cfg.keys_word_title_black_list,
                    description_black_keywords=cfg.keys_word_description_black_list,
                    seller_blacklist=cfg.seller_black_list,
                    geo=cfg.geo,
                    max_age=cfg.max_age,
                    ignore_reserved=cfg.ignore_reserv,
                    ignore_promotion=cfg.ignore_promotion,
                    only_new_or_changed=True,
                    whole_words=cfg.whole_words,
                    enrich_details=enrich,
                    max_workers=cfg.max_workers,
                    notify_telegram=bool(self.notifier),
                    notify_vk=bool(self.vk_notifier),
                    telegram_progress=bool(self.notifier),
                    show_progress=True,
                    excel_path=out_file,
                )

                if cfg.parse_phone and cfg.cookies_api_key and items:
                    ParsePhone(api_key=cfg.cookies_api_key).enrich_phones(items)
                    if out_file:
                        to_excel(items, out_file)

                all_collected.extend(items)
                if idx < len(cfg.urls) - 1 and cfg.pause_between_links > 0:
                    time.sleep(cfg.pause_between_links)

            if cfg.one_time_start:
                if self.notifier:
                    self.notifier.notify(message="Парсинг Авито завершён. Все ссылки обработаны")
                break
            time.sleep(max(cfg.pause_general, 1))

        return all_collected

    def monitor(
        self,
        urls: Sequence[str],
        *,
        ads_filter: Optional[Any] = None,
        interval_sec: float = 25.0,
        pause_between_links: float = 2.0,
        seed_initial: bool = True,
        persist_seen: bool = True,
        track_price_drops: bool = True,
        enrich_details: bool = True,
        state_path: Union[str, Path] = "storage/monitor_state.json",
        once: bool = False,
        stop_event: Optional[Any] = None,
        on_items: Optional[Any] = None,
    ) -> List[Item]:
        """
        Run a headless 24/7 sniping/monitoring loop (ideal for Linux VPS / systemd / tmux).
        Uses the same two-stage pipeline as Desktop GUI: skips seen items without wasting
        card fetches, seeds initial snapshot silently when ``seed_initial=True``, persists seen
        IDs/prices in SQLite, enriches surviving fresh candidates, and alerts Telegram/VK.
        """
        import json
        import random
        import threading
        from avito_sdk.filters import AdsFilter, evaluate_and_process_feed_items

        target_urls = [str(u).strip() for u in urls if str(u).strip()]
        if not target_urls:
            raise ValueError("No monitoring URLs configured.")

        active_filter = ads_filter if ads_filter is not None else AdsFilter()
        stop_ev = stop_event if stop_event is not None else threading.Event()
        seen_ids = set()
        seen_prices = {}
        tracker = self.tracker if persist_seen else None
        if tracker is not None:
            try:
                known = tracker.get_known_prices()
                seen_ids.update(known.keys())
                seen_prices.update(known)
                if known:
                    logger.info(f"[Monitor] Loaded {len(known)} previously seen items from SQLite.")
            except Exception as err:
                logger.warning(f"[Monitor] Could not load SQLite history: {err}")

        st_file = Path(state_path)
        seeded_urls = set()
        if persist_seen and st_file.exists():
            try:
                loaded_st = json.loads(st_file.read_text(encoding="utf-8"))
                seeded_urls = {
                    str(u).strip() for u in (loaded_st.get("seeded_urls") or []) if str(u).strip()
                }
            except Exception:
                seeded_urls = set()

        all_alerted: List[Item] = []
        waf_cycle_streak = 0
        has_rotation = isinstance(getattr(self.transport, "proxy_change_url", None), str) and bool(
            getattr(self.transport, "proxy_change_url", None)
        )
        has_mobileproxy = isinstance(getattr(self.transport, "mobileproxy_key", None), str) and bool(
            getattr(self.transport, "mobileproxy_key", None)
        )
        has_pool = getattr(self.transport, "has_proxy_pool", None) is True
        is_static_single_ip = not (has_pool or has_rotation or has_mobileproxy)

        while not stop_ev.is_set():
            cycle_waf_errors = 0
            cycle_successes = 0
            for idx, norm_url in enumerate(target_urls):
                if stop_ev.is_set():
                    break

                is_url_first_pass = seed_initial and (norm_url not in seeded_urls)
                try:
                    raw_items = self.scrape_page_items(norm_url)
                    cycle_successes += 1
                    if raw_items:
                        feed_items, notify_pairs = evaluate_and_process_feed_items(
                            raw_items,
                            ads_filter=active_filter,
                            seen_ids=seen_ids,
                            seen_prices=seen_prices,
                            is_url_first_pass=is_url_first_pass,
                            only_new=seed_initial,
                            track_price_drops=track_price_drops,
                            enrich_details=enrich_details,
                            enrich_fn=self.enrich_item,
                            tracker=tracker,
                        )

                        if norm_url not in seeded_urls:
                            seeded_urls.add(norm_url)
                            if persist_seen:
                                try:
                                    st_file.parent.mkdir(parents=True, exist_ok=True)
                                    st_file.write_text(
                                        json.dumps({"seeded_urls": sorted(seeded_urls)}, ensure_ascii=False, indent=2),
                                        encoding="utf-8",
                                    )
                                except Exception:
                                    pass

                        if on_items and feed_items:
                            try:
                                on_items(feed_items, notify_pairs)
                            except Exception:
                                pass

                        for item, is_drop in notify_pairs:
                            all_alerted.append(item)
                            if self.notifier:
                                try:
                                    self.notifier.notify(item=item)
                                except Exception as tg_err:
                                    logger.warning(f"[Monitor] Telegram notify failed for {item.id}: {tg_err}")
                            if self.vk_notifier:
                                try:
                                    self.vk_notifier.notify(item=item)
                                except Exception as vk_err:
                                    logger.warning(f"[Monitor] VK notify failed for {item.id}: {vk_err}")

                        if is_url_first_pass:
                            logger.info(f"[Monitor] Seeded {len(raw_items)} baseline items for {norm_url[:60]}")
                        elif notify_pairs:
                            logger.info(f"[Monitor] Sent {len(notify_pairs)} new alert(s) for {norm_url[:60]}")
                except Exception as exc:
                    msg_low = str(exc).lower()
                    is_waf = any(tok in msg_low for tok in ("403", "429", "439", "captcha", "challenge", "доступ ограничен"))
                    if is_waf:
                        cycle_waf_errors += 1
                    logger.warning(f"[Monitor] Poll error on {norm_url[:60]}: {exc}")
                    if is_waf and is_static_single_ip and cycle_waf_errors >= 2 and idx < len(target_urls) - 1:
                        logger.warning(
                            f"[Monitor] Static IP hit {cycle_waf_errors} WAF/rate-limit blocks in a row — stopping cycle early for cooldown."
                        )
                        break

                if idx < len(target_urls) - 1 and pause_between_links > 0:
                    if stop_ev.wait(timeout=pause_between_links):
                        break

            if once or stop_ev.is_set():
                break

            if cycle_waf_errors > 0 and cycle_successes == 0:
                waf_cycle_streak += 1
                waf_cooldown = min(300.0, 60.0 * (2 ** (waf_cycle_streak - 1)))
                sleep_sec = max(waf_cooldown, float(interval_sec) * random.uniform(0.95, 1.2))
                logger.warning(
                    f"[Monitor] All links blocked/rate-limited this cycle (streak={waf_cycle_streak}). "
                    f"Cooling down {int(sleep_sec)}s before next cycle."
                )
            else:
                waf_cycle_streak = 0
                sleep_sec = max(5.0, float(interval_sec) * random.uniform(0.9, 1.15))

            if stop_ev.wait(timeout=sleep_sec):
                break

        return all_alerted

    def scrape_page_items(self, url: str) -> List[Item]:
        """Fetch and extract items from a single page URL."""
        html_text = self.transport.fetch_html(url)
        lower_html = html_text.lower()
        if "такой страницы не существует" in lower_html or "страница не найдена" in lower_html:
            logger.warning(f"Avito page not found (404 Not Found): {url}")
            return []
        if any(kw in lower_html for kw in ("проблема с ip", "доступ ограничен", "smartcaptcha")):
            raise RuntimeError(f"Avito security challenge/block page on {url}")

        soup = BeautifulSoup(html_text, "html.parser")
        for state in extract_all_embedded_states(soup):
            items = extract_catalog_items(state)
            if items:
                return items

        embedded = extract_embedded_state(soup)
        if embedded:
            items = extract_catalog_items(embedded)
            if items:
                return items

        from avito_sdk.extractors import extract_items_from_soup
        return extract_items_from_soup(soup)

    def get_item(self, item_id: int) -> Item:
        """
        Fetch full details for an item by ID, including:
        - Full description (Issue #305)
        - Parameters and specs (PR #337)
        - Seller name and ID (PR #334)
        - View counts (total and today)
        """
        item = Item(id=item_id, url=build_item_web_url(item_id))
        self.enrich_item(item)
        return item

    def enrich_item(self, item: Item) -> Item:
        """Enrich an existing Item instance with deep card parameters and views."""
        try:
            payload = self.transport.fetch_item_card(item.id)
            if payload:
                # Parameters (PR #337)
                params = extract_params(payload)
                if params:
                    item.params = params

                # Seller info (PR #334)
                if not item.seller_name:
                    item.seller_name = extract_seller_name(payload)
                if not item.seller_id:
                    item.seller_id = extract_seller_id(payload)

                # Description, images and views
                desc = extract_description(payload)
                if desc:
                    item.description = desc

                self._merge_images(item, extract_images(payload))

                total_views, today_views = extract_views(payload)
                if total_views is not None:
                    item.total_views = total_views
                if today_views is not None:
                    item.today_views = today_views

                # Deep card metadata: address, location, coords, category, publication timestamp
                mobile = payload.get("success", {}).get("mobile", {}) if isinstance(payload, dict) else {}
                if isinstance(mobile, dict):
                    if not item.address and mobile.get("address"):
                        item.address = str(mobile["address"]).strip()
                    if not item.location_name:
                        if item.address:
                            item.location_name = item.address.split(",")[0].strip()
                        elif mobile.get("breadcrumbs") and isinstance(mobile["breadcrumbs"], list) and mobile["breadcrumbs"]:
                            loc_title = mobile["breadcrumbs"][0].get("title", "")
                            if " в " in loc_title:
                                item.location_name = loc_title.split(" в ")[-1].strip()
                    if not item.coords and mobile.get("coords") and isinstance(mobile["coords"], dict):
                        item.coords = mobile["coords"]
                    if not item.category_name and mobile.get("breadcrumbs"):
                        b = mobile["breadcrumbs"]
                        if isinstance(b, list) and b and isinstance(b[0], dict):
                            item.category_name = b[0].get("name") or b[0].get("title")
                    if not item.published_at and mobile.get("time"):
                        from datetime import datetime, timezone
                        from avito_sdk.extractors import safe_int
                        ts = safe_int(mobile["time"])
                        if ts > 0:
                            try:
                                item.published_at = datetime.fromtimestamp(ts, timezone.utc)
                            except Exception:
                                pass
        except Exception as err:
            logger.debug(f"API card fetch failed for item {item.id}, attempting HTML fallback: {err}")
            try:
                web_url = item.url or build_item_web_url(item.id)
                html_text = self.transport.fetch_html(web_url, allow_rotation=False)
                if not item.seller_name:
                    item.seller_name = extract_seller_name({}, html_text=html_text)
                if not item.params:
                    html_params = extract_params_from_html(html_text)
                    if html_params:
                        item.params = html_params
                if not item.description:
                    item.description = extract_description({}, html_text=html_text)
                self._merge_images(item, extract_images({}, html_text=html_text))
                if not item.address or not item.location_name or not item.published_at:
                    html_loc, html_addr, html_pub = extract_location_and_date_from_html(html_text)
                    if not item.location_name and html_loc:
                        item.location_name = html_loc
                    if not item.address and html_addr:
                        item.address = html_addr
                    if not item.published_at and html_pub:
                        item.published_at = html_pub
                total_views, today_views = extract_views({}, html_text=html_text)
                if total_views is not None:
                    item.total_views = total_views
                if today_views is not None:
                    item.today_views = today_views
            except Exception as html_err:
                logger.warning(f"Could not enrich item {item.id}: {html_err}")

        return item

    # Export helper shortcuts
    def export_excel(self, items: List[Item], filepath: Union[str, Path]) -> None:
        to_excel(items, filepath)

    def export_json(self, items: List[Item], filepath: Union[str, Path], indent: int = 2) -> None:
        to_json(items, filepath, indent=indent)

    def export_csv(self, items: List[Item], filepath: Union[str, Path]) -> None:
        to_csv(items, filepath)

    def export_dataframe(self, items: List[Item]) -> Any:
        return to_dataframe(items)

    def close(self) -> None:
        self.transport.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
