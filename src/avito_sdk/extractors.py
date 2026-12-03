"""
Extraction logic for Avito items, parameters, descriptions, and seller details.
Combines and optimizes parser algorithms from PR #334, PR #337, and Issue #305.
"""

from __future__ import annotations

import html as html_lib
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup

from avito_sdk.models import Item


def nested_get(data: Any, *keys: str) -> Any:
    """Safely traverse nested dictionary keys."""
    current = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def safe_int(val: Any, default: int = 0) -> int:
    """
    Safely extract ASCII decimal digits (0-9) and convert to int.
    Filters out unicode superscripts (e.g. '²' in '2466²' or 'м²') that cause int() to raise ValueError.
    """
    if val is None or isinstance(val, bool):
        return default
    if isinstance(val, (int, float)):
        return int(val)
    # Only keep ASCII decimal digits '0'..'9'
    digits = "".join(ch for ch in str(val) if "0" <= ch <= "9")
    if not digits:
        return default
    try:
        return int(digits)
    except (ValueError, TypeError):
        return default



def extract_params(payload: Any) -> Dict[str, str]:
    """
    Extract item parameters and characteristics (e.g. «О помещении», авто, электроника).
    Supports:
    1. Beduin scenario: payload['success']['view']['scenario']['beduin']['main']['params']
    2. Mobile API: payload['success']['mobile']['params' / 'parameters' / 'properties']
    3. Flat dictionary / key-value lists
    """
    if not isinstance(payload, dict):
        return {}

    params_dict: Dict[str, str] = {}

    # 1. Beduin scenario widgets: success.view.scenario.beduin.main.params
    card_params = nested_get(
        payload, "success", "view", "scenario", "beduin", "main", "params"
    )
    if isinstance(card_params, dict):
        for _, widget_data in card_params.items():
            if isinstance(widget_data, dict):
                items = widget_data.get("items")
                if isinstance(items, list):
                    for item in items:
                        if isinstance(item, dict):
                            title = (
                                item.get("title")
                                or item.get("name")
                                or item.get("label")
                            )
                            desc = (
                                item.get("description")
                                or item.get("value")
                                or item.get("text")
                            )
                            if isinstance(title, str) and title.strip():
                                if desc is not None and str(desc).strip():
                                    params_dict[title.strip()] = str(desc).strip()

    # 2. Mobile API structures: success.mobile.params / parameters / properties
    mobile = nested_get(payload, "success", "mobile")
    if isinstance(mobile, dict):
        for container_key in ("params", "parameters", "properties"):
            container = mobile.get(container_key)
            if isinstance(container, list):
                for item in container:
                    if isinstance(item, dict):
                        title = (
                            item.get("title")
                            or item.get("name")
                            or item.get("label")
                        )
                        desc = (
                            item.get("description")
                            or item.get("value")
                            or item.get("text")
                        )
                        if isinstance(title, str) and title.strip():
                            if desc is not None and str(desc).strip():
                                params_dict[title.strip()] = str(desc).strip()
            elif isinstance(container, dict):
                # Unpack flat items list: e.g. parameters['flat']
                flat_list = container.get("flat")
                if isinstance(flat_list, list):
                    for item in flat_list:
                        if isinstance(item, dict):
                            title = item.get("title") or item.get("name") or item.get("label")
                            desc = item.get("description") or item.get("value") or item.get("text")
                            if isinstance(title, str) and title.strip():
                                if desc is not None and str(desc).strip():
                                    params_dict[title.strip()] = str(desc).strip()

                # Unpack grouped items: e.g. parameters['groups']
                groups_list = container.get("groups")
                if isinstance(groups_list, list):
                    for grp in groups_list:
                        if isinstance(grp, dict) and isinstance(grp.get("items"), list):
                            for item in grp["items"]:
                                if isinstance(item, dict):
                                    title = item.get("title") or item.get("name") or item.get("label")
                                    desc = item.get("description") or item.get("value") or item.get("text")
                                    if isinstance(title, str) and title.strip():
                                        if desc is not None and str(desc).strip():
                                            params_dict[title.strip()] = str(desc).strip()

                # Other scalar key-values, skipping UI metadata containers
                for k, v in container.items():
                    if k in ("flat", "groups", "expandButton", "flatTitle"):
                        continue
                    if isinstance(k, str) and k.strip() and isinstance(v, (str, int, float, bool)):
                        params_dict[k.strip()] = str(v).strip()

    return params_dict


