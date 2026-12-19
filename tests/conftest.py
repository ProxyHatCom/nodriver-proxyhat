import pytest


@pytest.fixture(autouse=True)
def _cdp_auth_path(monkeypatch):
    # These tests check the 0.2 CDP auth path; test_local_forwarder.py turns the forwarder back on.
    monkeypatch.setenv("PROXYHAT_LOCAL_FORWARDER", "0")
