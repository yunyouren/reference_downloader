#!/usr/bin/env python3
"""Connect to a logged-in browser and export IEEE cookies."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.browser_cookies import (
    DEFAULT_LOGIN_TIMEOUT,
    DEFAULT_SITE,
    DEFAULT_STARTUP_TIMEOUT,
    BrowserBridgeError,
    extract_browser_cookies,
)
from core.version import __version__


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Connect to an already running Chrome/Edge session, let the user log in to IEEE, "
            "and export IEEE cookies without printing cookie values."
        )
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--site", choices=[DEFAULT_SITE], default=DEFAULT_SITE)
    parser.add_argument("--output", required=True, help="Cookie JSON output path, for example cookies/ieee.json")
    parser.add_argument("--browser", choices=["auto", "chrome", "edge"], default="auto")
    parser.add_argument("--profile-dir", help="Persistent bridge-owned browser profile directory")
    parser.add_argument("--port", type=int, help="Connect to an already running CDP browser on this local port")
    parser.add_argument(
        "--launch-dedicated", action="store_true",
        help="找不到已打开的调试浏览器时，才启动独立浏览器。默认不会新开窗口",
    )
    parser.add_argument("--startup-timeout", type=float, default=DEFAULT_STARTUP_TIMEOUT)
    parser.add_argument("--login-timeout", type=float, default=DEFAULT_LOGIN_TIMEOUT)
    parser.add_argument("--poll-interval", type=float, default=1.5)
    parser.add_argument(
        "--min-cookies",
        type=int,
        default=1,
        help="Minimum number of active IEEE-domain cookies before login is considered ready",
    )
    parser.add_argument(
        "--no-navigate",
        action="store_true",
        help="Keep the current page in the connected browser instead of opening the IEEE login page",
    )
    parser.add_argument(
        "--format",
        choices=["json", "text"],
        default="text",
        help="Value-free result format for stdout",
    )
    return parser


def _print_result(result: dict, output_format: str) -> None:
    if output_format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"Cookie 提取成功：{result.get('output', '')}")
    print(f"IEEE Cookie 条目：{result.get('cookie_count', 0)}")
    print(f"专用浏览器端口：{result.get('browser_port', '')}")
    print(result.get("browser_reminder", ""))


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.startup_timeout <= 0 or args.login_timeout <= 0 or args.poll_interval <= 0:
        parser.error("timeout and poll interval must be greater than 0")
    if args.min_cookies <= 0:
        parser.error("--min-cookies must be greater than 0")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    def progress(message: str) -> None:
        print(f"[browser] {message}", file=sys.stderr, flush=True)

    try:
        result = extract_browser_cookies(
            Path(args.output),
            site=args.site,
            browser=args.browser,
            profile_dir=args.profile_dir,
            port=args.port,
            startup_timeout=args.startup_timeout,
            login_timeout=args.login_timeout,
            poll_interval=args.poll_interval,
            min_cookies=args.min_cookies,
            launch_dedicated=args.launch_dedicated,
            navigate=not args.no_navigate,
            progress_callback=progress,
        )
    except (BrowserBridgeError, OSError) as exc:
        print(f"浏览器 Cookie 提取失败：{exc}", file=sys.stderr)
        print("请保持浏览器窗口和 IEEE 登录页面打开，完成登录后再试。", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已取消。浏览器会继续保持打开。", file=sys.stderr)
        return 130
    _print_result(result, args.format)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
