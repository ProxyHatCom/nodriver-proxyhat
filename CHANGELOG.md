# Changelog

All notable changes to this project are documented here. Format: [Keep a Changelog](https://keepachangelog.com/).

## [0.3.0] - 2026-12-19

### Fixed
- Google and YouTube no longer hang. With CDP proxy auth (`Fetch.authRequired`), Chrome's restarted request after their HTTP/2 `ACCEPT_CH` frame never completes (microsoft/playwright#40194). `proxyhat_browser()` now starts a local forwarder on 127.0.0.1 (`proxyhat.forwarder`) that adds the gateway login, and launches Chrome with `--proxy-server=http://127.0.0.1:<port>`. `browser.stop()` stops it too, and so does Chrome exiting by itself (crash, closed window). Measured through the gateway with nodriver 0.50.99: Google about 2.5 s and YouTube about 15 s through the forwarder; with CDP auth both timed out.

### Changed
- Requires `proxyhat>=0.5,<0.6` (the forwarder).
- **Breaking for a Chrome on another host or in another container:** it can't reach 127.0.0.1. Set `PROXYHAT_LOCAL_FORWARDER=0` to keep the 0.2 behaviour (gateway flag + CDP auth).
- The forwarder has no password: any local process can use it while the browser runs.
- Attaching to a running Chrome (`host=` and `port=`) keeps CDP auth: nodriver does not launch that Chrome, so a forwarder flag would never reach it.
- With `config=` (a `nodriver.Config`, which makes nodriver ignore `browser_args`) the proxy flag is now put on a copy of the config, replacing any `--proxy-server` on it. In 0.2 the flag was silently dropped there and Chrome went out without the proxy.
- The `nodriver.Config` you pass is no longer changed. In 0.2 nodriver wrote the started Chrome's host/port into it, so passing the same config again silently attached to the first Chrome; now each call starts its own. Pass a fresh `Config` per browser.

## [0.2.0] - 2026-12-16

- Requires `proxyhat>=0.3.0,<0.4`. The SDK now returns `socks5h://` for SOCKS5, so hostnames resolve at the gateway; auto-pick also skips `provisioning` sub-users.
### Fixed
- Sub-user auto-pick now only considers `lifecycle_status == "active"` sub-users, skips `provisioning` ones, and treats a traffic cap as binding only when `is_traffic_limited` is set (`traffic_limit == 0` on a limited sub-user means no traffic, never unlimited).
- `city` without `region` now raises a clear `ValueError` instead of building a username the gateway cannot resolve.

### Changed
- README: valid region/city example (`california` / `los_angeles`), a "Parallel use" note (one `sid` per worker; one sid saturates at ~4-5 parallel tunnels), 195+ countries, deep link to the gateway docs; added `AGENTS.md`.
- Upper bounds on upstream dependency ranges at the next major (verified against the latest upstream release in CI).
- compat.yml: keepalive step re-enables the workflow on every run so GitHub's 60-day inactivity auto-disable cannot silence the watchdog.

