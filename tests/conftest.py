import pytest


@pytest.fixture(autouse=True)
def _no_live_pricing(monkeypatch):
    """Tests must never call the real Cloud Billing API."""
    monkeypatch.setenv("AGENTOPS_LIVE_PRICING", "false")
