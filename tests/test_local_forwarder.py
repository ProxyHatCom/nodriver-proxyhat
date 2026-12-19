"""Chrome gets a local forwarder that adds the gateway login (microsoft/playwright#40194)."""

import asyncio
import base64
import socket
import sys
import threading
from types import ModuleType

import pytest
from proxyhat import forwarder

from nodriver_proxyhat import proxy as proxy_mod
from nodriver_proxyhat import proxyhat_browser


class _Browser:
    def __init__(self, browser_args, kwargs=None, process=None):
        self.browser_args = browser_args
        self.kwargs = kwargs or {}
        self.stops = 0
        self.main_tab = None  # the forwarder path must not touch CDP
        if process is not None:
            self._process = process

    def stop(self):
        self.stops += 1


class _Process:
    """Stands in for nodriver's ``asyncio.subprocess.Process``."""

    def __init__(self):
        self.exited = asyncio.Event()

    async def wait(self):
        await self.exited.wait()
        return 0


class _Config:
    """The parts of ``nodriver.Config`` the wrapper relies on."""

    def __init__(self, host=None, port=None, args=()):
        self.host, self.port = host, port
        self._browser_args = list(args)

    def add_argument(self, arg):
        self._browser_args.append(arg)


@pytest.fixture
def started(monkeypatch):
    """A fake ``nodriver`` whose ``start`` returns a new browser each call."""
    browsers = []

    async def start(*, browser_args=None, **kwargs):
        browsers.append(_Browser(browser_args, kwargs))
        return browsers[-1]

    nodriver = ModuleType("nodriver")
    nodriver.start = start
    monkeypatch.setitem(sys.modules, "nodriver", nodriver)
    return browsers


@pytest.fixture(autouse=True)
def _forwarder_on(monkeypatch):
    monkeypatch.delenv("PROXYHAT_LOCAL_FORWARDER", raising=False)
    yield
    with forwarder._shared_lock:
        leftovers = [fwd for fwd, _ in forwarder._shared.values()]
        forwarder._shared.clear()
    for fwd in leftovers:
        fwd.close()


def _local_of(browser) -> str:
    flags = [arg for arg in browser.browser_args if arg.startswith("--proxy-server=")]
    assert len(flags) == 1
    return flags[0].removeprefix("--proxy-server=")


def _is_listening(local: str) -> bool:
    port = int(local.rsplit(":", 1)[1])
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except OSError:
        return False
    return True


class _FakeGateway:
    """Accepts one CONNECT, records it, answers 200 and echoes the tunnel."""

    def __init__(self):
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.request = b""
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        conn, _ = self.sock.accept()
        with conn:
            while b"\r\n\r\n" not in self.request:
                self.request += conn.recv(4096)
            conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            conn.sendall(conn.recv(4096))


def test_chrome_points_at_a_local_forwarder_and_gets_no_password(started):
    browser = asyncio.run(
        proxyhat_browser(username="ph-1", password="secret", browser_args=["--window-size=1920,1080"])
    )
    local = _local_of(browser)
    assert local.startswith("http://127.0.0.1:")
    assert _is_listening(local)
    assert "--window-size=1920,1080" in browser.browser_args
    assert not any("secret" in arg or "gate.proxyhat.com" in arg for arg in browser.browser_args)


