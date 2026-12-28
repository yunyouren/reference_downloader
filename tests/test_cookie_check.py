from __future__ import annotations

import json
from pathlib import Path

import check_cookie
import download_paper
from core.cookies import cookie_recommendation, inspect_cookie_file


def test_inspect_json_cookie_file_reports_expired_entries_without_values(tmp_path: Path):
    path = tmp_path / "ieee.json"
    path.write_text(
        json.dumps([
            {
                "name": "active_session",
                "value": "super-secret-value",
                "domain": ".ieeexplore.ieee.org",
                "session": True,
            },
            {
                "name": "old_token",
                "value": "another-secret-value",
                "domain": ".ieee.org",
                "expirationDate": 100,
            },
        ]),
        encoding="utf-8",
    )
    report = inspect_cookie_file(path, now=200)
    encoded = json.dumps(report, ensure_ascii=False)
    assert report["format"] == "json"
    assert report["entries"] == 2
    assert report["active_entries"] == 1
    assert report["expired_entries"] == 1
    assert report["ieee_entries"] == 2
    assert "super-secret-value" not in encoded
    assert "another-secret-value" not in encoded
    assert "重新导出" in cookie_recommendation(report)


def test_inspect_netscape_cookie_file_reports_session_and_expired_entries(tmp_path: Path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        ".ieeexplore.ieee.org\tTRUE\t/\tTRUE\t100\told\told-secret\n"
        ".ieeexplore.ieee.org\tTRUE\t/\tTRUE\t0\tsession\tsession-secret\n",
        encoding="utf-8",
    )
    report = inspect_cookie_file(path, now=200)
    assert report["format"] == "netscape"
    assert report["entries"] == 2
    assert report["active_entries"] == 1
    assert report["expired_entries"] == 1
    assert report["session_entries"] == 1


def test_cookie_check_success_keeps_diagnostics_value_free(tmp_path: Path):
    path = tmp_path / "ieee.json"
    path.write_text(
        json.dumps([{
            "name": "session",
            "value": "secret",
            "domain": ".ieeexplore.ieee.org",
            "session": True,
        }]),
        encoding="utf-8",
    )

    def fake_session(*args, **kwargs):
        return object()

    def fake_fetch(session, url, timeout):
        return b"%PDF-1.7 test", url, "application/pdf"

    result = check_cookie.run_cookie_check(
        path,
        ["10.1109/TEST.1"],
        session_factory=fake_session,
        fetcher=fake_fetch,
    )
    encoded = json.dumps(result, ensure_ascii=False)
    assert result["valid"] is True
    assert result["reason"] == "pdf_access_ok"
    assert result["results"][0]["reason"] == "pdf_access_ok"
    assert "secret" not in encoded
    assert "browser_reminder" in result


def test_cookie_check_classifies_login_page(tmp_path: Path):
    path = tmp_path / "ieee.json"
    path.write_text(
        json.dumps([{
            "name": "session",
            "value": "secret",
            "domain": ".ieeexplore.ieee.org",
            "session": True,
        }]),
        encoding="utf-8",
    )

    result = check_cookie.run_cookie_check(
        path,
        ["10.1109/TEST.1"],
        session_factory=lambda *args, **kwargs: object(),
        fetcher=lambda session, url, timeout: (None, "https://ieeexplore.ieee.org/Xplore/login.jsp", "text/html"),
    )
    assert result["valid"] is False
    assert result["reason"] == "login_page_returned"
    assert "重新登录" in result["recommendation"]


def test_cookie_check_classifies_publisher_html_page(tmp_path: Path):
    path = tmp_path / "ieee.json"
    path.write_text(
        json.dumps([{
            "name": "session",
            "value": "secret",
            "domain": ".ieeexplore.ieee.org",
            "session": True,
        }]),
        encoding="utf-8",
    )

    def fake_fetch(session, url, timeout):
        download_paper._download_diagnostics.rows = [{
            "url": url,
            "final_url": "https://ieeexplore.ieee.org/document/1/",
            "status_code": "200",
            "content_type": "text/html",
            "pdf_header": "false",
        }]
        return None, "", ""

    result = check_cookie.run_cookie_check(
        path,
        ["10.1109/TEST.1"],
        session_factory=lambda *args, **kwargs: object(),
        fetcher=fake_fetch,
    )
    assert result["reason"] == "publisher_html_page_returned"
    assert "全文权限" in result["recommendation"]


def test_cookie_check_missing_file_is_a_distinct_exit_condition(tmp_path: Path):
    result = check_cookie.run_cookie_check(tmp_path / "missing.json")
    assert result["valid"] is False
    assert result["reason"] == "cookie_file_not_found"
    assert result["results"] == []
