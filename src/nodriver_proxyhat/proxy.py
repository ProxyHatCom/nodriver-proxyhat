"""Route a nodriver (undetected Chrome) browser through the ProxyHat gateway.

nodriver launches Chrome with ``nodriver.start(browser_args=[...])``, but Chrome's
``--proxy-server`` flag can't carry a username/password. nodriver gives raw CDP
access, so the credentialed residential gateway is authenticated the CDP way:
enable the Fetch domain with ``handle_auth_requests=True`` and answer
``Fetch.authRequired`` with the ProxyHat targeting username + sub-user password
(see :mod:`nodriver_proxyhat._auth`).

Three entry points:

- ``proxyhat_browser_args()`` — the ``--proxy-server`` launch flag for the gateway.
- ``proxyhat_auth()`` — the ``(username, password)`` for wiring the CDP auth
  handler yourself.
- ``proxyhat_browser()`` — start Chrome routed through ProxyHat, ready to browse.

``proxyhat_browser()`` does not use CDP auth by default. When the browser answers
the proxy's 407 itself (CDP ``Fetch.authRequired``, like Playwright's proxy
credentials), Chrome hangs on Google and YouTube: their HTTP/2 ``ACCEPT_CH`` frame
restarts the request and the restarted request never completes
(microsoft/playwright#40194). So it starts a local forwarder on 127.0.0.1
(``proxyhat.forwarder``) that adds the gateway login, and points
``--proxy-server`` at it. ``PROXYHAT_LOCAL_FORWARDER=0`` brings back the CDP auth
path, for a Chrome that runs on another host. Attaching to a Chrome that is
already running (``host=`` and ``port=``) always uses CDP auth: nodriver does not
launch that Chrome, so it never sees a ``--proxy-server`` flag from here.

This is the HTTP gateway (port 8080); CDP proxy auth applies to the HTTP proxy.
"""

from __future__ import annotations

import asyncio
import copy
import threading
from typing import TYPE_CHECKING, Any

from proxyhat import (
    PROXYHAT_GATEWAY,
    PROXYHAT_PORT_HTTP,
    build_proxy_username,
)
from proxyhat.forwarder import acquire_local_proxy, local_forwarder_enabled, release_local_proxy

from nodriver_proxyhat._auth import enable_proxy_auth
from nodriver_proxyhat._resolve import require_region_for_city, resolve_credentials

if TYPE_CHECKING:
    from nodriver import Browser

# A browser session takes many steps against the same site, so pin one
# residential IP for the whole session by default — keeps cookies and
# fingerprint consistent. sticky=False rotates a fresh IP per connection.
DEFAULT_STICKY = "30m"


def proxyhat_browser_args(**_targeting: Any) -> list[str]:
    """Return the Chrome launch args pointing nodriver at the ProxyHat gateway.

    Just ``["--proxy-server=gate.proxyhat.com:8080"]`` — the HTTP gateway host and
    port. Targeting (``country`` / ``region`` / ``city`` / ``sticky`` / ``filter``)
    is *not* encoded here, because Chrome's ``--proxy-server`` can't carry it: it
    lives in the CDP auth username built by :func:`proxyhat_auth` and applied by
    :func:`proxyhat_browser`. Targeting keyword arguments are accepted (so you can
    splat the same dict you pass to those) but do not change the returned flag.

    Merge the result into your own ``nodriver.start(browser_args=[...])`` call and
    wire auth yourself with :func:`proxyhat_auth` + ``enable_proxy_auth`` — or just
    use :func:`proxyhat_browser`. CDP auth hangs Google and YouTube (see the module
    docstring); to avoid it when wiring Chrome yourself, start
    ``proxyhat.forwarder.acquire_local_proxy(...)`` and pass its address instead.
    """
    return [f"--proxy-server={PROXYHAT_GATEWAY}:{PROXYHAT_PORT_HTTP}"]


