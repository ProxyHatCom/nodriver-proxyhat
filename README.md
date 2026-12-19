# nodriver-proxyhat

Route [nodriver](https://github.com/ultrafunkamsterdam/nodriver) — the successor to undetected-chromedriver — through [ProxyHat](https://proxyhat.com?utm_source=github&utm_medium=readme&utm_campaign=nodriver) residential proxies. **Authenticated** gateway proxies wired into nodriver through a local forwarder (Google and YouTube load; no CDP auth hang), plus a sticky residential IP pinned for the whole session, geo-targeting, and rotation.

[![CI](https://github.com/ProxyHatCom/nodriver-proxyhat/actions/workflows/ci.yml/badge.svg)](https://github.com/ProxyHatCom/nodriver-proxyhat/actions/workflows/ci.yml)
[![Compatible with nodriver latest](https://github.com/ProxyHatCom/nodriver-proxyhat/actions/workflows/compat.yml/badge.svg)](https://github.com/ProxyHatCom/nodriver-proxyhat/actions/workflows/compat.yml)
[![PyPI](https://img.shields.io/pypi/v/nodriver-proxyhat)](https://pypi.org/project/nodriver-proxyhat/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> [!TIP]
> **Recommended proxies — [ProxyHat](https://proxyhat.com?utm_source=github&utm_medium=readme&utm_campaign=nodriver&utm_content=callout) residential IPs.** Every feature in this package is tested end-to-end against ProxyHat and works great. First-class integration; also works with any proxy, or none.


## Why

Chrome's `--proxy-server` flag **can't carry a username and password**, so pointing an undetected browser at a credentialed residential gateway normally means a manual CDP dance. And running a real browser from a datacenter IP gets flagged, CAPTCHA-walled, and blocked anyway — exactly what you're using nodriver to avoid.

`nodriver-proxyhat` fixes both. It plugs ProxyHat's residential IPs (50M+ across 150+ countries) into nodriver and handles gateway auth with a small local forwarder: Chrome talks to `127.0.0.1` without a password, and the forwarder adds your login on the way to the gateway. One pinned residential IP per session by default, so cookies and fingerprint stay consistent while your script works.

## Install

```bash
pip install nodriver-proxyhat nodriver
```

`nodriver` is a peer dependency — bring your own version (and its Chrome). The `proxyhat_browser_args()` / `proxyhat_auth()` helpers work without it; `proxyhat_browser()` needs nodriver installed.

## Quick start

```python
import nodriver as uc
from nodriver_proxyhat import proxyhat_browser

async def main():
    # An API key (PROXYHAT_API_KEY) auto-selects an active residential sub-user:
    browser = await proxyhat_browser(country="us")   # sticky US IP for the whole session
    page = await browser.get("https://httpbin.org/ip")
    print(await page.get_content())
    browser.stop()

uc.loop().run_until_complete(main())
```

Get an API key at [proxyhat.com](https://proxyhat.com?utm_source=github&utm_medium=readme&utm_campaign=nodriver).

`proxyhat_browser(...)` calls `nodriver.start(...)` for you and forwards any extra keyword arguments (`headless`, `user_data_dir`, `browser_args`, …) unchanged.

## Credentials

Pass them explicitly or via environment variables — options win over env:

| Option | Env var | Notes |
|---|---|---|
| `api_key` | `PROXYHAT_API_KEY` | Auto-selects an active sub-user with remaining traffic |
| `sub_user` | `PROXYHAT_SUBUSER` | Pick a specific sub-user by uuid or name (with an API key) |
| `username` | `PROXYHAT_USERNAME` | Explicit gateway `proxy_username` (skips the API) |
| `password` | `PROXYHAT_PASSWORD` | Explicit gateway `proxy_password` |

## Targeting

```python
await proxyhat_browser(
    country="us",      # ISO code or "any" (default)
    region="california",
    city="los_angeles",
    filter="high",     # AI IP-quality tier
    sticky="30m",      # session lifetime (default); sticky=False rotates every request
    headless=True,     # any extra kwarg is forwarded to nodriver.start
)
```

The same targeting keyword arguments work on `proxyhat_auth(...)`.

### Sticky IP per session (default)

A browser session takes many steps against the same site — logging in, clicking, scrolling. If the exit IP changed mid-session the site would see a user teleporting between cities and block it. So this package is **sticky by default**: one residential IP is pinned for the whole session (`sticky="30m"`, renewed as you work), keeping cookies and fingerprint coherent.

Want a fresh IP on **every** request instead (e.g. many independent one-shot fetches)? Turn stickiness off:

```python
await proxyhat_browser(country="us", sticky=False)  # rotating residential IP per connection
```

Set a custom lifetime with `sticky="2h"`.

## How authentication works

A residential gateway needs a username (the ProxyHat targeting string) and a password, and Chrome's `--proxy-server` flag can't carry them. `proxyhat_browser` starts a local forwarder on `127.0.0.1` (`proxyhat.forwarder` from the official SDK) that holds the login and adds it to every tunnel it opens to `gate.proxyhat.com:8080`, and launches Chrome with `--proxy-server=http://127.0.0.1:<port>`. `browser.stop()` stops the forwarder too, and so does Chrome exiting on its own. With `config=` (a `nodriver.Config`) the flag goes on a copy of your config, since nodriver then ignores `browser_args`.

Why not answer the proxy's 407 over CDP (`Fetch.authRequired`), as 0.2 did? When the browser itself answers the challenge, Chrome hangs on Google and YouTube: their HTTP/2 `ACCEPT_CH` frame restarts the request, and the restarted request never completes ([microsoft/playwright#40194](https://github.com/microsoft/playwright/issues/40194); the same happens with CDP auth in nodriver). Measured through the gateway with nodriver 0.50: Google loads in about 2.5 s and YouTube in about 15 s through the forwarder; with CDP auth both time out.

- One forwarder per gateway login: rotating browsers with the same targeting share one, and each sticky browser gets its own.
- The forwarder has no password: while the browser runs, any process on the machine can send traffic through it on your account. Don't run it on a shared host or a shared CI runner.
- The forwarder runs inside your Python process. A Chrome on another host or in another container can't reach its `127.0.0.1`: set `PROXYHAT_LOCAL_FORWARDER=0` there, and `proxyhat_browser` points Chrome at the gateway and answers its 407 over CDP, as in 0.2 (Google and YouTube then hang). Attaching to a Chrome that is already running (`host=` and `port=`) works the same way, whatever the variable says: start that Chrome with `--proxy-server=gate.proxyhat.com:8080`, or with a forwarder of your own (see [Wiring it yourself](#wiring-it-yourself)).

The targeting username (e.g. `<user>-country-us-sid-<id>-ttl-30m`) is built by the official [`proxyhat`](https://pypi.org/project/proxyhat/) SDK, so a sticky session mints a single session id shared across the run.

This is the **HTTP gateway** (port 8080).

## Wiring it yourself

Prefer to drive `nodriver.start()` your way? Resolve the credentials, start the forwarder yourself and point Chrome at it:

```python
import nodriver as uc
from proxyhat.forwarder import acquire_local_proxy, release_local_proxy
from nodriver_proxyhat import proxyhat_auth

async def main():
    username, password = proxyhat_auth(country="de", sticky="1h")
    local = acquire_local_proxy("http://gate.proxyhat.com:8080", username, password)
    try:
        browser = await uc.start(browser_args=[f"--proxy-server={local}", "--headless=new"])
        page = await browser.get("https://httpbin.org/ip")
        print(await page.get_content())
        browser.stop()
    finally:
        release_local_proxy(local)

uc.loop().run_until_complete(main())
```

For a Chrome that can't reach your `127.0.0.1`, the 0.2 helpers are still there: `proxyhat_browser_args()` returns `["--proxy-server=gate.proxyhat.com:8080"]`, and `enable_proxy_auth(browser.main_tab, username, password)` answers the gateway's 407 over CDP (Google and YouTube hang with it, see above).

## Parallel use

A sticky `sid` pins one exit IP, and one `sid` saturates at roughly 4-5 parallel tunnels — past that the gateway starts refusing connections. Each `proxyhat_browser(...)` / `proxyhat_auth(...)` call mints its own `sid`, so start one browser (with its own proxy) per worker rather than pointing many parallel tabs/browsers at one proxy. For high-volume scraping pass `sticky=False` to rotate.

## Docs

Full gateway reference (username grammar, ports, sticky vs rotating, city needs region): <https://docs.proxyhat.com/connecting>. Agent-oriented notes: [AGENTS.md](AGENTS.md).

## License

MIT © [ProxyHat](https://proxyhat.com)
