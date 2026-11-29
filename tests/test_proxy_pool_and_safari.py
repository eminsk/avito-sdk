"""
Regression tests for:
1. Native curl_cffi Safari iOS TLS impersonation & header preservation (no UA/Accept-Language clobbering)
2. ProxyPool per-proxy pacing, LRU load balancing, exponential WAF cooldown, and failover retry
3. Sync/Async transport failover across proxies on 403/429/439 and socket errors
4. End-to-end wiring of proxy_notifier / tg_proxy and proxy pools across Config, Client, CLI, MCP, Bot, and GUI
"""

from __future__ import annotations

import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import avito_sdk.http as http_mod
from avito_sdk import (
    AsyncAvitoClient,
    AvitoClient,
    AvitoMCPServer,
    AvitoTelegramBot,
    ProxyPool,
    SAFARI_IOS_PROFILES,
    load_avito_config,
    parse_proxy_list,
)
from avito_sdk.cli import main as cli_main
from avito_sdk.gui.app import GUIConfig, classify_proxy_error
from avito_sdk.http import (
    AsyncHttpTransport,
    SyncHttpTransport,
    build_native_impersonate_headers,
    is_safari_impersonate,
)


def test_safari_ios_profiles_and_native_headers(monkeypatch):
    assert len(SAFARI_IOS_PROFILES) >= 1
    assert all(is_safari_impersonate(p) for p in SAFARI_IOS_PROFILES)

    # Default transport uses stable Safari iOS 18.x profile automatically
    t = SyncHttpTransport()
    assert is_safari_impersonate(t.impersonate)
    if "safari184_ios" in SAFARI_IOS_PROFILES and "safari180_ios" in SAFARI_IOS_PROFILES:
        assert t.impersonate in ("safari184_ios", "safari180_ios")
        other = http_mod.pick_safari_ios_impersonate(exclude=t.impersonate)
        assert other in ("safari184_ios", "safari180_ios") and other != t.impersonate

    # Explicit impersonate override is still respected
    t_chrome = SyncHttpTransport(impersonate="chrome")
    assert t_chrome.impersonate == "chrome"

    # Native headers omit User-Agent, sec-ch-ua*, and Accept-Language
    html_headers = build_native_impersonate_headers(accept_html=True)
    assert html_headers == {"referer": "https://m.avito.ru/"}
    assert "user-agent" not in {k.lower() for k in html_headers}
    assert "accept-language" not in {k.lower() for k in html_headers}

    api_headers = build_native_impersonate_headers(accept_html=False)
    assert api_headers["referer"] == "https://m.avito.ru/"
    assert "application/json" in api_headers["accept"]
    assert "user-agent" not in {k.lower() for k in api_headers}
    assert "accept-language" not in {k.lower() for k in api_headers}

    # Verify fetch_html and fetch_item_card pass native minimal headers when curl_cffi is available
    captured = []

    def fake_request(method, url, headers=None, **kwargs):
        captured.append((url, headers or {}))
        return SimpleNamespace(status_code=200, text="<html></html>", json=lambda: {"ok": True})

    monkeypatch.setattr(http_mod, "CURL_CFFI_AVAILABLE", True)
    monkeypatch.setattr(t, "request", fake_request)

    t.fetch_html("https://www.avito.ru/moskva/noutbuki?s=104&cd=1")
    html_url, sent_html_headers = captured[-1]
    assert html_url == "https://m.avito.ru/moskva/noutbuki"
    assert sent_html_headers == {"referer": "https://m.avito.ru/"}

    t.fetch_item_card(123456)
    card_url, sent_card_headers = captured[-1]
    assert card_url == "https://m.avito.ru/api/1/card/items/123456"
    assert sent_card_headers == {
        "accept": "application/json, text/plain, */*",
        "referer": "https://m.avito.ru/",
    }

    # When curl_cffi is unavailable, fallback sends explicit Safari iOS headers
    monkeypatch.setattr(http_mod, "CURL_CFFI_AVAILABLE", False)
    t.fetch_html("https://www.avito.ru/moskva/noutbuki")
    _, fallback_headers = captured[-1]
    assert "iPhone" in fallback_headers["user-agent"] or "iPad" in fallback_headers["user-agent"]
    assert "sec-ch-ua" not in fallback_headers


