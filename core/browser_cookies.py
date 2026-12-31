"""Browser-assisted Cookie export through Chrome/Edge DevTools Protocol.

This module deliberately keeps the browser boundary small.  It first connects
to an already running browser with a local CDP port, lets the user complete the
normal website login, and reads only cookies for the selected site through CDP.
Cookie names
and values never appear in return values, logs, or exceptions created here.

The default profile is persistent so a later run can reconnect to the same
bridge-owned browser.  The browser process is intentionally left open after a
successful export because the authenticated session may be needed by a
following download or retry.
"""
from __future__ import annotations

import json
import hashlib
import math
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from core.pdf_files import atomic_write_text


DEFAULT_SITE = "ieee"
DEFAULT_IEEE_LOGIN_URL = "https://ieeexplore.ieee.org/Xplore/home.jsp"
DEFAULT_STARTUP_TIMEOUT = 25.0
DEFAULT_LOGIN_TIMEOUT = 300.0
DEFAULT_POLL_INTERVAL = 1.5
DEFAULT_DEBUG_PORTS = (9222, 9223, 9229)
BRIDGE_STATE_DIR_NAME = ".reference_downloader"


class BrowserBridgeError(RuntimeError):
    """A user-actionable browser bridge failure."""


class _WebSocketLike(Protocol):
    def send(self, message: str) -> None: ...

    def recv(self) -> str | bytes: ...

    def close(self, *args: Any, **kwargs: Any) -> Any: ...


@dataclass(frozen=True)
class SiteConfig:
    name: str
    login_url: str
    cookie_domains: tuple[str, ...]


SITE_CONFIGS: dict[str, SiteConfig] = {
    "ieee": SiteConfig(
        name="IEEE Xplore",
        login_url=DEFAULT_IEEE_LOGIN_URL,
        cookie_domains=("ieeexplore.ieee.org", "ieee.org"),
    ),
}


@dataclass
class BrowserSession:
    """A connected page target and the process metadata needed for cleanup."""

    port: int
    ws_url: str
    browser_path: Path | None
    profile_dir: Path
    process: subprocess.Popen[Any] | None = None
    started_by_bridge: bool = False
    target_id: str = ""


def _default_state_dir() -> Path:
    return Path.home() / BRIDGE_STATE_DIR_NAME / "browser_sessions"


def default_profile_dir(site: str = DEFAULT_SITE, browser: str = "auto") -> Path:
    browser_name = browser if browser in {"chrome", "edge"} else "auto"
    return Path.home() / BRIDGE_STATE_DIR_NAME / "browser_profiles" / f"{site}-{browser_name}"


def _normalise_domain(domain: str) -> str:
    return str(domain or "").strip().lower().lstrip(".")


def cookie_domain_allowed(domain: str, allowed_domains: Iterable[str]) -> bool:
    """Return whether a browser cookie belongs to one of the configured sites."""
    value = _normalise_domain(domain)
    if not value:
        return False
    for allowed in allowed_domains:
        base = _normalise_domain(allowed)
        if value == base or value.endswith("." + base):
            return True
    return False


def _finite_positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def filter_site_cookies(raw_cookies: Iterable[dict[str, Any]], *, site: str = DEFAULT_SITE) -> list[dict[str, Any]]:
    """Convert CDP cookies to extension-compatible JSON for one site.

    Values are retained in the returned data because this function is the
    explicit export boundary.  Callers must treat the result as secret data.
    Diagnostic code should use :func:`summarise_export` instead.
    """
    config = SITE_CONFIGS.get(site)
    if config is None:
        raise BrowserBridgeError(f"不支持的网站：{site}")
    output: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for raw in raw_cookies:
        if not isinstance(raw, dict):
            continue
        domain = str(raw.get("domain") or "").strip()
        name = str(raw.get("name") or "")
        value = raw.get("value")
        path = str(raw.get("path") or "/")
        if not domain or not name or not isinstance(value, str) or not value:
            continue
        if not cookie_domain_allowed(domain, config.cookie_domains):
            continue
        key = (domain.lower(), path, name, value)
        if key in seen:
            continue
        seen.add(key)
        row: dict[str, Any] = {
            "domain": domain,
            "hostOnly": not domain.startswith("."),
            "httpOnly": bool(raw.get("httpOnly", False)),
            "name": name,
            "path": path,
            "secure": bool(raw.get("secure", False)),
            "session": bool(raw.get("session", False)),
            "value": value,
        }
        same_site = raw.get("sameSite")
        if isinstance(same_site, str) and same_site.lower() in {"strict", "lax", "none"}:
            row["sameSite"] = same_site.title()
        expires = _finite_positive(raw.get("expires"))
        if expires is None:
            expires = _finite_positive(raw.get("expirationDate"))
        if expires is not None and not row["session"]:
            row["expirationDate"] = expires
        output.append(row)
    output.sort(key=lambda item: (str(item["domain"]).lower(), str(item["path"]), str(item["name"])))
    return output