def extract_params_from_html(html_text: str) -> Dict[str, str]:
    """Fallback extractor for item parameters from rendered HTML."""
    if not html_text:
        return {}
    soup = BeautifulSoup(html_text, "html.parser")
    params: Dict[str, str] = {}

    # Check for parameters list
    for li in soup.select('[data-marker*="item-params/item"], li[class*="params-item"]'):
        text = li.get_text(separator=":", strip=True)
        if ":" in text:
            parts = text.split(":", 1)
            k, v = parts[0].strip(), parts[1].strip()
            if k and v:
                params[k] = v

    # Check embedded JSON
    embedded_data = extract_embedded_state(soup)
    if embedded_data:
        item_data = nested_get(embedded_data, "loaderData", "data", "item")
        if isinstance(item_data, dict):
            params.update(extract_params({"success": {"mobile": item_data}}))

    return params


def extract_seller_name(payload: Any, html_text: Optional[str] = None) -> Optional[str]:
    """
    Extract seller name from API payload or HTML markup.
    Addresses Issue #333 and PR #334.
    """
    # 1. From payload
    if isinstance(payload, dict):
        seller = (
            nested_get(payload, "success", "mobile", "seller")
            or nested_get(payload, "seller")
            or nested_get(payload, "user")
        )
        if isinstance(seller, dict):
            name = seller.get("name") or seller.get("title")
            if isinstance(name, str) and name.strip():
                return name.strip()

    # 2. From HTML
    if html_text:
        soup = BeautifulSoup(html_text, "html.parser")
        for marker in (
            '[data-marker="seller-info/name"]',
            '[data-marker="seller-link/link"]',
            '[data-marker="seller-info/label"]',
            '[data-marker="seller-name"]',
        ):
            el = soup.select_one(marker)
            if el and el.get_text(strip=True):
                return el.get_text(strip=True)

        embedded_data = extract_embedded_state(soup)
        if embedded_data:
            seller = nested_get(embedded_data, "loaderData", "data", "item", "seller")
            if isinstance(seller, dict):
                name = seller.get("name")
                if isinstance(name, str) and name.strip():
                    return name.strip()

    return None


def extract_seller_id(payload_or_link: Any) -> Optional[str]:
    """Extract seller ID, user hash, or public slug from userLogo, seller info, or URL."""
    if not payload_or_link:
        return None

    if isinstance(payload_or_link, dict):
        seller = (
            nested_get(payload_or_link, "success", "mobile", "seller")
            or nested_get(payload_or_link, "success", "mobile", "sellerInfo")
            or payload_or_link.get("seller")
            or payload_or_link.get("sellerInfo")
            or payload_or_link
        )
        if isinstance(seller, dict):
            h = seller.get("userHash") or seller.get("userHashId") or seller.get("sellerId")
            if h and isinstance(h, str):
                return h.strip()
        link = (
            nested_get(payload_or_link, "userLogo", "link")
            or (seller.get("link") if isinstance(seller, dict) else None)
            or payload_or_link.get("sellerId")
        )
    else:
        link = str(payload_or_link)

    if link:
        match = re.search(r"userKey=([a-zA-Z0-9_\-]+)", str(link))
        if match:
            return match.group(1)
        match = re.search(r"/(?:brands|user)/([^/?#'\"\s]+)", str(link))
        if match:
            return match.group(1).rstrip("/")
        match = re.search(r"/(?:brands|user)/([a-zA-Z0-9_\-]+)", str(link))
        if match:
            return match.group(1)

    return None


def extract_description(payload: Any, html_text: Optional[str] = None) -> Optional[str]:
    """
    Extract full item description from API payload or HTML markup.
    Addresses Issue #305 (PR #329).
    """
    # 1. From API payload
    if isinstance(payload, dict):
        mobile = nested_get(payload, "success", "mobile")
        if isinstance(mobile, dict):
            desc = mobile.get("description")
            if isinstance(desc, str) and desc.strip():
                return desc.strip()

        # From scenario beduin description segments
        card_params = nested_get(
            payload, "success", "view", "scenario", "beduin", "main", "params"
        )
        if isinstance(card_params, dict):
            segments = nested_get(card_params, "description", "segments")
            if isinstance(segments, list):
                parts = [
                    s["text"]
                    for s in segments
                    if isinstance(s, dict) and isinstance(s.get("text"), str)
                ]
                text = "".join(parts).replace("\u2028", "\n").strip()
                if text:
                    return text

    # 2. From HTML
    if html_text:
        soup = BeautifulSoup(html_text, "html.parser")
        desc_el = soup.select_one('[data-marker="item-description/text"]')
        if desc_el:
            text = desc_el.get_text(separator="\n", strip=True)
            if text:
                return text

        desc_meta = soup.select_one('[itemprop="description"]')
        if desc_meta:
            text = desc_meta.get_text(separator="\n", strip=True)
            if text:
                return text

        embedded_data = extract_embedded_state(soup)
        if embedded_data:
            item_data = nested_get(embedded_data, "loaderData", "data", "item")
            if isinstance(item_data, dict):
                desc = item_data.get("description")
                if isinstance(desc, str) and desc.strip():
                    return desc.strip()

    return None


