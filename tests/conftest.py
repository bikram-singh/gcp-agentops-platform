import pytest


@pytest.fixture(autouse=True)
def _no_live_pricing(monkeypatch):
    """Tests must never call the real Cloud Billing API."""
    monkeypatch.setenv("AGENTOPS_LIVE_PRICING", "false")


@pytest.fixture(autouse=True)
def _no_real_audit_table(monkeypatch):
    """Tests must never write rows into the real BigQuery audit table (it mixes fake runs into the real trail)."""
    monkeypatch.delenv("AGENTOPS_AUDIT_TABLE", raising=False)