def summarise_export(cookies: Iterable[dict[str, Any]], *, output_path: Path | str) -> dict[str, Any]:
    """Return a value-free export summary suitable for logs and GUI messages."""
    rows = list(cookies)
    return {
        "output": str(Path(output_path)),
        "cookie_count": len(rows),
        "domains": sorted({str(row.get("domain") or "").lower() for row in rows if row.get("domain")}),
        "session_cookie_count": sum(1 for row in rows if row.get("session")),
        "browser_reminder": (
            "导出后请保持浏览器窗口、IEEE 登录页面和登录状态打开，直到下载、重试和人工复核完成。"
        ),
    }


def write_cookie_export(path: Path | str, cookies: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Atomically write the cookie JSON and return a value-free summary."""
    output_path = Path(path).expanduser()
    rows = list(cookies)
    if not rows:
        raise BrowserBridgeError("没有检测到 IEEE Cookie。请完成登录后再试。")
    atomic_write_text(output_path, json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    if os.name != "nt":
        try:
            output_path.chmod(0o600)
        except OSError:
            pass
    return summarise_export(rows, output_path=output_path)


def _safe_json_response(raw: str | bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (TypeError, ValueError) as exc:
        raise BrowserBridgeError("浏览器调试接口返回了无法解析的数据。") from exc
    if not isinstance(value, dict):
        raise BrowserBridgeError("浏览器调试接口返回了异常数据。")
    return value


class CdpClient:
    """Small synchronous CDP client with injectable transport for tests."""

    def __init__(
        self,
        ws_url: str,
        *,
        timeout: float = 10.0,
        connection_factory: Callable[..., _WebSocketLike] | None = None,
    ) -> None:
        self.ws_url = ws_url
        self.timeout = float(timeout)
        self._connection_factory = connection_factory or _default_websocket_connection
        self._connection: _WebSocketLike | None = None
        self._next_id = 0

    def connect(self) -> None:
        if self._connection is not None:
            return
        try:
            self._connection = self._connection_factory(
                self.ws_url,
                timeout=self.timeout,
                suppress_origin=True,
            )
        except Exception as exc:
            raise BrowserBridgeError("无法连接浏览器调试接口，请确认浏览器仍在运行。") from exc

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.connect()
        assert self._connection is not None
        self._next_id += 1
        request_id = self._next_id
        try:
            self._connection.send(json.dumps({"id": request_id, "method": method, "params": params or {}}))
            while True:
                response = _safe_json_response(self._connection.recv())
                if response.get("id") != request_id:
                    continue
                if response.get("error"):
                    raise BrowserBridgeError(f"浏览器调试命令失败：{method}")
                result = response.get("result", {})
                return result if isinstance(result, dict) else {}
        except BrowserBridgeError:
            raise
        except Exception as exc:
            raise BrowserBridgeError("浏览器调试连接中断，请保持浏览器窗口打开后重试。") from exc

    def close(self) -> None:
        if self._connection is None:
            return
        try:
            self._connection.close()
        finally:
            self._connection = None


def _default_websocket_connection(url: str, *, timeout: float, suppress_origin: bool = True) -> _WebSocketLike:
    try:
        import websocket
    except ImportError as exc:  # pragma: no cover - project dependency normally supplies it
        raise BrowserBridgeError(
            "缺少 websocket-client，请运行：python -m pip install 'websocket-client>=1.8'"
        ) from exc
    return websocket.create_connection(url, timeout=timeout, suppress_origin=suppress_origin)


def _http_json(url: str, *, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "ReferenceDownloader browser bridge"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise BrowserBridgeError("无法访问浏览器调试接口。") from exc


def _debug_version(port: int, *, timeout: float = 1.0) -> dict[str, Any] | None:
    try:
        value = _http_json(f"http://127.0.0.1:{port}/json/version", timeout=timeout)
    except BrowserBridgeError:
        return None
    return value if isinstance(value, dict) else None


def _page_targets(port: int, *, timeout: float = 1.0) -> list[dict[str, Any]]:
    value = _http_json(f"http://127.0.0.1:{port}/json/list", timeout=timeout)
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict) and row.get("type") == "page"]


def _find_page_target(port: int, *, timeout: float = 1.0) -> dict[str, Any] | None:
    try:
        targets = _page_targets(port, timeout=timeout)
    except BrowserBridgeError:
        return None
    usable = [t for t in targets if isinstance(t.get("webSocketDebuggerUrl"), str)]
    for target in usable:
        try:
            if urlsplit(str(target.get("url") or "")).hostname == "ieeexplore.ieee.org":
                return target
        except ValueError:
            continue
    if usable:
        return usable[0]
    return None


def _discover_debug_ports() -> list[int]:
    """Return common local CDP ports that are actually serving a browser."""
    return [port for port in DEFAULT_DEBUG_PORTS if _debug_version(port) is not None]


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _browser_candidates(name: str) -> list[Path]:
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("PROGRAMFILES", "")
    program_files_x86 = os.environ.get("PROGRAMFILES(X86)", "")
    candidates: dict[str, list[str]] = {
        "chrome": [
            str(Path(local_app_data) / "Google/Chrome/Application/chrome.exe"),
            str(Path(program_files) / "Google/Chrome/Application/chrome.exe"),
            str(Path(program_files_x86) / "Google/Chrome/Application/chrome.exe"),
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
        ],
        "edge": [
            str(Path(program_files_x86) / "Microsoft/Edge/Application/msedge.exe"),
            str(Path(program_files) / "Microsoft/Edge/Application/msedge.exe"),
            str(Path(local_app_data) / "Microsoft/Edge/Application/msedge.exe"),
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/usr/bin/microsoft-edge",
            "/usr/bin/microsoft-edge-stable",
        ],
    }
    result: list[Path] = []
    executable_names = {
        "chrome": ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"),
        "edge": ("microsoft-edge", "microsoft-edge-stable", "msedge"),
    }
    for executable in executable_names.get(name, ()):
        resolved = shutil.which(executable)
        if resolved:
            path = Path(resolved)
            if path not in result:
                result.append(path)
    for raw in candidates.get(name, []):
        path = Path(raw)
        if path.is_file() and path not in result:
            result.append(path)
    return result


def find_browser(browser: str = "auto") -> tuple[str, Path]:
    requested = browser.lower().strip()
    if requested not in {"auto", "chrome", "edge"}:
        raise BrowserBridgeError("浏览器只能选择 auto、chrome 或 edge。")
    names = ["edge", "chrome"] if requested == "auto" else [requested]
    for name in names:
        candidates = _browser_candidates(name)
        if candidates:
            return name, candidates[0]
    raise BrowserBridgeError(
        "没有找到 Chrome 或 Edge。请安装其中一个浏览器，或使用 --port 连接已启用远程调试的浏览器。"
    )


def _load_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(path: Path, *, port: int, browser: str, profile_dir: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        path,
        json.dumps(
            {"port": int(port), "browser": browser, "profile_dir": str(profile_dir)},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )


def _wait_for_debug_endpoint(port: int, *, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(1.0, float(timeout))
    while time.monotonic() < deadline:
        version = _debug_version(port)
        if version and isinstance(version.get("Browser"), str):
            return version
        time.sleep(0.2)
    raise BrowserBridgeError(
        "浏览器启动后没有打开调试接口。请关闭占用专用配置目录的浏览器后重试，或手动指定 --port。"
    )


def _wait_for_page_target(port: int, *, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + max(1.0, float(timeout))
    while time.monotonic() < deadline:
        target = _find_page_target(port)
        if target:
            return target
        time.sleep(0.2)
    raise BrowserBridgeError("浏览器没有可用的网页标签页。请保持 IEEE 页面打开后重试。")


def _is_login_page(snapshot: dict[str, Any]) -> bool:
    url = str(snapshot.get("href") or "").lower()
    title = str(snapshot.get("title") or "").lower()
    body = str(snapshot.get("body") or "").lower()
    login_routes = ("/login", "/signin", "/sign-in", "authenticate", "sso/login")
    if any(marker in url for marker in login_routes):
        return True
    if any(marker in title for marker in ("sign in", "log in", "login", "登录")):
        return True
    return any(marker in body for marker in ("sign in", "log in", "login to ieee", "登录")) and not any(
        marker in body for marker in ("sign out", "log out", "logout", "退出登录")
    )


def _is_authenticated(
    snapshot: dict[str, Any],
    *,
    cookie_count: int,
    min_cookies: int,
    cookie_changed: bool = False,
    page_changed: bool = False,
) -> bool:
    # Page markers are login evidence only, never proof of full-text access.
    try:
        url = urlsplit(str(snapshot.get("href") or ""))
    except ValueError:
        return False
    if url.scheme != "https" or url.hostname != "ieeexplore.ieee.org":
        return False
    if cookie_count < max(1, int(min_cookies)) or _is_login_page(snapshot):
        return False
    body = str(snapshot.get("body") or "").lower()
    return any(marker in body for marker in ("sign out", "log out", "logout", "退出登录"))


def _cookie_signature(cookies: Iterable[dict[str, Any]]) -> str:
    """Create a private change detector without exposing Cookie data."""
    parts = []
    for row in cookies:
        parts.append(
            "|".join(
                str(row.get(key) or "")
                for key in ("domain", "path", "name", "value", "expirationDate", "session")
            )
        )
    payload = "\n".join(sorted(parts)).encode("utf-8", errors="ignore")
    return hashlib.sha256(payload).hexdigest()


def _page_snapshot(client: CdpClient) -> dict[str, Any]:
    result = client.call(
        "Runtime.evaluate",
        {
            "expression": (
                "JSON.stringify({href: location.href, title: document.title, "
                "body: ((document.body && document.body.innerText) || '').slice(0, 8000)})"
            ),
            "returnByValue": True,
        },
    )
    value = result.get("result", {}).get("value") if isinstance(result.get("result"), dict) else None
    if not isinstance(value, str):
        return {}
    try:
        parsed = json.loads(value)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


class BrowserCookieBridge:
    """Launch or reuse a dedicated browser and export authenticated site cookies."""

    def __init__(
        self,
        *,
        site: str = DEFAULT_SITE,
        browser: str = "auto",
        profile_dir: Path | str | None = None,
        port: int | None = None,
        startup_timeout: float = DEFAULT_STARTUP_TIMEOUT,
        login_timeout: float = DEFAULT_LOGIN_TIMEOUT,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        min_cookies: int = 1,
        launch_dedicated: bool = False,
        state_file: Path | str | None = None,
        progress_callback: Callable[[str], None] | None = None,
        connection_factory: Callable[..., _WebSocketLike] | None = None,
    ) -> None:
        if site not in SITE_CONFIGS:
            raise BrowserBridgeError(f"不支持的网站：{site}")
        self.site = site
        self.config = SITE_CONFIGS[site]
        self.browser = browser
        self.profile_dir = (Path(profile_dir).expanduser() if profile_dir else default_profile_dir(site, browser)).resolve()
        self.port = int(port) if port else None
        self.startup_timeout = float(startup_timeout)
        self.login_timeout = float(login_timeout)
        self.poll_interval = max(0.2, float(poll_interval))
        self.min_cookies = max(1, int(min_cookies))
        self.launch_dedicated = bool(launch_dedicated)
        profile_key = hashlib.sha256(str(self.profile_dir).encode()).hexdigest()[:16]
        self.state_file = Path(state_file).expanduser() if state_file else _default_state_dir() / f"{site}-{browser}-{profile_key}.json"
        self.progress_callback = progress_callback or (lambda _message: None)
        self.connection_factory = connection_factory
        self.session: BrowserSession | None = None
        self.client: CdpClient | None = None

    def _progress(self, message: str) -> None:
        try:
            self.progress_callback(message)
        except Exception:
            pass

    def _connect_existing(self, port: int) -> BrowserSession | None:
        if _debug_version(port) is None:
            return None
        target = _find_page_target(port)
        if not target:
            return None
        ws_url = target.get("webSocketDebuggerUrl")
        if not isinstance(ws_url, str) or not ws_url:
            return None
        return BrowserSession(
            port=port,
            ws_url=ws_url,
            browser_path=None,
            profile_dir=self.profile_dir,
            target_id=str(target.get("id") or ""),
        )

    def open(self) -> BrowserSession:
        if self.session is not None and self.client is not None:
            return self.session
        state = _load_state(self.state_file)
        candidate_ports = [self.port] if self.port else _discover_debug_ports()
        saved_port = state.get("port")
        saved_profile = state.get("profile_dir")
        matching_state = (
            isinstance(saved_profile, str)
            and Path(saved_profile).expanduser().resolve() == self.profile_dir
            and (self.browser == "auto" or state.get("browser") == self.browser)
        )
        if self.launch_dedicated and not candidate_ports and matching_state and isinstance(saved_port, int) and 0 < saved_port < 65536:
            candidate_ports.append(saved_port)
        for candidate in candidate_ports:
            existing = self._connect_existing(candidate)
            if existing:
                self.session = existing
                self.port = candidate
                self._progress("已连接到现有专用浏览器会话。")
                break

        if self.port and self.session is None:
            raise BrowserBridgeError("指定端口没有可用浏览器，请确认远程调试会话仍在运行。")

        if self.session is None and not self.launch_dedicated:
            raise BrowserBridgeError(
                "没有找到可连接的已打开浏览器。请用带 --remote-debugging-port=9222 的 Edge/Chrome 启动，"
                "或显式添加 --launch-dedicated 使用专用浏览器。"
            )

        if self.session is None:
            browser_name, browser_path = find_browser(self.browser)
            port = self.port or _find_free_port()
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            args = [
                str(browser_path),
                f"--remote-debugging-port={port}",
                "--remote-debugging-address=127.0.0.1",
                f"--user-data-dir={self.profile_dir}",
                "--new-window",
                "--no-first-run",
                "--no-default-browser-check",
                self.config.login_url,
            ]
            try:
                process = subprocess.Popen(
                    args,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                )
            except OSError as exc:
                raise BrowserBridgeError(f"无法启动 {browser_name}，请确认浏览器可执行文件正常。") from exc
            try:
                _wait_for_debug_endpoint(port, timeout=self.startup_timeout)
                target = _wait_for_page_target(port, timeout=self.startup_timeout)
            except Exception:
                if process.poll() is None:
                    process.terminate()
                raise
            ws_url = target.get("webSocketDebuggerUrl")
            if not isinstance(ws_url, str) or not ws_url:
                if process.poll() is None:
                    process.terminate()
                raise BrowserBridgeError("浏览器网页标签页没有提供调试连接地址。")
            self.session = BrowserSession(
                port=port,
                ws_url=ws_url,
                browser_path=browser_path,
                profile_dir=self.profile_dir,
                process=process,
                started_by_bridge=True,
                target_id=str(target.get("id") or ""),
            )
            self.port = port
            _save_state(self.state_file, port=port, browser=browser_name, profile_dir=self.profile_dir)
            self._progress(f"已启动 {browser_name} 专用浏览器。")

        assert self.session is not None
        self.client = CdpClient(
            self.session.ws_url,
            timeout=min(10.0, max(2.0, self.startup_timeout)),
            connection_factory=self.connection_factory,
        )
        self.client.call("Page.enable")
        self.client.call("Runtime.enable")
        self.client.call("Network.enable")
        return self.session

    def _refresh_page_target(self) -> None:
        """Follow a new IEEE tab and reconnect after a target disappears."""
        assert self.session is not None
        target = _find_page_target(self.session.port)
        if not target:
            raise BrowserBridgeError("正在等待浏览器网页标签页。")
        ws_url = str(target.get("webSocketDebuggerUrl") or "")
        if self.client is not None and ws_url == self.session.ws_url:
            return
        self.close_connection()
        self.session.ws_url = ws_url
        self.session.target_id = str(target.get("id") or "")
        self.client = CdpClient(ws_url, connection_factory=self.connection_factory)
        self.client.call("Page.enable")
        self.client.call("Runtime.enable")
        self.client.call("Network.enable")

    def _navigate_to_login(self) -> None:
        assert self.client is not None
        self.client.call("Page.navigate", {"url": self.config.login_url})

    def wait_for_login(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        assert self.client is not None
        deadline = time.monotonic() + max(1.0, self.login_timeout)
        last_status = ""
        baseline_signature: str | None = None
        baseline_href = ""
        while time.monotonic() < deadline:
            try:
                self._refresh_page_target()
                assert self.client is not None
                snapshot = _page_snapshot(self.client)
                cookies_result = self.client.call("Network.getAllCookies")
            except BrowserBridgeError:
                self.close_connection()
                time.sleep(self.poll_interval)
                continue
            raw_cookies = cookies_result.get("cookies", [])
            if not isinstance(raw_cookies, list):
                raw_cookies = []
            site_cookies = filter_site_cookies(raw_cookies, site=self.site)
            current_signature = _cookie_signature(site_cookies)
            current_href = str(snapshot.get("href") or "")
            if baseline_signature is None:
                baseline_signature = current_signature
                baseline_href = current_href
            status = "登录页面已打开，请在浏览器中完成 IEEE 登录。"
            if _is_authenticated(
                snapshot,
                cookie_count=len(site_cookies),
                min_cookies=self.min_cookies,
                cookie_changed=current_signature != baseline_signature,
                page_changed=current_href != baseline_href,
            ):
                self._progress("已检测到 IEEE 登录迹象，全文访问权限仍需运行 Cookie 检查确认。")
                return snapshot, site_cookies
            if _is_login_page(snapshot):
                status = "请在打开的浏览器中完成 IEEE 登录，登录成功前不要关闭窗口。"
            elif len(site_cookies) < self.min_cookies:
                status = "正在等待 IEEE 登录 Cookie，请保持浏览器窗口和登录页面打开。"
            if status != last_status:
                self._progress(status)
                last_status = status
            time.sleep(self.poll_interval)
        raise BrowserBridgeError(
            "等待 IEEE 登录超时。请在浏览器完成登录并保持窗口打开，然后再次运行提取命令。"
        )

    def export(self, output_path: Path | str, *, navigate: bool = True) -> dict[str, Any]:
        self.open()
        assert self.client is not None
        if navigate:
            self._progress("正在打开 IEEE 登录页面。")
            self._navigate_to_login()
        _snapshot, cookies = self.wait_for_login()
        summary = write_cookie_export(output_path, cookies)
        summary.update(
            {
                "login_evidence": "page_marker",
                "full_text_access": "not_checked",
                "site": self.site,
                "browser_port": self.session.port if self.session else None,
                "profile_dir": str(self.profile_dir),
                "browser_kept_open": True,
            }
        )
        self._progress(
            f"Cookie 已安全写入 {summary['output']}（条目 {summary['cookie_count']}）。浏览器将保持打开。"
        )
        return summary

    def close_connection(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None

    def close_browser(self) -> None:
        """Close a browser process started by this bridge when explicitly requested."""
        self.close_connection()
        if self.session and self.session.started_by_bridge and self.session.process:
            if self.session.process.poll() is None:
                self.session.process.terminate()
        self.session = None

    def __enter__(self) -> "BrowserCookieBridge":
        self.open()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close_connection()


def extract_browser_cookies(
    output_path: Path | str,
    *,
    site: str = DEFAULT_SITE,
    browser: str = "auto",
    profile_dir: Path | str | None = None,
    port: int | None = None,
    startup_timeout: float = DEFAULT_STARTUP_TIMEOUT,
    login_timeout: float = DEFAULT_LOGIN_TIMEOUT,
    poll_interval: float = DEFAULT_POLL_INTERVAL,
    min_cookies: int = 1,
    navigate: bool = True,
    launch_dedicated: bool = False,
    progress_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Convenience API that leaves the browser process running."""
    bridge = BrowserCookieBridge(
        site=site,
        browser=browser,
        profile_dir=profile_dir,
        port=port,
        startup_timeout=startup_timeout,
        login_timeout=login_timeout,
        poll_interval=poll_interval,
        min_cookies=min_cookies,
        launch_dedicated=launch_dedicated,
        progress_callback=progress_callback,
    )
    try:
        return bridge.export(output_path, navigate=navigate)
    finally:
        bridge.close_connection()
