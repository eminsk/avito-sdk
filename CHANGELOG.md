# Changelog

## [0.4.14] - 2026-12-09

### Improved
- **Desktop GUI Unified Launch / Pause Control (`gui/app.py`)**:
  - Replaced the separate Start and Stop buttons inside the Monitoring tab with a single mutually-interchangeable toggle button (`▶ ЗАПУСТИТЬ МОНИТОРИНГ` → `⏸ ПАУЗА (ОСТАНОВИТЬ)` → `▶ ПРОДОЛЖИТЬ МОНИТОРИНГ`).
  - Added a synchronized always-visible Launch/Pause button in the top stats bar (`btn_top_toggle`) so users can pause or resume parsing from any tab (Live Feed, Proxy, Telegram, Event Log) without switching back to the Monitoring tab.
  - Added isolated per-run `threading.Event` instances and clean SQLite tracker closure across rapid Pause/Resume toggles.

## [0.4.13] - 2026-12-05

### Added
- **Configurable Card Formatting & Emoji Toggle (`telegram.py`, `vk.py`, `config.py`, `client.py`, `cli.py`, `gui/app.py`)**:
  - Added `tg_show_emojis` / `show_emojis` (`--tg-no-emojis` in CLI, `tg_show_emojis = true/false` in `config.toml` and `gui_config.json`, plus Desktop GUI checkbox on the Telegram tab) allowing users to disable all decorative icons (`📍`, `📝`, `📌`, `📋`, `🕒`, `👁`, `📞`, `🔗`, `📉`, `📈`, `🢁`, `⏱️`, `📷`, `💰`, `👤`) across Telegram alerts, VK alerts, and GUI Live Feed cards.
  - Added GUI checkboxes on the Telegram tab for `tg_include_params` («Показывать характеристики товара») and `tg_include_description` («Показывать текст описания»), wired through `_test_telegram`, `_monitoring_loop`, `_add_item_card`, `_load_gui_json_config()`, and CLI `--tg-no-params` / `--tg-no-description`.

## [0.4.12] - 2026-12-03

### Fixed
- **SPFA Billing Protection & Persistent Recovery (`cookies.py`, `client.py`, `gui/app.py`)**:
  - Persisted `last_purchase_at`, `unblock_attempts`, `status_history`, and `blocked_until_wall` inside `storage/cookies_external.json`, preventing repeated `-3.00 ₽` SPFA charges on restarts or within `purchase_cooldown` (`600s` default).
  - Sent `"mobile": True` on `/api/cookies/mobile/`, extracted `User-Agent` case-insensitively from fingerprint headers, added `purchase_cooldown_remaining()` and `update_from_response()` / `update()` to track HTTP `403`/`429`/`439` history and store refreshed non-challenge telemetry cookies (`u`, `v`, `h_u`, `srv_id`).
  - Wired `cookies_provider` into `AvitoClient.__init__`, `AvitoClient.from_config()` (`cookies_api_key`, `purchase_cooldown`, `block_threshold`), GUI `_check_proxy()`, GUI `_monitoring_loop()`, `SyncHttpTransport`, and `AsyncHttpTransport` (replacing the dead `if not raw_items` recovery branch in GUI monitoring).
- **TLS/UA Alignment, Session Warmup & Static-Proxy WAF Backoff (`http.py`, `client.py`, `gui/app.py`)**:
  - Automatically aligned `impersonate` (`"chrome"` vs Safari iOS) when SPFA returns a desktop/Android `User-Agent` without an explicit `"impersonate"` key, and kept `www.avito.ru` only for desktop UAs while rewriting mobile UAs cleanly to `m.avito.ru`.
  - Added benign once-per-session `/favicon.ico` cookie warmup for real transport sessions (acquiring `u`, `v`, `h_u`, `srv_id`) and dropped transient `_avisc` / `pow_challenge` cookies before retries.
  - Added static-IP WAF storm protection in both `AvitoClient.monitor()` and GUI `_monitoring_loop()`: aborts the remaining URLs in the current cycle after 2 consecutive `403`/`429`/`439` blocks and applies exponential cooldown backoff (`60s` → `120s` → `240s` → `300s`).
- **Avito Beduin v2 Search Extraction (`extractors.py`)**:
  - Unwrapped `elementData.itemSnippet` entries inside `search.screenFeed.items`, added `search.screenFeed` to `_score_embedded_candidate()` and `extract_catalog_items()`, supported `gallery.items`, and prevented empty `{}`/`[]` stubs in `itemSnippet.item` from overwriting populated `price`/`gallery` objects.

