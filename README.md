<p align="center">
  <img src="https://raw.githubusercontent.com/eminsk/avito-sdk/main/assets/logo.png" width="140" alt="Avito SDK Pro Logo">
</p>
<h1 align="center">Avito SDK Pro (`avito-sdk`)</h1>
<p align="center">
  <b>Высокопроизводительный парсер Avito, автономный Desktop GUI (Windows .exe), интерактивный Telegram-бот, мониторинг цен, CLI и MCP-сервер.</b>
</p>

[![Релиз](https://img.shields.io/badge/релиз-v0.4.14-0969da.svg?style=flat&logo=github)](https://github.com/eminsk/avito-sdk/releases/tag/v0.4.14)
[![Документация RU/EN](https://img.shields.io/badge/Документация-RU_%2F_EN-00f0ff.svg?style=flat&logo=readthedocs&logoColor=white)](https://eminsk.github.io/avito-sdk.html)
[![Glama MCP Server](https://glama.ai/mcp/servers/eminsk/avito-sdk/badges/score.svg)](https://glama.ai/mcp/servers/eminsk/avito-sdk)
[![Бесплатный тест прокси 3 часа](https://img.shields.io/badge/Прокси_без_VPN-Тест_3_часа_бесплатно-00C853?style=flat&logo=cloudflare&logoColor=white)](https://mobileproxy.rent/user.html?free&p=279117)
[![PyPI](https://img.shields.io/pypi/v/avito-sdk.svg?style=flat&logo=pypi&color=blue)](https://pypi.org/project/avito-sdk/)
[![Скачивания PyPI](https://img.shields.io/pypi/dm/avito-sdk.svg?style=flat&logo=pypi)](https://pypi.org/project/avito-sdk/)
[![Python](https://img.shields.io/badge/python-3.8%20--%203.16+%20%7C%20PyPy%20%7C%20No--GIL-3776AB.svg?style=flat&logo=python&logoColor=white)](https://pypi.org/project/avito-sdk/)
[![uv](https://img.shields.io/badge/uv-package%20manager-DE5FE9.svg?style=flat)](https://github.com/astral-sh/uv)
[![Тесты](https://img.shields.io/badge/pytest-123%20passed-2ea44f.svg?style=flat&logo=pytest&logoColor=white)](https://github.com/eminsk/avito-sdk/tree/main/tests)
[![Desktop GUI](https://img.shields.io/badge/Desktop%20GUI-Windows%20.exe%20%7C%20CustomTkinter-blueviolet.svg?style=flat)](https://github.com/eminsk/avito-sdk#desktop-gui)
[![MCP](https://img.shields.io/badge/MCP-3%20инструмента%20JSON--RPC%202.0-00C853.svg?style=flat)](https://github.com/eminsk/avito-sdk#mcp-server-for-ai-agents)
[![Telegram Канал](https://img.shields.io/badge/Telegram_Канал-@avito__sdk__pro-26A5E4?style=flat&logo=telegram&logoColor=white)](https://t.me/avito_sdk_pro)
[![Telegram Бот](https://img.shields.io/badge/Telegram_Бот-@eminsk__avito__bot-2CA5E0?style=flat&logo=telegram&logoColor=white)](https://t.me/eminsk_avito_bot)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=flat)](https://opensource.org/licenses/MIT)

> **Автономный парсер и Python SDK для Авито (`avito-sdk`):** чистый нативный HTTP-транспорт с ротацией нативных TLS-отпечатков **Safari iOS / Chrome** (`curl_cffi`, без тяжёлого Chromium), пул прокси (`ProxyPool`) с per-proxy pacing и cooldown, сквозная раздельная маршрутизация Avito и Telegram (`tg_proxy` / `proxy_notifier`), многопоточный и асинхронный сбор полных характеристик («О помещении», авто и др.), трекинг снижения цен в SQLite, **интерактивный Telegram-бот (`AvitoTelegramBot`)**, CLI, нативный **MCP-сервер (`avito-mcp`)**, настольное приложение на **CustomTkinter** и автономный **Windows `.exe` (`AvitoSDK_Pro.exe`)**.

> ### 🤝 Сообщество, мобильные прокси и поддержка
> - 🌐 **Ошибка 429 / 403 при парсинге Авито?** Возьмите [бесплатный тест мобильного прокси на 3 часа](https://mobileproxy.rent/user.html?free&p=279117) ([личный кабинет MobileProxy](https://mobileproxy.rent/?p=279117) — работает в РФ без VPN).
> - 📢 **Релизы, настройка прокси и чат:** подписывайтесь на [Telegram-канал @avito_sdk_pro](https://t.me/avito_sdk_pro).
> - 🐛 **Нашли баг или изменилась вёрстка Авито?** [Откройте Issue (тикет)](https://github.com/eminsk/avito-sdk/issues) — исправления парсера выходят в приоритетном порядке!
> - 💬 **Вопросы, прокси или идеи новых функций?** Загляните в [GitHub Discussions (Обсуждения)](https://github.com/eminsk/avito-sdk/discussions).
> - ⭐ **Полезен проект?** Поставьте звезду репозиторию на GitHub — это помогает большему числу разработчиков найти библиотеку!
> - ☕ **Поддержать разработку (USDT TRC-20):** `TDVbEdnpgNgoAhNcn1EwXxWHiR3RKLit5P` ([Проверить в TronScan](https://tronscan.org/#/address/TDVbEdnpgNgoAhNcn1EwXxWHiR3RKLit5P))

<p align="center">
  <img src="https://raw.githubusercontent.com/eminsk/avito-sdk/main/docs/images/gui_monitor.png" alt="Avito SDK Pro Desktop GUI — Вкладка Мониторинг и фильтры" width="820">
</p>

---

## 🚀 Ключевые возможности

- 🖥️ **Стабильный настольный интерфейс (`Avito SDK Pro` Desktop GUI)**: Тёмное приложение на `CustomTkinter` с **единой кнопкой «Запуск / Пауза» на всех вкладках**, живой лентой карточек, настраиваемым оформлением (отключаемые эмодзи и блоки), проверкой прокси/Telegram в 1 клик и экспортом в Excel.
- 📦 **Автономный Windows `.exe` дистрибутив**: Запускается в 1 клик на Windows 10/11 без установки Python, виртуальных окружений и браузера Chromium (архив `~40.8 МБ` ZIP со встроенным Python 3.12 и `curl_cffi` Safari iOS / Chrome TLS).
- 🌐 **Гибкая работа с любыми прокси и пулами (`ProxyPool`)**: Поддержка серверных пулов IPv4/SOCKS5 (LRU-распределение, интервал `>= 4` сек на IP, экспоненциальный cooldown и failover при `403/429/439`), защита статических IP (`60–300с` backoff и автоподбор TLS/прогрев сессий), экономный Pay-As-You-Go (AstroProxy, Asocks), стойкий кэш `spfa.pro` (без повторных списаний) и 4G/LTE-модемы (`MobileProxy.rent`).
- ⚡ **Синхронный и Асинхронный движок**: `AsyncAvitoClient` для высоконагруженных Telegram-ботов (Aiogram 3, FastAPI, aiohttp) и `AvitoClient` для простых скриптов и многопоточного сбора.
- 📉 **Трекинг изменения цен (`PriceTracker`)**: Фиксация истории цен в SQLite, автоматический расчёт скидок и падений цены (`price_drop`) с мгновенной отправкой алертов в Telegram.
- 👤 **Данные продавца и контакты**: Извлечение имени продавца (`seller_name`), ID/slug профиля или магазина (`seller_id`) и опциональное получение телефона через `ParsePhone` (`spfa.pro`).
- 📋 **Глубокий сбор характеристик и описаний**: Извлечение всех параметров («О помещении», площадь, этаж, характеристики авто и электроники) и полного многострочного текста описания из сценариев Beduin, Mobile API и Schema.org.
- 🛡️ **Защита от блокировок (Нативный Safari iOS / Chrome TLS)**: Автоматическая ротация нативных iOS Safari профилей `curl_cffi` (`safari172_ios`, `safari180_ios`, `safari184_ios`, `safari260_ios`, `safari270_ios`) без перетирания `User-Agent`/`Accept-Language` поверх TLS-отпечатка, с прозрачным фолбэком на `httpx` / `requests`.
- 📊 **Экспорт во все популярные форматы**: Стилизованный Excel (`.xlsx` с автошириной колонок и кликабельными ссылками), CSV (UTF-8), JSON, JSONL, а также Pandas / Polars `DataFrame`.
- 🤖 **Интерактивный Telegram-бот (`AvitoTelegramBot`) & CLI**: Управление парсингом прямо из Telegram-чата (`/search`, `/proxy`, `/proxies`, `/tg_proxy`, `/workers`, живой прогресс-бар и автовыгрузка `.xlsx`) и готовые консольные команды `avito-sdk` / `avito-parser`.
- 🔌 **Нативный MCP-сервер (`avito-mcp`)**: Готовая интеграция по стандарту Model Context Protocol JSON-RPC 2.0 для AI-агентов (Antigravity, Claude Desktop, Cursor, Windsurf).
- 🐍 **Универсальная совместимость**: CPython 3.8 – 3.16+, Free-Threaded No-GIL (3.13t – 3.16t) и PyPy (3.8 – 3.12).

---

<a id="desktop-gui"></a>
## 🖥️ Графический интерфейс Avito SDK Pro (Desktop GUI — `v0.4.14`)

Полностью доработанный и стабильный настольный клиент для мониторинга и снайпинга объявлений без написания кода:

### 1. Запуск готового приложения для Windows (без Python):
1. Скачайте архив **[AvitoSDK_Pro_Windows_x64.zip](https://github.com/eminsk/avito-sdk/releases/latest)** (~40.8 МБ) из раздела [Releases](https://github.com/eminsk/avito-sdk/releases).
2. Распакуйте и запустите `AvitoSDK_Pro.exe` (внутри уже вшиты Python 3.12, `CustomTkinter` и движок Safari iOS / Chrome TLS `curl_cffi`).
3. Популярные категории и фильтры цен уже преднастроены из коробки; настройки автоматически сохраняются в `storage/gui_config.json`.

### 2. Или запуск через Python / PyPI:
```bash
# Мгновенный запуск без установки в глобальное окружение:
uvx --from "avito-sdk[gui]" avito-gui

# Или установка через uv / pip:
pip install "avito-sdk[gui]"
avito-gui
```
Или из клонированного репозитория:
```bash
uv run python run_gui.py
# либо дважды кликните по run_gui.bat
```

### Возможности и вкладки интерфейса:
- ⏯️ **Быстрое управление с любой вкладки**: единая взаимозаменяемая кнопка **«Запуск / Пауза / Продолжить»** на панели мониторинга и её постоянный переключатель в верхней шапке — останавливайте и возобновляйте парсинг прямо из «Живой ленты», «Прокси», «Telegram» или «Журнала событий» без потери истории просмотренных лотов.
- 🔍 **Мониторинг и снайпинг**: одновременный опрос нескольких ссылок Авито (`?s=104`), фильтры цен и **максимального возраста (мин)**, белый список, **раздельный ЧС в заголовке и в описании** (`ЧС только в названии` / `ЧС только в описании`) + режим `Точные слова (или =слово)`, ЧС продавцов, двухэтапная дозагрузка полных описаний/параметров только для свежих кандидатов, сохранение истории в SQLite и кнопка **`🧹 Сбросить историю (seen)`**. Конфиг `storage/gui_config.json` полностью переносится на Linux VPS (`avito-sdk monitor gui_config.json`).
- ⚡ **Живая лента и карточки**: лента объявлений с бейджами снижения цен (`📉`), локацией/адресом, возрастом и кнопкой *«Открыть на Avito ↗»*; оформление синхронизируется с настройками эмодзи, характеристик и описания; экспорт в отформатированный Excel (`.xlsx`).
- 🌐 **Прокси и Сессия**: строка одиночного прокси, многострочный пул серверных прокси (`ProxyPool`), кнопка **«🔍 Проверить прокси»** с замером пинга и точной диагностикой (`407`, `403/429 WAF`, таймауты), ротация `MobileProxy.rent`, а также стабильная интеграция `spfa.pro` со стойким `purchase_cooldown` на диске (без повторных списаний), прогревом сессий и откатом на статических IP.
- ✈️ **Telegram**: один или **несколько `Chat ID` через запятую**, выбор **1 фото** или **Альбом до 3–4 фото** (и безопасный fallback на текстовую карточку, если у товара нет фото), чекбоксы **«Присылать только текст»**, **«Показывать эмодзи в карточках (📍 📝 📌 📋 и др.)»**, **«Показывать характеристики»** и **«Показывать описание»**, нативный **SOCKS5 (`pysocks`)** и HTTP `tg_proxy`, плюс тестовая отправка с предпросмотром и диагностикой ошибок (`401`, `/start`, `SOCKS5`).
- 📋 **Журнал событий и ☕ Донат**: лог проверок, ротаций IP и статусов в реальном времени, а также ссылки на [@avito_sdk_pro](https://t.me/avito_sdk_pro) и поддержку проекта.

<p align="center">
  <img src="https://raw.githubusercontent.com/eminsk/avito-sdk/main/docs/images/gui_feed.png" alt="Avito SDK Pro Desktop GUI — Живая лента и трекер снижения цен" width="820">
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/eminsk/avito-sdk/main/docs/images/gui_proxy.png" alt="Avito SDK Pro Desktop GUI — Вкладка Прокси и пул серверных прокси ProxyPool" width="820">
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/eminsk/avito-sdk/main/docs/images/gui_tg.png" alt="Avito SDK Pro Desktop GUI — Вкладка Telegram и раздельный tg_proxy" width="820">
</p>

---

## 📦 Установка для разработчиков

### PyPI (`uv` / `pip`)

```bash
# Базовая библиотека (включая SOCKS5 через pysocks), CLI (avito-sdk / avito-parser) и MCP-сервер (avito-mcp)
uv add avito-sdk
# или: pip install avito-sdk

# С графическим интерфейсом Desktop GUI
pip install "avito-sdk[gui]"

# Полная установка (GUI, Excel, Safari/Chrome TLS, Async, DataFrames)
pip install "avito-sdk[all]"
```

### Debian / Ubuntu (APT PPA)

```bash
curl -sS https://eminsk.github.io/ppa/setup.sh | sudo bash
sudo apt install python3-avito-sdk
```

### Conda / Pixi (`conda-forge`)

```bash
conda install -c conda-forge avito-sdk
```

---

## 🌟 Что нового в версиях 0.4.7 – 0.4.14

- ⏯️ **Единая кнопка «Запуск / Пауза / Продолжить» на всех вкладках GUI (`v0.4.14`)**:
  - Вместо двух отдельных кнопок запуска и остановки теперь используется одна взаимозаменяемая кнопка (`▶ ЗАПУСТИТЬ МОНИТОРИНГ` ↔ `⏸ ПАУЗА (ОСТАНОВИТЬ)` ↔ `▶ ПРОДОЛЖИТЬ МОНИТОРИНГ`), а её компактный синхронизированный дубль (`▶ Запустить` ↔ `⏸ Пауза` ↔ `▶ Продолжить`) всегда закреплён в верхней панели над вкладками — остановить или возобновить парсинг можно прямо из «Живой ленты», «Прокси», «Telegram» или «Журнала событий» без переключения вкладок.
- 🎛️ **Настройка оформления карточек и отключение эмодзи (`v0.4.13`)**:
  - На вкладке **Telegram** в Desktop GUI (а также через `tg_show_emojis = false` в `config.toml`/`gui_config.json`, параметр `show_emojis=False` в SDK и флаг `--tg-no-emojis` в CLI) можно одной галочкой отключить эмодзи-значки (`📍`, `📝`, `📌`, `📋`, `🔗` и др.) — карточки в Telegram, VK и Живой ленте GUI переводятся в строгий текстовый вид без визуального шума.
  - Там же в GUI вынесены отдельные переключатели **«Показывать характеристики товара»** (`tg_include_params`) и **«Показывать текст описания»** (`tg_include_description`) с полным переносом на Linux VPS.
- 🛠️ **Стабильный парсинг со статических серверных прокси, защита баланса `spfa.pro` и Beduin v2 (`v0.4.12`)**:
  - Устранено повторное списание `spfa.pro` (сохранение `last_purchase_at`, `unblock_attempts`, `status_history` и `blocked_until_wall` на диск в `cookies_external.json`, соблюдение `purchase_cooldown`, `"mobile": true` для `/cookies/mobile/`, автоматический вызов `handle_block()` из `SyncHttpTransport`, `AsyncHttpTransport`, `AvitoClient` и GUI).
  - Исправлен рассинхрон TLS-отпечатка и `User-Agent` (подбор `chrome` vs Safari iOS, прогрев сессии через `/favicon.ico` для получения `u`/`v`/`h_u`, удаление одноразовых `_avisc`/`pow_challenge`, откат `60с → 300с` и досрочное прерывание цикла на статическом IP после 2 подряд `403`/`429`/`439`).
  - Добавлена поддержка свежей Beduin v2 обёртки `elementData.itemSnippet`, прямого `search.screenFeed` и `gallery.items` в `extractors.py`.
- ⚡ **Снайпинг 24/7 (GUI & VPS), раздельный ЧС, богатые фото-карточки в Telegram и парсер `freeForm` (`v0.4.11`)**:
  двухэтапная фильтрация перед дозагрузкой карточек (`AdsFilter.matches_preliminary`), раздельные чёрные списки для заголовка и описания (`=слово`, `whole_words`, `seller_blacklist`, `max_age` / `max_age_minutes`), сортировка по дате (`s=104`), альбомы до 10 фото в Telegram с UTF-16 защитой лимита 1024 символа, нативный `pysocks` для SOCKS5-прокси, парсер карточек `m.avito.ru` `freeForm` (`addressLabel`, `oldPrice`, `sortTimeGrid`, `sellerAndRatingSellerLabel`) и headless-демон `avito-sdk monitor` с импортом `gui_config.json`.
- 🛡️ **Устойчивость прямого IP без прокси, SPFA cooldown и стабильные TLS-профили (`v0.4.10`)**:
  - В автовыборе `Safari iOS TLS` приоритет отдан проверенным профилям **`safari184_ios`** и **`safari180_ios`**; при `403/429/439 WAF` без пула и ротации IP сессия сбрасывается, профиль переключается, и выполняется максимум 1 чистый повтор (без 3-кратного шторма по одному IP).
  - Добавлен мягкий pacing прямого IP (`3.5с + джиттер`) и прерываемая пауза между ссылками в Desktop GUI (`~6.4–7.6с` + `8с` остывания при `429/439`).
  - В `ExternalApiCookiesProvider` (`spfa.pro`) активирован `purchase_cooldown` на ошибки `401/403/429` (`No free desktop cookies` и др.), а `PriceTracker` детерминированно закрывает SQLite-соединения на Windows (`WinError 32` fixed).
- 🚀 **Нативный Safari iOS TLS, `ProxyPool` с cooldown и сквозной `tg_proxy` (`v0.4.9`)**:
  - По умолчанию `curl_cffi` автоматически использует и ротирует нативные iOS Safari профили (`safari172_ios`, `safari180_ios`, `safari184_ios`, `safari260_ios`, `safari270_ios`) без перетирания `User-Agent`, `sec-ch-ua*` и `Accept-Language` (передаётся только `Referer`), что заметно снижает частоту `429`/`439`.
  - Добавлен `ProxyPool` (`proxies=...` / `--proxies` / поле пула в GUI / `config.toml`) с LRU-распределением, интервалом `>= 4` сек на каждый IP, экспоненциальным cooldown при `403`/`429`/`439` и мгновенным failover-повтором через другой здоровый прокси.
  - Проброшен раздельный прокси для Telegram (`proxy_notifier` / `tg_proxy`) в `AvitoClient.from_config()`, CLI (`--tg-proxy`), `AvitoTelegramBot` (включая `getUpdates`) и MCP-сервер (`AVITO_TG_PROXY`).
  - Добавлена поддержка новой SSR-выдачи Авито (`screenFeed` / `itemSnippet` и `serpGridFeed` в едином парсере для sync/async клиентов), мягкий межинтервальный pacing для прямого IP без прокси, а кнопка «Проверить прокси» проверяет реальный поисковый каталог и точно диагностирует `407`, `403/429 WAF`, таймауты и ошибки подключения.
  - Доработан интерактивный Telegram-бот (`AvitoTelegramBot` / `TelegramNotifier`): команды `/proxies`, `/tg_proxy`, `/proxy off`, `/help`, корректное отображение `ProxyPool`, прямого IP (Safari iOS TLS) и `tg_proxy` в панели `/status` и живых прогресс-барах.
- 🔧 **Полная синхронизация со спецификацией `spfa.pro/api/docs` и точные статусы WAF (`v0.4.8`)**: при пустом поле прокси запрашивается эндпоинт `/api/cookies/` (без `400` от `/cookies/mobile/`), соблюдается асинхронное ожидание очереди `202` в `/api/unblock/`, введён 12-часовой TTL для кэша cookies и исправлена передача причины `403/429 WAF` в диагностике кнопки «Проверить прокси».
- 🛠️ **Исправление работы `spfa.pro` + серверных прокси и диагностика GUI (`v0.4.7`)**: сохранение реального `fingerprint` (`impersonate`, `headers`, `user-agent`) от `spfa.pro` в `SyncHttpTransport`/`AvitoClient`/GUI, отмена принудительной подмены `www.avito.ru` → `m.avito.ru` при активном отпечатке, автоматический сброс кэша `cookies_external.json` при смене прокси, корректное ожидание `/api/unblock/`, устранение 9-кратных повторов на статическом прокси и понятная расшифровка `407` / `403 WAF` / таймаутов в кнопке «Проверить прокси».
- 🇷🇺 **Полная русскоязычная документация и релизы (`v0.4.6`)**: переведены на русский язык основной `README.md`, карточка пакета на PyPI, описания репозитория и примечания к релизам для максимального удобства разработчиков из РФ/СНГ; обновлены прямые ссылки на логотип и скриншоты GUI.
- 📍 **`Item.location` и стабильность карточек (`v0.4.5`)**: добавлен `@property def location` с фолбэком (`location_name` / `address`), исключающий ошибки отображения локации в живой ленте GUI, а также бейджи снижения цены `(📉 -...)`.
- 🛡️ **Встроенный Chrome TLS (`curl_cffi`) в Windows `.exe`**: автономная сборка GUI работает на Python 3.12 со встроенным TLS-отпечатком Chrome и индикатором статуса в шапке окна.
- 🔑 **Поддержка `spfa.pro` (автообновление cookies и номера телефонов)**: обновлён `ParsePhone` (`https://spfa.pro/api/phone/`) и добавлено поле `spfa_api_key` на вкладке «Прокси».
- 🤖 **Публикация в MCP-каталогах**: добавлены манифест `glama.json`, `smithery.yaml` и `Dockerfile` для автоматической индексации `avito-mcp`.

---

## 🌐 Выбор и настройка сетевых прокси

`Avito SDK Pro` поддерживает любые типы прокси под ваш бюджет и нагрузку:

### 1. Серверные статические прокси и пулы (`ProxyPool`, IPv4 / SOCKS5 — от 30–50 ₽/мес)
* **Для чего подходит:** спокойный мониторинг 1–3 ссылок с одним прокси (`max_workers=1`) или высоконагруженный парсинг через пул из десятков серверных IP без `proxy_change_url`.
* **Как подключить:**
  ```python
  from avito_sdk import AvitoClient

  # Один прокси (формат: логин:пароль@хост:порт)
  client = AvitoClient(proxy="http://user:pass@185.123.45.67:8000")

  # Или пул серверных прокси (LRU, >= 4с на каждый IP, авто-cooldown при 429/439 и failover)
  # + отдельный прокси для Telegram-алертов (чтобы не конфликтовать с VPN/РКН)
  client = AvitoClient(
      proxies=[
          "user1:pass1@185.123.45.67:8000",
          "user2:pass2@185.123.45.68:8000",
          "socks5://user3:pass3@185.123.45.69:1080",
      ],  # или путь к файлу "proxies.txt"
      tg_token="123456:ABC-DEF",
      tg_chat_id="-1001234567890",
      tg_proxy="socks5://tguser:tgpass@9.9.9.9:1080",
  )
  ```
* **Совет:** в GUI во вкладке «🌐 Прокси» можно вставить как один прокси, так и целый список пула по одному на строке, а кнопка «🔍 Проверить прокси» сразу покажет пинг и статус пула.

### 2. Мобильные прокси с оплатой за трафик — Pay-As-You-Go (~150–200 ₽ за 1 ГБ)
* **Для чего подходит:** круглосуточный личный мониторинг **без переплат по 2500 ₽/мес за отдельный модем**.
* **Где взять:** [AstroProxy](https://astroproxy.com) или [Asocks](https://asocks.com).
* **Экономика:** поскольку SDK скачивает только компактный JSON/HTML без картинок (~10–15 КБ на запрос), **1 ГБ хватает на 70 000+ проверок** — целый месяц непрерывной работы!
  ```python
  client = AvitoClient(proxy="http://user:pass@asocks-proxy.com:port")
  ```

### 3. Выделенные мобильные 4G/LTE-модемы с ротацией IP (рекомендуется)
* **Для чего подходит:** высоконагруженный коммерческий парсинг, глубокий сбор характеристик карточек (`enrich_details=True`) и многопоточность (`max_workers=4..16`).
* **Где взять:** [MobileProxy (mobileproxy.rent)](https://mobileproxy.rent/?p=279117) ([бесплатный тест 3 часа без VPN](https://mobileproxy.rent/user.html?free&p=279117)).
  ```python
  client = AvitoClient(
      proxy="http://login:password@proxy-domain.space:port",
      mobileproxy_key="ВАШ_КЛЮЧ_РОТАЦИИ",  # сам соберет URL changeip.mobileproxy.space
  )
  ```

---

## ⚡ Быстрый старт (Python SDK)

### 1. Поиск и выгрузка в Excel (минимум кода)

```python
from avito_sdk import AvitoClient

client = AvitoClient(
    proxy="http://login:password@host:port",
    proxy_change_url="https://changeip.mobileproxy.space/?proxy_key=ВАШ_КЛЮЧ",
    modems_count=1,
)

# Поиск по запросу
for item in client.search("RTX 4090", limit=10, show_progress=True):
    print(f"{item.title} | {item.price:,} ₽ | {item.url}")
    print(f"  Продавец: {item.seller_name} | Просмотров: {item.total_views}")

# Либо сбор прямо по URL каталога с сохранением в красивый Excel (.xlsx)
client.scrape_url(
    url="https://www.avito.ru/moskva/noutbuki?cd=1",
    limit=30,
    enrich_details=True,
    excel_path="noutbuki.xlsx",
)
```

### 2. Асинхронный стриминг (для Telegram-ботов и FastAPI)

```python
import asyncio
from avito_sdk import AsyncAvitoClient

async def main():
    async with AsyncAvitoClient() as client:
        async for item in client.search("rtx 4070", region="Санкт-Петербург", limit=20):
            print(f"Найдено: {item.title} ({item.price:,} ₽) -> {item.url}")

asyncio.run(main())
```

### 3. Получение полных параметров и характеристик карточек

```python
from avito_sdk import AvitoClient

client = AvitoClient()
item = client.get_item(1234567890)

print("Название:", item.title)
print("Цена:", item.price)
print("Локация:", item.location)
print("Продавец:", item.seller_name)
print("Просмотры:", f"{item.total_views} всего, {item.today_views} сегодня")

print("\nХарактеристики:")
for param_name, param_val in item.params.items():
    print(f"  • {param_name}: {param_val}")

print("\nПолное описание:")
print(item.description)
```

### 4. Отслеживание снижения цен (SQLite `PriceTracker`)

```python
from avito_sdk import AvitoClient

client = AvitoClient(tracker_db="prices.db")

items = list(client.search("iPhone 15 Pro", region="Москва", limit=50))

drops = client.tracker.get_price_drops()
for drop in drops:
    diff = drop["initial_price"] - drop["current_price"]
    print(f"📉 Скидка! {drop['title']}: {drop['initial_price']:,} -> {drop['current_price']:,} ₽ (-{diff:,} ₽)")
```

### 5. Экспорт в Excel / JSON / Pandas DataFrame

```python
from avito_sdk import AvitoClient, to_dataframe, to_excel, to_json

client = AvitoClient()
items = list(client.search("PlayStation 5", limit=30, enrich_details=True))

to_excel(items, "ps5_listings.xlsx")   # Excel с автошириной колонок и ссылками
to_json(items, "ps5_listings.json")    # JSON для аналитики и ML
df = to_dataframe(items)               # Pandas DataFrame
print(df[["id", "title", "price", "seller_name"]].head())
```

### 6. Многопоточность через мобильные прокси (`MobileProxySpace`)

> [!IMPORTANT]
> При включении многопоточности (`max_workers > 1`) или глубоком парсинге карточек (`enrich_details=True`) используйте мобильные прокси (`proxy` + `proxy_change_url` / `mobileproxy_key`), чтобы избежать лимитов 429/403.

```python
from avito_sdk import AvitoClient, MobileProxySpace

client = AvitoClient(
    proxy="http://login:password@proxy-domain.space:port",
    mobileproxy_key="ВАШ_КЛЮЧ_РОТАЦИИ",
)

items = list(
    client.search(
        query="коммерческая недвижимость",
        region="moskva",
        enrich_details=True,  # Забирает блок «О помещении», параметры, просмотры и описание
        max_workers=8,
        limit=100,
    )
)

# Или прямая смена IP вручную:
mps = MobileProxySpace.from_key("ВАШ_КЛЮЧ_РОТАЦИИ")
res = mps.rotate_ip(wait_reconnect=True)
print("Новый внешний IP:", res.get("new_ip"))
```

### 7. Живой прогресс-бар и выгрузка Excel в Telegram

```python
from avito_sdk import AvitoClient

client = AvitoClient(
    proxy="http://user:pass@ip:port",
    proxy_change_url="https://changeip.mobileproxy.space/?proxy_key=ВАШ_КЛЮЧ",
    tg_token="123456:ABC-DEF_ТОКЕН_БОТА",
    tg_chat_id="-1001234567890",
)

items = list(
    client.search(
        query="аренда склада",
        region="moskva",
        enrich_details=True,
        max_workers=4,
        limit=50,
        notify_telegram=True,
        telegram_progress=True,
        show_progress=True,
        excel_path="warehouses.xlsx",
    )
)
```

Пример живого прогресс-бара в Telegram во время парсинга:
```text
⏳ Парсинг Авито: аренда склада
🟩🟩🟩🟩🟩⬜⬜⬜⬜⬜ 50% (25/50)
🌐 Мобильный прокси: Активен (ротаций IP: 2)
🧵 Потоков: 4  |  📉 Снижений цен: 3
```

### 8. Интерактивный Telegram-бот (`AvitoTelegramBot`)

Управляйте парсингом напрямую из чата (`/search`, `/proxy`, `/proxies`, `/tg_proxy`, `/workers`, `/limit`, `/status`, `/code`, `/help`), отслеживайте прогресс и получайте готовый `.xlsx` файл:

```python
from avito_sdk import AvitoTelegramBot

bot = AvitoTelegramBot(
    bot_token="123456:ABC-DEF_ТОКЕН_БОТА",
    proxies=["u1:p1@ip1:8000", "u2:p2@ip2:8000"],  # или proxy + proxy_change_url
    tg_proxy="socks5://tg_user:tg_pass@host:1080",   # отдельный прокси только для Telegram
    workers=4,
)
bot.run_polling()
```

### 9. Двухэтапный снайпинг 24/7, раздельный ЧС и фото-карточки в Telegram

Специально для быстрого выкупа свежих объявлений `AvitoClient.monitor()` сначала фильтрует выдачу по быстрым полям ленты (`AdsFilter.matches_preliminary()`), а тяжёлую дозагрузку карточки (`enrich_details=True` — полное описание, характеристики, просмотры и все фото) запускает **только для новых или подешевевших кандидатов**:

```python
from avito_sdk import AdsFilter, AvitoClient

f = AdsFilter(
    min_price=10_000,
    max_price=50_000,
    max_age=900,  # не старше 15 минут (в секундах)
    white_keywords=["smartmi", "dyson"],
    title_black_keywords=["чехол", "коробка", "ремонт", "=бу"],
    description_black_keywords=["дефект", "без торга", "не включается"],
    seller_blacklist=["ПерекупStore"],
    whole_words=True,
    only_new_or_changed=True,
)

with AvitoClient(
    proxies="proxies.txt",
    tg_token="123456:BOT_TOKEN",
    tg_chat_id="111111111, -1002222222222",  # один или несколько Chat ID
    tg_proxy="",                              # пусто на VPS без блокировок Telegram
    tg_max_photos=3,                          # 1 = главное фото, 2..10 = медиа-альбом
) as client:
    client.monitor(
        urls=["https://www.avito.ru/all/bytovaya_tehnika?q=dyson&s=104"],
        ads_filter=f,
        interval_sec=25,
        seed_initial=True,   # первый проход сохраняет базу, уведомляет со второго цикла
        enrich_details=True,
    )
```

---

## 💻 Консольная утилита (CLI)

После установки доступны команды `avito-sdk`, `avito-parser`, `avito` (**8 подкоманд**: `search`, `bot`, `item`, `drops`, `config`, `init-config`, `monitor`, `mcp`) и GUI `avito-gui`:

```bash
# Быстрый поиск с сохранением в Excel:
avito-sdk search "MacBook M2" --region moskva --max-price 90000 --output macbooks.xlsx

# Многопоточный сбор характеристик («О помещении») через мобильный прокси + выгрузка .xlsx в Telegram:
avito-sdk search "помещение" --region moskva --enrich --workers 5 \
  --proxy "http://user:pass@ip:port" \
  --proxy-change-url "https://changeip.mobileproxy.space/?proxy_key=..." \
  --tg-token "123456:ABC..." --tg-chat-id "-1001234567890" \
  --output premises.xlsx

# Поиск через пул серверных прокси (файл proxies.txt) + отдельный прокси для Telegram:
avito-sdk search "видеокарта" --region moskva --proxies proxies.txt --workers 4 \
  --tg-token "123456:ABC..." --tg-chat-id "-1001234567890" \
  --tg-proxy "socks5://user:pass@host:1080"

# Запуск интерактивного Telegram-бота (с пулом прокси и отдельным tg-proxy):
avito-sdk bot --tg-token "123456:ABC..." \
  --proxy "http://user:pass@ip:port" \
  --proxy-change-url "https://changeip.mobileproxy.space/?proxy_key=..." \
  --tg-proxy "socks5://user:pass@host:1080" \
  --workers 4

# Запуск сценария из готового config.toml или 24/7 снайпинг на VPS:
avito-sdk init-config config.toml
avito-sdk monitor config.toml
# Или перенесите настройки прямо из Desktop GUI (storage/gui_config.json):
avito-sdk monitor gui_config.json
# Однократный прогон (или CLI-флаги без конфига):
avito-sdk monitor --url "https://www.avito.ru/all/bytovaya_tehnika?q=dyson&s=104" --max-price 50000 --max-age 900 --black-title "чехол,коробка" --black-desc "дефект" --tg-token "ТОКЕН" --tg-chat-id "CHAT_ID" --tg-photos 3 --once

avito-sdk config config.toml

# Просмотр детальной карточки объявления и списка снижений цен:
avito-sdk item 3854129841
avito-sdk drops --db prices.db

# Запуск MCP-сервера через stdio:
avito-mcp --proxy "http://user:pass@ip:port" --proxy-change-url "https://..."
```

---

<a id="mcp-server-for-ai-agents"></a>
## 🤖 Нативный MCP-сервер (Model Context Protocol)

[![eminsk/avito-sdk MCP server](https://glama.ai/mcp/servers/eminsk/avito-sdk/badges/score.svg)](https://glama.ai/mcp/servers/eminsk/avito-sdk)

В **`avito-sdk`** встроен высокопроизводительный [Model Context Protocol (MCP)](https://modelcontextprotocol.io) сервер (`avito-mcp` / `avito-sdk mcp`) на базе JSON-RPC 2.0 `stdio` (опубликован в каталоге [Glama MCP](https://glama.ai/mcp/servers/eminsk/avito-sdk)).

Это позволяет нейросетям в **Google Antigravity**, **Claude Code / Claude Desktop**, **Cursor IDE**, **OpenAI Codex** и **Windsurf** искать товары на Авито, извлекать полные характеристики и проверять снижения цен.

### 🛠️ Доступные MCP-инструменты

| Инструмент | Описание | Основные параметры |
| :--- | :--- | :--- |
| `avito_search` | Поиск на Авито с фильтрами снайпинга, сортировкой по дате и экспортом в Excel | `query`, `region`, `sort` (`date`/`price_asc`/`price_desc`/`default`), `min_price`, `max_price`, `white_keywords`, `black_keywords`, `title_black_keywords`, `description_black_keywords`, `seller_blacklist`, `max_age`, `whole_words`, `ignore_reserved`, `only_new_or_changed`, `enrich_details`, `limit`, `max_pages`, `excel_path` |
| `avito_get_item` | Полный сбор карточки товара (характеристики, описание, продавец, просмотры) | `item_id` |
| `avito_price_drops` | Список товаров со сниженной ценой или история изменения цены | `item_id` (опционально) |

### Конфигурация для AI IDE (`mcp_config.json` / `.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "avito": {
      "command": "uvx",
      "args": ["--from", "avito-sdk", "avito-mcp", "--workers", "2"],
      "env": {
        "AVITO_PROXY": "http://user:pass@ip:port",
        "AVITO_PROXIES": "proxies.txt",
        "AVITO_PROXY_CHANGE_URL": "https://changeip.mobileproxy.space/?proxy_key=ВАШ_КЛЮЧ",
        "AVITO_TG_PROXY": "socks5://tguser:tgpass@host:1080"
      }
    }
  }
}
```

Для **Antigravity CLI**: `agy mcp add avito -- avito-mcp --workers 2`  
Для **Claude Code**: `claude mcp add avito avito-mcp -- --workers 2`

### 💬 Примеры запросов к нейросети
- *«Найди на Авито 5 объявлений по аренде складов в Москве до 300 000 руб и сохрани в `warehouses.xlsx`»*
- *«Открой объявление 4176185210, извлеки все характеристики помещения и покажи данные продавца»*
- *«Проверь локальную базу данных на снижение цен на видеокарты и покажи лучшие скидки»*

---

## 🛠️ Сравнение: `Avito Parser` (Flet / Playwright GUI) vs `Avito SDK Pro` (`avito-sdk`)

| Параметр | [`Avito Parser` v3.2.29](https://github.com/eminsk/parser_avito) (Flet + Playwright GUI) | **Avito SDK Pro (`avito-sdk` v0.4.14)** |
| :--- | :---: | :---: |
| Графический интерфейс | ✅ Стабильный **Flet GUI** (`AvitoParser.exe`) с браузерной авторизацией | ✅ Лёгкий **CustomTkinter GUI** (`AvitoSDK_Pro.exe`, ~40.8 МБ ZIP) с единой кнопкой Запуск/Пауза |
| Сетевой движок | ✅ `curl_cffi` HTTP + Playwright Chromium (вход в аккаунт и anti-bot fallback) + опц. `spfa.pro` | ✅ Чистый HTTP + автоподбор **Safari iOS / Chrome TLS (`curl_cffi`)**, без Chromium (+ опц. `spfa.pro`) |
| Работа с прокси | ✅ Мобильные прокси (URL ротации) и серверные прокси | ✅ **`ProxyPool`** (LRU, `>=4с`/IP, cooldown `403/429/439`, failover) + откат статических IP (`60–300с`) |
| Запуск на сервере / VPS | ✅ Консольный режим `parser_cls.py` и **Docker** (выше расход RAM при запуске Chromium) | ✅ Нативный 24/7 режим (`avito-sdk monitor`), **~30–40 МБ RAM** без Chromium и Xvfb |
| Асинхронный API (`asyncio`) / SDK | Готовое десктопное и CLI/Docker-приложение | ✅ Библиотека **`AsyncAvitoClient`** + sync **`AvitoClient`** для Telegram-ботов и FastAPI |
| Telegram / VK и настройка алертов | ✅ Мгновенные уведомления в Telegram и VK из `config.toml` | ✅ Фото-альбомы (1–10 фото), отключаемые эмодзи/поля, SOCKS5 (`tg_proxy`) и бот **`AvitoTelegramBot`** |
| Отслеживание истории цен | ✅ Встроенная БД **SQLite** (`db_service.py`) и детекция изменений цены | ✅ Встроенный **SQLite `PriceTracker`** и бейджи падения цен (`📉`) в ленте/Telegram |
| Характеристики и выдача Авито | ✅ Глубокий парсинг характеристик («О помещении», авто) и полных описаний | ✅ Beduin v2 (`elementData.itemSnippet`, `freeForm`) + двухэтапная фильтрация и раздельный ЧС |
| Автоматизация, AI и Python | CPython 3.10–3.12 (`61` автотест) | ✅ CPython 3.8–3.16, **Free-Threaded No-GIL**, **PyPy**, CLI (8 команд), **MCP (`avito-mcp`)**, **123** теста |

> 💡 **Что выбрать:** оба проекта стабильны и активно поддерживаются. **[Avito Parser (`v3.2.29`)](https://github.com/eminsk/parser_avito)** отлично подходит, если нужен вход в свой аккаунт Авито через встроенный браузер Playwright и готовый Flet/Docker-формат. **`Avito SDK Pro` (`avito-sdk`)** оптимален для лёгкого снайпинга 24/7 без Chromium (~30–40 МБ RAM на VPS), пулов `ProxyPool`, асинхронного Python SDK, Telegram-бота и AI-интеграций через MCP.

---

## ☁️ Запуск 24/7 на Linux VPS (вместо GitHub Actions)

Для быстрого снайпинга выгоднее держать парсер на **VPS**, а не в GitHub Actions:
- на GitHub Actions расписание cron срабатывает раз в 5–15+ минут (карточку успеют забрать), а датацентровые IP GitHub часто режет WAF Авито;
- на **VPS** команда `avito-sdk monitor` крутится 24/7 с циклом 15–30 сек, потребляет ~30–40 МБ RAM, хранит историю цен в SQLite (`avito_prices.db`) и шлёт фото-алерты в Telegram мгновенно.

```bash
# 1. Установка на Ubuntu/Debian VPS (через uv)
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install "avito-sdk[all]"

# 2. Создайте config.toml (или просто скопируйте storage/gui_config.json с Windows ПК)
avito-sdk init-config config.toml
nano config.toml
# Важно: поле tg_proxy оставьте ПУСТЫМ (""), если с VPS открывается Telegram;
# прокси для Авито прописывайте в proxy_string / proxies!
# У своего Telegram-бота обязательно нажмите /start перед запуском.

# 3. Быстрый пробный прогон (1 цикл без бесконечного ожидания):
avito-sdk monitor config.toml --once

# 4. Постоянный запуск в фоне через tmux (или настройте systemd ниже):
tmux new -s avito
avito-sdk monitor config.toml
# Отключиться от tmux, оставив мониторинг работать: Ctrl+B, затем D
```

Готовый **`systemd`-сервис** для автозапуска при перезагрузке сервера (`/etc/systemd/system/avito-monitor.service`):

```ini
[Unit]
Description=Avito SDK Pro 24/7 Monitor
After=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/avito-monitor
ExecStart=/root/.local/bin/avito-sdk monitor /opt/avito-monitor/config.toml
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now avito-monitor
sudo journalctl -u avito-monitor -f
```

---

## 🧪 Автотесты (`pytest`)

```bash
uv run --with pytest pytest -v
```

**123 автотеста** успешно проходят на всех актуальных версиях Python (CPython 3.8–3.16, No-GIL 3.13t–3.16t, PyPy 3.8–3.12).

---

## 🌐 Другие проекты автора для маркетплейсов и системного Python

* 🟣 [**WB SDK Pro (`wb-sdk-pro`)**](https://github.com/eminsk/wildberries_parser) — Универсальный парсер и SDK для Wildberries (CDN, Кошелёк, Rank, Умные отзывы + AI `g4f`, Telegram-бот, 7-вкладочный GUI `.exe` и MCP).
* 🔵 [**Ozon SDK Pro (`ozon-sdk-pro`)**](https://github.com/eminsk/ozon_parser) — Парсер и SDK для Ozon (Composer API v2, ИНН продавцов, Ozon Карта, Rank, Умные отзывы + AI, Telegram-бот, 7-вкладочный GUI `.exe` и MCP).
* ⚡ [**NanoVector**](https://github.com/eminsk/nanovector) • [**AgentJIT**](https://github.com/eminsk/agentjit) • [**NanoGEMM**](https://github.com/eminsk/nanogemm) • [**PureAPK**](https://github.com/eminsk/pyapk) — высокопроизводительные системные и AI-библиотеки (портфолио на [eminsk.github.io](https://eminsk.github.io/)).

---

## ☕ Поддержка, сообщество и донаты

Если проект помогает вам в работе или экономит время:

* ⭐ **Поставьте звезду репозиторию** на [GitHub](https://github.com/eminsk/avito-sdk) — это помогает проекту расти!
* 🐛 **Нашли ошибку?** [Откройте Issue](https://github.com/eminsk/avito-sdk/issues) с деталями воспроизведения.
* 📢 **Telegram-канал и чат:** [@avito_sdk_pro](https://t.me/avito_sdk_pro) — релизы `.exe`, инструкции по прокси и помощь.
* ☕ **Поддержать разработку (USDT TRC-20):**  
  `TDVbEdnpgNgoAhNcn1EwXxWHiR3RKLit5P`  
  *(Сеть: TRON / TRC-20 | [Проверить в TronScan](https://tronscan.org/#/address/TDVbEdnpgNgoAhNcn1EwXxWHiR3RKLit5P))*

[![GitHub Repo stars](https://img.shields.io/github/stars/eminsk/avito-sdk?style=social)](https://github.com/eminsk/avito-sdk)
[![Telegram Канал](https://img.shields.io/badge/Telegram-@avito__sdk__pro-26A5E4?logo=telegram&style=flat-square)](https://t.me/avito_sdk_pro)
[![GitHub Issues](https://img.shields.io/github/issues/eminsk/avito-sdk?color=red&style=flat-square)](https://github.com/eminsk/avito-sdk/issues)
[![GitHub Discussions](https://img.shields.io/badge/Discussions-Сообщество-blue?logo=github&style=flat-square)](https://github.com/eminsk/avito-sdk/discussions)
[![Donate USDT](https://img.shields.io/badge/Donate-USDT_(TRC20)-26A17B?style=flat-square&logo=tether&logoColor=white)](https://tronscan.org/#/address/TDVbEdnpgNgoAhNcn1EwXxWHiR3RKLit5P)

---

## 📄 Лицензия

Распространяется под свободной лицензией **MIT**.  
Автор: **eminsk** ([M_N_Nik@yahoo.com](mailto:M_N_Nik@yahoo.com))