def extract_views(payload: Any, html_text: Optional[str] = None) -> Tuple[Optional[int], Optional[int]]:
    """Extract (total_views, today_views) from API payload or HTML."""
    total: Optional[int] = None
    today: Optional[int] = None

    def parse_count(val: Any) -> Optional[int]:
        if isinstance(val, bool) or val is None:
            return None
        res = safe_int(val, default=-1)
        return res if res >= 0 else None

    # 1. From payload
    if isinstance(payload, dict):
        mobile_views = nested_get(payload, "success", "mobile", "stats", "views")
        if isinstance(mobile_views, dict):
            total = parse_count(mobile_views.get("total"))
            today = parse_count(mobile_views.get("today"))

        if total is None or today is None:
            card_views = nested_get(
                payload, "success", "view", "scenario", "beduin", "main", "params", "metaDataAndStats", "views"
            )
            if isinstance(card_views, dict):
                if total is None:
                    total = parse_count(card_views.get("total"))
                if today is None:
                    today = parse_count(
                        card_views.get("today")
                        or card_views.get("todayViews")
                        or card_views.get("today_views")
                    )

    # 2. From HTML
    if (total is None or today is None) and html_text:
        soup = BeautifulSoup(html_text, "html.parser")
        total_el = soup.select_one('[data-marker="item-view/total-views"]')
        today_el = soup.select_one('[data-marker="item-view/today-views"]')
        if total is None and total_el:
            total = parse_count(total_el.get_text())
        if today is None and today_el:
            today = parse_count(today_el.get_text())

    return total, today