## [0.4.11] - 2026-12-03

### Added
- **Two-Stage Sniping Pipeline & Split Blacklists**:
  - Added `parse_keywords()` with `whole_words` mode and exact-word `=word` operator.
  - Split `title_black_keywords` and `description_black_keywords`, plus `seller_blacklist` and `max_age_minutes` freshness filtering.
  - Added `AdsFilter.matches_preliminary()` and shared `evaluate_and_process_feed_items()` so heavy detail enrichment (`enrich_details=True`) runs only on new/price-dropped candidates that survive cheap Stage-1 filters.
- **24/7 Headless VPS Monitoring (`avito-sdk monitor`)**:
  - Added `AvitoClient.monitor()`, CLI `avito-sdk monitor` and `avito-sdk init-config`, and extended `avito-sdk search` / MCP `avito_search` filtering options.
  - `load_avito_config()` now supports both `.toml` configs and exported Desktop GUI `storage/gui_config.json`.
- **Rich Telegram Cards & Photo Albums**:
  - Upgraded `TelegramNotifier.format_item()` with price drop indicators, badges (`📌 Бронь`, `🢁`), seller name/phone, address/location, relative age via `format_published_age()`, views, parameters, description snippet, and UTF-16 `1024`-char caption safety truncation.
  - Added `max_photos` album support (`sendMediaGroup` up to 10 photos with multipart byte upload fallbacks) and comma-separated `chat_id` routing.
- **Mobile & HTML Extractors (`m.avito.ru` `freeForm`)**:
  - Added `SORT_MAP["date"] = "104"`, image protocol normalization (`//` -> `https://`), `firstGalleryImage` fallback, `srcset`/HTML card gallery extraction, `_extract_freeform_fields()` (`addressLabel`, `oldPrice`, `sortTimeGrid`, `sellerAndRatingSellerLabel`), `parse_relative_ru_time()`, and enhanced `extract_items_from_soup()`.
- **Desktop GUI (`avito-gui`)**:
  - Added split title/description blacklists, `max_age_minutes`, `seller_blacklist`, `whole_words`, `persist_seen`, `enrich_details`, Telegram album photo limit (`combo_tg_photos`), history reset (`btn_reset_history`), and rich test preview cards.

### Fixed
- Fixed `_test_telegram` `location=` -> `location_name=` keyword argument bug in GUI.
- Added `classify_telegram_error()` diagnostics, sanitized API error messages (never exposing `bot_token`), and declared `pysocks>=1.7.1` / `requests[socks]>=2.28.0` for SOCKS5 Telegram proxies.
- Removed gitignored `storage/gui_config.json` from `AvitoSDK_Pro.spec` so Windows `.exe` builds remain clean and credential-free.

## [0.4.10] - 2026-11-29

### Исправлено и улучшено
- **Защита прямого IP от шторма `439` и приоритет стабильных Safari iOS TLS-профилей (`http.py`)**:
  - В автовыборе `pick_safari_ios_impersonate()` и дефолтном пуле `ProxyPool` выставлен приоритет на проверенные профили `safari184_ios` и `safari180_ios` (снижен риск мгновенного `439` при случайном старте с экспериментального `safari260_ios`).
  - В `SyncHttpTransport` и `AsyncHttpTransport` при `403`/`429`/`439 WAF` без `ProxyPool` и ротации IP сессия с грязными cookies теперь гарантированно закрывается (`_discard_session_for_slot`), профиль переключается (`_rotate_auto_impersonate`) и выполняется **максимум 1 повтор** (вместо 3 ударов подряд), сохраняя точное число попыток и первопричину в ошибке.
  - Базовый межинтервальный pacing для повторных запросов с прямого IP увеличен до `3.5с + джиттер` (при `0с` на первом запросе), а в Desktop GUI для прямого IP без прокси добавлена прерываемая пауза между ссылками (`~6.4–7.6с` + `8с` остывания при `429/439`/пустом ответе).
- **Cooldown для `spfa.pro` при отказах `401/403/429` (`cookies.py` и `gui/app.py`)**:
  - В `ExternalApiCookiesProvider` задействован `purchase_cooldown`: при `403` (например, `No free desktop cookies`) или `401`/`429` повторные обращения в `spfa.pro` не спамятся каждый цикл, а откладываются на cooldown; в журнале GUI выводится понятная подсказка при работе без прокси.