def test_parse_proxy_list_formats_and_file(tmp_path):
    proxy_file = tmp_path / "proxies.txt"
    proxy_file.write_text(
        "# server proxies\n"
        "u1:p1@10.0.0.1:8000\n"
        "10.0.0.2:8001@u2:p2\n"
        "10.0.0.3:8002:u3:p3\n"
        "u4:p4:10.0.0.4:8003\n"
        "socks5://u5:p5@10.0.0.5:1080\n"
        "u1:p1@10.0.0.1:8000\n",
        encoding="utf-8",
    )

    parsed_from_file = parse_proxy_list(proxy_file)
    assert parsed_from_file == [
        "http://u1:p1@10.0.0.1:8000",
        "http://u2:p2@10.0.0.2:8001",
        "http://u3:p3@10.0.0.3:8002",
        "http://u4:p4@10.0.0.4:8003",
        "socks5://u5:p5@10.0.0.5:1080",
    ]

    parsed_inline = parse_proxy_list("u1:p1@1.1.1.1:8000, u2:p2@2.2.2.2:8000")
    assert parsed_inline == [
        "http://u1:p1@1.1.1.1:8000",
        "http://u2:p2@2.2.2.2:8000",
    ]


def test_proxy_pool_lru_pacing_and_exponential_cooldown(monkeypatch):
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    pool = ProxyPool(
        proxies=["http://u:p@1.1.1.1:8000", "http://u:p@2.2.2.2:8000", "http://u:p@3.3.3.3:8000"],
        cooldown_seconds=60.0,
        max_cooldown_seconds=300.0,
        jitter_range=(0.0, 0.0),
    )
    assert pool.min_interval == 4.0
    assert pool.healthy_count() == 3

    # First 3 acquisitions distribute evenly across all 3 proxies without sleeping
    picked = [pool.acquire_sync().url for _ in range(3)]
    assert set(picked) == {
        "http://u:p@1.1.1.1:8000",
        "http://u:p@2.2.2.2:8000",
        "http://u:p@3.3.3.3:8000",
    }
    assert sleeps == []

    # Concurrent threads reserve distinct slots without colliding
    pool2 = ProxyPool(
        proxies=[f"http://u:p@10.0.0.{i}:8000" for i in range(1, 6)],
        min_interval=4.0,
        jitter_range=(0.0, 0.0),
    )
    with ThreadPoolExecutor(max_workers=5) as ex:
        urls = list(ex.map(lambda _: pool2.acquire_sync().url, range(5)))
    assert len(set(urls)) == 5
    assert sleeps == []

    # Cooldown skips blocked proxy and escalates exponentially
    slot1 = pool.slots[0]
    cd1 = pool.mark_blocked(slot1, reason="WAF 429")
    assert cd1 == 60.0
    assert pool.healthy_count() == 2
    next_slot = pool.acquire_sync()
    assert next_slot.url != slot1.url

    cd2 = pool.mark_blocked(slot1, reason="WAF 439")
    assert cd2 == 120.0
    pool.mark_success(slot1)
    assert slot1.consecutive_failures == 0
    assert slot1.is_healthy()


def test_sync_transport_proxy_pool_failover_on_waf(monkeypatch):
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda sec: sleeps.append(sec))

    transport = SyncHttpTransport(
        proxies=[
            "http://u:p@10.0.0.1:8000",
            "http://u:p@10.0.0.2:8000",
            "http://u:p@10.0.0.3:8000",
        ],
        proxy_min_interval=0.0,
        proxy_cooldown=60.0,
        max_retries=3,
    )
    assert transport.has_proxy_pool is True

    used_proxies = []

    def fake_create_session(proxy=None, impersonate=None):
        sess = MagicMock()
        sess.cookies = {}

        def req(**kwargs):
            used_proxies.append(proxy)
            if proxy == "http://u:p@10.0.0.1:8000":
                return SimpleNamespace(status_code=439, text="WAF 439", raise_for_status=lambda: None)
            if proxy == "http://u:p@10.0.0.2:8000":
                return SimpleNamespace(status_code=429, text="Too Many Requests", raise_for_status=lambda: None)
            return SimpleNamespace(status_code=200, text="<html>OK</html>", raise_for_status=lambda: None)

        sess.request = req
        return sess

    monkeypatch.setattr(transport, "_create_session", fake_create_session)

    resp = transport.request("GET", "https://m.avito.ru/moskva")
    assert resp.status_code == 200
    assert len(used_proxies) == 3
    assert len(set(used_proxies)) == 3
    assert transport.proxy_pool.healthy_count() == 1
    assert sleeps == []
    transport.close()


