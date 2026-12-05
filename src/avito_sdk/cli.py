"""
Command-line interface (CLI) for avito-sdk.
Run queries, inspect items, monitor prices, and export datasets directly from terminal.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from avito_sdk.client import AvitoClient
from avito_sdk.config import (
    AvitoConfig,
    DOCS_URL,
    ISSUES_URL,
    TELEGRAM_CHANNEL_URL,
    load_avito_config,
    render_example_config_toml,
)
from avito_sdk.export import to_csv, to_excel, to_json
from avito_sdk.filters import AdsFilter, parse_keywords
from avito_sdk.mobileproxy import DEFAULT_FREE_TRIAL_URL
from avito_sdk.tracker import PriceTracker


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="avito-sdk",
        description="High-performance Avito Scraper & SDK with price tracking and parameters extraction",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            f"Telegram Channel & Support: {TELEGRAM_CHANNEL_URL}\n"
            f"Free 3h Mobile Proxy Trial (no VPN in RU): {DEFAULT_FREE_TRIAL_URL}\n"
            f"Docs & Portal: {DOCS_URL}\n"
            f"Issues: {ISSUES_URL}"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", help="Available subcommands")

    # Search command
    search_p = subparsers.add_parser("search", help="Search Avito listings")
    search_p.add_argument("query", help="Search query (e.g. 'ноутбук lenovo')")
    search_p.add_argument("-r", "--region", default="rossiya", help="Region slug or city (default: rossiya)")
    search_p.add_argument("--min-price", type=int, default=None, help="Minimum price filter in RUB")
    search_p.add_argument("--max-price", type=int, default=None, help="Maximum price filter in RUB")
    search_p.add_argument("-n", "--limit", type=int, default=20, help="Maximum number of items to fetch")
    search_p.add_argument("-p", "--pages", type=int, default=3, help="Max search result pages to scan")
    search_p.add_argument("--sort", default="date", choices=["date", "price_asc", "price_desc", "default"], help="Sort order (default: date)")
    search_p.add_argument("--max-age", type=int, default=None, help="Maximum listing age in seconds (e.g. 900 for 15 min)")
    search_p.add_argument("--white", default=None, help="White-list required keywords (comma-separated)")
    search_p.add_argument("--black", default=None, help="General blacklist keywords across title and description")
    search_p.add_argument("--black-title", default=None, help="Blacklist keywords checked only in listing title")
    search_p.add_argument("--black-desc", default=None, help="Blacklist keywords checked only in description/params")
    search_p.add_argument("--whole-words", action="store_true", help="Match blacklist/whitelist keywords as whole words")
    search_p.add_argument("--only-new", action="store_true", help="Keep only new or price-changed listings")
    search_p.add_argument("-o", "--output", help="Save output to file (.json, .csv, .xlsx)")
    search_p.add_argument("--enrich", action="store_true", help="Fetch detailed parameters and full descriptions")
    search_p.add_argument("--proxy", default=None, help="Mobile/server proxy URL (e.g. http://user:pass@ip:port)")
    search_p.add_argument("--proxies", default=None, help="Comma/newline-separated proxy pool or path to .txt proxy list")
    search_p.add_argument("--proxy-change-url", default=None, help="Mobile proxy IP rotation URL")
    search_p.add_argument("--mobileproxy-key", default=None, help="MobileProxy.space rotation key (auto-builds change URL)")
    search_p.add_argument("--workers", type=int, default=2, help="Number of parallel threads for card enrichment (max 2 for 1 modem)")
    search_p.add_argument("--tg-token", default=None, help="Telegram bot token for sending notifications & Excel report")
    search_p.add_argument("--tg-chat-id", default=None, help="Telegram channel (@channel or -100...) or chat ID")
    search_p.add_argument("--tg-proxy", default=None, help="Separate proxy for Telegram API requests (e.g. socks5://user:pass@host:port)")
    search_p.add_argument("--tg-photos", type=int, default=1, help="Max photos per Telegram alert (1=single photo, 2..4=media album)")
    search_p.add_argument("--tg-no-emojis", action="store_true", help="Disable emoji icons (📍 📝 📌 etc.) in Telegram cards")

    # Bot controller command
    bot_p = subparsers.add_parser("bot", help="Start interactive Telegram Bot controller with live progress bar and Excel export")
    bot_p.add_argument("--tg-token", required=True, help="Telegram Bot Token")
    bot_p.add_argument("--channel-id", default=None, help="Target Telegram channel ID for forwarding listings")
    bot_p.add_argument("--proxy", default=None, help="Mobile/server proxy URL (e.g. http://user:pass@ip:port)")
    bot_p.add_argument("--proxies", default=None, help="Comma/newline-separated proxy pool or path to .txt proxy list")
    bot_p.add_argument("--proxy-change-url", default=None, help="Mobile proxy IP rotation URL")
    bot_p.add_argument("--mobileproxy-key", default=None, help="MobileProxy.space rotation key")
    bot_p.add_argument("--tg-proxy", default=None, help="Separate proxy for Telegram API requests")
    bot_p.add_argument("--workers", type=int, default=2, help="Parallel worker threads for card enrichment (max 2 for 1 modem)")
    bot_p.add_argument("-n", "--limit", type=int, default=30, help="Default item limit per search")

    # Item command
    item_p = subparsers.add_parser("item", help="Fetch detailed info for a single item")
    item_p.add_argument("item_id", type=int, help="Avito numeric item ID")
    item_p.add_argument("-o", "--output", help="Save output to JSON file")
    item_p.add_argument("--proxy", default=None, help="Mobile/server proxy URL")
    item_p.add_argument("--proxies", default=None, help="Comma/newline-separated proxy pool or path to .txt proxy list")
    item_p.add_argument("--proxy-change-url", default=None, help="Mobile proxy IP rotation URL")
    item_p.add_argument("--mobileproxy-key", default=None, help="MobileProxy.space rotation key")

    # Drops command
    drops_p = subparsers.add_parser("drops", help="Show all tracked items whose price has dropped")
    drops_p.add_argument("--db", default="avito_prices.db", help="Path to SQLite price database")

    # Config command (100% compatible with parser_avito config.toml & gui_config.json)
    cfg_p = subparsers.add_parser("config", help="Run full parser_avito workflow from config.toml or gui_config.json")
    cfg_p.add_argument("path", nargs="?", default="config.toml", help="Path to config.toml or gui_config.json")

    # Init-config command (generates clean VPS config template)
    init_p = subparsers.add_parser("init-config", help="Generate a ready-to-edit config.toml template for VPS / CLI monitoring")
    init_p.add_argument("path", nargs="?", default="config.toml", help="Output path (default: config.toml)")
    init_p.add_argument("--force", action="store_true", help="Overwrite existing config file")

    # Headless 24/7 sniping monitor command (for VPS / systemd / tmux)
    mon_p = subparsers.add_parser("monitor", help="Run 24/7 headless Avito sniping monitor (supports config.toml, gui_config.json, or CLI flags)")
    mon_p.add_argument("path", nargs="?", default=None, help="Optional path to config.toml or gui_config.json")
    mon_p.add_argument("--url", action="append", dest="urls", default=None, help="Avito search/catalog URL to monitor (can repeat)")
    mon_p.add_argument("--interval", type=float, default=None, help="Polling interval in seconds (default: from config or 25)")
    mon_p.add_argument("--once", action="store_true", help="Run one polling cycle and exit")
    mon_p.add_argument("--no-seed-first", action="store_true", help="Send alerts on first pass too instead of seeding baseline")
    mon_p.add_argument("--no-enrich", action="store_true", help="Disable per-card detail enrichment for fresh candidates")
    mon_p.add_argument("--min-price", type=int, default=None, help="Minimum price filter in RUB")
    mon_p.add_argument("--max-price", type=int, default=None, help="Maximum price filter in RUB")
    mon_p.add_argument("--max-age", type=int, default=None, help="Maximum listing age in seconds (e.g. 900)")
    mon_p.add_argument("--white", default=None, help="Required keywords (comma-separated)")
    mon_p.add_argument("--black", default=None, help="General blacklist keywords")
    mon_p.add_argument("--black-title", default=None, help="Blacklist keywords checked only in title")
    mon_p.add_argument("--black-desc", default=None, help="Blacklist keywords checked only in description/params")
    mon_p.add_argument("--seller-black", default=None, help="Seller blacklist (names/IDs)")
    mon_p.add_argument("--whole-words", action="store_true", help="Match keywords as whole words")
    mon_p.add_argument("--proxy", default=None, help="Mobile/server proxy URL")
    mon_p.add_argument("--proxies", default=None, help="Comma/newline proxy list or path to proxies.txt")
    mon_p.add_argument("--proxy-change-url", default=None, help="Mobile proxy IP rotation URL")
    mon_p.add_argument("--mobileproxy-key", default=None, help="MobileProxy.space rotation key")
    mon_p.add_argument("--db", default=None, help="SQLite price history path")
    mon_p.add_argument("--tg-token", default=None, help="Telegram bot token")
    mon_p.add_argument("--tg-chat-id", default=None, help="Telegram chat ID(s), comma-separated")
    mon_p.add_argument("--tg-proxy", default=None, help="Separate proxy ONLY for Telegram API")
    mon_p.add_argument("--tg-photos", type=int, default=None, help="Max photos per Telegram alert (1..4)")
    mon_p.add_argument("--tg-only-text", action="store_true", help="Send text-only Telegram alerts without photos")
    mon_p.add_argument("--tg-no-emojis", action="store_true", help="Disable emoji icons (📍 📝 📌 etc.) in Telegram cards")
    mon_p.add_argument("--tg-no-params", action="store_true", help="Omit item parameters from Telegram cards")
    mon_p.add_argument("--tg-no-description", action="store_true", help="Omit description text from Telegram cards")

    # MCP server command
    mcp_p = subparsers.add_parser("mcp", help="Start Model Context Protocol (MCP) Server over stdio for Claude/Cursor/Windsurf")
    mcp_p.add_argument("--proxy", default=None, help="Mobile/server proxy URL")
    mcp_p.add_argument("--proxies", default=None, help="Comma/newline-separated proxy pool or path to .txt proxy list")
    mcp_p.add_argument("--proxy-change-url", default=None, help="Mobile proxy IP rotation URL")
    mcp_p.add_argument("--mobileproxy-key", default=None, help="MobileProxy.space rotation key")
    mcp_p.add_argument("--db", default="avito_prices.db", help="Path to SQLite price database")
    mcp_p.add_argument("--tg-token", default=None, help="Telegram Bot Token")
    mcp_p.add_argument("--tg-chat-id", default=None, help="Telegram Channel/Chat ID")
    mcp_p.add_argument("--tg-proxy", default=None, help="Separate proxy for Telegram API requests")
    mcp_p.add_argument("--workers", type=int, default=2, help="Parallel worker threads (max 2 for 1 modem)")

    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        return 0

    if getattr(args, "mobileproxy_key", None) and not getattr(args, "proxy_change_url", None):
        from avito_sdk.mobileproxy import MobileProxySpace
        args.proxy_change_url = MobileProxySpace.build_change_url(args.mobileproxy_key)

    if args.command == "mcp":
        from avito_sdk.mcp_server import AvitoMCPServer
        server = AvitoMCPServer(
            proxy=args.proxy,
            proxies=args.proxies,
            proxy_change_url=args.proxy_change_url,
            tracker_db=args.db,
            tg_token=args.tg_token,
            tg_chat_id=args.tg_chat_id,
            tg_proxy=args.tg_proxy,
            workers=args.workers,
        )
        server.run_stdio()
        return 0

    if args.command == "config":
        client = AvitoClient.from_config(args.path)
        items = client.run_config(args.path)
        print(f"[✓] Finished config run: collected {len(items)} items.")
        return 0

    if args.command == "init-config":
        out_cfg = Path(args.path)
        if out_cfg.exists() and not args.force:
            print(f"[!] Config already exists: {out_cfg} (pass --force to overwrite)")
            return 1
        out_cfg.parent.mkdir(parents=True, exist_ok=True)
        out_cfg.write_text(render_example_config_toml(), encoding="utf-8")
        print(f"[✓] Created config template: {out_cfg}")
        print(f"    Next steps:\n      1. Edit {out_cfg} (URLs, filters, proxy, tg_token, tg_chat_id)\n      2. Run: avito-sdk monitor {out_cfg}")
        return 0

    if args.command == "monitor":
        cfg = load_avito_config(args.path) if args.path else AvitoConfig()
        urls = args.urls if args.urls else cfg.urls
        if not urls:
            print("[!] No URLs to monitor. Pass config.toml / gui_config.json or --url 'https://www.avito.ru/...'")
            return 1

        min_price = args.min_price if args.min_price is not None else (cfg.min_price or None)
        max_price = args.max_price if args.max_price is not None else (cfg.max_price if cfg.max_price < 999_999_999 else None)
        max_age = args.max_age if args.max_age is not None else (cfg.max_age or None)
        white_kw = parse_keywords(args.white) if args.white is not None else cfg.keys_word_white_list
        black_kw = parse_keywords(args.black) if args.black is not None else cfg.keys_word_black_list
        title_black_kw = parse_keywords(args.black_title) if args.black_title is not None else cfg.keys_word_title_black_list
        desc_black_kw = parse_keywords(args.black_desc) if args.black_desc is not None else cfg.keys_word_description_black_list
        seller_black = parse_keywords(args.seller_black) if args.seller_black is not None else cfg.seller_black_list
        whole_words = bool(args.whole_words or cfg.whole_words)

        tg_token = args.tg_token or cfg.tg_token
        tg_chat_id = args.tg_chat_id or (cfg.tg_chat_id if cfg.tg_chat_id else None)
        tg_proxy = args.tg_proxy if args.tg_proxy is not None else cfg.proxy_notifier
        tg_photos = args.tg_photos if args.tg_photos is not None else cfg.tg_max_photos
        tg_only_text = bool(args.tg_only_text or cfg.tg_only_text)
        tg_show_emojis = False if args.tg_no_emojis else cfg.tg_show_emojis
        tg_include_description = False if args.tg_no_description else cfg.tg_include_description
        tg_include_params = False if args.tg_no_params else cfg.tg_include_params

        proxy = args.proxy if args.proxy is not None else cfg.proxy_string
        proxies = args.proxies if args.proxies is not None else (cfg.proxies or None)
        proxy_change = args.proxy_change_url if args.proxy_change_url is not None else cfg.proxy_change_url
        tracker_db = args.db or (str(cfg.output_dir / "avito_prices.db") if cfg.output_dir else "avito_prices.db")

        client = AvitoClient(
            proxy=proxy,
            proxies=proxies,
            proxy_change_url=proxy_change,
            mobileproxy_key=getattr(args, "mobileproxy_key", None) or cfg.mobileproxy_key,
            tracker_db=tracker_db,
            enable_tracking=bool(cfg.persist_seen),
            tg_token=tg_token,
            tg_chat_id=tg_chat_id,
            tg_proxy=tg_proxy,
            tg_only_text=tg_only_text,
            tg_max_photos=tg_photos,
            tg_include_description=tg_include_description,
            tg_include_params=tg_include_params,
            tg_show_emojis=tg_show_emojis,
            impersonate=cfg.impersonate,
            timeout=cfg.timeout,
            max_retries=cfg.max_count_of_retry,
        )
        ads_filter = AdsFilter(
            min_price=min_price,
            max_price=max_price,
            white_keywords=white_kw,
            black_keywords=black_kw,
            title_black_keywords=title_black_kw,
            description_black_keywords=desc_black_kw,
            seller_blacklist=seller_black,
            geo=cfg.geo,
            max_age=max_age,
            ignore_reserved=cfg.ignore_reserv,
            ignore_promotion=cfg.ignore_promotion,
            whole_words=whole_words,
        )
        interval = args.interval if args.interval is not None else float(cfg.pause_general or 25)
        enrich = False if args.no_enrich else bool(
            cfg.enrich_details if cfg.enrich_details is not None else True
        )
        seed_initial = False if args.no_seed_first else bool(cfg.seed_initial)

        print(f"[*] Avito SDK Monitor started: {len(urls)} URL(s), interval={interval:.0f}s, enrich={enrich}, tg_photos={tg_photos}")
        try:
            alerted = client.monitor(
                urls=urls,
                ads_filter=ads_filter,
                interval_sec=interval,
                seed_initial=seed_initial,
                persist_seen=bool(cfg.persist_seen),
                track_price_drops=bool(cfg.track_price_drops),
                enrich_details=enrich,
                once=bool(args.once),
            )
            print(f"[✓] Monitor finished cleanly ({len(alerted)} alert(s) dispatched).")
        except KeyboardInterrupt:
            print("\n[*] Monitor stopped by user.")
        finally:
            client.close()
        return 0

    if args.command == "bot":
        from avito_sdk.telegram import AvitoTelegramBot
        bot = AvitoTelegramBot(
            bot_token=args.tg_token,
            proxy=args.proxy,
            proxies=args.proxies,
            proxy_change_url=args.proxy_change_url,
            tg_proxy=args.tg_proxy,
            channel_id=args.channel_id,
            workers=args.workers,
            limit=args.limit,
        )
        bot.run_polling()
        return 0

    if args.command == "search":
        print(f"[*] Searching for '{args.query}' in '{args.region}' (limit={args.limit})...")
        has_tg = bool(args.tg_token and args.tg_chat_id)
        excel_out = args.output if (args.output and args.output.lower().endswith(".xlsx")) else None
        client = AvitoClient(
            proxy=args.proxy,
            proxies=args.proxies,
            proxy_change_url=args.proxy_change_url,
            tg_token=args.tg_token,
            tg_chat_id=args.tg_chat_id,
            tg_proxy=args.tg_proxy,
            tg_max_photos=getattr(args, "tg_photos", 1),
            tg_show_emojis=not bool(getattr(args, "tg_no_emojis", False)),
        )
        items = list(
            client.search(
                query=args.query,
                region=args.region,
                min_price=args.min_price,
                max_price=args.max_price,
                sort=getattr(args, "sort", "date"),
                white_keywords=getattr(args, "white", None),
                black_keywords=getattr(args, "black", None),
                title_black_keywords=getattr(args, "black_title", None),
                description_black_keywords=getattr(args, "black_desc", None),
                max_age=getattr(args, "max_age", None),
                only_new_or_changed=bool(getattr(args, "only_new", False)),
                whole_words=bool(getattr(args, "whole_words", False)),
                enrich_details=args.enrich,
                max_workers=args.workers,
                notify_telegram=has_tg,
                telegram_progress=has_tg,
                show_progress=True,
                excel_path=excel_out,
                limit=args.limit,
                max_pages=args.pages,
            )
        )
        print(f"[+] Found {len(items)} items:")
        for idx, item in enumerate(items, 1):
            price_str = f"{item.price:,} ₽"
            if item.old_price:
                price_str += f" (было: {item.old_price:,} ₽, снижение на {item.price_drop:,} ₽)"
            seller_str = f" | {item.seller_name}" if item.seller_name else ""
            print(f" {idx:2d}. [{item.id}] {item.title[:45]} - {price_str}{seller_str}")

        if args.output:
            out_path = Path(args.output)
            suffix = out_path.suffix.lower()
            if suffix == ".xlsx" and not excel_out:
                to_excel(items, out_path)
            elif suffix == ".csv":
                to_csv(items, out_path)
            elif suffix != ".xlsx":
                to_json(items, out_path)
            print(f"[✓] Saved {len(items)} items to {out_path}")

    elif args.command == "item":
        print(f"[*] Fetching item {args.item_id}...")
        client = AvitoClient(proxy=args.proxy, proxies=args.proxies, proxy_change_url=args.proxy_change_url)
        item = client.get_item(args.item_id)
        print(f"\nID: {item.id}")
        print(f"Title: {item.title}")
        print(f"Price: {item.price:,} ₽")
        if item.seller_name:
            print(f"Seller: {item.seller_name} (ID: {item.seller_id})")
        if item.total_views is not None:
            print(f"Views: {item.total_views} (today: {item.today_views})")
        if item.params:
            print("Parameters:")
            for k, v in item.params.items():
                print(f"  - {k}: {v}")
        if item.description:
            print(f"\nDescription:\n{item.description[:300]}...")

        if args.output:
            to_json([item], args.output)
            print(f"[✓] Saved to {args.output}")

    elif args.command == "drops":
        tracker = PriceTracker(db_path=args.db)
        drops = tracker.get_price_drops()
        if not drops:
            print("[-] No price drops recorded yet in database.")
        else:
            print(f"[+] Found {len(drops)} items with price drops:")
            for d in drops:
                diff = d['initial_price'] - d['current_price']
                print(
                    f" - [{d['item_id']}] {d.get('title', '')[:40]}: "
                    f"{d['initial_price']:,} -> {d['current_price']:,} ₽ (-{diff:,} ₽)"
                )

    return 0


if __name__ == "__main__":
    sys.exit(main())