- **Детерминированное закрытие SQLite в `PriceTracker` (`tracker.py`)**:
  - Все запросы к БД выполняются через `contextlib.closing(...)`, что исключает удержание файловых дескрипторов (`WinError 32`) на Windows.

## [0.4.9] - 2026-11-29

### Добавлено и улучшено
- **Нативная TLS-имперсонация Safari iOS и чистые заголовки (`curl_cffi`)**:
  - `SyncHttpTransport` и `AsyncHttpTransport` по умолчанию (`impersonate="auto"`) автоматически выбирают и ротируют нативные iOS Safari профили (`safari172_ios`, `safari180_ios`, `safari184_ios`, `safari260_ios` и др. из `SAFARI_IOS_PROFILES`).
  - Устранён рассинхрон между десктопным `impersonate="chrome"` и мобильными заголовками; при использовании `curl_cffi` больше не перетираются `User-Agent`, `sec-ch-ua*` и `Accept-Language` (передаются только контекстный `Referer` и `Accept` для JSON-карточек), что снижает риск 429/439 от WAF Авито.
- **Пул прокси (`ProxyPool`) с per-proxy pacing, WAF cooldown и failover-ретраями**:
  - Добавлен потокобезопасный и asyncio-совместимый `ProxyPool` (`parse_proxy_list` для списков, многострочного текста и `.txt`-файлов во всех 6 форматах).
  - Реализованы LRU-балансировка нагрузки, автоматический интервал `>= 4.0` сек на каждый IP для пулов серверных/статических прокси, экспоненциальный cooldown при `403`/`429`/`439`/сетевых сбоях и мгновенный повтор запроса через другой здоровый прокси с изолированной HTTP-сессией.
  - Масштабирование `AvitoClient.sanitize_workers()` под количество прокси в пуле и интеграция пула во вкладку «🌐 Прокси» Desktop GUI.
- **Сквозная раздельная маршрутизация Avito и Telegram (`proxy_notifier` / `tg_proxy`)**:
  - Исправлен проброс `cfg.proxy_notifier` (и `tg_proxy`) из `config.toml` в `TelegramNotifier` при инициализации через `AvitoClient.from_config()`.
  - Добавлены аргументы `--proxies` и `--tg-proxy` в CLI (`search`, `bot`, `item`, `mcp`), переменные `AVITO_PROXIES` и `AVITO_TG_PROXY` в MCP-сервере и проброс `tg_proxy` в `AvitoTelegramBot` (включая `getUpdates`).
- **Поддержка новой SSR-выдачи Авито `screenFeed` / `serpGridFeed` и точная проверка прокси в GUI**:
  - `extract_catalog_items()` и `parse_raw_item()` теперь извлекают объявления из нового Beduin-формата `search.screenLayout.screenContent.main.params.screenFeed.items` (`itemSnippet`) даже при пустом `allItems`, а единый HTML-парсер (`extract_items_from_soup`) поддерживает как `[data-marker="item"]`, так и `serpGridFeed` (`snippetTitle` / `snippetPriceValue`) в sync/async клиентах.
  - Кнопка «Проверить прокси» проверяет реальный поисковый/каталожный URL вместо корневого рубрикатора `/rossiya`, корректно закрывает HTTP-клиент при сбоях, валидирует строку прокси до обращения к внешнему API и точно различает `407`, `403/429 WAF` и таймауты.
  - В `SyncHttpTransport` / `AsyncHttpTransport` добавлен мягкий межинтервальный pacing для повторных запросов с прямого IP без задержки первого запроса.
- **Обновление интерактивного Telegram-бота (`AvitoTelegramBot` / `TelegramNotifier`)**:
  - Добавлены команды `/proxies` (настройка/очистка `ProxyPool`), `/tg_proxy` (отдельный прокси Telegram API на лету), `/proxy off` и обновлённый `/help` / `/code`.
  - Статус-панель `/status`, `/proxy`, логи `_audit_proxy_status()` и прогресс-бары теперь точно различают `ProxyPool`, мобильный 4G-прокси, статичный прокси, прямой IP (`Safari iOS TLS`) и изолированный `tg_proxy` с полной маскировкой учётных данных.

## [0.4.8] - 2026-11-29

