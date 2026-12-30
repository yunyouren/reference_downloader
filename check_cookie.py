#!/usr/bin/env python3
"""Check whether a cookie file can access an IEEE full-text PDF."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Callable

from core.cookies import cookie_recommendation, inspect_cookie_file
from core.version import __version__
from download_paper import (
    DEFAULT_USER_AGENT, _try_fetch_pdf, diagnostic_url, get_download_diagnostics,
    http_failure, make_session, reset_download_diagnostics,
)


DEFAULT_TEST_DOI = "10.1109/TPEL.2022.3192052"
_BROWSER_REMINDER = (
    "使用机构 Cookie 时，请保持浏览器窗口、IEEE 登录页面和登录状态打开，"
    "直到 Cookie 检查、下载重试和人工复核全部完成。"
)


def _diagnostic_reason(result: dict, cookie_report: dict) -> str:
    if result["valid"]:
        return "pdf_access_ok"
    diagnostics = result.get("diagnostics") or []
    failure = http_failure(diagnostics)
    if failure:
        return failure
    observed_urls = [str(result.get("final_url") or "")] + [
        str(row.get("final_url") or "") for row in diagnostics
    ]
    final_url = " ".join(observed_urls).lower()
    if "login" in final_url or "signin" in final_url or "authenticate" in final_url:
        return "login_page_returned"
    if int(cookie_report.get("active_entries", 0)) == 0:
        return "cookie_entries_expired"
    if diagnostics and all(row.get("pdf_header") == "false" for row in diagnostics):
        if any("text/html" in str(row.get("content_type") or "").lower() for row in diagnostics):
            return "publisher_html_page_returned"
        return "response_was_not_a_pdf"
    return "pdf_access_failed"


def run_cookie_check(
    cookie_path: Path | str,
    dois: list[str] | None = None,
    *,
    timeout: int = 30,
    session_factory: Callable | None = None,
    fetcher: Callable | None = None,
) -> dict:
    """Run one or more access probes and return value-free JSON data."""
    path = Path(cookie_path)
    cookie_report = inspect_cookie_file(path)
    result: dict = {
        "valid": False,
        "cookie_file": cookie_report,
        "recommendation": cookie_recommendation(cookie_report),
        "browser_reminder": _BROWSER_REMINDER,
        "results": [],
    }
    if cookie_report.get("parse_error") == "cookie_file_not_found":
        result["reason"] = "cookie_file_not_found"
        return result

    session_factory = session_factory or make_session
    fetcher = fetcher or _try_fetch_pdf
    try:
        session = session_factory(DEFAULT_USER_AGENT, path)
    except Exception as exc:
        result["reason"] = "cookie_load_failed"
        result["error_type"] = type(exc).__name__
        result["recommendation"] = "Cookie 文件无法加载，请重新导出 JSON 或 Netscape 格式。"
        return result

    test_dois = [str(doi).strip() for doi in (dois or [DEFAULT_TEST_DOI]) if str(doi).strip()]
    for doi in test_dois:
        url = f"https://doi.org/{doi}"
        reset_download_diagnostics()
        content, final_url, content_type = fetcher(session, url, timeout)
        item = {
            "valid": content is not None,
            "doi": doi,
            "final_url": diagnostic_url(final_url),
            "content_type": content_type,
            "pdf_bytes": len(content) if content else 0,
            "diagnostics": get_download_diagnostics(),
        }
        item["reason"] = _diagnostic_reason(item, cookie_report)
        result["results"].append(item)
    if hasattr(session, "close"):
        session.close()
    result["valid"] = bool(result["results"]) and all(item["valid"] for item in result["results"])
    if not result["valid"]:
        result["reason"] = next(
            (item["reason"] for item in result["results"] if not item["valid"]),
            "pdf_access_failed",
        )
        if result["reason"] == "cookie_entries_expired":
            result["recommendation"] = "Cookie 已过期。请重新登录 IEEE，保持浏览器打开并重新导出 Cookie。"
        elif result["reason"] == "login_page_returned":
            result["recommendation"] = "请求被重定向到登录页。请重新登录 IEEE，保持浏览器打开并重新导出 Cookie。"
        elif result["reason"] == "publisher_denied_access":
            result["recommendation"] = "访问被拒绝，请核对登录状态及机构对这篇论文的全文授权。"
        elif result["reason"] == "publisher_rate_limited":
            result["recommendation"] = "请求被限流。请按站点提示等待并降低请求频率。"
        elif result["reason"] == "not_found":
            result["recommendation"] = "未找到测试论文，请核对 DOI 或更换测试论文。"
        elif result["reason"] in {"publisher_unavailable", "network_error"}:
            result["recommendation"] = "网络或出版方暂不可用，稍后重试。当前无法判断登录状态。"
        elif result["reason"] == "publisher_html_page_returned":
            result["recommendation"] = (
                "出版社返回了网页而不是 PDF。请保持浏览器登录状态，重新导出 Cookie，"
                "并确认学校或机构账号有全文权限。"
            )
    else:
        result["reason"] = "pdf_access_ok"
    return result


def _print_human(result: dict) -> None:
    report = result.get("cookie_file", {})
    state = "通过" if result.get("valid") else "失败"
    print(f"Cookie 检查：{state}")
    print(f"文件：{report.get('path', '')}")
    print(
        "Cookie 摘要："
        f"格式={report.get('format', 'unknown')}，"
        f"条目={report.get('entries', 0)}，"
        f"有效={report.get('active_entries', 0)}，"
        f"过期={report.get('expired_entries', 0)}，"
        f"IEEE 条目={report.get('ieee_entries', 0)}"
    )
    print(f"原因：{result.get('reason', '')}")
    print(f"建议：{result.get('recommendation', '')}")
    print(result.get("browser_reminder", _BROWSER_REMINDER))
    for item in result.get("results", []):
        print(f"  {item['doi']}：{'通过' if item['valid'] else '失败'} ({item['reason']})")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check IEEE cookie access without exposing cookie values")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--cookies", required=True, help="Cookie JSON or Netscape text file")
    parser.add_argument("--doi", action="append", dest="dois",
                        help="DOI used for the access test, repeat for multiple papers")
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--format", choices=("json", "text"), default="json",
                        help="Output format (default: json)")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be greater than 0")
    result = run_cookie_check(args.cookies, args.dois, timeout=args.timeout)
    if args.format == "text":
        _print_human(result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("reason") == "cookie_file_not_found" or result.get("reason") == "cookie_load_failed":
        return 2
    return 0 if result.get("valid") else 1


if __name__ == "__main__":
    raise SystemExit(main())