def test_sync_transport_proxy_pool_all_blocked_preserves_waf_cause(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda sec: None)

    transport = SyncHttpTransport(
        proxies=["http://u:p@10.0.0.1:8000", "http://u:p@10.0.0.2:8000"],
        proxy_min_interval=0.0,
        proxy_cooldown=60.0,
        max_retries=5,
    )

    def fake_create_session(proxy=None, impersonate=None):
        sess = MagicMock()
        sess.cookies = {}
        sess.request = lambda **kwargs: SimpleNamespace(
            status_code=429, text="Rate limit", raise_for_status=lambda: None
        )
        return sess

    monkeypatch.setattr(transport, "_create_session", fake_create_session)

    with pytest.raises(RuntimeError) as exc_info:
        transport.request("GET", "https://m.avito.ru/moskva")

    msg, color = classify_proxy_error(exc_info.value, has_proxy=True)
    assert "403/429 WAF" in msg and color == "#f59e0b"
    transport.close()


def test_async_transport_proxy_pool_failover_on_waf(monkeypatch):
    async def _run():
        transport = AsyncHttpTransport(
            proxies=["http://u:p@10.0.0.1:8000", "http://u:p@10.0.0.2:8000"],
            proxy_min_interval=0.0,
            proxy_cooldown=60.0,
            max_retries=2,
        )
        used = []

        def fake_create_async_session(proxy=None, impersonate=None):
            sess = MagicMock()
            sess.cookies = {}

            async def req(**kwargs):
                used.append(proxy)
                if len(used) == 1:
                    return SimpleNamespace(status_code=439, text="WAF 439", raise_for_status=lambda: None)
                return SimpleNamespace(status_code=200, text="<html>OK</html>", raise_for_status=lambda: None)

            async def close():
                pass

            sess.request = req
            sess.close = close
            return sess

        monkeypatch.setattr(transport, "_create_async_session", fake_create_async_session)

        resp = await transport.request("GET", "https://m.avito.ru/moskva")
        assert resp.status_code == 200
        assert len(used) == 2
        assert len(set(used)) == 2
        assert transport.proxy_pool.healthy_count() == 1
        await transport.close()

    asyncio.run(_run())