### Исправлено и улучшено (по официальной документации spfa.pro/api/docs)
- **Поддержка `spfa.pro` без собственного прокси (`POST /api/cookies/`)**: при пустом поле прокси `ExternalApiCookiesProvider` теперь обращается к эндпоинту `/api/cookies/` (вместо `/api/cookies/mobile/`, который по спецификации SPFA возвращает `400`, если не передан `proxy` с `@`), а также добавлен 12-часовой TTL для кэша `cookies_external.json`.
- **Корректная асинхронная очередь `/api/unblock/`**: учтено предупреждение `spfa.pro` о том, что ответ `202` возвращает текущие кэшированные cookies до завершения разблокировки в очереди — добавлена обязательная пауза перед повторным запросом и автоматическая перепокупка новой сессии после 2 неудачных попыток разблокировки подряд.
- **Сохранение причины `403/429/439 WAF` в `SyncHttpTransport` / `AsyncHttpTransport`**: переменная `last_error` теперь заполняется перед `continue`, чтобы `classify_proxy_error` в GUI точно различал блокировку IP Авито (включая прямое подключение без прокси) и ошибки `spfa.pro` вместо общего сообщения `Ошибка подключения к прокси`.

## [0.4.7] - 2026-11-29

### Исправлено и улучшено
- **Полноценная передача `fingerprint` и TLS `impersonate` из `spfa.pro`**:
  - `SyncHttpTransport`, `AvitoClient` и GUI (`_check_proxy` и `_monitoring_loop`) теперь передают и сохраняют `user_agent`, `fingerprint.impersonate` и `fingerprint.headers` от `spfa.pro`, не перезаписывая их случайными мобильными заголовками и не перенаправляя принудительно `www.avito.ru` на `m.avito.ru` при активном отпечатке браузера (также сохраняется сортировка `s=104`).
  - Добавлена нормализация прокси для `spfa.pro` (`normalize_spfa_proxy`) и автоматическая инвалидация `storage/cookies_external.json` при смене прокси, чтобы не переиспользовать cookies от старого IP.
  - Исправлен `ExternalApiCookiesProvider.unblock_or_refresh()`: добавлено корректное ожидание асинхронной разблокировки (`200/202/409`), обновление cookies при ответе с новыми `results` и автоматический фолбэк на `purchase_new_cookies()` при истёкшем ID (`404`/`410`), с мгновенным обновлением TLS-сессии через `apply_to_transport()`.
  - Добавлена безопасная распаковка структурированных `storage/own_cookies.json` (`{"cookies": {...}, "user_agent": ..., "fingerprint": ...}`) через `extract_cookies_bundle()`.
- **Устранение лишних повторов на статических прокси и точная диагностика в GUI**:
  - `AvitoClient.scrape_url()` больше не повторяет 3 внешних попытки поверх `max_retries` без `proxy_change_url` — при блокировке `403` сразу передаёт управление обновлению `spfa.pro`.
  - В кнопке «Проверить прокси» и логе GUI теперь различаются `407` ошибка авторизации прокси, `403/429 WAF` блокировка IP Авито (`⚠️ Прокси работает, но Avito заблокировал IP (403/429 WAF)`), таймаут и сетевая ошибка.

## [0.4.6] - 2026-11-26

### Обновлено
- **Полная русскоязычная документация на GitHub и PyPI**: основной `README.md`, описание пакета на PyPI и примечания к релизам переведены на русский язык; удалён дублирующий `README_RU.md`; прописаны прямые ссылки на логотип и скриншоты GUI для корректного отображения на PyPI.

## [0.4.5] - 2026-11-25

### Added & Fixed
- **Item.location & Feed Cards Stability**: Added `@property def location` fallback (`location_name` or `address`) on `Item` model, resolving runtime `AttributeError` when displaying live listings in GUI cards.
- **Price Drop Badge in Live Feed**: Highlighted listing discounts with `(📉 -...)` directly on feed cards.
- **Official Community & Support Links**: Added direct `✈️ Telegram` link buttons in GUI header & Telegram tab to official channel `@avito_sdk_pro` and documentation links in GUI and CLI epilog.
- **Native MCP Ecosystem & Catalogs**: Integrated `smithery.yaml` and `Dockerfile` for automated container indexing on Glama, Smithery, PulseMCP, and Awesome MCP Servers.
- **High-DPI Showcase Media**: Embedded real GUI screenshots (`gui_monitor.png`, `gui_feed.png`) into README documentation.

## [0.4.4] - 2026-11-25