def extract_all_embedded_states(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """Extract all candidate JSON state dictionaries from HTML scripts."""
    states: List[Dict[str, Any]] = []

    # 1. MFE state scripts: script[type="mime/invalid"][data-mfe-state="true"]
    try:
        for script in soup.select('script[type="mime/invalid"][data-mfe-state="true"]'):
            txt = script.text or ""
            if "sandbox" not in txt:
                try:
                    data = json.loads(html_lib.unescape(txt))
                    if isinstance(data, dict):
                        states.append(data)
                except Exception:
                    pass
    except Exception:
        pass

    # 2. window.__initialData__ scripts
    try:
        for s in soup.find_all("script"):
            text = s.string or s.text or ""
            if "__initialData__" in text:
                m = re.search(r'__initialData__\s*=\s*(["\'])(.*?)\1;', text, re.DOTALL)
                if m:
                    raw_val = m.group(2)
                    try:
                        decoded = json.loads(f'"{raw_val}"')
                        data = json.loads(decoded) if isinstance(decoded, str) else decoded
                        if isinstance(data, dict):
                            states.append(data)
                    except Exception:
                        pass
                m2 = re.search(r'__initialData__\s*=\s*({.+?});', text, re.DOTALL)
                if m2:
                    try:
                        data = json.loads(m2.group(1))
                        if isinstance(data, dict):
                            states.append(data)
                    except Exception:
                        pass
    except Exception:
        pass

    return states


def _score_embedded_candidate(d: Dict[str, Any]) -> int:
    score = 0
    if any(d.get(k) for k in ("catalog", "items", "allItems")):
        score += 10
    res = d.get("result")
    if isinstance(res, dict):
        if any(res.get(k) for k in ("catalog", "items", "allItems")):
            score += 10
        elif "items" in str(res):
            score += 2
    search = d.get("search")
    if isinstance(search, dict):
        score += 5
        if any(search.get(k) for k in ("catalog", "items", "allItems")):
            score += 10
        screen_items = (
            nested_get(search, "screenLayout", "screenContent", "main", "params", "screenFeed", "items")
            or nested_get(search, "screenFeed", "items")
        )
        if isinstance(screen_items, list) and screen_items:
            score += 12
    screen_items_root = (
        nested_get(d, "screenLayout", "screenContent", "main", "params", "screenFeed", "items")
        or nested_get(d, "screenFeed", "items")
    )
    if isinstance(screen_items_root, list) and screen_items_root:
        score += 12
    return score


def extract_embedded_state(soup: BeautifulSoup) -> Optional[Dict[str, Any]]:
    """Extract window.__initialData__ or JSON state scripts from HTML with catalog prioritization."""
    candidates = extract_all_embedded_states(soup)
    if not candidates:
        return None

    candidates.sort(key=_score_embedded_candidate, reverse=True)
    return candidates[0]


def _pick_first_text(val: Any) -> Optional[str]:
    """Extract readable text from strings or nested Beduin text objects."""
    if isinstance(val, str):
        cleaned = val.strip()
        return cleaned if cleaned else None
    if isinstance(val, dict):
        for key in ("text", "title", "value", "string", "current", "name", "formatted", "label"):
            inner = val.get(key)
            if isinstance(inner, str) and inner.strip():
                return inner.strip()
    return None


def _normalize_image_url(url: Any) -> Optional[str]:
    """Normalize an extracted Avito image URL to an absolute HTTPS URL."""
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or cleaned.startswith("data:") or cleaned.lower().endswith(".svg"):
        return None
    if cleaned.startswith("//"):
        cleaned = f"https:{cleaned}"
    elif cleaned.startswith("http://"):
        cleaned = "https://" + cleaned[7:]
    if not cleaned.startswith("https://"):
        return None
    return cleaned


def _pick_url_from_srcset(srcset: str) -> Optional[str]:
    """Pick the highest-resolution image URL from an HTML srcset attribute."""
    if not srcset:
        return None
    best_url = None
    best_score = -1
    for part in srcset.split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        cand = _normalize_image_url(tokens[0])
        if not cand:
            continue
        score = 0
        if len(tokens) > 1:
            m = re.match(r"(\d+)", tokens[1])
            if m:
                score = int(m.group(1))
        if score >= best_score:
            best_score = score
            best_url = cand
    return best_url


def _pick_best_image_url(img_map: Dict[str, Any]) -> Optional[str]:
    if not img_map:
        return None

    def _calc_dim(k: str) -> int:
        parts = str(k).lower().split("x")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            return int(parts[0]) * int(parts[1])
        return 0

    best_key = max(img_map.keys(), key=_calc_dim)
    best = img_map.get(best_key)
    return _normalize_image_url(best)


def _collect_images_from_obj(raw: Any) -> List[str]:
    """Collect deduplicated HTTPS image URLs from catalog snippet or card JSON objects."""
    if not isinstance(raw, dict):
        return []
    images: List[str] = []
    seen = set()

    def _add(url: Any) -> None:
        norm = _normalize_image_url(url)
        if norm and norm not in seen:
            seen.add(norm)
            images.append(norm)

    gallery = raw.get("gallery")
    if isinstance(gallery, dict):
        for key in ("image_large_urls", "image_urls", "imageUrls", "images"):
            vals = gallery.get(key)
            if isinstance(vals, list):
                for entry in vals:
                    if isinstance(entry, dict):
                        _add(_pick_best_image_url(entry))
                    else:
                        _add(entry)
        for container_key in ("elements", "items"):
            entries = gallery.get(container_key)
            if isinstance(entries, list):
                for el in entries:
                    if not isinstance(el, dict):
                        continue
                    img_obj = el.get("image") if isinstance(el.get("image"), dict) else el
                    _add(_pick_best_image_url(img_obj))

    for list_key in ("galleryItems", "images", "photos", "imageUrls", "image_urls"):
        vals = raw.get(list_key)
        if not isinstance(vals, list):
            continue
        for entry in vals:
            if isinstance(entry, str):
                _add(entry)
            elif isinstance(entry, dict):
                val = entry.get("value") if isinstance(entry.get("value"), dict) else entry
                best = (
                    val.get("1280x960")
                    or val.get("678x678")
                    or val.get("640x480")
                    or val.get("372x372")
                    or _pick_best_image_url(val)
                )
                if not best:
                    for v in val.values():
                        if isinstance(v, str):
                            best = v
                            break
                _add(best)

    if not images and isinstance(raw.get("firstGalleryImage"), dict):
        _add(_pick_best_image_url(raw["firstGalleryImage"]))

    return images


def _extract_freeform_fields(raw: Any) -> Dict[str, str]:
    """Extract {content_id: text} pairs from m.avito.ru freeForm widget trees."""
    if not isinstance(raw, dict):
        return {}
    freeform = raw.get("freeForm")
    if not isinstance(freeform, list) or not freeform:
        return {}
    fields: Dict[str, str] = {}
    stack: List[Any] = list(freeform)
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            content = cur.get("content")
            if isinstance(content, dict):
                cid = content.get("id")
                txt = content.get("text")
                if isinstance(cid, str) and cid and isinstance(txt, str) and txt.strip():
                    fields[cid] = txt.strip()
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend(cur)
    return fields


def parse_relative_ru_time(text: Optional[str], now: Optional[datetime] = None) -> Optional[datetime]:
    """Parse Avito Russian relative timestamp strings (e.g. '5 минут назад', '1 час назад', 'сегодня в 14:20')."""
    if not text or not isinstance(text, str):
        return None
    low = text.strip().lower().replace("\u00a0", " ")
    if not low:
        return None
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)

    if "только что" in low or "сейчас" in low:
        return ref

    if "назад" in low:
        num_m = re.search(r"(\d+)", low)
        num = int(num_m.group(1)) if num_m else 1
        if "сек" in low:
            return ref - timedelta(seconds=num)
        if "мин" in low:
            return ref - timedelta(minutes=num)
        if "час" in low:
            return ref - timedelta(hours=num)
        if "дн" in low or "ден" in low:
            return ref - timedelta(days=num)
        if "нед" in low:
            return ref - timedelta(weeks=num)

    time_m = re.search(r"(\d{1,2}):(\d{2})", low)
    if time_m:
        hh, mm = int(time_m.group(1)), int(time_m.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            local_ref = ref.astimezone()
            if "вчера" in low:
                target_date = (local_ref - timedelta(days=1)).date()
            elif "сегодня" in low:
                target_date = local_ref.date()
            else:
                target_date = None
            if target_date is not None:
                dt_local = datetime(
                    target_date.year, target_date.month, target_date.day, hh, mm, tzinfo=local_ref.tzinfo
                )
                return dt_local.astimezone(timezone.utc)
    return None


def extract_location_and_date_from_html(
    html_text: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[datetime]]:
    """Extract (location_name, address, published_at) from rendered item HTML fallback."""
    if not html_text:
        return None, None, None
    soup = BeautifulSoup(html_text, "html.parser")

    addr_el = (
        soup.select_one('[data-marker="item-view/item-address"]')
        or soup.select_one('[itemprop="address"]')
        or soup.select_one('[class*="style-item-address"]')
    )
    address = addr_el.get_text(" ", strip=True) if addr_el else None
    loc_name = address.split(",")[0].strip() if address else None

    date_el = soup.select_one('[data-marker="item-view/item-date"]')
    pub_dt = parse_relative_ru_time(date_el.get_text(" ", strip=True)) if date_el else None
    return loc_name, address, pub_dt


def extract_images(payload: Any, html_text: Optional[str] = None) -> List[str]:
    """Extract deduplicated listing photos from mobile/card JSON payload or HTML DOM."""
    images: List[str] = []
    seen = set()

    def _add_all(urls: List[str]) -> None:
        for u in urls:
            if u not in seen:
                seen.add(u)
                images.append(u)

    if isinstance(payload, dict):
        mobile = nested_get(payload, "success", "mobile")
        if isinstance(mobile, dict):
            _add_all(_collect_images_from_obj(mobile))
        _add_all(_collect_images_from_obj(payload))

    if html_text and not images:
        soup = BeautifulSoup(html_text, "html.parser")
        for img in soup.select(
            '[data-marker="item-view/gallery"] img, '
            '[data-marker="gallery-img-frame"] img, '
            '[data-marker="item-photo"] img, '
            '[data-marker*="slider"] img'
        ):
            src = (
                _pick_url_from_srcset(img.get("srcset") or img.get("data-srcset") or "")
                or img.get("data-src")
                or img.get("src")
            )
            norm = _normalize_image_url(src)
            if norm and "avatar" not in norm.lower() and norm not in seen:
                seen.add(norm)
                images.append(norm)
        if not images:
            og = soup.select_one('meta[property="og:image"]')
            if og and og.get("content"):
                norm = _normalize_image_url(og.get("content"))
                if norm:
                    images.append(norm)
        if not images:
            embedded = extract_embedded_state(soup)
            if embedded:
                item_data = nested_get(embedded, "loaderData", "data", "item")
                if isinstance(item_data, dict):
                    _add_all(_collect_images_from_obj(item_data))

    return images


def _extract_nested_uri(obj: Any) -> Optional[str]:
    if not isinstance(obj, dict):
        return None
    for key in ("urlPath", "uri", "link", "href", "url"):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for nested_key in ("onClick", "action"):
        sub = obj.get(nested_key)
        if isinstance(sub, dict):
            found = _extract_nested_uri(sub)
            if found:
                return found
    return None


def parse_raw_item(raw: Dict[str, Any]) -> Optional[Item]:
    """Parse a single raw JSON dictionary from Avito classic or screenFeed API into an Item dataclass."""
    if not isinstance(raw, dict):
        return None

    # Unwrap Beduin v2 wrapper {"elementData": {"itemSnippet": {...}}}
    if isinstance(raw.get("elementData"), dict):
        ed = raw["elementData"]
        if isinstance(ed.get("itemSnippet"), dict):
            raw = ed
        elif ed.get("id") or ed.get("itemId") or isinstance(ed.get("item"), dict):
            raw = ed

    # Ignore advertising banners inside screenFeed
    if "advBanner" in raw and "itemSnippet" not in raw:
        return None

    # Handle Beduin screenFeed itemSnippet wrapper without clobbering non-empty snippet keys
    analytics: Dict[str, Any] = {}
    inner_item: Dict[str, Any] = {}
    if isinstance(raw.get("itemSnippet"), dict):
        snippet = raw["itemSnippet"]
        analytics = snippet.get("analytics") if isinstance(snippet.get("analytics"), dict) else {}
        inner_item = snippet.get("item") if isinstance(snippet.get("item"), dict) else {}
        merged = dict(snippet)
        merged.update({k: v for k, v in inner_item.items() if v is not None and v != "" and v != {} and v != []})
        raw = merged
    elif "value" in raw and isinstance(raw["value"], dict):
        # Handle mobile wrapper {"type": "item", "value": {...}}
        raw = raw["value"]

    url_path = _extract_nested_uri(raw) or _extract_nested_uri(inner_item) or ""

    item_id_val = (
        raw.get("id")
        or raw.get("itemId")
        or analytics.get("itemId")
        or inner_item.get("id")
    )
    if (isinstance(item_id_val, bool) or item_id_val is None) and isinstance(url_path, str):
        id_match = re.search(r"_(\d+)(?:\?|$|/)", url_path)
        if id_match:
            item_id_val = id_match.group(1)
    if isinstance(item_id_val, bool) or item_id_val is None:
        return None
    item_id = safe_int(item_id_val, default=0)
    if not item_id:
        return None

    freeform = _extract_freeform_fields(raw)
    if inner_item and not freeform:
        freeform = _extract_freeform_fields(inner_item)

    # Title & Price
    title = (
        _pick_first_text(raw.get("title"))
        or _pick_first_text(inner_item.get("title"))
        or freeform.get("titleLabelGrid")
        or _pick_first_text(raw.get("name"))
        or ""
    )
    price_detailed = raw.get("priceDetailed") or inner_item.get("priceDetailed") or {}
    raw_price = (
        raw.get("price")
        if raw.get("price") is not None
        else (inner_item.get("price") if inner_item.get("price") is not None else raw.get("priceInfo"))
    )
    price = 0
    price_str: Optional[str] = None
    old_price: Optional[int] = None
    if isinstance(price_detailed, dict) and price_detailed.get("value") is not None:
        price = safe_int(price_detailed.get("value"), default=0)
        price_str = _pick_first_text(price_detailed.get("string"))
        if price_detailed.get("previous") is not None:
            cand_old = safe_int(price_detailed.get("previous"), default=0)
            if cand_old > price > 0:
                old_price = cand_old
    elif isinstance(raw_price, (int, float, str)):
        price = safe_int(raw_price, default=0)
        if isinstance(raw_price, str) and raw_price.strip():
            price_str = raw_price.strip()
    elif isinstance(raw_price, dict):
        cur = (
            raw_price.get("value")
            or raw_price.get("current")
            or raw_price.get("text")
            or raw_price.get("string")
            or raw_price.get("formatted")
            or ""
        )
        price = safe_int(cur, default=0)
        price_str = _pick_first_text(raw_price)
        prev = raw_price.get("previous") or raw_price.get("old") or raw_price.get("oldPrice")
        if prev is not None:
            cand_old = safe_int(prev, default=0)
            if cand_old > price > 0:
                old_price = cand_old

    if old_price is None:
        raw_old = raw.get("oldPrice") or freeform.get("oldPrice")
        if raw_old is not None:
            cand_old = safe_int(raw_old, default=0)
            if cand_old > price > 0:
                old_price = cand_old

    # URL path (desktop urlPath or mobile uri) exactly as in parser_avito
    url_path_clean = url_path.split("?")[0].strip() if isinstance(url_path, str) else ""
    if url_path_clean.startswith("http://") or url_path_clean.startswith("https://"):
        full_url = url_path_clean
    elif url_path_clean:
        clean = url_path_clean.lstrip("/")
        full_url = f"https://www.avito.ru/{clean}"
    else:
        full_url = f"https://www.avito.ru/{item_id}"

    # Seller info early reference (also carries logoImageAlt address on m.avito.ru)
    seller_info = raw.get("sellerInfo") or raw.get("seller") or {}

    # Category & Location
    cat = raw.get("category") or {}
    cat_name = cat.get("name") if isinstance(cat, dict) else None
    cat_id = (
        (cat.get("id") if isinstance(cat, dict) else None)
        or raw.get("categoryId")
        or analytics.get("categoryId")
    )

    loc = raw.get("location") or {}
    loc_name = loc.get("name") if isinstance(loc, dict) else None

    addr = raw.get("addressDetailed") or raw.get("geo") or {}
    formatted_addr = (
        addr.get("formattedAddress")
        or addr.get("locationName")
        or (addr.get("name") if isinstance(addr, dict) else None)
        if isinstance(addr, dict)
        else (str(addr).strip() if isinstance(addr, str) and addr.strip() else None)
    )
    if not formatted_addr and isinstance(seller_info, dict):
        logo_alt = seller_info.get("logoImageAlt")
        if isinstance(logo_alt, str) and logo_alt.strip():
            formatted_addr = logo_alt.strip()
    if not formatted_addr and freeform.get("addressLabel"):
        formatted_addr = freeform["addressLabel"]
    if not loc_name:
        if freeform.get("addressLabel"):
            loc_name = freeform["addressLabel"].split(",")[0].strip()
        elif formatted_addr:
            loc_name = str(formatted_addr).split(",")[0].strip()

    # Images (desktop gallery/images, mobile galleryItems, or Beduin gallery.elements)
    images: List[str] = _collect_images_from_obj(raw)
    if not images and inner_item:
        images = _collect_images_from_obj(inner_item)
    gallery = raw.get("gallery") or {}

    # Fallback title to description if title wasn't populated separately in screenFeed
    description = raw.get("description") or inner_item.get("description")
    if not title and isinstance(description, str) and description.strip():
        title = description.strip().splitlines()[0][:120]

    # Promotion & Reserve detection
    is_promo = bool(raw.get("isPromotion", False))
    iva = raw.get("iva")
    if not is_promo and isinstance(iva, dict):
        date_steps = iva.get("DateInfoStep") or []
        for step in date_steps:
            payload = getattr(step, "payload", None) or (step.get("payload") if isinstance(step, dict) else None)
            if isinstance(payload, dict):
                vas = payload.get("vas") or []
                if any(isinstance(v, dict) and v.get("title") == "Продвинуто" for v in vas):
                    is_promo = True
                    break

    is_reserved = bool(raw.get("isReserved", False))
    contacts = raw.get("contacts")
    has_phone = bool(contacts.get("phone")) if isinstance(contacts, dict) else False

    # Seller ID & Name (desktop or mobile sellerInfo / freeForm)
    seller_name = (
        raw.get("sellerName")
        or (seller_info.get("name") or seller_info.get("displayName") if isinstance(seller_info, dict) else None)
        or freeform.get("sellerAndRatingSellerLabel")
        or freeform.get("sellerName")
    )
    seller_id = extract_seller_id(raw) or (
        str(seller_info.get("userKey")) if isinstance(seller_info, dict) and seller_info.get("userKey") else None
    )

    # Timestamp (supports sortTimeStamp ms/sec or relative Russian sortTimeGrid)
    sort_ts = raw.get("sortTimeStamp") or inner_item.get("sortTimeStamp") or raw.get("time")
    pub_dt = None
    if isinstance(sort_ts, str) and sort_ts.strip().isdigit():
        sort_ts = int(sort_ts.strip())
    if isinstance(sort_ts, (int, float)) and sort_ts > 0:
        try:
            sec_ts = sort_ts / 1000.0 if sort_ts > 10_000_000_000 else float(sort_ts)
            pub_dt = datetime.fromtimestamp(sec_ts, tz=timezone.utc)
        except Exception:
            pass
    if pub_dt is None:
        pub_dt = parse_relative_ru_time(
            freeform.get("sortTimeGrid") or raw.get("timeLabel") or raw.get("date")
        )

    return Item(
        id=item_id,
        title=title,
        price=price,
        old_price=old_price,
        price_string=price_str,
        seller_id=seller_id,
        seller_name=seller_name,
        url=full_url,
        description=description,
        params=raw.get("params") or {},
        category_name=cat_name,
        category_id=cat_id if isinstance(cat_id, int) else None,
        location_name=loc_name,
        address=formatted_addr,
        coords=raw.get("coords") if isinstance(raw.get("coords"), dict) else None,
        images=images,
        images_count=len(images) or (gallery.get("imagesCount") if isinstance(gallery, dict) else 0),
        is_promotion=is_promo,
        is_reserved=is_reserved,
        phone=raw.get("phone"),
        has_phone=has_phone,
        published_at=pub_dt,
        raw_data=raw,
    )


def extract_catalog_items(payload: Any) -> List[Item]:
    """Extract a list of Item models from search / catalog JSON response."""
    if not isinstance(payload, dict):
        return []

    result = payload.get("result")
    search_cand = payload.get("search")
    candidates = [
        payload.get("catalog"),
        result.get("catalog") if isinstance(result, dict) else None,
        search_cand.get("catalog") if isinstance(search_cand, dict) else None,
        search_cand.get("screenFeed") if isinstance(search_cand, dict) else None,
        result.get("screenFeed") if isinstance(result, dict) else None,
        payload.get("screenFeed"),
        nested_get(search_cand, "screenLayout", "screenContent", "main", "params", "screenFeed"),
        nested_get(result, "screenLayout", "screenContent", "main", "params", "screenFeed"),
        nested_get(payload, "screenLayout", "screenContent", "main", "params", "screenFeed"),
        search_cand,
        result,
        payload,
    ]

    for cand in candidates:
        if not isinstance(cand, dict):
            continue
        raw_entries: List[Any] = []
        if isinstance(cand.get("items"), list) and cand["items"]:
            raw_entries = cand["items"]
        elif isinstance(cand.get("allItems"), dict) and cand["allItems"]:
            raw_entries = list(cand["allItems"].values())
        elif isinstance(cand.get("allItems"), list) and cand["allItems"]:
            raw_entries = cand["allItems"]

        if raw_entries:
            parsed = [item for raw in raw_entries if isinstance(raw, dict) and (item := parse_raw_item(raw)) is not None]
            if parsed:
                return parsed

    return []


def extract_items_from_soup(soup: BeautifulSoup) -> List[Item]:
    """Extract listing items from HTML DOM cards across classic and serpGridFeed layouts."""
    items: List[Item] = []
    seen_ids = set()
    candidates = soup.select('[data-marker="item"], div[data-item-id]')
    if not candidates:
        for title_el in soup.select('a[data-marker="snippetTitle"], a[data-marker="item-title"]'):
            parent = title_el.find_parent(
                lambda tag: tag.name in ("div", "article", "li")
                and (
                    tag.get("data-item-id")
                    or tag.select_one(
                        '[data-marker="snippetPrice"], [data-marker="snippetPriceValue"], [data-marker="item-price"]'
                    )
                )
            )
            candidates.append(parent or title_el)

    for el in candidates:
        item_id_str = el.get("data-item-id") or el.get("id")
        if not item_id_str:
            href_el = el if el.name == "a" else el.select_one('a[href*="_"]')
            href_val = href_el.get("href", "") if href_el else ""
            m = re.search(r"_(\d+)(?:\?|$|/)", href_val)
            if m:
                item_id_str = m.group(1)
        if not item_id_str:
            continue
        item_id = safe_int(item_id_str, default=0)
        if not item_id or item_id in seen_ids:
            continue
        seen_ids.add(item_id)

        title_el = (
            el
            if el.name == "a" and el.get("data-marker") in ("item-title", "snippetTitle")
            else (el.select_one('[data-marker="item-title"], [data-marker="snippetTitle"]') or el.select_one("h3"))
        )
        title = title_el.get_text(strip=True) if title_el else ""

        price_el = (
            el.select_one(
                '[data-marker="item-price"], [data-marker="snippetPrice"], [data-marker="snippetPriceValue"]'
            )
            or el.select_one('[itemprop="price"]')
        )
        price = safe_int(price_el.get_text(), default=0) if price_el else 0

        url_el = (
            el
            if el.name == "a"
            else (el.select_one('a[data-marker="item-title"], a[data-marker="snippetTitle"]') or el.select_one('a[itemprop="url"]'))
        )
        link = url_el.get("href") if url_el else ""
        if link:
            if link.startswith("/"):
                link = f"https://www.avito.ru{link}"
            elif not link.startswith("http"):
                link = f"https://www.avito.ru/{link}"
            elif link.startswith("https://m.avito.ru/"):
                link = link.replace("https://m.avito.ru/", "https://www.avito.ru/")
            elif link.startswith("http://m.avito.ru/"):
                link = link.replace("http://m.avito.ru/", "https://www.avito.ru/")
        else:
            link = f"https://www.avito.ru/item_{item_id}"

        seller_name = extract_seller_name({}, html_text=str(el))
        card_images: List[str] = []
        seen_card_imgs = set()
        for img in el.select('[data-marker*="slider"] img, [data-marker*="photo"] img, img'):
            src = (
                _pick_url_from_srcset(img.get("srcset") or img.get("data-srcset") or "")
                or img.get("data-src")
                or img.get("src")
            )
            norm = _normalize_image_url(src)
            if norm and "avatar" not in norm.lower() and norm not in seen_card_imgs:
                seen_card_imgs.add(norm)
                card_images.append(norm)

        desc_el = el.select_one('[data-marker="item-description"], meta[itemprop="description"]')
        card_desc = None
        if desc_el:
            card_desc = (desc_el.get("content") if desc_el.name == "meta" else desc_el.get_text(" ", strip=True)) or None

        loc_el = el.select_one('[data-marker="item-location"], [data-marker="snippetLocation"], [data-marker="item-address"]')
        card_loc = loc_el.get_text(" ", strip=True) if loc_el else None

        items.append(
            Item(
                id=item_id,
                title=title,
                price=price,
                url=link,
                seller_name=seller_name,
                description=card_desc,
                location_name=card_loc.split(",")[0].strip() if card_loc else None,
                address=card_loc,
                images=card_images,
                images_count=len(card_images),
            )
        )

    return items

