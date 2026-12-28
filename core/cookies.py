"""Safe, value-free inspection helpers for exported browser cookies.

The downloader still owns cookie loading and request routing.  This module only
summarises a cookie file so diagnostics can explain common failures without
ever printing cookie names or values.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from http.cookiejar import MozillaCookieJar
from pathlib import Path
from typing import Any


def _utc_iso(timestamp: float | int | None) -> str | None:
    if timestamp is None:
        return None
    try:
        return datetime.fromtimestamp(float(timestamp), timezone.utc).isoformat()
    except (OverflowError, OSError, TypeError, ValueError):
        return None


def _is_ieee_domain(domain: str) -> bool:
    domain = domain.lower().lstrip(".")
    return domain == "ieee.org" or domain.endswith(".ieee.org")


def _empty_report(path: Path) -> dict[str, Any]:
    return {
        "path": str(path),
        "format": "unknown",
        "entries": 0,
        "active_entries": 0,
        "expired_entries": 0,
        "session_entries": 0,
        "ieee_entries": 0,
        "domains": [],
        "earliest_expiry": None,
        "parse_error": "",
    }


def inspect_cookie_file(path: Path | str, *, now: float | None = None) -> dict[str, Any]:
    """Return a safe summary of a JSON or Netscape cookie export.

    The returned mapping intentionally excludes cookie names and values.  A
    session cookie is considered active because it has no expiry timestamp.
    """
    cookie_path = Path(path)
    report = _empty_report(cookie_path)
    if not cookie_path.exists():
        report["parse_error"] = "cookie_file_not_found"
        return report
    if not cookie_path.is_file():
        report["parse_error"] = "cookie_path_is_not_a_file"
        return report

    current_time = time.time() if now is None else float(now)
    try:
        raw = cookie_path.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        report["parse_error"] = type(exc).__name__
        return report
    if not raw.strip():
        report["parse_error"] = "cookie_file_empty"
        return report

    # Browser extensions commonly export a JSON array, sometimes preceded by
    # a short header.  Parse it without passing values into the report.
    bracket = raw.find("[")
    if bracket >= 0:
        try:
            data = json.loads(raw[bracket:])
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            report["format"] = "json"
            domains: set[str] = set()
            expiry_values: list[float] = []
            for row in data:
                if not isinstance(row, dict):
                    continue
                domain = row.get("domain")
                name = row.get("name")
                value = row.get("value")
                if not all(isinstance(item, str) and item for item in (domain, name, value)):
                    continue
                if value == "_remove_":
                    continue
                report["entries"] += 1
                domains.add(domain.lower())
                if _is_ieee_domain(domain):
                    report["ieee_entries"] += 1
                session_cookie = bool(row.get("session", False))
                expiration = row.get("expirationDate")
                if session_cookie or not isinstance(expiration, (int, float)) or expiration <= 0:
                    report["session_entries"] += 1
                    report["active_entries"] += 1
                    continue
                expiry = float(expiration)
                expiry_values.append(expiry)
                if expiry <= current_time:
                    report["expired_entries"] += 1
                else:
                    report["active_entries"] += 1
            report["domains"] = sorted(domains)
            report["earliest_expiry"] = _utc_iso(min(expiry_values)) if expiry_values else None
            if report["entries"] == 0:
                report["parse_error"] = "no_valid_cookie_entries"
            return report

    # Netscape exports are parsed by the standard library.  Expired entries
    # are deliberately retained for inspection, while the downloader decides
    # which entries requests should send.
    try:
        jar = MozillaCookieJar(str(cookie_path))
        jar.load(ignore_discard=True, ignore_expires=True)
    except Exception as exc:
        report["format"] = "netscape"
        report["parse_error"] = type(exc).__name__
        return report

    report["format"] = "netscape"
    domains: set[str] = set()
    expiry_values: list[float] = []
    for cookie in jar:
        report["entries"] += 1
        domain = str(cookie.domain or "").lower()
        domains.add(domain)
        if _is_ieee_domain(domain):
            report["ieee_entries"] += 1
        if cookie.expires is None or cookie.expires <= 0:
            report["session_entries"] += 1
            report["active_entries"] += 1
        else:
            expiry_values.append(float(cookie.expires))
            if cookie.expires <= current_time:
                report["expired_entries"] += 1
            else:
                report["active_entries"] += 1
    report["domains"] = sorted(domain for domain in domains if domain)
    report["earliest_expiry"] = _utc_iso(min(expiry_values)) if expiry_values else None
    if report["entries"] == 0:
        report["parse_error"] = "no_valid_cookie_entries"
    return report


def cookie_recommendation(report: dict[str, Any]) -> str:
    """Return an actionable diagnosis without exposing cookie data."""
    error = str(report.get("parse_error") or "")
    if error:
        if error == "cookie_file_not_found":
            return "Cookie 文件不存在，请检查路径并重新导出。"
        if error == "cookie_file_empty":
            return "Cookie 文件为空，请从已登录的浏览器重新导出。"
        if error == "no_valid_cookie_entries":
            return "没有可用的 Cookie 条目，请重新导出 JSON 或 Netscape 格式。"
        return "Cookie 文件无法解析，请重新导出 JSON 或 Netscape 格式。"
    if int(report.get("active_entries", 0)) == 0:
        return "Cookie 条目都已过期，请重新登录 IEEE 后导出 Cookie。"
    if int(report.get("ieee_entries", 0)) == 0:
        return "文件中没有 IEEE 域名 Cookie，请在 IEEE 登录状态下重新导出。"
    if int(report.get("expired_entries", 0)):
        return "文件中有已过期 Cookie。保留浏览器登录状态并重新导出后再批量下载。"
    return "Cookie 文件结构正常。仍需通过 PDF 测试确认机构权限和登录态。"