### Added & Fixed
- **Bundled Native Chrome TLS in Standalone Windows `.exe`**: Switched PyInstaller builds (`AvitoSDK_Pro.spec`, `build_exe.bat`, `run_gui.bat`) to Python 3.12 with `curl_cffi` bundled natively and added a header TLS badge in the GUI.
- **`spfa.pro` API Key & Phone Endpoint**: Updated `ParsePhone.API_URL` from deprecated `spfa.ru` to `https://spfa.pro/api/phone/` and added optional `spfa_api_key` cookie auto-refresh in the Proxy tab.
- **GUI & Alerts Polish**: Added clear labels above filter controls, fixed Telegram toggle persistence and `seen_prices` price-drop notifications, attached SDK log queue streaming, and wired dynamic `__version__` across GUI & launcher.
- **Unified Partner & Packaging Parity**: Synchronized all MobileProxy links to the VPN-free `mobileproxy.rent/?p=279117` mirror and 3-hour free trial, and aligned versions across PyPI, Conda recipe, and Debian packaging.

## [0.4.3] - 2026-11-24

### Added
- **Avito SDK Pro Desktop GUI & Standalone Binary**: Dark CustomTkinter desktop UI (`AvitoSDK_Pro.exe`) with 3D icon, Windows Taskbar `AppUserModelID` integration, live sniping feed, 1-click proxy latency test, Telegram proxy decoupling, Excel export, and pre-configured climate presets.

## [0.4.2] - 2026-11-16

### Added & Enhanced
- **Mobile Proxy Auto-Rotation & Multi-Threaded Scraping**:
  - First-class support for mobile proxy rotation (`MobileProxyRotator` and MobileProxy.space integration) for high-concurrency scraping without anti-bot bans or 429 rate limits.
  - Seamless support for external IP-change rotation URLs (`change_ip_url`) with configurable cooldowns and automatic retry mechanisms.
- **PyInstaller & Bundled Environment Compatibility**:
  - Added robust `get_ca_bundle()` resolution supporting `sys._MEIPASS` when compiled into standalone `.exe` binaries with PyInstaller.
  - Automatic Windows 8.3 short-path conversion (`GetShortPathNameW`) to eliminate issues with Cyrillic or special characters in user profile directory paths.
- **Resilient SSL Fallback (`curl: (77)`)**:
  - Graceful auto-recovery in both `SyncHttpTransport` and `AsyncHttpTransport` when SSL CA certificates cannot be loaded: transparently retries with `verify=False` to prevent parser downtime.

### Fixed
- **Typing Imports**: Resolved missing `Any`, `Tuple`, and `AvitoConfig` type hints across exporters, parameters, and models.
- **ProcessGuard**: Harmonized cross-platform process collision messages and regex patterns across Windows, Linux, and macOS (`flock`).

## [0.4.1] - 2026-10-17

### Added
- **Pure Native HTTP Transport**:
  - Zero Playwright dependency by default for ultra-lightweight execution.
  - Built-in Mobile Proxy Auto-Rotation integration.
  - Full compatibility with PyPy 3.8–3.12 and Python 3.13 free-threaded (no-GIL) builds.

## [0.1.0] - 2026-10-05

### Added
- **Core SDK & Clients**:
  - `AvitoClient`: intuitive synchronous client for search, enrichment, and export.
  - `AsyncAvitoClient`: native asyncio streaming client for bot and web frameworks (Aiogram 3, FastAPI, aiohttp).
  - Headless execution with zero desktop GUI dependencies.
- **Price Tracking Engine (PR #334 / Issue #214)**:
  - `PriceTracker` backed by SQLite and in-memory engine.
  - Automatic detection of price changes, drops (`price_drop`), and full price history log.
- **Seller Information Extraction (PR #334 / Issue #333)**:
  - Extraction of seller display name (`seller_name`) from API payloads and HTML markers.
  - Extraction of seller profile/brand slug (`seller_id`).
- **Item Parameters & Characteristics (PR #337 / Issue #335)**:
  - Deep parser for Beduin scenario widget structures and Mobile API properties.
  - Full support for real estate («О помещении», этаж, площадь), auto specs, electronics, and goods.
- **Full Description Extraction (PR #329 / Issue #305)**:
  - Support for multi-line description parsing from JSON scenarios and Schema.org microdata.
- **Exporters**:
  - Styled Excel (`.xlsx`) export via openpyxl with auto-sized columns.
  - JSON and JSON Lines (`.jsonl`) streaming export.
  - CSV export with utf-8-sig encoding.
  - Pandas / Polars DataFrame conversion.
- **CLI Tool**:
  - Built-in `avito-sdk` and `avito-parser` command-line interfaces.
- **Anti-Bot & Transport**:
  - TLS browser impersonation via `curl_cffi` with graceful fallback to `httpx` and `requests`.
  - Automatic retry logic on 429/403 with exponential backoff and jitter.