def proxyhat_auth(
    *,
    api_key: str | None = None,
    username: str | None = None,
    password: str | None = None,
    sub_user: str | None = None,
    country: str | None = None,
    region: str | None = None,
    city: str | None = None,
    sticky: bool | str | None = DEFAULT_STICKY,
    filter: str | None = None,
) -> tuple[str, str]:
    """Resolve the ``(gateway_username, password)`` for the ProxyHat gateway.

    Resolves credentials (``api_key`` / ``PROXYHAT_API_KEY`` auto-picks an active
    sub-user, or pass explicit ``username`` / ``password``), then builds the
    targeting username — geo and stickiness reflected — with the official
    ``proxyhat`` SDK grammar. Feed the pair to a CDP ``Fetch.authRequired`` handler
    (``ProvideCredentials``) if you're wiring nodriver yourself; otherwise
    :func:`proxyhat_browser` does it for you.

    Sticky vs rotating:

    - ``sticky="30m"`` (default) or ``sticky=True`` pins one residential IP for
      the session — recommended for a browser.
    - ``sticky=False`` (or ``None``) rotates: a fresh residential IP per connection.
    - ``sticky="2h"`` sets a custom session lifetime.

    Geo/quality targeting: ``country`` (ISO code or ``"any"``), ``region``,
    ``city``, ``filter`` (AI IP-quality tier).
    """
    user, pw = resolve_credentials(
        api_key=api_key,
        username=username,
        password=password,
        sub_user=sub_user,
    )
    # Build the targeting username once so a sticky session mints a single sid
    # shared by every request the browser makes.
    require_region_for_city(region, city)
    gateway_username = build_proxy_username(
        user,
        country=country,
        region=region,
        city=city,
        sticky=sticky,
        filter=filter,
    )
    return gateway_username, pw


async def proxyhat_browser(
    *,
    api_key: str | None = None,
    username: str | None = None,
    password: str | None = None,
    sub_user: str | None = None,
    country: str | None = None,
    region: str | None = None,
    city: str | None = None,
    sticky: bool | str | None = DEFAULT_STICKY,
    filter: str | None = None,
    **start_kwargs: Any,
) -> Browser:
    """Start a nodriver Chrome routed through ProxyHat.

    Resolves credentials, starts a local forwarder on 127.0.0.1 that carries the
    ProxyHat targeting username + sub-user password to the gateway, and calls
    ``nodriver.start(browser_args=[...], **start_kwargs)`` with ``--proxy-server``
    pointing at it (with ``config=``, the flag goes on a copy of that config).
    Chrome itself gets no password, so Google and YouTube do not hang
    (microsoft/playwright#40194). ``browser.stop()`` also stops the forwarder.
    Returns the started ``Browser`` — navigate with ``await browser.get(url)``.

    The forwarder has no password: any local process can use it while the browser
    runs. With ``PROXYHAT_LOCAL_FORWARDER=0`` (for a Chrome on another host),
    ``--proxy-server`` points at the gateway and a CDP ``Fetch.authRequired``
    handler answers its 407 instead, as in 0.2. The same CDP handler is used when
    you attach to a Chrome that is already running (both ``host`` and ``port``):
    start that Chrome with ``--proxy-server=gate.proxyhat.com:8080`` yourself, and
    expect the Google/YouTube hang there (see the README for wiring a forwarder to
    your own Chrome).

    With ``config=`` (a ``nodriver.Config``), which makes nodriver ignore
    ``browser_args``, the proxy flag goes on a copy of your config and replaces any
    ``--proxy-server`` already on it; put your own flags on the config.

    Any extra keyword arguments (``headless``, ``user_data_dir``, ``sandbox``, …)
    are forwarded to ``nodriver.start``; if you pass your own ``browser_args`` they
    are merged with the ProxyHat flag. Sticky by default (one pinned IP for the
    whole session); pass ``sticky=False`` for a rotating IP. See :func:`proxyhat_auth`
    for the full targeting keyword set.

    ``nodriver`` is imported lazily — install it (``pip install nodriver-proxyhat[nodriver]``)
    to use this helper; :func:`proxyhat_browser_args` and :func:`proxyhat_auth` work
    without it.
    """
    gateway_username, pw = proxyhat_auth(
        api_key=api_key,
        username=username,
        password=password,
        sub_user=sub_user,
        country=country,
        region=region,
        city=city,
        sticky=sticky,
        filter=filter,
    )

    caller_args = list(start_kwargs.pop("browser_args", None) or [])

    # Imported lazily: nodriver is an optional (peer) dependency, so importing
    # this module never forces a Chrome/nodriver install.
    import nodriver

    if not local_forwarder_enabled() or _attaches_to_running_chrome(start_kwargs):
        launch = _start_kwargs(proxyhat_browser_args(), caller_args, start_kwargs)
        browser = await nodriver.start(**launch)
        await enable_proxy_auth(browser.main_tab, gateway_username, pw)
        return browser

    local = acquire_local_proxy(f"http://{PROXYHAT_GATEWAY}:{PROXYHAT_PORT_HTTP}", gateway_username, pw)
    try:
        browser = await nodriver.start(**_start_kwargs([f"--proxy-server={local}"], caller_args, start_kwargs))
    except BaseException:
        release_local_proxy(local)
        raise
    _release_on_stop(browser, local)
    return browser


