"""
Comprehensive ad filtering engine (AdsFilter).
Supports all core rules plus split title/description blacklists and whole-word matching:
1. only_new_or_changed (viewed filter with price-drop pass-through)
2. min_price / max_price
3. black_keywords (general exclude keywords across title, description, params)
   + title_black_keywords (exclude keywords checked only in title)
   + description_black_keywords (exclude keywords checked only in description & params)
4. white_keywords (required keywords across title, description, params)
5. geo (address / location substring match)
6. seller_blacklist (seller_black_list by seller_id or seller_name)
7. max_age (maximum age in seconds from published_at)
8. ignore_reserved (ignore_reserv)
9. ignore_promotion (ignore_promotion)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Pattern, Sequence, Set, Tuple, Union

from avito_sdk.models import Item

_filter_logger = logging.getLogger("avito_sdk")


def parse_keywords(raw: Optional[Union[str, Sequence[str]]]) -> List[str]:
    """Parse keywords from a sequence or comma/semicolon/newline-delimited string."""
    if not raw:
        return []
    if isinstance(raw, str):
        tokens = re.split(r"[,;\r\n]+", raw)
    else:
        tokens = []
        for entry in raw:
            if isinstance(entry, str) and entry.strip():
                tokens.extend(re.split(r"[,;\r\n]+", entry))
    result: List[str] = []
    seen = set()
    for tok in tokens:
        cleaned = tok.strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _compile_keyword_rules(
    phrases: Sequence[str], whole_words: bool = False
) -> List[Tuple[str, Optional[Pattern[str]]]]:
    """
    Prepare keyword matchers.
    Entries prefixed with ``=`` (e.g. ``=брак``) or evaluated with ``whole_words=True``
    use Unicode word-boundary regexes so short stop-words avoid false partial hits.
    """
    rules: List[Tuple[str, Optional[Pattern[str]]]] = []
    for raw in phrases:
        term = raw.strip().lower()
        if not term:
            continue
        exact = whole_words
        if term.startswith("="):
            exact = True
            term = term[1:].strip()
        if not term:
            continue
        if exact:
            pattern = re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.UNICODE)
            rules.append((term, pattern))
        else:
            rules.append((term, None))
    return rules


def _any_rule_matches(rules: Sequence[Tuple[str, Optional[Pattern[str]]]], text: str) -> bool:
    if not rules or not text:
        return False
    for term, pattern in rules:
        if pattern is not None:
            if pattern.search(text):
                return True
        elif term in text:
            return True
    return False


class AdsFilter:
    """
    Applies configurable sniping/filtering rules to a list or stream of Avito Item objects.
    Supports two-stage filtering: ``matches_preliminary()`` before expensive detail fetches
    and ``matches()`` on the full (or enriched) item.
    """

    def __init__(
        self,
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
    ):
        self.min_price = min_price
        self.max_price = max_price
        self.white_keywords = parse_keywords(white_keywords)
        self.black_keywords = parse_keywords(black_keywords)
        self.title_black_keywords = parse_keywords(title_black_keywords)
        self.description_black_keywords = parse_keywords(description_black_keywords)
        self.seller_blacklist = set(parse_keywords(seller_blacklist))
        self.geo = geo.strip().lower() if (geo and geo.strip()) else None
        self.max_age = max_age if (max_age and max_age > 0) else None
        self.ignore_reserved = ignore_reserved
        self.ignore_promotion = ignore_promotion
        self.only_new_or_changed = only_new_or_changed
        self.whole_words = bool(whole_words)

        self._white_rules = _compile_keyword_rules(self.white_keywords, whole_words=self.whole_words)
        self._black_rules = _compile_keyword_rules(self.black_keywords, whole_words=self.whole_words)
        self._title_black_rules = _compile_keyword_rules(
            self.title_black_keywords, whole_words=self.whole_words
        )
        self._desc_black_rules = _compile_keyword_rules(
            self.description_black_keywords, whole_words=self.whole_words
        )

    def _matches_base_metadata(self, item: Item, require_geo_if_present: bool = False) -> bool:
        # 1. Viewed / price-change filter
        if self.only_new_or_changed:
            if not getattr(item, "is_new", True) and not item.has_price_changed:
                return False

        # 2. Price range
        price = item.price or 0
        if self.min_price is not None and self.min_price > 0 and price < self.min_price:
            return False
        if self.max_price is not None and self.max_price > 0 and price > self.max_price:
            return False

        # 5. Geo / Address filter
        if self.geo:
            addr_text = f"{item.address or ''} {item.location_name or ''}".strip().lower()
            if addr_text or not require_geo_if_present:
                if self.geo not in addr_text:
                    return False

        # 6. Seller blacklist (matches seller_id or seller_name)
        if self.seller_blacklist:
            sid = (item.seller_id or "").strip().lower()
            sname = (item.seller_name or "").strip().lower()
            if (sid and sid in self.seller_blacklist) or (sname and sname in self.seller_blacklist):
                return False

        # 7. Max age (in seconds)
        if self.max_age and item.published_at is not None:
            now = datetime.now(timezone.utc)
            pub = item.published_at
            if pub.tzinfo is None:
                pub = pub.replace(tzinfo=timezone.utc)
            if (now - pub) > timedelta(seconds=self.max_age):
                return False

        # 8. Ignore reserved
        if self.ignore_reserved and getattr(item, "is_reserved", False):
            return False

        # 9. Ignore promotion
        if self.ignore_promotion and getattr(item, "is_promotion", False):
            return False

        return True

    def matches_preliminary(self, item: Item) -> bool:
        """
        Fast Stage-1 check run BEFORE fetching full card details (``enrich_item``).
        Rejects items failing price, age, freshness, seller, reserved/promo, or title blacklists
        without rejecting items whose ``white_keywords`` or ``description_black_keywords`` may
        only appear in the full card description.
        """
        if not self._matches_base_metadata(item, require_geo_if_present=True):
            return False

        title_text = (item.title or "").lower()
        if title_text:
            if _any_rule_matches(self._title_black_rules, title_text):
                return False
            if _any_rule_matches(self._black_rules, title_text):
                return False

        return True

    def matches(self, item: Item) -> bool:
        """Return True if a single Item passes all configured filters."""
        if not self._matches_base_metadata(item, require_geo_if_present=False):
            return False

        title_text = (item.title or "").lower()
        params_text = " ".join(f"{k} {v}" for k, v in (item.params or {}).items())
        desc_and_params = f"{item.description or ''} {params_text}".strip().lower()
        full_text = f"{title_text} {desc_and_params}".strip()

        if _any_rule_matches(self._title_black_rules, title_text):
            return False
        if _any_rule_matches(self._desc_black_rules, desc_and_params):
            return False
        if _any_rule_matches(self._black_rules, full_text):
            return False
        if self._white_rules and not _any_rule_matches(self._white_rules, full_text):
            return False

        return True

    def apply(self, items: Iterable[Item]) -> List[Item]:
        """Filter an iterable of Item objects and return the matching list."""
        return [item for item in items if self.matches(item)]


def evaluate_and_process_feed_items(
    raw_items: Sequence[Item],
    ads_filter: AdsFilter,
    seen_ids: Set[int],
    seen_prices: Dict[int, int],
    *,
    is_url_first_pass: bool = False,
    only_new: bool = True,
    track_price_drops: bool = True,
    enrich_details: bool = False,
    enrich_fn: Optional[Callable[[Item], Any]] = None,
    tracker: Optional[Any] = None,
) -> Tuple[List[Item], List[Tuple[Item, bool]]]:
    """
    Shared two-stage sniping/monitoring pipeline for Desktop GUI and headless VPS monitor:
    1. Immediately skips unchanged seen items (or detects price drops).
    2. On initial snapshot with ``only_new=True``, seeds seen state without spamming Telegram
       or spending card enrichment requests.
    3. For new candidates / price drops: runs ``matches_preliminary()`` first, then enriches
       surviving candidates, verifies full ``matches()`` (including description blacklist),
       and queues matching items for Feed & Telegram alerts.
    """
    feed_items: List[Item] = []
    notify_pairs: List[Tuple[Item, bool]] = []

    for item in raw_items:
        is_seen = item.id in seen_ids
        is_price_drop = (
            is_seen
            and track_price_drops
            and item.price is not None
            and item.id in seen_prices
            and item.price < seen_prices[item.id]
        )
        if is_seen and not is_price_drop:
            continue

        if is_url_first_pass and only_new and not is_price_drop:
            seen_ids.add(item.id)
            if item.price is not None:
                seen_prices[item.id] = item.price
            if tracker is not None:
                try:
                    tracker.check_and_update(item)
                except Exception:
                    pass
            if ads_filter.matches(item):
                feed_items.append(item)
            continue

        if not ads_filter.matches_preliminary(item):
            continue

        if is_price_drop:
            item.old_price = seen_prices[item.id]

        if enrich_details and enrich_fn is not None:
            try:
                enrich_fn(item)
            except Exception as exc:
                _filter_logger.debug(f"Enrichment skipped for item {item.id}: {exc}")

        seen_ids.add(item.id)
        if item.price is not None:
            seen_prices[item.id] = item.price
        if tracker is not None:
            try:
                tracker.check_and_update(item)
            except Exception:
                pass

        if not ads_filter.matches(item):
            continue

        feed_items.append(item)
        notify_pairs.append((item, is_price_drop))

    return feed_items, notify_pairs
