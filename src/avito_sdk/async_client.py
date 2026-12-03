"""
Asynchronous high-level client for Avito (AsyncAvitoClient).
Designed for modern asyncio backends (FastAPI, aiohttp, Aiogram, Celery).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, AsyncGenerator, List, Optional, Sequence, Union

from bs4 import BeautifulSoup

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
from avito_sdk.http import AsyncHttpTransport
from avito_sdk.models import Item, SearchFilter
from avito_sdk.tracker import PriceTracker
from avito_sdk.url import (
    build_item_web_url,
    build_search_url,
)

logger = logging.getLogger("avito_sdk")


class AsyncAvitoClient:
    """
    High-level asynchronous Avito SDK client.

    Example:
        >>> async with AsyncAvitoClient() as client:
        ...     async for item in client.search("rtx 4070", limit=10):
        ...         print(item.title, item.price)
    """

    def __init__(
        self,
        proxy: Optional[str] = None,
        proxy_change_url: Optional[str] = None,
        timeout: int = 25,
        max_retries: int = 3,
        tracker_db: Optional[Union[str, Path]] = "avito_prices.db",
        enable_tracking: bool = True,
        proxies: Optional[Union[str, Path, list]] = None,
        proxy_min_interval: Optional[float] = None,
        proxy_cooldown: float = 60.0,
        impersonate: str = "auto",
        user_agent: Optional[str] = None,
        fingerprint: Optional[dict] = None,
        mobileproxy_key: Optional[str] = None,
        cookies: Optional[dict] = None,
    ):
        self.transport = AsyncHttpTransport(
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
            user_agent=user_agent,
            fingerprint=fingerprint,
        )
        self.tracker = PriceTracker(db_path=tracker_db) if (enable_tracking and tracker_db) else None
        if not any(isinstance(h, logging.FileHandler) for h in logger.handlers):
            try:
                from avito_sdk.logging_utils import setup_logging
                setup_logging(log_file="storage/logs/avito_sdk.log")
            except Exception:
                pass

    async def search(
        self,
        query: str = "",
        region: Optional[str] = "rossiya",
        min_price: Optional[int] = None,
        max_price: Optional[int] = None,
        sort: str = "date",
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
        concurrency: int = 1,
        limit: Optional[int] = None,
        max_pages: int = 5,
    ) -> AsyncGenerator[Item, None]:
        """
        Asynchronously search Avito and stream items with two-stage sniping filters.
        Note: When using concurrency > 1 or enrich_details=True, a mobile proxy
        (proxy + proxy_change_url) is strongly recommended to prevent IP bans.
        """
        import asyncio
        from avito_sdk.filters import AdsFilter

        if limit:
            needed_pages = max(1, (limit + 29) // 30)
            if max_pages == 5 or max_pages < needed_pages:
                max_pages = needed_pages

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

        yielded_count = 0
        for page_num in range(1, max_pages + 1):
            search_filter.page = page_num
            url = build_search_url(search_filter)

            items = await self.scrape_page_items(url)
            if not items:
                break

            if limit and not has_filters:
                remaining = limit - yielded_count
                items = items[:remaining]

            candidates: List[Item] = []
            for item in items:
                if self.tracker:
                    self.tracker.check_and_update(item)
                if ads_filter.matches_preliminary(item):
                    candidates.append(item)

            enriched_in_parallel = False
            if enrich_details and concurrency > 1 and len(candidates) > 1:
                sem = asyncio.Semaphore(concurrency)

                async def _enrich(it: Item):
                    async with sem:
                        await self.enrich_item(it)

                await asyncio.gather(*(_enrich(it) for it in candidates))
                enriched_in_parallel = True

            for item in candidates:
                if enrich_details and not enriched_in_parallel:
                    await self.enrich_item(item)

                if not ads_filter.matches(item):
                    continue

                yield item
                yielded_count += 1
                if limit and yielded_count >= limit:
                    return

    async def scrape_page_items(self, url: str) -> List[Item]:
        """Fetch and extract items from a single page URL asynchronously."""
        html_text = await self.transport.fetch_html(url)
        lower_html = html_text.lower()
        if "такой страницы не существует" in lower_html or "страница не найдена" in lower_html:
            logger.warning(f"Async: Avito page not found (404 Not Found): {url}")
            return []
        if any(kw in lower_html for kw in ("проблема с ip", "доступ ограничен", "smartcaptcha")):
            raise RuntimeError(f"Async Avito security challenge/block page on {url}")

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

    async def get_item(self, item_id: int) -> Item:
        """Fetch full details for an item by ID asynchronously."""
        item = Item(id=item_id, url=build_item_web_url(item_id))
        await self.enrich_item(item)
        return item

    async def enrich_item(self, item: Item) -> Item:
        """Enrich an item with card parameters, seller, description, and views asynchronously."""
        try:
            payload = await self.transport.fetch_item_card(item.id)
            if payload:
                params = extract_params(payload)
                if params:
                    item.params = params

                if not item.seller_name:
                    item.seller_name = extract_seller_name(payload)
                if not item.seller_id:
                    item.seller_id = extract_seller_id(payload)

                desc = extract_description(payload)
                if desc:
                    item.description = desc

                from avito_sdk.client import AvitoClient
                AvitoClient._merge_images(item, extract_images(payload))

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
            logger.debug(f"Async API card fetch failed for item {item.id}: {err}")
            try:
                web_url = item.url or build_item_web_url(item.id)
                html_text = await self.transport.fetch_html(web_url)
                if not item.seller_name:
                    item.seller_name = extract_seller_name({}, html_text=html_text)
                if not item.params:
                    html_params = extract_params_from_html(html_text)
                    if html_params:
                        item.params = html_params
                if not item.description:
                    item.description = extract_description({}, html_text=html_text)
                from avito_sdk.client import AvitoClient
                AvitoClient._merge_images(item, extract_images({}, html_text=html_text))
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
                logger.warning(f"Could not enrich item {item.id} asynchronously: {html_err}")

        return item

    async def close(self) -> None:
        await self.transport.close()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
