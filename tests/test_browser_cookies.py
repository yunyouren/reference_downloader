from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.browser_cookies import (
    BrowserCookieBridge,
    BrowserBridgeError,
    CdpClient,
    _is_authenticated,
    _is_login_page,
    filter_site_cookies,
    summarise_export,
    write_cookie_export,
)


def test_filter_site_cookies_limits_domain_and_maps_cdp_expiry() -> None:
    rows = filter_site_cookies(
        [
            {
                "domain": ".ieeexplore.ieee.org",
                "name": "auth",
                "value": "synthetic-secret",
                "path": "/",
                "expires": 2_000_000_000,
                "sameSite": "Lax",
                "httpOnly": True,
            },
            {"domain": "assets.ieee.org", "name": "prefs", "value": "1", "session": True},
            {"domain": "example.org", "name": "other", "value": "must-not-export"},
            {"domain": ".ieeexplore.ieee.org", "name": "empty", "value": ""},
        ]
    )

    assert [(row["domain"], row["name"]) for row in rows] == [
        (".ieeexplore.ieee.org", "auth"),
        ("assets.ieee.org", "prefs"),
    ]
    assert rows[0]["expirationDate"] == 2_000_000_000.0
    assert rows[0]["sameSite"] == "Lax"
    assert rows[1]["session"] is True


def test_export_summary_has_no_cookie_values() -> None:
    rows = [{"domain": ".ieee.org", "name": "auth", "value": "synthetic-secret", "session": True}]
    summary = summarise_export(rows, output_path=Path("cookies/ieee.json"))
    assert summary["cookie_count"] == 1
    assert "synthetic-secret" not in json.dumps(summary)
    assert "auth" not in json.dumps(summary)


def test_write_cookie_export_is_json_and_returns_safe_summary(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "ieee.json"
    rows = [{"domain": ".ieee.org", "name": "auth", "value": "synthetic-secret", "session": True}]

    summary = write_cookie_export(target, rows)

    assert target.exists()
    assert json.loads(target.read_text(encoding="utf-8"))[0]["value"] == "synthetic-secret"
    assert summary["output"] == str(target)
    assert "synthetic-secret" not in json.dumps(summary)


def test_cdp_client_ignores_events_until_matching_response() -> None:
    class FakeSocket:
        def __init__(self) -> None:
            self.sent: list[str] = []
            self.responses = [
                json.dumps({"method": "Page.loadEventFired", "params": {}}),
                json.dumps({"id": 1, "result": {"cookies": []}}),
            ]
            self.closed = False

        def send(self, message: str) -> None:
            self.sent.append(message)

        def recv(self) -> str:
            return self.responses.pop(0)

        def close(self) -> None:
            self.closed = True

    fake = FakeSocket()
    client = CdpClient("ws://127.0.0.1/test", connection_factory=lambda *_args, **_kwargs: fake)
    result = client.call("Network.getAllCookies")

    assert result == {"cookies": []}
    assert json.loads(fake.sent[0])["method"] == "Network.getAllCookies"
    client.close()
    assert fake.closed is True


def test_cdp_client_raises_without_exposing_response_payload() -> None:
    class FakeSocket:
        def send(self, _message: str) -> None:
            pass

        def recv(self) -> str:
            return json.dumps({"id": 1, "error": {"message": "synthetic failure"}})

        def close(self) -> None:
            pass

    client = CdpClient("ws://127.0.0.1/test", connection_factory=lambda *_args, **_kwargs: FakeSocket())
    with pytest.raises(BrowserBridgeError, match="Network.getAllCookies"):
        client.call("Network.getAllCookies")


def test_bridge_reuses_debug_session_and_exports_without_real_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeSocket:
        def __init__(self) -> None:
            self.responses: list[str] = []

        def send(self, message: str) -> None:
            request = json.loads(message)
            method = request["method"]
            if method == "Runtime.evaluate":
                result = {
                    "result": {
                        "result": {
                            "type": "string",
                            "value": json.dumps(
                                {
                                    "href": "https://ieeexplore.ieee.org/Xplore/home.jsp",
                                    "title": "IEEE Xplore",
                                    "body": "Sign out",
                                }
                            ),
                        }
                    }
                }
            elif method == "Network.getAllCookies":
                result = {
                    "result": {
                        "cookies": [
                            {
                                "domain": ".ieeexplore.ieee.org",
                                "name": "auth",
                                "value": "synthetic-secret",
                                "path": "/",
                                "session": True,
                            }
                        ]
                    }
                }
            else:
                result = {"result": {}}
            self.responses.append(json.dumps({"id": request["id"], **result}))

        def recv(self) -> str:
            return self.responses.pop(0)

        def close(self) -> None:
            pass

    fake_socket = FakeSocket()
    monkeypatch.setattr("core.browser_cookies._debug_version", lambda _port: {"Browser": "synthetic"})
    monkeypatch.setattr(
        "core.browser_cookies._find_page_target",
        lambda _port: {"id": "page-1", "webSocketDebuggerUrl": "ws://synthetic/page"},
    )

    bridge = BrowserCookieBridge(
        site="ieee",
        port=9222,
        profile_dir=tmp_path / "profile",
        state_file=tmp_path / "session.json",
        connection_factory=lambda *_args, **_kwargs: fake_socket,
    )
    result = bridge.export(tmp_path / "cookies" / "ieee.json")
    bridge.close_connection()

    assert result["cookie_count"] == 1
    assert result["browser_port"] == 9222
    assert "synthetic-secret" not in json.dumps(result)
    assert json.loads((tmp_path / "cookies" / "ieee.json").read_text(encoding="utf-8"))[0]["value"] == "synthetic-secret"


@pytest.mark.parametrize(
    ("snapshot", "expected_login", "expected_authenticated"),
    [
        ({"href": "https://ieeexplore.ieee.org/login", "title": "Sign in", "body": ""}, True, False),
        ({"href": "https://ieeexplore.ieee.org/Xplore/home.jsp", "title": "IEEE", "body": "Sign out"}, False, True),
        ({"href": "https://ieeexplore.ieee.org/Xplore/home.jsp", "title": "IEEE", "body": ""}, False, False),
    ],
)
def test_login_state_detection(snapshot: dict, expected_login: bool, expected_authenticated: bool) -> None:
    assert _is_login_page(snapshot) is expected_login
    assert _is_authenticated(snapshot, cookie_count=1, min_cookies=1) is expected_authenticated


def test_login_state_accepts_cookie_or_page_change_after_login() -> None:
    snapshot = {"href": "https://ieeexplore.ieee.org/Xplore/home.jsp", "title": "IEEE", "body": ""}
    assert _is_authenticated(snapshot, cookie_count=1, min_cookies=1, cookie_changed=True)
    assert _is_authenticated(snapshot, cookie_count=1, min_cookies=1, page_changed=True)

\n