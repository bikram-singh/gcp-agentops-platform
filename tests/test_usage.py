import json
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agents.common import config, usage
from ui.app import app

H = {"X-AgentOps-Action": "1"}


def ev(author, p, o, t=0):
    return SimpleNamespace(author=author, usage_metadata=SimpleNamespace(
        prompt_token_count=p, candidates_token_count=o, thoughts_token_count=t))


def test_price_follows_the_date():
    assert usage.price("gemini-3.8-flash", date(2026, 12, 2))["input"] == 0.75
    assert usage.price("gemini-3.8-flash", date(2027, 1, 2))["input"] == 1.5
    assert usage.price("some-other-model", date(2026, 12, 2))["output"] == 7.5


def test_meter_adds_events_and_thinking_tokens(monkeypatch):
    monkeypatch.setattr(usage, "date", SimpleNamespace(today=lambda: date(2026, 12, 2), fromisoformat=date.fromisoformat))
    m = usage.Meter("gemini-3.8-flash")
    m.add(ev("architect", 1000, 500, 500))
    m.add(SimpleNamespace(author="x", usage_metadata=None))
    m.add(ev("finops", 2000, 0))
    s = m.summary()
    assert (s["prompt_tokens"], s["output_tokens"], s["calls"]) == (3000, 1000, 2)
    assert s["usd"] == round((3000 * 0.75 + 1000 * 3.75) / 1e6, 4)
    assert s["by_agent"] == {"architect": 2000, "finops": 2000}


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTOPS_UI_ACTIONS", "true")
    monkeypatch.setattr(config, "OUTPUT_DIR", str(tmp_path))
    return TestClient(app, base_url="http://localhost:8080"), tmp_path


def test_daily_design_limit(local, monkeypatch):
    from agents.common import hosting
    client, base = local
    monkeypatch.setenv("AGENTOPS_DAILY_DESIGNS", "2")
    who = hosting.actor()
    rows = [{"ts": datetime.now(timezone.utc).isoformat(), "event": "designed", "run_id": "x", "actor": who, "details": "{}"}] * 2
    (base / "audit.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    r = client.post("/api/actions/design", headers=H, json={"request": "A private bucket for logs please"})
    assert r.status_code == 429 and "Daily limit" in r.json()["detail"]
    assert client.get("/api/mode").json()["daily_designs"] == 2


def test_runs_list_carries_usage(local):
    client, base = local
    d = base / "u1"
    d.mkdir()
    (d / "USAGE.json").write_text(json.dumps({"design": {"total_tokens": 1234, "usd": 0.01}}))
    run = client.get("/api/runs", headers=H).json()["runs"][0]
    assert run["usage"]["design"]["total_tokens"] == 1234
