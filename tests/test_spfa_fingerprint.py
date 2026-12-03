"""Regression tests for SPFA cookies, fingerprint preservation, static proxy retry bounds, and GUI proxy diagnostics."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
import requests

from avito_sdk.client import AvitoClient
from avito_sdk.cookies import (
    ExternalApiCookiesProvider,
    extract_cookies_bundle,
    normalize_spfa_proxy,
)
from avito_sdk.gui.app import (
    DEFAULT_PROXY_CHECK_URL,
    classify_proxy_error,
    has_masked_proxy_password,
    pick_proxy_check_url,
    resolve_gui_proxy_context,
)


def test_normalize_spfa_proxy_formats():
    assert normalize_spfa_proxy(None) is None
    assert normalize_spfa_proxy("  ") is None
    assert normalize_spfa_proxy("demo_user:SecretPass@proxy.example:8080") == "demo_user:SecretPass@proxy.example:8080"
    assert normalize_spfa_proxy("http://user:pass@1.2.3.4:8000") == "user:pass@1.2.3.4:8000"
    assert normalize_spfa_proxy("1.2.3.4:8000:user:pass") == "user:pass@1.2.3.4:8000"
    assert normalize_spfa_proxy("socks5://user:pass@1.2.3.4:1080") == "socks5://user:pass@1.2.3.4:1080"


def test_external_cookies_provider_invalidates_cache_on_proxy_change(tmp_path):
    cache_file = tmp_path / "cookies_external.json"
    cache_file.write_text(
        json.dumps(
            {
                "id": "sess_1",
                "proxy": "u1:p1@1.1.1.1:8000",
                "cookies": {"ft": "old_cookie"},
                "user_agent": "OldUA",
                "fingerprint": {"impersonate": "chrome120", "headers": {"user-agent": "OldUA"}},
                "saved_at": time.time(),
            }
        ),
        encoding="utf-8",
    )

    # Same proxy (normalized from http://...) reuses cache cleanly
    same_provider = ExternalApiCookiesProvider(
        api_key="k1",
        proxy="http://u1:p1@1.1.1.1:8000",
        storage_path=str(cache_file),
    )
    assert same_provider.last_cookies == {"ft": "old_cookie"}
    assert same_provider.last_id == "sess_1"

    # Different proxy must ignore stale IP-bound cookies
    changed_provider = ExternalApiCookiesProvider(
        api_key="k1",
        proxy="u2:p2@2.2.2.2:9000",
        storage_path=str(cache_file),
    )
    assert changed_provider.last_cookies is None
    assert changed_provider.last_id is None

    # Expired (>12h) cache must be ignored too
    cache_file.write_text(
        json.dumps(
            {
                "id": "sess_expired",
                "proxy": "u1:p1@1.1.1.1:8000",
                "cookies": {"ft": "expired_cookie"},
                "saved_at": time.time() - (13 * 3600),
            }
        ),
        encoding="utf-8",
    )
    expired_provider = ExternalApiCookiesProvider(
        api_key="k1",
        proxy="u1:p1@1.1.1.1:8000",
        storage_path=str(cache_file),
    )
    assert expired_provider.last_cookies is None


def test_external_cookies_unblock_waits_updates_and_falls_back(monkeypatch, tmp_path):
    cache_file = tmp_path / "cookies_external.json"
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    calls = []

    class DummyResp:
        def __init__(self, status_code, data=None):
            self.status_code = status_code
            self._data = data or {}
            self.text = json.dumps(self._data)

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError(f"HTTP {self.status_code}")

        def json(self):
            return self._data

    provider = ExternalApiCookiesProvider(
        api_key="key",
        proxy="u:p@1.2.3.4:8000",
        storage_path=str(cache_file),
    )
    provider.last_id = "id_1"
    provider.last_cookies = {"ft": "v1"}
    provider.user_agent = "UA_1"

    # 1. Async 202 always sleeps (even if results holds current pre-unblock snapshot)
    def post_202(url, json=None, timeout=120):
        calls.append((url, json))
        return DummyResp(202, {"success": True, "results": {"id": "id_1", "cookies": {"ft": "v1"}}})

    monkeypatch.setattr(requests, "post", post_202)
    c1, ua1 = provider.unblock_or_refresh()
    assert c1 == {"ft": "v1"}
    assert ua1 == "UA_1"
    assert sleeps == [6.0]

    # 2. Expired session (404) falls back to purchasing new cookies with normalized proxy
    def post_404_then_buy(url, json=None, timeout=120):
        calls.append((url, json))
        if "/unblock/" in url:
            return DummyResp(404, {})
        return DummyResp(
            200,
            {
                "success": True,
                "results": {
                    "id": "id_2",
                    "cookies": {"ft": "v2"},
                    "fingerprint": {
                        "impersonate": "chrome131_android",
                        "headers": {"user-agent": "Mozilla/5.0 (Linux; Android 14 Mobile)"},
                    },
                },
            },
        )

    monkeypatch.setattr(requests, "post", post_404_then_buy)
    c2, ua2 = provider.unblock_or_refresh()
    assert c2 == {"ft": "v2"}
    assert ua2 == "Mozilla/5.0 (Linux; Android 14 Mobile)"
    assert provider.last_id == "id_2"
    saved = json.loads(cache_file.read_text(encoding="utf-8"))
    assert saved["proxy"] == "u:p@1.2.3.4:8000"


def test_external_cookies_no_proxy_uses_desktop_cookies_endpoint(monkeypatch, tmp_path):
    class DummyResp:
        def __init__(self, status_code, data):
            self.status_code = status_code
            self._data = data
            self.text = ""

        def json(self):
            return self._data

    seen_urls = []

    def post_desktop(url, json=None, timeout=120):
        seen_urls.append((url, json))
        if url.endswith("/api/cookies/"):
            return DummyResp(
                200,
                {
                    "success": True,
                    "results": {
                        "id": 99,
                        "cookies": {"as": "desk_as", "_csrf": "desk_csrf"},
                        "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    },
                },
            )
        return DummyResp(400, {"success": False, "message": "proxy required"})

    monkeypatch.setattr(requests, "post", post_desktop)
    provider = ExternalApiCookiesProvider(api_key="k1", proxy=None, storage_path=str(tmp_path / "np.json"))
    cookies, ua = provider.get_cookies()
    assert seen_urls == [("https://spfa.pro/api/cookies/", {"api_key": "k1", "full_format": False})]
    assert cookies == {"as": "desk_as", "_csrf": "desk_csrf"}
    assert ua == "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"


def test_extract_cookies_bundle_flat_and_nested():
    flat = extract_cookies_bundle({"ft": "abc", "srv_id": "xyz"})
    assert flat == ({"ft": "abc", "srv_id": "xyz"}, None, None)

    nested = extract_cookies_bundle(
        {
            "cookies": {"ft": "nested_ft"},
            "user_agent": "CustomUA",
            "fingerprint": {"impersonate": "chrome120", "headers": {"accept-language": "ru"}},
            "saved_at": 123456,
        }
    )
    assert nested == (
        {"ft": "nested_ft"},
        "CustomUA",
        {"impersonate": "chrome120", "headers": {"accept-language": "ru"}},
    )


def test_transport_preserves_spfa_fingerprint_and_url(monkeypatch, tmp_path):
    fp = {
        "impersonate": "chrome120",
        "headers": {
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0.0.0 Safari/537.36",
            "sec-ch-ua-mobile": "?0",
            "accept-language": "ru-RU,ru;q=0.9",
        },
    }
    client = AvitoClient(
        proxy="http://u:p@1.2.3.4:8000",
        cookies={"ft": "spfa_tok"},
        fingerprint=fp,
        tracker_db=tmp_path / "fp.db",
    )
    assert client.transport.impersonate == "chrome120"

    captured = {}

    def fake_request(method, url, headers=None, **kwargs):
        captured["url"] = url
        captured["headers"] = headers or {}
        return SimpleNamespace(text="<html></html>", status_code=200)

    monkeypatch.setattr(client.transport, "request", fake_request)

    raw_url = "https://www.avito.ru/all/bytovaya_tehnika?q=Smartmi&s=104"
    client.transport.fetch_html(raw_url)

    # Must NOT force m.avito.ru rewrite or strip s=104 when SPFA fingerprint is active
    assert captured["url"] == raw_url
    ua_headers = {k: v for k, v in captured["headers"].items() if k.lower() == "user-agent"}
    assert len(ua_headers) == 1
    assert next(iter(ua_headers.values())) == fp["headers"]["user-agent"]
    assert captured["headers"].get("sec-ch-ua-mobile") == "?0"

    # Re-applying updated fingerprint bumps session generation and impersonate profile
    gen_before = client.transport._session_generation
    provider = ExternalApiCookiesProvider(api_key="k", storage_path=str(tmp_path / "c.json"))
    provider.last_cookies = {"ft": "new_tok"}
    provider.fingerprint = {"impersonate": "safari15_5", "headers": {"user-agent": "SafariUA"}}
    provider.user_agent = "SafariUA"
    provider.apply_to_transport(client.transport)
    assert client.transport._session_generation == gen_before + 1
    assert client.transport.impersonate == "safari15_5"
    assert client.transport.cookies["ft"] == "new_tok"


def test_scrape_url_static_proxy_does_not_repeat_outer_attempts(monkeypatch, tmp_path):
    client = AvitoClient(
        proxy="http://u:p@1.2.3.4:8000",
        proxy_change_url=None,
        tracker_db=tmp_path / "static.db",
    )
    calls = []

    def fail_page(url):
        calls.append(url)
        raise RuntimeError("HTTP request failed after 3 attempts: 403")

    monkeypatch.setattr(client, "scrape_page_items", fail_page)
    res = client.scrape_url("https://www.avito.ru/rossiya", max_pages=1)
    assert res == []
    assert len(calls) == 1


def test_gui_proxy_diagnostics_helpers():
    assert has_masked_proxy_password("demo_user:Secr**Pass@proxy.example:8080") is True
    assert has_masked_proxy_password("demo_user:RealPassword@proxy.example:8080") is False

    msg_407, color_407 = classify_proxy_error(RuntimeError("Proxy Error: 407 Proxy Authentication Required"))
    assert "407" in msg_407 and color_407 == "#ef4444"

    msg_waf, color_waf = classify_proxy_error(RuntimeError("Avito security challenge/block detected (status 403)"))
    assert "Avito" in msg_waf and "403/429 WAF" in msg_waf and color_waf == "#f59e0b"

    msg_to, color_to = classify_proxy_error(RuntimeError("Request timed out after 25s"))
    assert "Таймаут" in msg_to and color_to == "#ef4444"

    msg_conn, color_conn = classify_proxy_error(RuntimeError("Failed to connect to proxy.example port 8080"))
    assert "Ошибка подключения" in msg_conn and color_conn == "#ef4444"

    msg_direct_waf, color_dw = classify_proxy_error(
        RuntimeError("Avito security challenge/block detected (status 403)"),
        has_proxy=False,
    )
    assert "Прямой IP" in msg_direct_waf and "403/429 WAF" in msg_direct_waf and color_dw == "#f59e0b"

    msg_spfa, color_spfa = classify_proxy_error(
        RuntimeError("Socket error"),
        has_proxy=False,
        spfa_error="SPFA HTTP 403: Нет свободных прокси",
    )
    assert "spfa.pro" in msg_spfa and color_spfa == "#ef4444"


def test_sync_transport_403_preserves_cause_for_proxy_classifier(monkeypatch, tmp_path):
    from avito_sdk.http import SyncHttpTransport

    transport = SyncHttpTransport(max_retries=1)
    monkeypatch.setattr(time, "sleep", lambda _: None)

    class FakeSession:
        cookies = {}

        def request(self, **kwargs):
            return SimpleNamespace(status_code=403, text="Forbidden", raise_for_status=lambda: None)

        def close(self):
            pass

    monkeypatch.setattr(transport, "_get_thread_session", lambda: FakeSession())

    with pytest.raises(RuntimeError) as exc_info:
        transport.request("GET", "https://www.avito.ru/rossiya")

    msg, color = classify_proxy_error(exc_info.value, has_proxy=True)
    assert "403/429 WAF" in msg and color == "#f59e0b"

    msg_masked, color_masked = classify_proxy_error(
        RuntimeError("CONNECT tunnel failed, response 407"),
        has_proxy=True,
        masked_password=True,
    )
    assert "407" in msg_masked and "**" in msg_masked and color_masked == "#ef4444"

    assert pick_proxy_check_url("https://www.avito.ru/rossiya\nhttps://www.avito.ru/moskva?q=laptop") == "https://www.avito.ru/moskva?q=laptop"
    assert pick_proxy_check_url("https://www.avito.ru/rossiya") == DEFAULT_PROXY_CHECK_URL
    assert pick_proxy_check_url("") == DEFAULT_PROXY_CHECK_URL

    # Masked proxy must suppress SPFA request; valid pool fallback or unmasked proxy keeps SPFA key
    fp1, masked1, spfa1 = resolve_gui_proxy_context("demo_user:Secr**Pass@proxy.example:8080", "", "real_spfa_key")
    assert fp1 == "demo_user:Secr**Pass@proxy.example:8080"
    assert masked1 is True
    assert spfa1 is None

    fp2, masked2, spfa2 = resolve_gui_proxy_context("", "u1:p1@1.1.1.1:8000\nu2:p2@2.2.2.2:8000", "real_spfa_key")
    assert fp2 == "http://u1:p1@1.1.1.1:8000"
    assert masked2 is False
    assert spfa2 == "real_spfa_key"


def test_external_cookies_provider_enters_cooldown_on_403(monkeypatch, tmp_path):
    from avito_sdk.gui.app import compute_gui_url_pause

    class DummyResp:
        def __init__(self, status_code, message):
            self.status_code = status_code
            self._message = message
            self.text = message

        def json(self):
            return {"success": False, "message": self._message}

    post_calls = []

    def post_403(url, json=None, timeout=120):
        post_calls.append(url)
        return DummyResp(403, "No free desktop cookies")

    monkeypatch.setattr(requests, "post", post_403)
    provider = ExternalApiCookiesProvider(
        api_key="k1",
        proxy=None,
        purchase_cooldown=600,
        storage_path=str(tmp_path / "cd.json"),
    )

    with pytest.raises(RuntimeError, match="No free desktop cookies"):
        provider.get_cookies()
    assert provider.is_in_cooldown is True
    assert provider.cooldown_remaining() > 500
    assert len(post_calls) == 1

    # Subsequent calls during cooldown must NOT hit SPFA again
    with pytest.raises(RuntimeError, match="cooldown"):
        provider.get_cookies()
    with pytest.raises(RuntimeError, match="cooldown"):
        provider.unblock_or_refresh()
    assert len(post_calls) == 1

    # Direct-IP multi-URL GUI pauses should prevent bursts while pools stay fast
    assert compute_gui_url_pause(False, False, 1, False) == 0.0
    assert compute_gui_url_pause(False, False, 3, False) >= 6.0
    assert compute_gui_url_pause(False, False, 3, True) >= 14.0
    assert compute_gui_url_pause(True, False, 3, False) == 1.2


def test_extractors_unwrap_element_data_and_preserve_snippet_fields():
    from bs4 import BeautifulSoup
    from avito_sdk.extractors import extract_catalog_items, extract_embedded_state

    payload = {
        "search": {
            "screenFeed": {
                "items": [
                    {
                        "elementData": {
                            "itemSnippet": {
                                "analytics": {"itemId": 771234567},
                                "price": {"text": "4 500 ₽"},
                                "gallery": {"items": [{"image": {"640x480": "https://img.avito.ru/a.jpg"}}]},
                                "item": {
                                    "title": "Увлажнитель Smartmi Pure",
                                    "uri": "/moskva/bytovaya_tehnika/uvlazhnitel_771234567",
                                    "price": {},
                                    "gallery": [],
                                },
                            }
                        }
                    },
                    {"advBanner": {"id": "banner_1"}},
                ]
            }
        }
    }

    items = extract_catalog_items(payload)
    assert len(items) == 1
    assert items[0].id == 771234567
    assert items[0].price == 4500
    assert items[0].title == "Увлажнитель Smartmi Pure"
    assert items[0].images == ["https://img.avito.ru/a.jpg"]
    assert items[0].url.endswith("uvlazhnitel_771234567")

    import html as html_lib
    import json

    html = (
        '<html><script type="mime/invalid" data-mfe-state="true">'
        + html_lib.escape(json.dumps(payload, ensure_ascii=False))
        + "</script></html>"
    )
    embedded = extract_embedded_state(BeautifulSoup(html, "html.parser"))
    assert embedded is not None
    soup_items = extract_catalog_items(embedded)
    assert len(soup_items) == 1
    assert soup_items[0].id == 771234567
    assert soup_items[0].price == 4500


def test_spfa_provider_persists_purchase_cooldown_and_status_history(monkeypatch, tmp_path):
    class DummyResp:
        def __init__(self, status_code, data=None, cookies=None):
            self.status_code = status_code
            self._data = data or {}
            self.cookies = cookies or {}
            self.text = ""

        def json(self):
            return self._data

    post_calls = []

    def fake_post(url, json=None, timeout=120):
        post_calls.append((url, dict(json or {})))
        if url.endswith("/cookies/mobile/"):
            return DummyResp(
                200,
                {
                    "success": True,
                    "results": {
                        "id": "999111",
                        "cookies": {"ft": "base_ft", "u": "old_u"},
                        "fingerprint": {
                            "headers": {
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36"
                            }
                        },
                    },
                },
            )
        if url.endswith("/unblock/"):
            return DummyResp(202, {"success": True})
        raise AssertionError(f"Unexpected SPFA URL: {url}")

    monkeypatch.setattr(requests, "post", fake_post)
    monkeypatch.setattr(time, "sleep", lambda _: None)

    storage_file = tmp_path / "cookies_external.json"
    provider = ExternalApiCookiesProvider(
        api_key="test_spfa_key",
        proxy="user:pass@1.2.3.4:8080",
        purchase_cooldown=600,
        storage_path=str(storage_file),
    )
    cookies, ua = provider.get_cookies()
    assert cookies["ft"] == "base_ft"
    assert "Chrome/131" in (ua or "")
    assert provider.purchase_cooldown_remaining() > 500
    assert post_calls[0][1].get("mobile") is True

    # Record a 429 response with a refreshed benign cookie and transient challenge cookies
    provider.update_from_response(
        DummyResp(429, cookies={"u": "fresh_u", "_avisc": "drop_me", "pow_challenge": "drop_pow"})
    )
    assert provider.status_history == [429]
    assert provider.last_cookies["u"] == "fresh_u"
    assert "_avisc" not in provider.last_cookies
    assert "pow_challenge" not in provider.last_cookies

    # Recreating provider from disk must restore purchase_cooldown and status_history
    reloaded = ExternalApiCookiesProvider(
        api_key="test_spfa_key",
        proxy="user:pass@1.2.3.4:8080",
        purchase_cooldown=600,
        storage_path=str(storage_file),
    )
    assert reloaded.last_id == "999111"
    assert reloaded.status_history == [429]
    assert reloaded.last_cookies["u"] == "fresh_u"
    assert reloaded.purchase_cooldown_remaining() > 500

    # Even after unblock attempts, purchase_new_cookies must NOT spend money again while cooldown is active
    for _ in range(3):
        reloaded.unblock_or_refresh()
    reloaded.purchase_new_cookies()
    purchase_requests = [u for u, _ in post_calls if "/cookies" in u]
    assert len(purchase_requests) == 1


def test_transport_derives_chrome_tls_warms_up_and_invokes_spfa_handle_block(monkeypatch):
    from avito_sdk.http import AsyncHttpTransport, SyncHttpTransport, _REAL_SESSION_MARKER

    monkeypatch.setattr(time, "sleep", lambda _: None)

    chrome_fp = {
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        }
    }
    sync_t = SyncHttpTransport(fingerprint=chrome_fp, max_retries=2)
    assert sync_t.impersonate == "chrome"
    req_url, _ = sync_t._prepare_html_request("https://www.avito.ru/moskva?q=test")
    assert req_url.startswith("https://www.avito.ru/")

    ios_fp = {
        "headers": {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.4 Mobile/15E148 Safari/604.1"
        }
    }
    async_t = AsyncHttpTransport(fingerprint=ios_fp, max_retries=2)
    assert "safari" in async_t.impersonate
    mob_url, _ = async_t._prepare_html_request("https://www.avito.ru/moskva?q=test")
    assert mob_url.startswith("https://m.avito.ru/")

    # Real-session warmup fetches /favicon.ico first once, then handles 429 via cookies_provider.handle_block
    calls = []
    block_calls = []

    class RealMarkerSession:
        _avito_real_marker = _REAL_SESSION_MARKER

        def __init__(self):
            self.cookies = {}

        def request(self, method, url, **kwargs):
            calls.append(url)
            if url.endswith("/favicon.ico"):
                self.cookies["u"] = "warm_u"
                return SimpleNamespace(status_code=200, text="", cookies={"u": "warm_u"}, raise_for_status=lambda: None)
            if len([u for u in calls if not u.endswith("/favicon.ico")]) == 1:
                return SimpleNamespace(
                    status_code=429,
                    text="Доступ ограничен: проблема с IP",
                    cookies={"_avisc": "bad"},
                    raise_for_status=lambda: None,
                )
            return SimpleNamespace(status_code=200, text="<html>ok</html>", cookies={"v": "ok_v"}, raise_for_status=lambda: None)

        def close(self):
            pass

    class StubProvider:
        is_in_cooldown = False

        def handle_block(self):
            block_calls.append("handle_block")
            return {"u": "refreshed_u"}, None

        def apply_to_transport(self, transport):
            block_calls.append("apply_to_transport")
            transport.cookies["u"] = "refreshed_u"

        def update_from_response(self, resp):
            block_calls.append(f"update:{resp.status_code}")

    session = RealMarkerSession()
    t = SyncHttpTransport(cookies_provider=StubProvider(), max_retries=2)
    monkeypatch.setattr(t, "_get_thread_session", lambda: session)

    resp = t.request("GET", "https://m.avito.ru/moskva?q=smartmi")
    assert resp.status_code == 200
    assert calls[0] == "https://m.avito.ru/favicon.ico"
    assert calls.count("https://m.avito.ru/favicon.ico") == 1
    assert "handle_block" in block_calls
    assert "apply_to_transport" in block_calls
    assert t.cookies.get("v") == "ok_v"


def test_client_from_config_wires_spfa_and_monitor_applies_static_ip_backoff(monkeypatch, tmp_path):
    from avito_sdk.client import AvitoClient
    from avito_sdk.config import AvitoConfig

    monkeypatch.setattr(
        ExternalApiCookiesProvider,
        "get_cookies",
        lambda self: ({"ft": "k_ft"}, "Mozilla/5.0 Chrome/131.0.0.0"),
    )
    cfg = AvitoConfig(
        urls=["https://www.avito.ru/a", "https://www.avito.ru/b", "https://www.avito.ru/c"],
        cookies_api_key="spfa_secret_test",
        purchase_cooldown=900,
        block_threshold=4,
        output_dir=tmp_path,
    )
    client = AvitoClient.from_config(cfg, tracker_db=tmp_path / "prices.db")
    assert client.cookies_provider is not None
    assert client.cookies_provider.purchase_cooldown == 900
    assert client.transport.cookies_provider is client.cookies_provider
    assert client.transport.block_threshold == 4

    scraped = []

    def always_429(url):
        scraped.append(url)
        raise RuntimeError(f"Avito security challenge/block detected (status 429) on {url}")

    monkeypatch.setattr(client, "scrape_page_items", always_429)
    waits = []

    class FakeEvent:
        def __init__(self):
            self._stopped = False

        def is_set(self):
            return self._stopped

        def wait(self, timeout=0):
            waits.append(timeout)
            if timeout >= 60.0:
                self._stopped = True
                return True
            return False

    monkeypatch.setattr("threading.Event", FakeEvent)
    client.monitor(
        urls=cfg.urls,
        interval_sec=10,
        pause_between_links=1.0,
        once=False,
        persist_seen=False,
    )
    # Must stop current cycle after 2 WAF errors (skipping URL #3) and cool down >= 60s
    assert len(scraped) == 2
    assert any(w >= 60.0 for w in waits)

