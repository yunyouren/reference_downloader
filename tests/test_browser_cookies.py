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


def test_login_state_rejects_cookie_or_page_change_without_login_marker() -> None:
    snapshot = {"href": "https://ieeexplore.ieee.org/Xplore/home.jsp", "title": "IEEE", "body": ""}
    assert not _is_authenticated(snapshot, cookie_count=1, min_cookies=1, cookie_changed=True)
    assert not _is_authenticated(snapshot, cookie_count=1, min_cookies=1, page_changed=True)


@pytest.mark.parametrize("href,body,count", [
    ("https://example.org", "Sign out", 1),
    ("https://ieeexplore.ieee.org.evil.test", "Sign out", 1),
    ("http://ieeexplore.ieee.org", "Sign out", 1),
    ("https://ieeexplore.ieee.org", "My Xplore Sign In", 1),
    ("https://ieeexplore.ieee.org", "Sign out", 0),
])
def test_login_rejects_anonymous_or_untrusted_pages(href, body, count):
    assert not _is_authenticated({"href": href, "body": body}, cookie_count=count,
                                 min_cookies=1, cookie_changed=True, page_changed=True)


def test_session_state_is_scoped_to_profile_and_browser(tmp_path):
    a = BrowserCookieBridge(profile_dir=tmp_path / "a", browser="edge")
    b = BrowserCookieBridge(profile_dir=tmp_path / "b", browser="edge")
    c = BrowserCookieBridge(profile_dir=tmp_path / "a", browser="chrome")
    assert len({a.state_file, b.state_file, c.state_file}) == 3


def test_target_discovery_prefers_ieee(monkeypatch):
    from core.browser_cookies import _find_page_target
    monkeypatch.setattr("core.browser_cookies._page_targets", lambda *_a, **_kw: [
        {"url": "https://example.org", "webSocketDebuggerUrl": "ws://other"},
        {"url": "https://ieeexplore.ieee.org/", "webSocketDebuggerUrl": "ws://ieee"},
    ])
    assert _find_page_target(9222)["webSocketDebuggerUrl"] == "ws://ieee"


def test_refresh_reconnects_to_new_tab(tmp_path, monkeypatch):
    from core.browser_cookies import BrowserSession
    calls = []
    class Client:
        def __init__(self, url, **kwargs): calls.append(url)
        def call(self, method): return {}
        def close(self): calls.append("closed")
    bridge = BrowserCookieBridge(profile_dir=tmp_path)
    bridge.session = BrowserSession(9222, "ws://old", None, tmp_path)
    bridge.client = Client("ws://old")
    monkeypatch.setattr("core.browser_cookies.CdpClient", Client)
    monkeypatch.setattr("core.browser_cookies._find_page_target", lambda _: {
        "id": "new", "webSocketDebuggerUrl": "ws://new"})
    bridge._refresh_page_target()
    assert calls == ["ws://old", "closed", "ws://new"]
    assert bridge.session.target_id == "new"


def test_failed_login_preserves_existing_cookie_file(tmp_path, monkeypatch):
    path = tmp_path / "ieee.json"
    path.write_text("original", encoding="utf-8")
    bridge = BrowserCookieBridge(profile_dir=tmp_path)
    bridge.client = object()
    monkeypatch.setattr(bridge, "open", lambda: None)
    def fail(): raise BrowserBridgeError("login not confirmed")
    monkeypatch.setattr(bridge, "wait_for_login", fail)
    with pytest.raises(BrowserBridgeError): bridge.export(path, navigate=False)
    assert path.read_text(encoding="utf-8") == "original"


def test_gui_default_cookie_path_survives_frozen_resource_directory(monkeypatch, tmp_path):
    from reference_tool_gui import browser_cookie_output_path
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert browser_cookie_output_path("") == tmp_path / ".reference_downloader/cookies/ieee.json"
    assert browser_cookie_output_path(str(tmp_path / "chosen.json")) == tmp_path / "chosen.json"



def test_release_never_includes_private_domain_config():
    import runpy
    build = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/build_exe.py"))
    assert all(source != "domain_cookies.json" for source, _ in build["DATA_FILES"])


def test_cli_json_progress_stays_on_stderr(monkeypatch, capsys, tmp_path):
    import browser_cookie_bridge as cli
    def extract(*args, **kwargs):
        kwargs["progress_callback"]("synthetic progress")
        return {"cookie_count": 1, "full_text_access": "not_checked"}
    monkeypatch.setattr(cli, "extract_browser_cookies", extract)
    assert cli.main(["--output", str(tmp_path / "cookies.json"), "--format", "json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["full_text_access"] == "not_checked"
    assert "synthetic progress" in captured.err


@pytest.mark.parametrize("browser,profile", [("chrome", "expected"), ("edge", "other")])
def test_open_rejects_saved_state_for_another_browser_or_profile(tmp_path, monkeypatch, browser, profile):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"port": 9222, "browser": browser,
                                 "profile_dir": str(tmp_path / profile)}), encoding="utf-8")
    bridge = BrowserCookieBridge(browser="edge", profile_dir=tmp_path / "expected", state_file=state)
    monkeypatch.setattr(bridge, "_connect_existing", lambda _: pytest.fail("wrong state reused"))
    def stop(_): raise BrowserBridgeError("launch requested")
    monkeypatch.setattr("core.browser_cookies.find_browser", stop)
    with pytest.raises(BrowserBridgeError, match="launch requested"):
        bridge.open()


def test_explicit_dead_port_fails_without_launching_browser(tmp_path, monkeypatch):
    bridge = BrowserCookieBridge(port=9222, profile_dir=tmp_path)
    monkeypatch.setattr(bridge, "_connect_existing", lambda _: None)
    monkeypatch.setattr("core.browser_cookies.find_browser", lambda _: pytest.fail("unexpected launch"))
    with pytest.raises(BrowserBridgeError): bridge.open()


def test_tracked_python_sources_are_parseable():
    import ast
    root = Path(__file__).resolve().parents[1]
    files = list(root.glob("*.py"))
    for folder in ("core", "gui", "scripts", "site_handlers", "src", "tests"):
        files.extend((root / folder).rglob("*.py"))
    for path in files:
        ast.parse(path.read_bytes(), filename=str(path.relative_to(root)))