def _attaches_to_running_chrome(start_kwargs: dict[str, Any]) -> bool:
    """nodriver attaches to a running Chrome instead of launching one when both host and port are set."""
    source: Any = start_kwargs.get("config")
    if source is None:
        return start_kwargs.get("host") is not None and start_kwargs.get("port") is not None
    return getattr(source, "host", None) is not None and getattr(source, "port", None) is not None


def _start_kwargs(proxy_args: list[str], caller_args: list[str], start_kwargs: dict[str, Any]) -> dict[str, Any]:
    """``nodriver.start`` keyword arguments that launch Chrome with ``proxy_args``.

    nodriver ignores ``browser_args`` when it gets a ``Config``, so then the proxy
    flag goes on a copy of that config (the caller's object is left alone),
    replacing any ``--proxy-server`` it already carries.
    """
    config = start_kwargs.get("config")
    if config is None:
        return {**start_kwargs, "browser_args": proxy_args + caller_args}
    config = copy.copy(config)
    config._browser_args = [arg for arg in getattr(config, "_browser_args", []) if not arg.startswith("--proxy-server")]
    for arg in proxy_args:
        config.add_argument(arg)
    return {**start_kwargs, "config": config}


def _release_on_stop(browser: Any, local: str) -> None:
    """Release the forwarder exactly once: on ``browser.stop()`` or when Chrome exits.

    nodriver's exit hook only stops browsers whose Chrome is still running, and a
    common pattern is ``if not browser.stopped: browser.stop()``. So a Chrome that
    crashed or was closed would keep its forwarder until the process ends: a
    watcher on the Chrome process releases it as soon as Chrome exits.
    """
    stop = browser.stop
    lock = threading.Lock()
    released = False

    def release_once() -> None:
        nonlocal released
        with lock:
            first, released = not released, True
        if first:
            release_local_proxy(local)

    def stop_and_release(*args: Any, **kwargs: Any) -> Any:
        try:
            return stop(*args, **kwargs)
        finally:
            release_once()

    browser.stop = stop_and_release

    process = getattr(browser, "_process", None)
    if process is None:
        return

    async def release_when_chrome_exits() -> None:
        try:
            await process.wait()
        except Exception:  # cannot tell if Chrome exited; stop() releases it
            return
        release_once()

    watcher = asyncio.ensure_future(release_when_chrome_exits())
    # The loop may finish while Chrome still runs; stop() releases it then.
    watcher._log_destroy_pending = False
    browser._proxyhat_exit_watcher = watcher  # keep a reference
