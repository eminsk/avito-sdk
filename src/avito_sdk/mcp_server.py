"""
Native Model Context Protocol (MCP) Server for avito-sdk.
Exposes Avito search, deep card inspection («О помещении» & characteristics),
price drop tracking, and Excel/Telegram reporting to Claude Desktop, Cursor,
Windsurf, Antigravity, and any MCP-compatible AI agent over JSON-RPC 2.0 stdio.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional

from avito_sdk.client import AvitoClient
from avito_sdk.tracker import PriceTracker

SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2024-11-05",
)
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]
MCP_PROTOCOL_VERSION = LATEST_PROTOCOL_VERSION

MCP_TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "name": "avito_search",
        "description": (
            "Search Avito listings with full filtering (price range, white/black keywords, "
            "seller blacklist, geo, ignore reserved/promotion), optional deep card enrichment "
            "(«О помещении», specs, seller name, views), price tracking, and Excel/Telegram export."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (e.g. 'помещение свободного назначения', 'rtx 4090')"},
                "region": {"type": "string", "description": "Region slug (default: 'rossiya' or 'moskva')", "default": "rossiya"},
                "min_price": {"type": "integer", "description": "Minimum price in RUB"},
                "max_price": {"type": "integer", "description": "Maximum price in RUB"},
                "sort": {"type": "string", "enum": ["date", "price_asc", "price_desc", "default"], "default": "date", "description": "Sort order (default: newest first 'date')"},
                "white_keywords": {"type": "array", "items": {"type": "string"}, "description": "Required keywords"},
                "black_keywords": {"type": "array", "items": {"type": "string"}, "description": "Excluded keywords across title and description"},
                "title_black_keywords": {"type": "array", "items": {"type": "string"}, "description": "Excluded keywords checked strictly in item title"},
                "description_black_keywords": {"type": "array", "items": {"type": "string"}, "description": "Excluded keywords checked strictly in item description and params"},
                "seller_blacklist": {"type": "array", "items": {"type": "string"}, "description": "Excluded seller names or IDs"},
                "max_age": {"type": "integer", "description": "Maximum age of listing in seconds (e.g. 900 for 15 min)"},
                "whole_words": {"type": "boolean", "default": False, "description": "Match keywords as whole words"},
                "ignore_reserved": {"type": "boolean", "default": False, "description": "Skip reserved items"},
                "only_new_or_changed": {"type": "boolean", "default": False, "description": "Only return new or price-changed listings"},
                "enrich_details": {"type": "boolean", "default": False, "description": "Fetch full card parameters, seller name, and views"},
                "limit": {"type": "integer", "default": 10, "description": "Maximum number of items to return"},
                "max_pages": {"type": "integer", "default": 1, "description": "Maximum search pages to scan (default: 1)"},
                "excel_path": {"type": "string", "description": "Optional path to save results as .xlsx"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "avito_get_item",
        "description": (
            "Fetch complete details for a single Avito listing by numeric item_id, "
            "including full description, all parameters («О помещении», auto specs, etc.), "
            "seller name/ID, and view statistics (total and today)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "integer", "description": "Avito numeric item ID"},
            },
            "required": ["item_id"],
        },
    },
    {
        "name": "avito_price_drops",
        "description": (
            "Retrieve all tracked Avito listings whose price has dropped compared to their "
            "initial recorded price in the local SQLite database, or get full price history for an item_id."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "integer", "description": "Optional item ID to get full historical price records"},
            },
        },
    },
]


class AvitoMCPServer:
    """Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 server for avito-sdk."""

    def __init__(
        self,
        proxy: Optional[str] = None,
        proxies: Optional[Any] = None,
        proxy_change_url: Optional[str] = None,
        tracker_db: str = "avito_prices.db",
        tg_token: Optional[str] = None,
        tg_chat_id: Optional[str] = None,
        tg_proxy: Optional[str] = None,
        workers: int = 2,
        client: Optional[AvitoClient] = None,
        **kwargs,
    ):
        self.proxy = proxy or os.environ.get("AVITO_PROXY")
        self.proxies = proxies or os.environ.get("AVITO_PROXIES")
        self.proxy_change_url = proxy_change_url or os.environ.get("AVITO_PROXY_CHANGE_URL")
        self.tracker_db = tracker_db or os.environ.get("AVITO_TRACKER_DB", "avito_prices.db")
        self.tg_token = tg_token or os.environ.get("AVITO_TG_TOKEN")
        self.tg_chat_id = tg_chat_id or os.environ.get("AVITO_TG_CHAT_ID")
        self.tg_proxy = tg_proxy or os.environ.get("AVITO_TG_PROXY")
        self.workers = workers
        self._client = client

    @property
    def client(self) -> AvitoClient:
        if self._client is None:
            self._client = AvitoClient(
                proxy=self.proxy,
                proxies=self.proxies,
                proxy_change_url=self.proxy_change_url,
                tracker_db=self.tracker_db,
                tg_token=self.tg_token,
                tg_chat_id=self.tg_chat_id,
                tg_proxy=self.tg_proxy,
            )
        return self._client

    def handle_request(self, request: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Process a single JSON-RPC 2.0 message and return a response dict (or None for notifications)."""
        method = request.get("method", "")
        req_id = request.get("id")
        params = request.get("params") or {}

        # Notifications have no id and expect no response
        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                from avito_sdk import __version__
                client_version = params.get("protocolVersion")
                negotiated_version = (
                    client_version
                    if client_version in SUPPORTED_PROTOCOL_VERSIONS
                    else LATEST_PROTOCOL_VERSION
                )
                result = {
                    "protocolVersion": negotiated_version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": "avito-sdk-mcp",
                        "version": __version__,
                    },
                }
                return {"jsonrpc": "2.0", "id": req_id, "result": result}

            if method == "ping":
                return {"jsonrpc": "2.0", "id": req_id, "result": {}}

            if method == "tools/list":
                return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_SCHEMA}}

            if method == "tools/call":
                tool_name = params.get("name", "")
                args = params.get("arguments") or {}
                tool_output = self._call_tool(tool_name, args)
                call_result = {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(tool_output, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": False,
                }
                if isinstance(tool_output, dict):
                    call_result["structuredContent"] = tool_output
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": call_result,
                }

            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    def _call_tool(self, name: str, args: Dict[str, Any]) -> Any:
        if name == "avito_search":
            items = list(
                self.client.search(
                    query=str(args.get("query", "")),
                    region=str(args.get("region", "rossiya")),
                    min_price=args.get("min_price"),
                    max_price=args.get("max_price"),
                    sort=str(args.get("sort", "date")),
                    white_keywords=args.get("white_keywords"),
                    black_keywords=args.get("black_keywords"),
                    title_black_keywords=args.get("title_black_keywords"),
                    description_black_keywords=args.get("description_black_keywords"),
                    seller_blacklist=args.get("seller_blacklist"),
                    max_age=args.get("max_age"),
                    whole_words=bool(args.get("whole_words", False)),
                    ignore_reserved=bool(args.get("ignore_reserved", False)),
                    only_new_or_changed=bool(args.get("only_new_or_changed", False)),
                    enrich_details=bool(args.get("enrich_details", False)),
                    max_workers=self.workers,
                    limit=int(args.get("limit", 10)),
                    max_pages=int(args.get("max_pages", 1)),
                    excel_path=args.get("excel_path"),
                    notify_telegram=bool(self.client.notifier),
                )
            )
            return {
                "count": len(items),
                "items": [it.to_dict() for it in items],
            }

        if name == "avito_get_item":
            item_id = int(args["item_id"])
            item = self.client.get_item(item_id)
            return item.to_dict()

        if name == "avito_price_drops":
            tracker = self.client.tracker or PriceTracker(db_path=self.tracker_db)
            if "item_id" in args and args["item_id"] is not None:
                history = tracker.get_history(int(args["item_id"]))
                return {
                    "item_id": int(args["item_id"]),
                    "history": [
                        {
                            "price": rec.price,
                            "timestamp": rec.timestamp.isoformat(),
                            "title": rec.title,
                            "seller_name": rec.seller_name,
                        }
                        for rec in history
                    ],
                }
            drops = tracker.get_price_drops()
            return {"count": len(drops), "drops": drops}

        raise ValueError(f"Unknown MCP tool: {name}")

    def run_stdio(self) -> None:
        """Run the MCP JSON-RPC 2.0 server over standard input/output."""
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue
            resp = self.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def main_mcp(argv=None) -> int:
    """CLI entry point for avito-mcp / avito-sdk mcp."""
    import argparse

    parser = argparse.ArgumentParser(description="Start Avito SDK Model Context Protocol (MCP) Server over stdio")
    parser.add_argument("--proxy", default=None, help="Mobile/server proxy URL")
    parser.add_argument("--proxies", default=None, help="Comma/newline-separated proxy pool or path to .txt proxy list")
    parser.add_argument("--proxy-change-url", default=None, help="Mobile proxy IP rotation URL")
    parser.add_argument("--db", default="avito_prices.db", help="Path to SQLite price tracker database")
    parser.add_argument("--tg-token", default=None, help="Telegram Bot Token")
    parser.add_argument("--tg-chat-id", default=None, help="Telegram Channel/Chat ID")
    parser.add_argument("--tg-proxy", default=None, help="Separate proxy for Telegram API requests")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker threads")
    args = parser.parse_args(argv)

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


if __name__ == "__main__":
    sys.exit(main_mcp())