def test_the_login_reaches_the_gateway(started, monkeypatch):
    gate = _FakeGateway()
    monkeypatch.setattr(proxy_mod, "PROXYHAT_GATEWAY", "127.0.0.1")
    monkeypatch.setattr(proxy_mod, "PROXYHAT_PORT_HTTP", gate.port)
    browser = asyncio.run(proxyhat_browser(username="ph-1", password="secret", country="de"))

    port = int(_local_of(browser).rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
        conn.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
        head = b""
        while b"\r\n\r\n" not in head:
            head += conn.recv(4096)
        assert head.startswith(b"HTTP/1.1 200")
        conn.sendall(b"ping")
        assert conn.recv(4) == b"ping"

    auth = next(line for line in gate.request.split(b"\r\n") if line.lower().startswith(b"proxy-authorization:"))
    user, _, password = base64.b64decode(auth.split()[-1]).decode().partition(":")
    assert user.startswith("ph-1-country-de-sid-") and user.endswith("-ttl-30m")
    assert password == "secret"


def test_stop_stops_the_browser_and_the_forwarder(started):
    browser = asyncio.run(proxyhat_browser(username="ph-1", password="secret"))
    local = _local_of(browser)
    browser.stop()
    assert browser.stops == 1
    assert not _is_listening(local)
    browser.stop()  # nodriver's exit hook may stop it again
    assert browser.stops == 2


def test_a_second_stop_keeps_a_shared_forwarder_for_the_other_browser(started):
    first = asyncio.run(proxyhat_browser(username="ph-1", password="secret", sticky=False))
    second = asyncio.run(proxyhat_browser(username="ph-1", password="secret", sticky=False))
    local = _local_of(first)
    assert _local_of(second) == local  # same rotating login, one forwarder
    first.stop()
    first.stop()
    assert _is_listening(local)
    second.stop()
    assert not _is_listening(local)


def test_each_sticky_browser_gets_its_own_forwarder(started):
    first = asyncio.run(proxyhat_browser(username="ph-1", password="secret"))
    second = asyncio.run(proxyhat_browser(username="ph-1", password="secret"))
    assert _local_of(first) != _local_of(second)  # one sid each, so one exit IP each


def test_a_failed_start_releases_the_forwarder(monkeypatch):
    async def start(**kwargs):
        raise RuntimeError("no chrome")

    nodriver = ModuleType("nodriver")
    nodriver.start = start
    monkeypatch.setitem(sys.modules, "nodriver", nodriver)
    with pytest.raises(RuntimeError, match="no chrome"):
        asyncio.run(proxyhat_browser(username="ph-1", password="secret"))
    assert forwarder._shared == {}


def test_opt_out_keeps_the_gateway_flag_and_cdp_auth(monkeypatch):
    monkeypatch.setenv("PROXYHAT_LOCAL_FORWARDER", "0")
    calls = []

    async def enable(tab, username, password):
        calls.append((username, password))

    monkeypatch.setattr(proxy_mod, "enable_proxy_auth", enable)
    browsers = []

    async def start(*, browser_args, **kwargs):
        browsers.append(_Browser(browser_args))
        return browsers[-1]

    nodriver = ModuleType("nodriver")
    nodriver.start = start
    monkeypatch.setitem(sys.modules, "nodriver", nodriver)
    asyncio.run(proxyhat_browser(username="ph-1", password="secret", sticky=False))
    assert browsers[0].browser_args == ["--proxy-server=gate.proxyhat.com:8080"]
    assert calls == [("ph-1-country-any", "secret")]
    assert forwarder._shared == {}


@pytest.fixture
def cdp_auth(monkeypatch):
    calls = []

    async def enable(tab, username, password):
        calls.append((username, password))

    monkeypatch.setattr(proxy_mod, "enable_proxy_auth", enable)
    return calls


def test_attaching_to_a_running_chrome_uses_cdp_auth(started, cdp_auth):
    # nodriver launches nothing when host and port are both set: a --proxy-server
    # flag would go nowhere, so only the CDP auth handler can log that Chrome in.
    asyncio.run(proxyhat_browser(username="ph-1", password="secret", sticky=False, host="127.0.0.1", port=9222))
    assert cdp_auth == [("ph-1-country-any", "secret")]
    assert forwarder._shared == {}


def test_attaching_through_a_config_uses_cdp_auth(started, cdp_auth):
    config = _Config(host="127.0.0.1", port=9222)
    asyncio.run(proxyhat_browser(username="ph-1", password="secret", sticky=False, config=config))
    assert cdp_auth == [("ph-1-country-any", "secret")]
    assert forwarder._shared == {}


def test_a_config_gets_the_forwarder_flag_on_a_copy(started):
    # nodriver ignores browser_args when it gets a Config.
    config = _Config(args=["--window-size=1920,1080", "--proxy-server=gate.proxyhat.com:8080"])
    browser = asyncio.run(proxyhat_browser(username="ph-1", password="secret", config=config))
    used = browser.kwargs["config"]
    assert used is not config
    assert config._browser_args == ["--window-size=1920,1080", "--proxy-server=gate.proxyhat.com:8080"]
    flags = [arg for arg in used._browser_args if arg.startswith("--proxy-server=")]
    assert len(flags) == 1 and flags[0].startswith("--proxy-server=http://127.0.0.1:")
    assert "--window-size=1920,1080" in used._browser_args
    assert browser.browser_args is None


def test_a_config_gets_the_gateway_flag_when_opted_out(started, cdp_auth, monkeypatch):
    monkeypatch.setenv("PROXYHAT_LOCAL_FORWARDER", "0")
    config = _Config()
    browser = asyncio.run(proxyhat_browser(username="ph-1", password="secret", sticky=False, config=config))
    assert browser.kwargs["config"]._browser_args == ["--proxy-server=gate.proxyhat.com:8080"]
    assert cdp_auth == [("ph-1-country-any", "secret")]


def test_a_chrome_that_exits_by_itself_releases_the_forwarder(monkeypatch):
    browsers = []

    async def start(*, browser_args=None, **kwargs):
        browsers.append(_Browser(browser_args, kwargs, process=_Process()))
        return browsers[-1]

    nodriver = ModuleType("nodriver")
    nodriver.start = start
    monkeypatch.setitem(sys.modules, "nodriver", nodriver)

    async def scenario():
        browser = await proxyhat_browser(username="ph-1", password="secret")
        local = _local_of(browser)
        assert _is_listening(local)
        browser._process.exited.set()  # Chrome crashed; nobody calls stop()
        for _ in range(100):
            if forwarder._shared == {}:
                break
            await asyncio.sleep(0.01)
        assert forwarder._shared == {}
        assert not _is_listening(local)
        browser.stop()  # a later stop() does not release it twice
        assert browser.stops == 1

    asyncio.run(scenario())


def test_a_stop_that_raises_still_releases_the_forwarder(monkeypatch):
    class _BrokenBrowser(_Browser):
        def stop(self):
            raise RuntimeError("terminate failed")

    async def start(*, browser_args=None, **kwargs):
        return _BrokenBrowser(browser_args, kwargs)

    nodriver = ModuleType("nodriver")
    nodriver.start = start
    monkeypatch.setitem(sys.modules, "nodriver", nodriver)
    browser = asyncio.run(proxyhat_browser(username="ph-1", password="secret"))
    local = _local_of(browser)
    with pytest.raises(RuntimeError, match="terminate failed"):
        browser.stop()
    assert forwarder._shared == {}
    assert not _is_listening(local)
