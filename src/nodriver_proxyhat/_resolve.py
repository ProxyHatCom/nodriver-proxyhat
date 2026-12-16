"""Gateway credential resolution for nodriver-proxyhat.

Mirrors the other ProxyHat integrations: explicit ``username``/``password``
(or ``PROXYHAT_USERNAME``/``PROXYHAT_PASSWORD``) win; otherwise an API key
(``PROXYHAT_API_KEY``) looks up your sub-users via the official ``proxyhat`` SDK
and picks an active one with remaining traffic — or the one named by ``sub_user``.
Everything here except the sub-user lookup is offline.
"""

from __future__ import annotations

import os

from proxyhat import ProxyHat


class ProxyHatConfigError(RuntimeError):
    """Raised when ProxyHat credentials cannot be resolved."""


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else None


def _is_usable(user: object) -> bool:
    """True if a sub-user can authenticate and still has traffic.

    Only ``lifecycle_status == "active"`` sub-users authenticate (an empty/missing
    status is treated as active), a ``provisioning`` one 401s until the proxy is
    registered, and a suspended one is refused. A traffic cap only applies when
    ``is_traffic_limited`` is set; then ``traffic_limit == 0`` means *no* traffic
    (never "unlimited") and the sub-user is spent once ``used_traffic >= traffic_limit``.
    """
    if getattr(user, "suspended_at", None) or getattr(user, "provisioning", False):
        return False
    if getattr(user, "lifecycle_status", None) not in (None, "", "active"):
        return False
    if getattr(user, "is_traffic_limited", False):
        return getattr(user, "used_traffic", 0) < getattr(user, "traffic_limit", 0)
    return True


def require_region_for_city(region: str | None, city: str | None) -> None:
    """Raise ``ValueError`` if a city is requested without a region.

    The gateway cannot resolve ``-city-`` without a ``-region-`` token, so the
    request would fail (or silently widen) upstream. Fail early with a clear message.
    """
    if city and not region:
        raise ValueError(
            "city targeting needs a region: pass region=... together with city=... "
            '(e.g. region="california", city="los_angeles").'
        )


def resolve_credentials(
    *,
    api_key: str | None = None,
    username: str | None = None,
    password: str | None = None,
    sub_user: str | None = None,
) -> tuple[str, str]:
    """Resolve a sub-user's ``(proxy_username, proxy_password)``.

    Options win over environment variables. Precedence:

    1. explicit ``username`` + ``password`` (``PROXYHAT_USERNAME`` / ``PROXYHAT_PASSWORD``)
    2. ``api_key`` (``PROXYHAT_API_KEY``) → auto-pick an active sub-user, or the
       one named by ``sub_user`` (``PROXYHAT_SUBUSER``).
    """
    username = username or _env("PROXYHAT_USERNAME")
    password = password or _env("PROXYHAT_PASSWORD")
    if username and password:
        return username, password

    api_key = api_key or _env("PROXYHAT_API_KEY")
    if not api_key:
        raise ProxyHatConfigError(
            "nodriver-proxyhat: no credentials. Pass api_key (or PROXYHAT_API_KEY), "
            "or username + password (PROXYHAT_USERNAME / PROXYHAT_PASSWORD)."
        )

    return _resolve_sub_user(api_key, sub_user or _env("PROXYHAT_SUBUSER"))


def _resolve_sub_user(api_key: str, want: str | None) -> tuple[str, str]:
    users = ProxyHat(api_key=api_key).sub_users.list()
    usable = [u for u in users if _is_usable(u)]
    if want:
        chosen = next((u for u in users if u.uuid == want or u.name == want), None)
    else:
        chosen = usable[0] if usable else None

    if chosen is None or not chosen.proxy_username or not chosen.proxy_password:
        raise ProxyHatConfigError(
            f'nodriver-proxyhat: no sub-user matched "{want}" (or it has no proxy credentials).'
            if want
            else "nodriver-proxyhat: no usable sub-user found (all suspended or out of traffic). "
            "Create one, top up, or pass sub_user."
        )
    return chosen.proxy_username, chosen.proxy_password
