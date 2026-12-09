"""
Unit tests for the avito-sdk GUI module and configuration persistence.
"""

import json
from pathlib import Path
import pytest

from avito_sdk.gui.app import GUIConfig


def test_gui_config_defaults_and_serialization(tmp_path, monkeypatch):
    test_cfg_path = tmp_path / "gui_config.json"
    monkeypatch.setattr(GUIConfig, "CONFIG_PATH", test_cfg_path)

    cfg = GUIConfig.load()
    assert len(cfg.urls) > 0
    assert cfg.interval_sec == 30
    assert cfg.only_new is True

    # Modify and save
    cfg.interval_sec = 45
    cfg.tg_token = "123456:ABC-DEF"
    cfg.tg_chat_id = "987654321"
    cfg.proxy_string = "http://user:pass@1.2.3.4:8080"
    cfg.spfa_api_key = "test-spfa-key"
    cfg.tg_notify = False
    cfg.save()

    assert test_cfg_path.exists()
    loaded_data = json.loads(test_cfg_path.read_text(encoding="utf-8"))
    assert loaded_data["interval_sec"] == 45
    assert loaded_data["tg_token"] == "123456:ABC-DEF"
    assert loaded_data["spfa_api_key"] == "test-spfa-key"
    assert loaded_data["tg_notify"] is False

    # Reload from disk
    reloaded_cfg = GUIConfig.load()
    assert reloaded_cfg.interval_sec == 45
    assert reloaded_cfg.tg_token == "123456:ABC-DEF"
    assert reloaded_cfg.proxy_string == "http://user:pass@1.2.3.4:8080"
    assert reloaded_cfg.spfa_api_key == "test-spfa-key"
    assert reloaded_cfg.tg_notify is False


def test_gui_module_exports():
    import avito_sdk
    import avito_sdk.gui.app as gui_app
    from avito_sdk.gui import main_gui
    from avito_sdk.config import DOCS_URL, ISSUES_URL, TELEGRAM_CHANNEL_URL
    from avito_sdk.cookies import ParsePhone
    from avito_sdk.mobileproxy import DEFAULT_FREE_TRIAL_URL, DEFAULT_REFERRAL_URL

    assert callable(main_gui)
    assert callable(gui_app.AvitoGUIApp._make_link_button)
    assert gui_app.__version__ == avito_sdk.__version__
    assert ParsePhone.API_URL == "https://spfa.pro/api/phone/"
    assert DEFAULT_REFERRAL_URL == "https://mobileproxy.rent/?p=279117"
    assert DEFAULT_FREE_TRIAL_URL == "https://mobileproxy.rent/user.html?free&p=279117"
    assert TELEGRAM_CHANNEL_URL == "https://t.me/avito_sdk_pro"
    assert DOCS_URL == "https://eminsk.github.io/#avito-sdk"
    assert ISSUES_URL == "https://github.com/eminsk/avito-sdk/issues"


def test_gui_launch_pause_toggle_controls_and_isolated_stop_events():
    import queue
    import threading
    from avito_sdk.gui.app import AvitoGUIApp, get_monitoring_controls_state

    # 1. Pure state spec for idle -> running -> paused transitions
    idle = get_monitoring_controls_state(is_running=False, has_started_once=False)
    running = get_monitoring_controls_state(is_running=True, has_started_once=True)
    paused = get_monitoring_controls_state(is_running=False, has_started_once=True)

    assert "ЗАПУСТИТЬ" in idle["main_text"] and "Запустить" in idle["top_text"]
    assert idle["fg_color"] == "#16a34a"
    assert "ПАУЗА" in running["main_text"] and "Пауза" in running["top_text"]
    assert running["fg_color"] == "#dc2626"
    assert "ПРОДОЛЖИТЬ" in paused["main_text"] and "Продолжить" in paused["top_text"]
    assert paused["status_text"] == "⏸ НА ПАУЗЕ"

    # 2. Simulate full toggle_monitoring cycle without requiring an X11/Tk display
    class FakeWidget:
        def __init__(self):
            self.attrs = {}

        def configure(self, **kw):
            self.attrs.update(kw)

    app = AvitoGUIApp.__new__(AvitoGUIApp)
    app.config = GUIConfig()
    app.config.urls = ["https://www.avito.ru/all?q=test&s=104"]
    app.config.interval_sec = 30
    app.is_running = False
    app._has_started_once = False
    app.stop_event = threading.Event()
    app.log_queue = queue.Queue()
    app.btn_toggle_monitor = FakeWidget()
    app.btn_start = app.btn_toggle_monitor
    app.btn_top_toggle = FakeWidget()
    app.status_pill = FakeWidget()
    app._save_ui_to_config = lambda: None

    started_events = []

    def fake_loop(stop_ev):
        started_events.append(stop_ev)
        stop_ev.wait(timeout=2.0)

    app._monitoring_loop = fake_loop

    # Start from idle via toggle_monitoring
    app.toggle_monitoring()
    assert app.is_running is True
    assert app._has_started_once is True
    assert app.btn_top_toggle.attrs["text"] == "⏸ Пауза"
    assert app.btn_toggle_monitor.attrs["text"] == "⏸ ПАУЗА (ОСТАНОВИТЬ)"
    ev1 = app.stop_event
    assert ev1.is_set() is False

    # Pause from any tab via toggle_monitoring
    app.toggle_monitoring()
    assert app.is_running is False
    assert ev1.is_set() is True
    assert app.btn_top_toggle.attrs["text"] == "▶ Продолжить"
    assert app.btn_toggle_monitor.attrs["text"] == "▶ ПРОДОЛЖИТЬ МОНИТОРИНГ"
    assert app.status_pill.attrs["text"] == "⏸ НА ПАУЗЕ"
    app.worker_thread.join(timeout=2.0)

    # Resume -> creates a new Event without unsetting ev1
    app.toggle_monitoring()
    ev2 = app.stop_event
    assert ev2 is not ev1
    assert ev1.is_set() is True
    assert ev2.is_set() is False
    assert app.btn_top_toggle.attrs["text"] == "⏸ Пауза"

    # Clean shutdown
    app.stop_monitoring()
    app.worker_thread.join(timeout=2.0)
    assert len(started_events) == 2

