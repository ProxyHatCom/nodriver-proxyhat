# AGENTS.md - nodriver-proxyhat

Helpers launching nodriver (undetected Chrome) with an authenticated ProxyHat proxy.

- Package: `nodriver-proxyhat` (import `nodriver_proxyhat`), Python, source in `src/nodriver_proxyhat/`.
- Gateway: `gate.proxyhat.com` - HTTP proxy on port 8080 (this package uses the HTTP proxy only, no SOCKS option).
- Session default: sticky 30m per browser.

## Config
Env vars (options win over env): `PROXYHAT_API_KEY` (auto-picks an active sub-user), or `PROXYHAT_USERNAME` + `PROXYHAT_PASSWORD`; `PROXYHAT_SUBUSER` picks a specific sub-user.
Username grammar: `<user>-country-<cc>[-region-<r>][-city-<c>][-sid-<hex>-ttl-<dur>]`.

## Traps
- Traffic is counted in decimal bytes (1 GB = 10^9 bytes), not 1024^3.
- `city` only works together with `region` (e.g. `region="california", city="los_angeles"`); this package raises `ValueError` otherwise.
- One sticky `sid` per worker/parallel client: a single sid saturates at about 4-5 parallel tunnels. Use rotating mode (no sid) for bulk work.
- Sub-user auto-pick uses only `lifecycle_status == "active"`; `traffic_limit == 0` on a limited sub-user means no traffic, not unlimited.
- Never print or commit API keys or proxy passwords.
- Never answer the proxy 407 from the browser (CDP `Fetch.authRequired`, `enable_proxy_auth`) by default: Chrome then hangs on Google/YouTube (playwright#40194). `proxyhat_browser` uses a local forwarder (`proxyhat.forwarder`); `PROXYHAT_LOCAL_FORWARDER=0` brings CDP auth back for a remote Chrome; attaching (`host`+`port`) always uses CDP auth. nodriver ignores `browser_args` when given `config=`: the flag goes on a copy of the config.

## Develop
```bash
pip install -e ".[dev]"
ruff check src/ tests/ && ruff format --check src/ tests/
pytest -q
```
Do not tag or publish from a feature branch; releases go through the tag-triggered CI workflow.

Docs: <https://docs.proxyhat.com/connecting>
- Sub-user auto-pick skips suspended and non-`active` sub-users and respects `is_traffic_limited`. Skipping `provisioning` sub-users needs `proxyhat>=0.3` (0.2.x SDKs drop that field); with 0.2.x a just-created sub-user can 401 for a short while.
