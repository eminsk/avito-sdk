"""
Tests for high-speed Avito sniping, split title/description blacklists,
two-stage card enrichment, rich Telegram cards, multi-photo media albums,
URL date sorting, HTML/image extractors, CLI/MCP flags, and GUI persistence.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
from unittest.mock import MagicMock

import pytest

from avito_sdk import (
    AdsFilter,
    AsyncAvitoClient,
    AvitoClient,
    AvitoMCPServer,
    Item,
    PriceTracker,
    SearchFilter,
    TelegramNotifier,
    build_search_url,
    extract_images,
    load_avito_config,
    parse_keywords,
)
from avito_sdk.cli import main as cli_main
from avito_sdk.extractors import extract_items_from_soup, parse_raw_item
from avito_sdk.gui.app import (
    GUIConfig,
    build_gui_ads_filter,
    evaluate_and_process_feed_items,
)


def test_split_blacklists_whole_words_and_preliminary_filter():
    now = datetime.now(timezone.utc)
    f = AdsFilter(
        min_price=1000,
        max_price=50000,
        white_keywords="dyson; увлажнитель\nsmartmi",
        black_keywords="=акб",
        title_black_keywords="чехол, коробка",
        description_black_keywords="дефект, без торга",
        max_age=1800,
    )

    assert parse_keywords("  A ; b\n c , A ") == ["a", "b", "c"]

    # Word in title_black_keywords triggers rejection on title, even before enrichment
    bad_title = Item(id=1, title="Коробка от Dyson", price=2000, published_at=now)
    assert f.matches_preliminary(bad_title) is False
    assert f.matches(bad_title) is False

    # Same word in description does NOT trigger title_black_keywords
    ok_title_mention_in_desc = Item(
        id=2,
        title="Увлажнитель Smartmi Air",
        description="Полный комплект, оригинальная коробка сохранена",
        price=4500,
        published_at=now,
    )
    assert f.matches_preliminary(ok_title_mention_in_desc) is True
    assert f.matches(ok_title_mention_in_desc) is True

    # description_black_keywords triggers on description/params, NOT when absent
    bad_desc = Item(
        id=3,
        title="Увлажнитель Smartmi Air",
        description="Есть небольшой дефект корпуса",
        price=4500,
        published_at=now,
    )
    assert f.matches_preliminary(bad_desc) is True
    assert f.matches(bad_desc) is False

    # Title-only check ignores description_black_keywords when phrase is only in title
    title_only_phrase = Item(
        id=4,
        title="Увлажнитель Smartmi без торга",
        description="Отличное состояние",
        price=4500,
        published_at=now,
    )
    assert f.matches(title_only_phrase) is True

    # Whole-word '=акб' must NOT match 'какбы', MUST match standalone 'акб'
    false_substring = Item(
        id=5,
        title="Smartmi какбы новый",
        description="Работает отлично",
        price=4500,
        published_at=now,
    )
    assert f.matches(false_substring) is True

    exact_word_hit = Item(
        id=6,
        title="Smartmi нужен акб",
        description="Работает",
        price=4500,
        published_at=now,
    )
    assert f.matches_preliminary(exact_word_hit) is False
    assert f.matches(exact_word_hit) is False

    # Stale listing older than max_age rejected in Stage-1 preliminary check
    stale = Item(
        id=7,
        title="Smartmi новый",
        price=4500,
        published_at=now - timedelta(minutes=45),
    )
    assert f.matches_preliminary(stale) is False


def test_two_stage_enrichment_skips_unwanted_items_sync_and_async(monkeypatch, tmp_path):
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    old_ms = int((datetime.now(timezone.utc) - timedelta(hours=3)).timestamp() * 1000)

    mock_html = (
        '<html><body><script type="mime/invalid" data-mfe-state="true">'
        + json.dumps(
            {
                "result": {
                    "catalog": {
                        "items": [
                            {"id": 101, "title": "Dyson дорого", "price": 90000, "sortTimeStamp": now_ms},
                            {"id": 102, "title": "Коробка Dyson", "price": 3000, "sortTimeStamp": now_ms},
                            {"id": 103, "title": "Dyson старый", "price": 15000, "sortTimeStamp": old_ms},
                            {"id": 104, "title": "Dyson V8", "price": 15000, "sortTimeStamp": now_ms},
                            {"id": 105, "title": "Dyson V11", "price": 18000, "sortTimeStamp": now_ms},
                        ]
                    }
                }
            }
        )
        + "</script></body></html>"
    )

    def _card_for(item_id: int):
        desc = "Продаю на запчасти, не работает" if item_id == 104 else "Полный комплект, чек"
        return {
            "success": {
                "mobile": {
                    "description": desc,
                    "seller": {"name": "Частник"},
                    "params": [{"title": "Бренд", "description": "Dyson"}],
                    "galleryItems": [{"value": {"1280x960": f"https://img.avito.st/{item_id}_card.jpg"}}],
                }
            }
        }

    # Sync client two-stage check
    client = AvitoClient(tracker_db=tmp_path / "sync.db")
    enriched_ids = []
    monkeypatch.setattr(client.transport, "fetch_html", lambda url: mock_html)

    def _sync_card(item_id: int):
        enriched_ids.append(item_id)
        return _card_for(item_id)

    monkeypatch.setattr(client.transport, "fetch_item_card", _sync_card)

    res = list(
        client.search(
            "dyson",
            max_price=25000,
            max_age=1800,
            title_black_keywords=["коробка"],
            description_black_keywords=["запчасти"],
            enrich_details=True,
            max_workers=2,
            max_pages=1,
        )
    )
    assert [it.id for it in res] == [105]
    # Only items passing Stage-1 preliminary check (104, 105) triggered detail HTTP requests
    assert sorted(enriched_ids) == [104, 105]
    assert "https://img.avito.st/105_card.jpg" in res[0].images
    client.close()

    # Async client parity check
    async def _run_async():
        aclient = AsyncAvitoClient(tracker_db=tmp_path / "async.db")
        async_enriched = []

        async def _afetch(url):
            return mock_html

        async def _acard(item_id: int):
            async_enriched.append(item_id)
            return _card_for(item_id)

        monkeypatch.setattr(aclient.transport, "fetch_html", _afetch)
        monkeypatch.setattr(aclient.transport, "fetch_item_card", _acard)

        out = []
        async for it in aclient.search(
            "dyson",
            max_price=25000,
            max_age=1800,
            title_black_keywords=["коробка"],
            description_black_keywords=["запчасти"],
            enrich_details=True,
            concurrency=2,
            max_pages=1,
        ):
            out.append(it)
        await aclient.close()
        return out, async_enriched

    ares, aenriched = asyncio.run(_run_async())
    assert [it.id for it in ares] == [105]
    assert sorted(aenriched) == [104, 105]


def test_telegram_rich_format_caption_limit_and_media_group(monkeypatch):
    import requests

    notifier = TelegramNotifier(
        bot_token="123:TEST",
        chat_id="555",
        max_photos=3,
    )
    now = datetime.now(timezone.utc) - timedelta(minutes=4)
    item = Item(
        id=777111,
        title="Пылесос Dyson V12 (Оригинал) - Новый!",
        price=32000,
        old_price=36000,
        url="https://www.avito.ru/moskva/dyson_777111",
        seller_name="Алексей",
        address="Москва, м. Сокол",
        total_views=85,
        today_views=14,
        is_reserved=True,
        phone="79991112233",
        published_at=now,
        params={"Состояние": "Новое", "Бренд": "Dyson"},
        description="Очень подробное описание. " * 120,
        images=[
            "//img.avito.st/1.jpg",
            "https://img.avito.st/2.jpg",
            "https://img.avito.st/3.jpg",
            "https://img.avito.st/4.jpg",
        ],
    )

    caption = notifier.format_item(item, max_caption_len=980)
    assert "36 000" in caption
    assert "32 000" in caption
    assert "Бронь" in caption
    assert "Москва, м" in caption
    assert "4 мин назад" in caption
    assert "85" in caption
    assert "Алексей" in caption
    assert "79991112233" in caption
    assert "Dyson" in caption
    assert "Очень подробное описание" in caption
    assert notifier._visible_mdv2_length(caption) <= 980
    # Must never end with an odd dangling escape backslash
    trailing_bs = len(caption) - len(caption.rstrip("\\"))
    assert trailing_bs % 2 == 0

    calls = []

    def fake_post(url, json=None, data=None, files=None, proxies=None, timeout=None):
        calls.append({"url": url, "json": json, "data": data, "files": files})
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = lambda: None
        resp.json.return_value = {"ok": True}
        return resp

    monkeypatch.setattr(requests, "post", fake_post)
    notifier.notify(item)

    assert len(calls) == 1
    assert calls[0]["url"].endswith("/sendMediaGroup")
    media = calls[0]["json"]["media"]
    assert len(media) == 3
    assert media[0]["media"] == "https://img.avito.st/1.jpg"
    assert media[0]["parse_mode"] == "MarkdownV2"
    assert "caption" in media[0]
    assert "caption" not in media[1]


def test_url_date_sort_and_html_image_extractors():
    url = build_search_url(SearchFilter(query="dyson", region="Москва", sort="date"))
    assert "s=104" in url

    raw = parse_raw_item(
        {
            "id": 222333,
            "title": "Dyson Airwrap",
            "price": 28000,
            "sortTimeStamp": "1700000000000",
            "gallery": {"image_urls": ["//img.avito.st/a.jpg", "https://img.avito.st/a.jpg"]},
        }
    )
    assert raw is not None
    assert raw.images == ["https://img.avito.st/a.jpg"]
    assert raw.published_at is not None

    from bs4 import BeautifulSoup

    html = """
    <div data-marker="item" data-item-id="444555">
      <a data-marker="item-title" href="/moskva/tehnika/dyson_444555">Dyson Styler</a>
      <span data-marker="item-price">25 000 ₽</span>
      <span data-marker="item-location">Москва, Арбат</span>
      <div data-marker="item-description">Состояние отличное</div>
      <div data-marker="item-photo">
        <img srcset="//img.avito.st/small.jpg 200w, //img.avito.st/large.jpg 1280w" />
      </div>
    </div>
    """
    soup_items = extract_items_from_soup(BeautifulSoup(html, "html.parser"))
    assert len(soup_items) == 1
    assert soup_items[0].images == ["https://img.avito.st/large.jpg"]
    assert soup_items[0].description == "Состояние отличное"
    assert soup_items[0].location_name == "Москва"

    card_imgs = extract_images({}, html_text='<meta property="og:image" content="//img.avito.st/og.jpg">')
    assert card_imgs == ["https://img.avito.st/og.jpg"]


def test_gui_sniping_pipeline_and_persistence(tmp_path, monkeypatch):
    cfg_path = tmp_path / "gui_config.json"
    monkeypatch.setattr(GUIConfig, "CONFIG_PATH", cfg_path)

    cfg = GUIConfig()
    cfg.max_price = "20000"
    cfg.max_age_minutes = "30"
    cfg.title_black_keywords = "чехол"
    cfg.description_black_keywords = "ремонт"
    cfg.seller_blacklist = "BadSeller"
    cfg.whole_words = True
    cfg.tg_max_photos = 4
    cfg.persist_seen = True
    cfg.enrich_details = True
    cfg.save()

    loaded = GUIConfig.load()
    assert loaded.title_black_keywords == "чехол"
    assert loaded.description_black_keywords == "ремонт"
    assert loaded.seller_blacklist == "BadSeller"
    assert loaded.max_age_minutes == "30"
    assert loaded.whole_words is True
    assert loaded.tg_max_photos == 4

    ads_filter = build_gui_ads_filter(loaded)
    tracker = PriceTracker(db_path=tmp_path / "gui_prices.db")
    seen_ids = set()
    seen_prices = {}
    enriched = []

    def _fake_enrich(it: Item):
        enriched.append(it.id)
        if it.id == 2:
            it.description = "Нужен ремонт двигателя"
        elif it.id == 3:
            it.description = "Идеал, полный комплект"

    now = datetime.now(timezone.utc)
    pass1 = [Item(id=1, title="Smartmi 1", price=5000, published_at=now)]
    feed1, notify1 = evaluate_and_process_feed_items(
        pass1,
        ads_filter,
        seen_ids,
        seen_prices,
        is_url_first_pass=True,
        only_new=True,
        enrich_details=True,
        enrich_fn=_fake_enrich,
        tracker=tracker,
    )
    assert len(feed1) == 1
    assert notify1 == []
    assert enriched == []

    # Simulate restart by reloading known prices from SQLite
    known_after_restart = tracker.get_known_prices()
    assert known_after_restart == {1: 5000}

    pass2 = [
        Item(id=1, title="Smartmi 1", price=5000, published_at=now),  # already seen, same price
        Item(id=10, title="Чехол Smartmi", price=1000, published_at=now),  # rejected by title_black
        Item(id=2, title="Smartmi 2", price=6000, published_at=now),  # enriched, rejected by desc_black
        Item(id=3, title="Smartmi 3", price=7000, published_at=now),  # enriched, clean -> notify!
    ]
    feed2, notify2 = evaluate_and_process_feed_items(
        pass2,
        ads_filter,
        seen_ids,
        seen_prices,
        is_url_first_pass=False,
        only_new=True,
        enrich_details=True,
        enrich_fn=_fake_enrich,
        tracker=tracker,
    )
    assert enriched == [2, 3]
    assert [it.id for it, _drop in notify2] == [3]
    assert [it.id for it in feed2] == [3]

    # Pass 3 must NOT re-enrich item 2 (rejected by description) or item 3
    feed3, notify3 = evaluate_and_process_feed_items(
        pass2,
        ads_filter,
        seen_ids,
        seen_prices,
        is_url_first_pass=False,
        only_new=True,
        enrich_details=True,
        enrich_fn=_fake_enrich,
        tracker=tracker,
    )
    assert enriched == [2, 3]
    assert notify3 == []


def test_config_cli_and_mcp_new_sniping_options(monkeypatch, tmp_path):
    cfg_file = tmp_path / "snipe.toml"
    cfg_file.write_text(
        '[avito]\nurls = ["https://www.avito.ru/moskva?s=104"]\n'
        'keys_word_title_black_list = ["коробка"]\n'
        'keys_word_description_black_list = ["дефект"]\n'
        'whole_words = true\n'
        'tg_max_photos = 4\n',
        encoding="utf-8",
    )
    cfg = load_avito_config(cfg_file)
    assert cfg.keys_word_title_black_list == ["коробка"]
    assert cfg.keys_word_description_black_list == ["дефект"]
    assert cfg.whole_words is True
    assert cfg.tg_max_photos == 4

    # CLI search flag forwarding
    captured_kwargs = {}

    def _mock_search(self, query="", **kwargs):
        captured_kwargs["query"] = query
        captured_kwargs.update(kwargs)
        return iter([])

    monkeypatch.setattr(AvitoClient, "search", _mock_search)
    rc = cli_main(
        [
            "search",
            "dyson",
            "--max-age",
            "600",
            "--black-title",
            "чехол",
            "--black-desc",
            "дефект",
            "--whole-words",
            "--only-new",
            "--tg-photos",
            "3",
        ]
    )
    assert rc == 0
    assert captured_kwargs["max_age"] == 600
    assert captured_kwargs["title_black_keywords"] == "чехол"
    assert captured_kwargs["description_black_keywords"] == "дефект"
    assert captured_kwargs["whole_words"] is True
    assert captured_kwargs["only_new_or_changed"] is True

    # MCP schema and forwarding
    server = AvitoMCPServer()
    tools = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    search_props = next(t for t in tools if t["name"] == "avito_search")["inputSchema"]["properties"]
    assert "title_black_keywords" in search_props
    assert "description_black_keywords" in search_props
    assert "max_age" in search_props
    assert "whole_words" in search_props


def test_telegram_media_group_400_fallback_and_url_parens_escaping(monkeypatch):
    import requests

    notifier = TelegramNotifier(bot_token="123:TEST", chat_id="555", max_photos=3)
    item = Item(
        id=888999,
        title="Увлажнитель Smartmi (новый)",
        price=4900,
        url="https://www.avito.ru/moskva/smartmi_(novyy)_888999",
        description="Отличная техника " * 40,
        images=["https://img.avito.st/p1.jpg", "https://img.avito.st/p2.jpg"],
    )
    rendered = notifier.format_item(item, max_caption_len=980)
    assert "https://www.avito.ru/moskva/smartmi_(novyy\\)_888999" in rendered

    post_calls = []

    def fake_post(url, json=None, data=None, files=None, proxies=None, timeout=None):
        post_calls.append({"url": url, "json": json, "data": data, "files": files})
        resp = MagicMock()
        if json is not None:
            resp.status_code = 400
            err = requests.HTTPError("400 Bad Request: failed to get HTTP URL content")
            err.response = resp
            resp.raise_for_status.side_effect = err
        else:
            resp.status_code = 200
            resp.raise_for_status = lambda: None
            resp.json.return_value = {"ok": True}
        return resp

    def fake_get(url, headers=None, proxies=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 200
        resp.content = b"JPEGDATA"
        resp.raise_for_status = lambda: None
        return resp

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(requests, "get", fake_get)

    notifier.notify(item)
    assert len(post_calls) == 2
    assert post_calls[0]["url"].endswith("/sendMediaGroup")
    assert post_calls[0]["json"] is not None
    assert post_calls[1]["url"].endswith("/sendMediaGroup")
    assert post_calls[1]["files"] is not None
    assert "photo0" in post_calls[1]["files"]
    assert "photo1" in post_calls[1]["files"]


def test_telegram_comma_chat_ids_json_error_hides_token_and_gui_error_classifier(monkeypatch):
    import requests
    from avito_sdk.gui.app import classify_telegram_error

    n = TelegramNotifier(bot_token="123456:SECRET_TOKEN_XYZ", chat_id="111, -100222")
    assert n.chat_ids == ["111", "-100222"]

    def fake_post(url, json=None, proxies=None, timeout=None):
        resp = MagicMock()
        resp.status_code = 400
        resp.json.return_value = {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
        return resp

    monkeypatch.setattr(requests, "post", fake_post)
    with pytest.raises(requests.HTTPError) as exc_info:
        n.send_message("hello")
    err_str = str(exc_info.value)
    assert "chat not found" in err_str
    assert "SECRET_TOKEN_XYZ" not in err_str

    lbl_chat, _ = classify_telegram_error(exc_info.value, has_tg_proxy=True)
    assert "/start" in lbl_chat

    lbl_tok, _ = classify_telegram_error(RuntimeError("Telegram API 401: Unauthorized"))
    assert "401" in lbl_tok

    lbl_socks, _ = classify_telegram_error(RuntimeError("Missing dependencies for SOCKS support"), has_tg_proxy=True)
    assert "SOCKS5" in lbl_socks


def test_vps_json_config_init_config_and_monitor_once(monkeypatch, tmp_path):
    # 1. init-config creates valid TOML loadable by load_avito_config
    toml_path = tmp_path / "vps.toml"
    assert cli_main(["init-config", str(toml_path)]) == 0
    assert toml_path.exists()
    parsed_toml = load_avito_config(toml_path)
    assert parsed_toml.seed_initial is True
    assert parsed_toml.tg_max_photos == 3

    # 2. load_avito_config can read Desktop GUI's gui_config.json directly for VPS deployment
    gui_json = tmp_path / "gui_config.json"
    gui_json.write_text(
        json.dumps(
            {
                "urls": ["https://www.avito.ru/moskva/bytovaya_tehnika?q=smartmi&s=104"],
                "min_price": "1000",
                "max_price": "20000",
                "max_age_minutes": "60",
                "title_black_keywords": "чехол",
                "description_black_keywords": "дефект",
                "seller_blacklist": "Перекуп1",
                "whole_words": True,
                "tg_token": "123:TOK",
                "tg_chat_id": "101, -100202",
                "tg_max_photos": 3,
                "enrich_details": True,
                "only_new": True,
                "persist_seen": True,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    jcfg = load_avito_config(gui_json)
    assert jcfg.max_age == 3600
    assert jcfg.keys_word_title_black_list == ["чехол"]
    assert jcfg.keys_word_description_black_list == ["дефект"]
    assert jcfg.seller_black_list == ["перекуп1"]
    assert jcfg.tg_chat_id == ["101", "-100202"]
    assert jcfg.tg_max_photos == 3

    # 3. Headless client.monitor() seeds Pass 1 silently and alerts Pass 2 candidates cleanly
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    page_pass1 = [Item(id=1, title="Smartmi Base", price=5000, published_at=datetime.now(timezone.utc))]
    page_pass2 = [
        Item(id=1, title="Smartmi Base", price=5000, published_at=datetime.now(timezone.utc)),
        Item(id=2, title="Smartmi New", price=6000, published_at=datetime.now(timezone.utc)),
    ]
    calls = {"pass": 0, "enriched": [], "notified": []}

    client = AvitoClient(tracker_db=tmp_path / "vps.db", tg_token="123:TOK", tg_chat_id="101")
    monkeypatch.setattr(
        client,
        "scrape_page_items",
        lambda url: page_pass1 if calls["pass"] == 0 else page_pass2,
    )
    monkeypatch.setattr(
        client,
        "enrich_item",
        lambda it: calls["enriched"].append(it.id) or it,
    )
    monkeypatch.setattr(
        client.notifier,
        "notify",
        lambda item=None, **kw: calls["notified"].append(item.id) if item else None,
    )

    state_file = tmp_path / "monitor_state.json"
    alerted1 = client.monitor(
        urls=["https://www.avito.ru/all?q=smartmi&s=104"],
        ads_filter=AdsFilter(description_black_keywords=["дефект"]),
        seed_initial=True,
        persist_seen=True,
        enrich_details=True,
        state_path=state_file,
        once=True,
    )
    assert alerted1 == []
    assert calls["enriched"] == []
    assert calls["notified"] == []

    calls["pass"] = 1
    alerted2 = client.monitor(
        urls=["https://www.avito.ru/all?q=smartmi&s=104"],
        ads_filter=AdsFilter(description_black_keywords=["дефект"]),
        seed_initial=True,
        persist_seen=True,
        enrich_details=True,
        state_path=state_file,
        once=True,
    )
    assert [it.id for it in alerted2] == [2]
    assert calls["enriched"] == [2]
    assert calls["notified"] == [2]
    client.close()


def test_mobile_freeform_location_relative_time_old_price_and_html_meta():
    from avito_sdk.extractors import extract_location_and_date_from_html, parse_relative_ru_time

    fixed_now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    dt_mins = parse_relative_ru_time("15 минут назад", now=fixed_now)
    assert dt_mins == fixed_now - timedelta(minutes=15)
    assert parse_relative_ru_time("только что", now=fixed_now) == fixed_now
    assert parse_relative_ru_time("1 час назад", now=fixed_now) == fixed_now - timedelta(hours=1)

    raw_mobile = {
        "id": 9123456,
        "title": "Dyson V15",
        "price": {"current": "29 000 ₽"},
        "firstGalleryImage": {"1280x960": "//img.avito.st/hi_res.jpg"},
        "sellerInfo": {
            "userKey": "user_xyz",
            "logoImageAlt": "Москва, ул. Арбат, 10",
        },
        "freeForm": [
            {
                "type": "spreadContainer",
                "content": {
                    "leftChildren": [
                        {"type": "text", "content": {"id": "sellerAndRatingSellerLabel", "text": "Анна"}},
                        {"type": "text", "content": {"id": "addressLabel", "text": "Москва"}},
                        {"type": "text", "content": {"id": "sortTimeGrid", "text": "5 минут назад"}},
                        {"type": "text", "content": {"id": "oldPrice", "text": "34 000 ₽"}},
                    ]
                },
            }
        ],
    }
    parsed = parse_raw_item(raw_mobile)
    assert parsed is not None
    assert parsed.price == 29000
    assert parsed.old_price == 34000
    assert parsed.price_drop == 5000
    assert parsed.location_name == "Москва"
    assert parsed.address == "Москва, ул. Арбат, 10"
    assert parsed.seller_name == "Анна"
    assert parsed.images == ["https://img.avito.st/hi_res.jpg"]
    assert parsed.published_at is not None

    loc, addr, pub = extract_location_and_date_from_html(
        '<html><body><span data-marker="item-view/item-address">Казань, Центр</span>'
        '<span data-marker="item-view/item-date">10 минут назад</span></body></html>'
    )
    assert loc == "Казань"
    assert addr == "Казань, Центр"
    assert pub is not None


def test_telegram_and_vk_disable_emojis_and_config_wiring(monkeypatch, tmp_path):
    from avito_sdk import VKNotifier

    now = datetime.now(timezone.utc) - timedelta(minutes=7)
    item = Item(
        id=555777,
        title="Увлажнитель Smartmi Pure",
        price=12000,
        old_price=14500,
        url="https://www.avito.ru/moskva/smartmi_555777",
        seller_name="Иван",
        address="Москва, Арбат",
        total_views=42,
        today_views=7,
        is_reserved=True,
        is_promotion=True,
        phone="79990001122",
        published_at=now,
        params={"Состояние": "Отличное"},
        description="Подробное описание товара. " * 60,
    )

    clean_notifier = TelegramNotifier(
        bot_token="123:TEST",
        chat_id="555",
        show_emojis=False,
    )
    rendered = clean_notifier.format_item(item, max_caption_len=980)
    for icon in ("📍", "📝", "📌", "📋", "🕒", "👁", "📞", "🔗", "📉", "📈", "🢁"):
        assert icon not in rendered
    assert "Бронь" in rendered
    assert "Продвинуто" in rendered
    assert "Просмотры: 42" in rendered
    assert "Москва, Арбат" in rendered
    assert "Тел\\.: 79990001122" in rendered
    assert "Состояние: Отличное" in rendered
    assert "Подробное описание" in rendered
    assert clean_notifier._visible_mdv2_length(rendered) <= 980

    minimal_notifier = TelegramNotifier(
        bot_token="123:TEST",
        chat_id="555",
        include_params=False,
        include_description=False,
        show_emojis=False,
    )
    minimal_text = minimal_notifier.format_item(item)
    assert "Состояние: Отличное" not in minimal_text
    assert "Подробное описание" not in minimal_text

    vk_clean = VKNotifier(vk_token="vk_tok", user_id="123", show_emojis=False)
    vk_text = vk_clean.format_item(item, show_emojis=False)
    for icon in ("💰", "📉", "📈", "🔥", "📦", "👤", "📋", "🔗"):
        assert icon not in vk_text
    assert "Продвинуто" in vk_text
    assert "Продавец: Иван" in vk_text

    # GUIConfig persistence + JSON/TOML config loader -> AvitoClient.from_config parity
    gui_path = tmp_path / "gui_config.json"
    monkeypatch.setattr(GUIConfig, "CONFIG_PATH", gui_path)
    gcfg = GUIConfig.load()
    assert gcfg.tg_show_emojis is True
    assert gcfg.tg_include_params is True
    assert gcfg.tg_include_description is True
    gcfg.tg_token = "123:TOK"
    gcfg.tg_chat_id = "999"
    gcfg.tg_show_emojis = False
    gcfg.tg_include_params = False
    gcfg.tg_include_description = False
    gcfg.save()

    reloaded_gui = GUIConfig.load()
    assert reloaded_gui.tg_show_emojis is False
    assert reloaded_gui.tg_include_params is False
    assert reloaded_gui.tg_include_description is False

    loaded_from_gui = load_avito_config(gui_path)
    assert loaded_from_gui.tg_show_emojis is False
    assert loaded_from_gui.tg_include_params is False
    assert loaded_from_gui.tg_include_description is False

    toml_path = tmp_path / "config.toml"
    toml_path.write_text(
        '[avito]\nurls = ["https://www.avito.ru/all?s=104"]\n'
        'tg_token = "123:TOK"\ntg_chat_id = ["999"]\nvk_token = "vk"\nvk_user_id = ["1"]\n'
        'tg_show_emojis = false\ntg_include_params = false\ntg_include_description = false\n',
        encoding="utf-8",
    )
    client = AvitoClient.from_config(toml_path, tracker_db=tmp_path / "prices.db")
    assert client.notifier is not None
    assert client.notifier.show_emojis is False
    assert client.notifier.include_params is False
    assert client.notifier.include_description is False
    assert client.vk_notifier is not None
    assert client.vk_notifier.show_emojis is False
    client.close()

    # CLI flags override TOML true defaults cleanly
    toml_true = tmp_path / "config_true.toml"
    toml_true.write_text(
        '[avito]\nurls = ["https://www.avito.ru/all?s=104"]\n'
        'tg_token = "123:TOK"\ntg_chat_id = ["999"]\n',
        encoding="utf-8",
    )
    captured = {}

    class StubClient:
        def __init__(self, **kw):
            captured.update(kw)

        def monitor(self, **kw):
            return []

        def close(self):
            pass

    monkeypatch.setattr("avito_sdk.cli.AvitoClient", StubClient)
    rc = cli_main(
        ["monitor", str(toml_true), "--tg-no-emojis", "--tg-no-params", "--tg-no-description", "--once"]
    )
    assert rc == 0
    assert captured["tg_show_emojis"] is False
    assert captured["tg_include_params"] is False
    assert captured["tg_include_description"] is False