def test_config_from_config_wires_proxy_notifier_and_pool(tmp_path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(
        '[avito]\n'
        'urls = ["https://www.avito.ru/moskva/noutbuki"]\n'
        'proxies = ["u1:p1@1.1.1.1:8000", "u2:p2@2.2.2.2:8000", "u3:p3@3.3.3.3:8000"]\n'
        'proxy_min_interval = 4.5\n'
        'proxy_cooldown = 90\n'
        'impersonate = "safari180_ios"\n'
        'tg_token = "123:TG_TOKEN"\n'
        'tg_chat_id = ["999888"]\n'
        'proxy_notifier = "socks5://tguser:tgpass@9.9.9.9:1080"\n',
        encoding="utf-8",
    )

    cfg = load_avito_config(cfg_file)
    assert len(cfg.proxies) == 3
    assert cfg.proxy_min_interval == 4.5
    assert cfg.proxy_cooldown == 90.0
    assert cfg.impersonate == "safari180_ios"
    assert cfg.proxy_notifier == "socks5://tguser:tgpass@9.9.9.9:1080"

    client = AvitoClient.from_config(cfg_file, tracker_db=tmp_path / "prices.db")
    assert client.transport.has_proxy_pool is True
    assert len(client.transport.proxy_pool) == 3
    assert client.transport.proxy_pool.min_interval == 4.5
    assert client.transport.proxy_pool.cooldown_seconds == 90.0
    assert client.transport.impersonate == "safari180_ios"
    assert client.sanitize_workers(10) == 3
    assert client.notifier is not None
    assert client.notifier.proxies == {
        "http": "socks5://tguser:tgpass@9.9.9.9:1080",
        "https": "socks5://tguser:tgpass@9.9.9.9:1080",
    }
    client.close()


def test_cli_mcp_bot_async_and_gui_pool_tg_proxy_wiring(monkeypatch, tmp_path):
    # 1. MCP Server wiring (proxies + tg_proxy)
    mcp_srv = AvitoMCPServer(
        proxies=["u1:p1@1.1.1.1:8000", "u2:p2@2.2.2.2:8000"],
        tg_token="123:TOK",
        tg_chat_id="555",
        tg_proxy="socks5://tg:p@8.8.8.8:1080",
        tracker_db=str(tmp_path / "mcp.db"),
    )
    assert mcp_srv.client.transport.has_proxy_pool is True
    assert mcp_srv.client.notifier.proxies == {
        "http": "socks5://tg:p@8.8.8.8:1080",
        "https": "socks5://tg:p@8.8.8.8:1080",
    }
    mcp_srv.client.close()

    # 2. AsyncAvitoClient accepts proxies & impersonate
    ac = AsyncAvitoClient(
        proxies=["u1:p1@1.1.1.1:8000", "u2:p2@2.2.2.2:8000"],
        tracker_db=None,
        enable_tracking=False,
    )
    assert ac.transport.has_proxy_pool is True
    assert is_safari_impersonate(ac.transport.impersonate)

    # 3. AvitoTelegramBot wires tg_proxy and proxies
    bot = AvitoTelegramBot(
        bot_token="123:BOT",
        proxies="u1:p1@1.1.1.1:8000\nu2:p2@2.2.2.2:8000",
        tg_proxy="socks5://tg:p@8.8.8.8:1080",
    )
    assert bot._tg_proxies == {
        "http": "socks5://tg:p@8.8.8.8:1080",
        "https": "socks5://tg:p@8.8.8.8:1080",
    }
    assert bot._make_notifier("111").proxies == bot._tg_proxies

    # 4. CLI search passes --proxies and --tg-proxy
    captured_clients = []
    orig_init = AvitoClient.__init__

    def spy_init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        captured_clients.append(self)

    monkeypatch.setattr(AvitoClient, "__init__", spy_init)
    monkeypatch.setattr(AvitoClient, "search", lambda self, *a, **kw: iter([]))

    rc = cli_main([
        "search",
        "thinkpad",
        "--proxies", "u1:p1@1.1.1.1:8000,u2:p2@2.2.2.2:8000",
        "--tg-token", "123:TOK",
        "--tg-chat-id", "777",
        "--tg-proxy", "http://tg:pass@7.7.7.7:8080",
    ])
    assert rc == 0
    assert len(captured_clients) == 1
    assert captured_clients[0].transport.has_proxy_pool is True
    assert captured_clients[0].notifier.proxies == {
        "http": "http://tg:pass@7.7.7.7:8080",
        "https": "http://tg:pass@7.7.7.7:8080",
    }
    captured_clients[0].close()

    # 5. GUIConfig persists proxies_text cleanly
    gui_cfg_file = tmp_path / "gui_config.json"
    monkeypatch.setattr(GUIConfig, "CONFIG_PATH", gui_cfg_file)
    gcfg = GUIConfig.load()
    gcfg.proxies_text = "u1:p1@1.1.1.1:8000\nu2:p2@2.2.2.2:8000"
    gcfg.save()
    reloaded = GUIConfig.load()
    assert reloaded.proxies_text == "u1:p1@1.1.1.1:8000\nu2:p2@2.2.2.2:8000"


def test_telegram_bot_v049_commands_and_progress(monkeypatch):
    from avito_sdk.telegram import TelegramNotifier

    sent = []
    edited = []
    monkeypatch.setattr(
        TelegramNotifier,
        "send_message",
        lambda self, text, **kw: sent.append(text) or {c: 101 for c in self.chat_ids},
    )
    monkeypatch.setattr(
        TelegramNotifier,
        "edit_message",
        lambda self, cid, mid, text, **kw: edited.append(text),
    )

    # Progress cards render ProxyPool and direct Safari TLS cleanly without leaking raw proxies
    notifier = TelegramNotifier(bot_token="123:TOK", chat_id="777")
    pids = notifier.start_progress("thinkpad", total=10, use_mobile_proxy=True, workers=3, proxy_pool_size=4)
    assert "ProxyPool (4 IP" in sent[-1]
    notifier.finish_progress(pids, "thinkpad", total_found=10, use_mobile_proxy=False, workers=1, proxy_pool_size=0)
    assert "Safari iOS TLS" in edited[-1]

    # AvitoTelegramBot /proxies, /tg_proxy, /proxy off, /help, /code commands
    bot = AvitoTelegramBot(bot_token="123:BOT")
    bot.handle_update({"message": {"chat": {"id": 777}, "text": "/proxies u1:p1@1.1.1.1:8000, u2:p2@2.2.2.2:8000"}})
    assert len(bot._pool_urls()) == 2
    assert "ProxyPool" in sent[-1]
    assert "p1" not in sent[-1] and "p2" not in sent[-1]

    bot.handle_update({"message": {"chat": {"id": 777}, "text": "/tg_proxy socks5://tg:secret@9.9.9.9:1080"}})
    assert bot.tg_proxy == "socks5://tg:secret@9.9.9.9:1080"
    assert bot._tg_proxies["https"] == "socks5://tg:secret@9.9.9.9:1080"
    assert "secret" not in sent[-1]

    bot.handle_update({"message": {"chat": {"id": 777}, "text": "/help"}})
    assert "/proxies" in sent[-1] and "/tg_proxy" in sent[-1]

    bot.handle_update({"message": {"chat": {"id": 777}, "text": "/code"}})
    assert "proxies=" in sent[-1] and "tg_proxy=" in sent[-1]

    bot.handle_update({"message": {"chat": {"id": 777}, "text": "/proxy off"}})
    assert bot.proxy is None and bot.proxy_change_url is None

    bot.handle_update({"message": {"chat": {"id": 777}, "text": "/proxies off"}})
    assert bot._pool_urls() == []

    bot.handle_update({"message": {"chat": {"id": 777}, "text": "/tg_proxy off"}})
    assert bot.tg_proxy is None and bot._tg_proxies is None


def test_direct_ip_waf_rotates_safari_discards_session_and_bounds_retries(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda _: None)

    transport = SyncHttpTransport(impersonate="auto", max_retries=5)
    # Direct-IP pacing: 0s first call, gentle ~3.5s+ backoff afterwards
    assert transport._compute_pacing_wait(100.0, 0.0) == 0.0
    assert transport._compute_pacing_wait(100.5, 100.0) >= 3.0

    created_impersonations = []
    closed_count = 0

    def fake_create_session(proxy=None, impersonate=None):
        created_impersonations.append(impersonate or transport.impersonate)
        sess = MagicMock()
        sess.cookies = {}
        sess.request = lambda **kwargs: SimpleNamespace(
            status_code=439, text="WAF 439", raise_for_status=lambda: None
        )

        def _close():
            nonlocal closed_count
            closed_count += 1

        sess.close = _close
        return sess

    monkeypatch.setattr(transport, "_create_session", fake_create_session)

    with pytest.raises(RuntimeError, match="439") as sync_exc:
        transport.request("GET", "https://m.avito.ru/all/bytovaya_tehnika")
    assert "after 2 attempts" in str(sync_exc.value)

    # Should try once + at most 1 fresh-profile retry (never 5x burst on one IP)
    assert len(created_impersonations) == 2
    assert closed_count >= 2
    if len(SAFARI_IOS_PROFILES) > 1:
        assert created_impersonations[0] != created_impersonations[1]
    transport.close()

    # Same bounded single-retry behavior for AsyncHttpTransport
    async def _run_async():
        at = AsyncHttpTransport(impersonate="auto", max_retries=5)
        async_calls = []

        def fake_create_async_session(proxy=None, impersonate=None):
            async_calls.append(impersonate or at.impersonate)
            sess = MagicMock()
            sess.cookies = {}

            async def req(**kwargs):
                return SimpleNamespace(status_code=439, text="WAF 439", raise_for_status=lambda: None)

            async def aclose():
                pass

            sess.request = req
            sess.close = aclose
            return sess

        monkeypatch.setattr(at, "_create_async_session", fake_create_async_session)
        with pytest.raises(RuntimeError, match="439") as async_exc:
            await at.request("GET", "https://m.avito.ru/all/bytovaya_tehnika")
        assert "after 2 attempts" in str(async_exc.value)
        assert len(async_calls) == 2
        if len(SAFARI_IOS_PROFILES) > 1:
            assert async_calls[0] != async_calls[1]
        await at.close()

    asyncio.run(_run_async())
